#!/usr/bin/env python3
"""
migrate_v12: pasa un vault de vault-project 1.1.x a la estructura 1.2.0.

  1.1.x                                   1.2.0
  Proyectos/X/X.md                    →   Proyectos/X.md            (landing)
  Proyectos/X/X Brief.md (y demás)    →   Proyectos/X/Brief.md
  [[X Brief]]                         →   [[X/Brief]]               (en todo el vault)
  root: Proyectos/X/                  →   root: /ruta/absoluta/del/repo
  (sin campos)                        →   last_session, stack, related; source_commit en State

También crea `00 - Home/`, `Recursos/Playbooks/`, `Recursos/Tecnologías/`,
`_Templates/`, los índices y el nuevo `START HERE - AI.md`.

Por defecto es una vista previa: no escribe nada. Con --apply ejecuta.
`--root "X=/ruta"` fija el root de un proyecto a mano (repetible);
`--root "X="` lo deja vacío.

El source_commit inicial es una aproximación: el último commit del repo
anterior o igual a la fecha `updated` del State. El primer handoff lo fija.
"""

import argparse
import os
import re
import shutil
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vault_schema  # noqa: E402

TEMPLATES = os.path.join(HERE, "templates")
SCAN_SKIP = {"node_modules", ".venv", "venv", "Library", ".Trash", "__pycache__", "dist", "build", ".next"}


def norm_remote(url):
    url = (url or "").strip().lower()
    url = re.sub(r"^git@([^:]+):", r"\1/", url)
    url = re.sub(r"^[a-z+]+://", "", url)
    url = re.sub(r"^[^@/]+@", "", url)
    return url.rstrip("/").removesuffix(".git")


def scan_repos(bases, vault, depth=5):
    """{remote normalizado: ruta} de los repos Git encontrados bajo `bases`."""
    found = {}
    vault_real = os.path.realpath(vault)
    for base in bases:
        base = os.path.expanduser(base)
        if not os.path.isdir(base):
            continue
        start = base.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, _ in os.walk(base):
            if os.path.realpath(dirpath).startswith(vault_real):
                dirnames[:] = []
                continue
            if ".git" in dirnames:
                r = vault_schema.git(dirpath, "remote", "get-url", "origin", timeout=5)
                if r and r.returncode == 0 and r.stdout.strip():
                    found.setdefault(norm_remote(r.stdout), dirpath)
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SCAN_SKIP]
            if dirpath.count(os.sep) - start >= depth:
                dirnames[:] = []
    return found


def path_hints(body, vault):
    out = []
    for m in re.finditer(r"`((?:~|/)[^`]+)`", body):
        cand = os.path.expanduser(m.group(1).strip().rstrip("/"))
        if os.path.isdir(cand) and not os.path.realpath(cand).startswith(os.path.realpath(vault)):
            out.append(cand)
    return out


def approx_source_commit(root, day):
    if not root or not vault_schema.is_git_repo(root):
        return ""
    r = vault_schema.git(root, "rev-list", "-1", f"--before={day} 23:59:59", "HEAD")
    sha = r.stdout.strip() if r and r.returncode == 0 else ""
    if not sha:
        return ""
    r = vault_schema.git(root, "rev-parse", "--short", sha)
    return r.stdout.strip() if r and r.returncode == 0 else sha[:7]


def render(name, values):
    text = vault_schema.read(os.path.join(TEMPLATES, name)) or ""
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


def legacy_projects(vault):
    base = os.path.join(vault, vault_schema.PROYECTOS)
    out = []
    for entry in sorted(os.listdir(base), key=str.lower):
        folder = os.path.join(base, entry)
        if os.path.isdir(folder) and os.path.isfile(os.path.join(folder, f"{entry}.md")):
            out.append(entry)
    return out


def build_plan(vault, overrides, scan_bases):
    d = date.today().isoformat()
    projects = legacy_projects(vault)
    renames, link_map, fm_updates, creates, notes = [], {}, {}, {}, []
    remotes = None
    for name in projects:
        folder = os.path.join(vault, vault_schema.PROYECTOS, name)
        old_landing = os.path.join(folder, f"{name}.md")
        new_landing = vault_schema.landing_path(vault, name)
        if os.path.exists(new_landing):
            notes.append(f"[{name}] ya existe {vault_schema.PROYECTOS}/{name}.md: se omite el proyecto")
            continue
        renames.append((old_landing, new_landing))
        for note in vault_schema.CANONICAL_NOTES:
            old = os.path.join(folder, f"{name} {note}.md")
            new = os.path.join(folder, f"{note}.md")
            if os.path.exists(old):
                if os.path.exists(new):
                    notes.append(f"[{name}] {note}.md ya existe; no se renombra «{name} {note}.md»")
                    continue
                renames.append((old, new))
                link_map[f"{name} {note}".lower()] = f"{name}/{note}"
            elif not os.path.exists(new):
                creates[new] = render(f"{note}.md", {"name": name, "date": d, "objective": "_Pendiente._",
                                                     "scope": "_Pendiente._"})
                notes.append(f"[{name}] se crea {note}.md (no existía)")

        text = vault_schema.read(old_landing) or ""
        fm, body = vault_schema.parse_frontmatter(text)
        state_old = os.path.join(folder, f"{name} State.md")
        sfm, _ = vault_schema.parse_frontmatter(vault_schema.read(state_old) or vault_schema.read(
            os.path.join(folder, "State.md")) or "")
        state_day = str(sfm.get("updated") or fm.get("updated") or d)[:10]

        if name in overrides:
            root, how = overrides[name], "indicado a mano"
        elif vault_schema.root_ok(fm.get("root") or "") and os.path.isabs(os.path.expanduser(fm.get("root"))):
            root, how = vault_schema.expand_root(fm.get("root")), "ya era válido"
        else:
            hints = path_hints(body, vault)
            root, how = (hints[0], "ruta citada en la landing") if hints else ("", "")
            if not root and fm.get("remote"):
                if remotes is None:
                    remotes = scan_repos(scan_bases, vault)
                key = norm_remote(fm.get("remote"))
                if key in remotes:
                    root, how = remotes[key], f"repo con origin = {fm.get('remote')}"
        upd = {"root": root, "last_session": state_day}
        if "stack" not in fm:
            upd["stack"] = []
        if "related" not in fm:
            upd["related"] = []
        fm_updates[new_landing] = upd
        sc = approx_source_commit(root, state_day)
        fm_updates[os.path.join(folder, "State.md")] = {"source_commit": sc}
        notes.append(f"[{name}] root: {root or '(vacío)'}" + (f" — {how}" if how else "")
                     + (f" · source_commit≈{sc} (último commit ≤ {state_day})" if sc else ""))
    return projects, renames, link_map, fm_updates, creates, notes


def rewrite_links(text, link_map):
    if not link_map:
        return text, 0
    pattern = re.compile(r"(!?\[\[)([^\]|#^]+)((?:[#^][^\]|]*)?(?:\|[^\]]*)?\]\])")
    count = 0

    def sub(m):
        nonlocal count
        target = m.group(2).strip()
        new = link_map.get(target.lower())
        if not new:
            return m.group(0)
        count += 1
        return m.group(1) + new + m.group(3)
    return pattern.sub(sub, text), count


def md_files(vault):
    for dirpath, dirnames, filenames in os.walk(vault):
        dirnames[:] = [x for x in dirnames if not x.startswith(".")]
        for fn in filenames:
            if fn.endswith(".md"):
                yield os.path.join(dirpath, fn)


def scaffold(vault, apply, d):
    actions = []
    for rel in (vault_schema.HOME_DIR, vault_schema.PLAYBOOKS_DIR, vault_schema.TECH_DIR,
                vault_schema.TEMPLATES_DIR):
        if not os.path.isdir(os.path.join(vault, rel)):
            actions.append(f"crear carpeta {rel}/")
            if apply:
                os.makedirs(os.path.join(vault, rel), exist_ok=True)
    files = {
        os.path.join(vault_schema.HOME_DIR, "Projects Index.md"):
            "---\ntags: [home, indice]\ntype: index\n---\n\n# Projects Index\n\n"
            "```dataview\nTABLE status, area, kind, last_session\nFROM \"Proyectos\"\n"
            "WHERE type = \"project\"\nSORT last_session DESC\n```\n",
        os.path.join(vault_schema.PLAYBOOKS_DIR, "Playbooks Index.md"):
            "---\ntags: [recurso, indice]\ntype: index\n---\n\n# Playbooks Index\n\n"
            "> Soluciones reutilizables: síntoma, causa y solución comprobada. "
            "Se crean con `handoff.py --playbook-*`.\n",
    }
    for note in vault_schema.CANONICAL_NOTES + ["Landing", "Playbook"]:
        files[os.path.join(vault_schema.TEMPLATES_DIR, f"{note}.md")] = \
            vault_schema.read(os.path.join(TEMPLATES, f"{note}.md"))
    for rel, content in files.items():
        if not os.path.exists(os.path.join(vault, rel)):
            actions.append(f"crear {rel}")
            if apply:
                vault_schema.atomic_write(os.path.join(vault, rel), content)
    start = os.path.join(vault, vault_schema.START_HERE)
    new_start = render(vault_schema.START_HERE, {"date": d})
    if vault_schema.read(start) != new_start:
        actions.append(f"reescribir {vault_schema.START_HERE} (protocolo 1.2.0)")
        if apply:
            vault_schema.atomic_write(start, new_start)
    gi = os.path.join(vault, ".gitignore")
    if not os.path.exists(gi):
        actions.append("crear .gitignore")
        if apply:
            vault_schema.atomic_write(gi, ".DS_Store\n.vault-handoff.lock\n.vault-*.tmp\n.red-*.tmp\n"
                                          ".radar-*.tmp\n.obsidian/workspace*.json\n.trash/\n")
    return actions


def main():
    p = argparse.ArgumentParser(description="Migra el vault de vault-project 1.1.x a 1.2.0.")
    p.add_argument("--vault", default=vault_schema.DEFAULT_VAULT)
    p.add_argument("--apply", action="store_true", help="Ejecuta (sin esto solo muestra el plan)")
    p.add_argument("--root", action="append", default=[], help="'Proyecto=/ruta' para fijar root a mano")
    p.add_argument("--scan", action="append", default=[], help="Carpetas donde buscar repos por remote "
                                                                "(por defecto ~/Documents)")
    args = p.parse_args()
    vault = os.path.abspath(os.path.expanduser(args.vault))
    overrides = {}
    for item in args.root:
        name, _, path = item.partition("=")
        overrides[name.strip()] = vault_schema.expand_root(path) if path.strip() else ""
    d = date.today().isoformat()

    projects, renames, link_map, fm_updates, creates, notes = build_plan(
        vault, overrides, args.scan or ["~/Documents"])
    print(f"# Migración a vault-project 1.2.0 {'(APLICANDO)' if args.apply else '(vista previa)'}")
    print(f"Vault: {vault} · proyectos con estructura 1.1: {len(projects)}\n")
    print("## Estructura")
    for a in scaffold(vault, args.apply, d):
        print(f"- {a}")
    print("\n## Proyectos")
    for n in notes:
        print(f"- {n}")
    print("\n## Renombres")
    for old, new in renames:
        print(f"- {os.path.relpath(old, vault)} → {os.path.relpath(new, vault)}")

    link_counts = {}
    for path in md_files(vault):
        text = vault_schema.read(path)
        if text is None:
            continue
        _, n = rewrite_links(text, link_map)
        if n:
            link_counts[path] = n
    print(f"\n## Wikilinks reescritos: {sum(link_counts.values())} en {len(link_counts)} notas")
    for path, n in sorted(link_counts.items(), key=lambda x: -x[1])[:15]:
        print(f"- {os.path.relpath(path, vault)}: {n}")
    if len(link_counts) > 15:
        print(f"- … y {len(link_counts) - 15} notas más")

    if not args.apply:
        print("\nNada escrito. Repite con --apply para migrar.")
        return

    for path in list(link_counts):
        text, _ = rewrite_links(vault_schema.read(path), link_map)
        vault_schema.atomic_write(path, text)
    for old, new in renames:
        os.makedirs(os.path.dirname(new), exist_ok=True)
        shutil.move(old, new)
    for path, content in creates.items():
        vault_schema.atomic_write(path, content)
    for path, upd in fm_updates.items():
        text = vault_schema.read(path)
        if text is None:
            continue
        if path.endswith(f"{os.sep}State.md") and not upd.get("source_commit"):
            fm, _ = vault_schema.parse_frontmatter(text)
            if "source_commit" in fm:
                continue
            upd = {"source_commit": ""}
        if not path.endswith(f"{os.sep}State.md"):
            upd = dict(upd, updated=vault_schema.parse_frontmatter(text)[0].get("updated") or d)
        vault_schema.atomic_write(path, vault_schema.set_frontmatter(text, upd))
    print("\nMigración aplicada. Siguiente: python3 red.py && python3 radar.py && python3 lint.py --quiet")


if __name__ == "__main__":
    main()

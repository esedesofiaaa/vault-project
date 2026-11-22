#!/usr/bin/env python3
"""
vault-linter: diagnóstico del vault (no modifica nada salvo --fix-roots --apply).

Por proyecto:
  E  landing sin campos obligatorios o nota canónica que falta
  E  `root:` con una ruta que no existe o no es absoluta
  W  proyecto de código (kind software/repo) sin root
  W  root sin repo Git, o State sin source_commit habiendo repo
  E/W  repos extra (`repos:`): ruta inexistente, sin Git o sin marcador en repo_commits
  W  restos de la estructura anterior a 1.2 (Proyectos/X/X.md, "X Brief.md")
En todo el vault:
  W  wikilinks rotos
  E  posibles secretos (claves, tokens, contraseñas)

Uso:
    python3 lint.py [--vault RUTA] [--quiet] [--fix-roots [--apply]]
Sale con 1 si hay errores (E).
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vault_schema  # noqa: E402

LINK_RE = re.compile(r"!?\[\[([^\]|#^]+)(?:[#^][^\]|]*)?(?:\|[^\]]*)?\]\]")
SKIP_DIRS = {".git", ".obsidian", ".trash", "node_modules"}
PATH_HINT_RE = re.compile(r"`((?:~|/)[^`]+)`")


def walk_notes(vault):
    for dirpath, dirnames, filenames in os.walk(vault):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            yield os.path.join(dirpath, fn)


def link_index(vault):
    """Conjunto de destinos válidos: rutas relativas sin .md y nombres de adjuntos."""
    notes, files = set(), set()
    for path in walk_notes(vault):
        rel = os.path.relpath(path, vault).replace(os.sep, "/")
        if rel.endswith(".md"):
            notes.add(rel[:-3].lower())
        else:
            files.add(rel.lower())
    return notes, files


def resolves(target, notes, files):
    t = target.strip().replace("\\", "/").lower()
    if not t:
        return True
    if t.endswith(".md"):
        t = t[:-3]
    for pool in (notes, files):
        if t in pool or any(p.endswith("/" + t) for p in pool):
            return True
    return False


def propose_root(vault, name, fm, body):
    """Ruta candidata para `root:` a partir de rutas citadas en la landing o del remote."""
    for m in PATH_HINT_RE.finditer(body):
        cand = os.path.expanduser(m.group(1).strip().rstrip("/"))
        if os.path.isdir(cand) and not os.path.realpath(cand).startswith(os.path.realpath(vault)):
            return cand
    return ""


def lint(vault, quiet=False):
    errors, warns = [], []
    names = vault_schema.list_projects(vault)
    for name in names:
        landing = vault_schema.landing_path(vault, name)
        fm, body = vault_schema.parse_frontmatter(vault_schema.read(landing) or "")
        tag = f"[{name}]"
        missing = [k for k in vault_schema.LANDING_REQUIRED if k not in fm]
        if missing:
            errors.append(f"{tag} landing sin campos: {', '.join(missing)}")
        for note in vault_schema.CANONICAL_NOTES:
            if not os.path.exists(vault_schema.note_path(vault, name, note)):
                errors.append(f"{tag} falta {vault_schema.PROYECTOS}/{name}/{note}.md")
        dormant = vault_schema.is_dormant_status(fm.get("status"))
        root = fm.get("root") if isinstance(fm.get("root"), str) else ""
        if root.strip():
            if not vault_schema.root_ok(root) and not fm.get("host"):
                errors.append(f"{tag} root no existe o no es absoluto: {root}")
            elif vault_schema.root_ok(root):
                exp = vault_schema.expand_root(root)
                if not vault_schema.is_git_repo(exp):
                    if not dormant:
                        warns.append(f"{tag} el root no es un repo Git (sin chequeo SYNCED/DESYNCED)")
                else:
                    sfm, _ = vault_schema.parse_frontmatter(
                        vault_schema.read(vault_schema.note_path(vault, name, "State")) or "")
                    if not str(sfm.get("source_commit") or "").strip():
                        warns.append(f"{tag} State sin source_commit (se fija en el próximo handoff)")
        if fm.get("repos") and not dormant:
            sfm, _ = vault_schema.parse_frontmatter(
                vault_schema.read(vault_schema.note_path(vault, name, "State")) or "")
            marks = vault_schema.repo_markers(sfm)
            for repo in vault_schema.project_repos(fm):
                if repo["main"]:
                    continue
                if not os.path.isdir(repo["path"]):
                    errors.append(f"{tag} repo extra no existe: {repo['path']}")
                elif not vault_schema.is_git_repo(repo["path"]):
                    warns.append(f"{tag} repo extra sin Git: {repo['path']}")
                elif repo["label"] not in marks:
                    warns.append(f"{tag} sin marcador {repo['label']}@… en repo_commits del State "
                                 "(se fija en el próximo handoff)")
        if not root.strip() and vault_schema.is_repo_kind(fm.get("kind")) and not dormant:
            warns.append(f"{tag} kind {fm.get('kind')} sin root: no recibe context pack automático")
        folder = os.path.join(vault, vault_schema.PROYECTOS, name)
        if os.path.exists(os.path.join(folder, f"{name}.md")):
            warns.append(f"{tag} resto de 1.1: {vault_schema.PROYECTOS}/{name}/{name}.md")
        for note in vault_schema.CANONICAL_NOTES:
            if os.path.exists(os.path.join(folder, f"{name} {note}.md")):
                warns.append(f"{tag} resto de 1.1: {name} {note}.md (debería ser {note}.md)")

    # Carpetas de proyecto sin landing (estructura antigua o sin registrar).
    base = os.path.join(vault, vault_schema.PROYECTOS)
    for entry in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if os.path.isdir(os.path.join(base, entry)) and entry not in names and not entry.startswith("."):
            warns.append(f"[{entry}] carpeta sin landing {vault_schema.PROYECTOS}/{entry}.md")

    notes, files = link_index(vault)
    broken = {}
    templates = os.path.join(vault, vault_schema.TEMPLATES_DIR) + os.sep
    for path in walk_notes(vault):
        if not path.endswith(".md") or path.startswith(templates):
            continue
        text = vault_schema.read(path) or ""
        text = re.sub(r"```.*?```", "", text, flags=re.S)
        text = re.sub(r"`[^`\n]*`", "", text)
        rel = os.path.relpath(path, vault)
        for m in LINK_RE.finditer(text):
            if not resolves(m.group(1), notes, files):
                broken.setdefault(rel, []).append(m.group(1))
        hits = vault_schema.find_secrets(vault_schema.read(path) or "")
        if hits:
            errors.append(f"[secreto] posible secreto en {rel}: {', '.join(hits[:3])}")
    for rel, targets in sorted(broken.items()):
        uniq = sorted(set(targets))
        warns.append(f"[enlaces] {rel}: {len(targets)} roto(s) → " + ", ".join(f"[[{t}]]" for t in uniq[:6])
                     + (" …" if len(uniq) > 6 else ""))

    for e in errors:
        print(f"E {e}")
    for w in warns:
        print(f"W {w}")
    if not quiet or errors or warns:
        print(f"vault-linter: {len(names)} proyectos · {len(errors)} errores · {len(warns)} avisos")
    return 1 if errors else 0


def fix_roots(vault, apply):
    changed = 0
    for name in vault_schema.list_projects(vault):
        landing = vault_schema.landing_path(vault, name)
        text = vault_schema.read(landing) or ""
        fm, body = vault_schema.parse_frontmatter(text)
        if vault_schema.root_ok(fm.get("root") or ""):
            continue
        cand = propose_root(vault, name, fm, body)
        if not cand:
            print(f"[{name}] sin candidato (root actual: {fm.get('root') or '—'})")
            continue
        print(f"[{name}] root propuesto: {cand}")
        if apply:
            vault_schema.atomic_write(landing, vault_schema.set_frontmatter(text, {"root": cand}))
            changed += 1
    if apply:
        print(f"{changed} landing(s) actualizadas.")
    else:
        print("Vista previa: añade --apply para escribir.")


def main():
    p = argparse.ArgumentParser(description="Diagnóstico del vault.")
    p.add_argument("--vault", default=vault_schema.DEFAULT_VAULT)
    p.add_argument("--quiet", action="store_true", help="Solo problemas y resumen")
    p.add_argument("--fix-roots", action="store_true", help="Propone root: a partir de las rutas de la landing")
    p.add_argument("--apply", action="store_true", help="Con --fix-roots, escribe los roots propuestos")
    args = p.parse_args()
    if args.fix_roots:
        fix_roots(args.vault, args.apply)
        return
    sys.exit(lint(args.vault, args.quiet))


if __name__ == "__main__":
    main()

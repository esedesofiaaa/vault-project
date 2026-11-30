#!/usr/bin/env python3
"""
context-packer: arma el Context Pack de un proyecto del vault.

El pack es lo mínimo que un agente necesita para retomar un proyecto sin
explorar: Brief, Map y State (y con --full, Decisions, References y
Changelog), más el estado de sincronización entre el vault y el repo:

  SYNCED     el último handoff documentó el HEAD actual del repo.
  DESYNCED   hay commits posteriores al `source_commit` del State:
             revisarlos antes de editar código.
  UNKNOWN    sin root, sin repo Git o sin source_commit.

Si la landing declara repos extra (`repos:`), cada uno se compara con su
marcador en `repo_commits:` del State; basta uno adelantado para DESYNCED.

El cierre (handoff y playbooks) y los playbooks que casan con el stack van al
principio, antes de las notas, para que el recorte del hook no los elimine. Al
final añade decisiones de OTROS proyectos sobre las mismas tecnologías (vault_tech).

Uso:
    python3 pack.py <proyecto> [--full] [--vault RUTA]
    python3 pack.py --from-cwd RUTA [--full]
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vault_schema  # noqa: E402

MAX_NOTE_CHARS = 8000


def clean_note(text):
    """Cuerpo de una nota sin frontmatter, título, backlink ni bloques generados."""
    _, body = vault_schema.parse_frontmatter(text or "")
    body = vault_schema.strip_generated(body)
    out = []
    for line in body.split("\n"):
        if re.match(r"^#\s+", line) and not any(x.strip() for x in out):
            continue
        if re.match(r"^←\s*\[\[", line.strip()):
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def demote(text):
    """Baja un nivel los encabezados para que quepan bajo `## Nota`."""
    return re.sub(r"^(#{1,5})(\s)", r"#\1\2", text, flags=re.M)


def truncate(text, limit, rel):
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n\n… (truncado; nota completa en `{rel}`)"


def suggest_playbooks(vault, corpus, limit=3):
    """[(ruta relativa con .md, título)] de playbooks cuyas etiquetas aparecen en `corpus`."""
    base = os.path.join(vault, vault_schema.PLAYBOOKS_DIR)
    low = (corpus or "").lower()
    scored = []
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return []
    for entry in entries:
        if not entry.endswith(".md"):
            continue
        text = vault_schema.read(os.path.join(base, entry))
        if not text:
            continue
        fm, _ = vault_schema.parse_frontmatter(text)
        if fm.get("type") != "playbook":
            continue
        tags = vault_schema.tech_tags(fm.get("tech") or fm.get("technology"))
        tags = [t for t in tags if t not in vault_schema.TECH_BROAD]
        score = sum(1 for t in tags if re.search(vault_schema.tech_pattern(t), low))
        if score:
            title = entry[:-3].split(" - ", 1)[-1]
            scored.append((score, fm.get("updated") or "", os.path.join(vault_schema.PLAYBOOKS_DIR, entry), title))
    scored.sort(key=lambda x: (-x[0], str(x[1])), reverse=False)
    return [(rel, title) for _, _, rel, title in scored[:limit]]


def desynced_commits(root, source_commit, limit=10):
    """Líneas `hash fecha asunto` de los commits del repo posteriores a source_commit."""
    r = vault_schema.git(root, "log", f"--max-count={limit}", "--format=%h %ad %s", "--date=short",
                         f"{source_commit}..HEAD")
    if not r or r.returncode != 0:
        return []
    lines = [x for x in r.stdout.splitlines() if x.strip()]
    total = vault_schema.git(root, "rev-list", "--count", f"{source_commit}..HEAD")
    try:
        n = int(total.stdout.strip())
    except (AttributeError, ValueError):
        n = len(lines)
    if n > len(lines):
        lines.append(f"… y {n - len(lines)} más")
    return lines


def sync_detail(rows):
    """Resumen en una línea del estado de los repos del proyecto."""
    if not rows:
        return "sin root"
    if len(rows) == 1:
        return rows[0]["detail"]
    bad = [r for r in rows if r["status"] != "SYNCED"]
    if not bad:
        return f"los {len(rows)} repos al día"
    return "; ".join(f"{r['label']}: {r['detail']}" for r in bad)


def desync_reminder(name, detail):
    """Instrucción para el agente cuando el vault va detrás del repo."""
    return (f"⚠ ACCIÓN AL EMPEZAR: el vault de «{name}» está DESYNCED ({detail}). En tu primera respuesta, "
            "antes de cualquier otra cosa, recuérdale a la usuaria este desfase con la lista de commits del "
            "pack y pregúntale cómo quiere abordarlo (por ejemplo: revisar esos commits y preparar un handoff "
            "con --dry-run, o dejarlo para más tarde). No lo resuelvas ni escribas en el vault por tu cuenta.")


def closing_rules(vault, name):
    """Reglas de cierre y de playbooks; van al inicio del pack."""
    return ["## Reglas de la sesión", "",
            "- Cierre: al terminar un bloque de trabajo relevante (no cada tarea), PROPÓN el handoff: "
            f"`handoff.py \"{name}\" --dry-run …`, muestra a la usuaria qué se escribirá y "
            "ejecútalo con --approved CÓDIGO solo tras su visto bueno; si algo cambia después, muestra solo la "
            "diferencia y vuelve a pedirlo. El commit del vault necesita su propio sí.",
            f"- Error de entorno o herramienta: lista solo los títulos "
            f"(`ls \"{os.path.join(vault, vault_schema.PLAYBOOKS_DIR)}\"`) y abre un playbook únicamente si su título "
            "coincide con la herramienta y el síntoma; si ninguno coincide, no abras ninguno.",
            "- Playbook: si resuelves un problema que costó varios intentos o tuvo una causa no evidente, "
            "con solución comprobada y repetible en otro proyecto, PROPÓNLO en ese momento sin esperar a "
            "que lo pidan (`--playbook-only` lo escribe solo a él). Título: "
            "`Herramienta - síntoma concreto`, con el texto literal del error si lo hay. En todo handoff declara el resultado: "
            "`--playbook-*` o `--no-playbook \"motivo\"`.", ""]


def build_pack(vault, name, full=False, note_limit=MAX_NOTE_CHARS, extras=True):
    landing = vault_schema.landing_path(vault, name)
    text = vault_schema.read(landing)
    if text is None:
        raise FileNotFoundError(f"No existe la landing {os.path.relpath(landing, vault)}")
    fm, _ = vault_schema.parse_frontmatter(text)
    state_text = vault_schema.read(vault_schema.note_path(vault, name, "State")) or ""
    sfm, _ = vault_schema.parse_frontmatter(state_text)
    label, rows = vault_schema.project_sync(fm, sfm)

    out = [f"# Context Pack — {name}", ""]
    out.append(f"- Landing: `{vault_schema.PROYECTOS}/{name}.md` · status: {fm.get('status') or '?'}"
               f" · kind: {fm.get('kind') or '?'}")
    out.append(f"- root: `{fm.get('root') or '(sin root)'}`")
    out.append(f"- Sync: **{label}** — {sync_detail(rows)}")
    if len(rows) > 1:
        for r in rows:
            out.append(f"  - {r['label']} (`{r['path']}`): {r['status']} — {r['detail']}")
    for r in rows:
        if r["status"] == "DESYNCED":
            out.append(f"  → Revisa `git -C \"{r['path']}\" log --oneline {r['marker']}..HEAD` antes de editar código.")
            for line in desynced_commits(r["path"], r["marker"]):
                out.append(f"    - {line}")
    last = fm.get("last_session") or sfm.get("updated")
    if last:
        out.append(f"- Última sesión: {last}")
    out.append("")
    out += closing_rules(vault, name)
    top = len(out)        # aquí se insertan después los playbooks sugeridos

    notes = ["Brief", "Map", "State"] + (["Decisions", "References", "Changelog"] if full else [])
    corpus = []
    for note in notes:
        rel = f"{vault_schema.PROYECTOS}/{name}/{note}.md"
        raw = vault_schema.read(os.path.join(vault, rel))
        if raw is None:
            out += [f"## {note}", "", f"(falta `{rel}`)", ""]
            continue
        body = clean_note(raw)
        if note in ("Brief", "Map", "State"):
            corpus.append(body)
        out += [f"## {note}", "", truncate(demote(body), note_limit, rel) or "(vacía)", ""]

    if extras:
        try:
            stack = fm.get("stack")
            corpus_text = "\n".join(corpus) + "\n" + " ".join(vault_schema.tech_tags(stack))
            playbooks = suggest_playbooks(vault, corpus_text)
            if playbooks:
                out[top:top] = (["## Playbooks sugeridos", ""]
                                + [f"- `{rel}` — {title}" for rel, title in playbooks] + [""])
            import vault_tech
            techs, decisions = vault_tech.cross_project_decisions(vault, name, corpus_text)
            if decisions:
                out += ["## Decisiones de otros proyectos (misma tecnología)", ""]
                for other, when, tag, summary in decisions:
                    out.append(f"- [{tag}] {other}{' · ' + when if when else ''}: {summary}")
                out.append("")
        except Exception:  # los extras nunca deben romper el pack
            pass

    return "\n".join(out).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description="Context Pack de un proyecto del vault.")
    parser.add_argument("project", nargs="?", help="Nombre del proyecto (Proyectos/<nombre>.md)")
    parser.add_argument("--from-cwd", metavar="RUTA", help="Detecta el proyecto por su root")
    parser.add_argument("--full", action="store_true", help="Incluye Decisions, References y Changelog")
    parser.add_argument("--vault", default=vault_schema.DEFAULT_VAULT, help="Ruta al vault")
    args = parser.parse_args()

    name = args.project
    if args.from_cwd:
        name = vault_schema.find_project_for_path(args.vault, args.from_cwd)
        if not name:
            print(f"Ningún proyecto del vault tiene un root que contenga {args.from_cwd}", file=sys.stderr)
            sys.exit(1)
    if not name:
        parser.error("indica el proyecto o --from-cwd")
    try:
        print(build_pack(args.vault, name, full=args.full), end="")
    except FileNotFoundError as e:
        names = ", ".join(vault_schema.list_projects(args.vault)) or "(ninguno)"
        print(f"{e}. Proyectos: {names}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
vault-red: teje los enlaces que convierten el vault en una red y no en un
archipiélago de carpetas.

Dataview lista notas pero no crea enlaces: en el grafo de Obsidian un índice
hecho con consultas es un nodo suelto. Este script escribe enlaces reales
(wikilinks) en bloques generados, delimitados por marcadores, sin tocar el
resto de la nota:

  · Landing de cada proyecto  → todas las notas de su carpeta, los playbooks
    que casan con su stack, y sus proyectos relacionados (por `related:`,
    en ambos sentidos, y por playbooks compartidos).
  · Cada playbook             → los proyectos donde aplica.
  · Projects Index            → todas las landings, agrupadas por área.
  · Playbooks Index           → todos los playbooks, agrupados por tecnología.

Así dos proyectos que comparten stack quedan a dos saltos (por el playbook),
y toda nota de proyecto cuelga de su landing.

Sin LLM en el loop. Sin dependencias externas. Idempotente: una nota solo se
reescribe si su bloque cambia. `handoff.py` lo ejecuta en cada cierre.

Uso:
    python3 red.py [--vault RUTA] [--check] [--quiet]

  --check   no escribe; informa de cuántas notas cambiarían y sale con 1 si alguna
"""

import argparse
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vault_schema  # noqa: E402
import vault_tech  # noqa: E402
import pack  # noqa: E402

DEFAULT_VAULT = vault_schema.DEFAULT_VAULT
PROYECTOS = vault_schema.PROYECTOS
PLAYBOOKS = vault_schema.PLAYBOOKS_DIR
PROJECTS_INDEX = os.path.join(vault_schema.HOME_DIR, "Projects Index.md")
PLAYBOOKS_INDEX = os.path.join(PLAYBOOKS, "Playbooks Index.md")

BEGIN = "<!-- red:inicio — generado por vault-red, no editar a mano -->"
END = "<!-- red:fin -->"
BLOCK_RE = re.compile(r"\n*<!-- red:inicio[^\n]*-->\n.*?<!-- red:fin -->\n?", re.S)

# Changelog cumple la función del Log.md del playbook original.
CANONICAL_ORDER = list(vault_schema.CANONICAL_NOTES)
# Playbooks enlazados por proyecto (el pack sugiere 3; la red admite más).
MAX_PLAYBOOKS_PER_PROJECT = 5
# Proyectos vecinos por stack compartido que se enlazan desde cada landing.
MAX_NEIGHBOURS = 4
# Decisiones listadas en cada nota de tecnología (las más recientes).
MAX_DECISIONS_PER_TECH = 15
TECH_INDEX = os.path.join(vault_tech.TECH_DIR, "Tecnologías.md")


def read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def atomic_write(path, content):
    fd, tmp = tempfile.mkstemp(prefix=".red-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o777)
        else:
            os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def link(target, alias=None):
    """Wikilink a `target` (ruta relativa al vault, sin .md)."""
    target = target.replace(os.sep, "/")
    alias = alias if alias is not None else target.rsplit("/", 1)[-1]
    # `|` y `]` romperían el enlace; en el alias se sustituyen.
    alias = alias.replace("|", "-").replace("[", "(").replace("]", ")")
    return f"[[{target}|{alias}]]" if alias != target else f"[[{target}]]"


def set_block(text, body):
    """Sustituye (o añade al final) el bloque generado. `body` vacío lo quita."""
    stripped = BLOCK_RE.sub("\n", text).rstrip("\n")
    if not body:
        return stripped + "\n"
    return f"{stripped}\n\n{BEGIN}\n{body.rstrip()}\n{END}\n"


def collect_projects(vault):
    """{nombre: {landing, fm, notes[(rel_sin_md, titulo)], corpus}} por landing."""
    base = os.path.join(vault, PROYECTOS)
    projects = {}
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return projects
    for entry in entries:
        path = os.path.join(base, entry)
        if not entry.endswith(".md") or not os.path.isfile(path):
            continue
        text = read(path)
        if text is None:
            continue
        fm, _ = vault_schema.parse_frontmatter(text)
        if fm.get("type") not in vault_schema.PROJECT_LANDING_TYPES:
            continue
        name = entry[:-3]
        notes, corpus = [], []
        folder = os.path.join(base, name)
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fn in sorted(filenames):
                if not fn.endswith(".md") or fn.startswith("."):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, vault)[:-3]
                notes.append((rel, fn[:-3], os.path.relpath(dirpath, folder)))
                if dirpath == folder and fn[:-3] in ("Brief", "Map", "State"):
                    body = read(full)
                    if body:
                        corpus.append(vault_schema.parse_frontmatter(body)[1])
        projects[name] = {"landing": path, "text": text, "fm": fm, "notes": notes,
                          "corpus": "\n".join(corpus)}
    return projects


def declared_related(fm):
    value = fm.get("related")
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        name = re.sub(r"^\[\[|\]\]$", "", str(item).strip()).split("|")[0].strip()
        if name:
            out.append(name)
    return out


def playbook_title(filename):
    stem = filename[:-3]
    return stem.split(" - ", 1)[1] if " - " in stem else stem


def collect_playbooks(vault):
    """{archivo: {path, text, fm, tags}} de los playbooks con `type: playbook`."""
    base = os.path.join(vault, PLAYBOOKS)
    out = {}
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return out
    for entry in entries:
        if not entry.endswith(".md"):
            continue
        path = os.path.join(base, entry)
        text = read(path)
        if text is None:
            continue
        fm, _ = vault_schema.parse_frontmatter(text)
        if fm.get("type") != "playbook":
            continue
        tags = fm.get("tech")
        tags = [str(x).lower() for x in tags] if isinstance(tags, list) and tags \
            else vault_schema.tech_tags(fm.get("technology"))
        out[entry] = {"path": path, "text": text, "fm": fm, "tags": tags}
    return out


def origin_projects(text, projects):
    """Proyectos enlazados a mano en el playbook, fuera del bloque generado
    (handoff.py escribe ahí el proyecto donde se resolvió el problema)."""
    manual = BLOCK_RE.sub("\n", text)
    found = []
    for m in re.finditer(r"\[\[([^\]|#^]+)", manual):
        name = m.group(1).strip().split("/")[-1]
        if name in projects and name not in found:
            found.append(name)
    return found


def build(vault):
    """Calcula el contenido nuevo de cada nota afectada: {ruta: texto}."""
    projects = collect_projects(vault)
    playbooks = collect_playbooks(vault)
    changes = {}

    # Proyecto ↔ playbook: por etiquetas (misma lógica que el pack) y por origen.
    proj_playbooks = {name: [] for name in projects}
    pb_projects = {entry: [] for entry in playbooks}
    for entry, pb in playbooks.items():
        for name in origin_projects(pb["text"], projects):
            pb_projects[entry].append(name)
            proj_playbooks[name].append(entry)
    for name, proj in projects.items():
        if not proj["corpus"]:
            continue
        for rel, _ in pack.suggest_playbooks(vault, proj["corpus"], limit=MAX_PLAYBOOKS_PER_PROJECT):
            entry = os.path.basename(rel)
            if entry in playbooks and entry not in proj_playbooks[name]:
                proj_playbooks[name].append(entry)
                pb_projects[entry].append(name)

    # Proyecto ↔ proyecto: `related:` declarado, hecho simétrico.
    related = {name: [] for name in projects}
    for name, proj in projects.items():
        for other in declared_related(proj["fm"]):
            if other in projects and other != name:
                if other not in related[name]:
                    related[name].append(other)
                if name not in related[other]:
                    related[other].append(name)

    # Tecnologías: vocabulario = semillas + etiquetas de playbooks + `tech:` de
    # decisiones + `stack:` de landings. Una tecnología tiene nota si la usan
    # al menos dos proyectos y hay algo que contar de ella (una decisión o un
    # playbook): con un solo proyecto no hay nada que transferir.
    decisions = vault_tech.project_decisions(vault)
    vocab = set(vault_schema.TECH_SEED)
    for pb in playbooks.values():
        vocab.update(pb["tags"])
    for entries in decisions.values():
        for e in entries:
            vocab.update(e["tech"])
    stacks = {}
    for name, proj in projects.items():
        stack = proj["fm"].get("stack")
        stack = vault_schema.tech_tags(" ".join(stack) if isinstance(stack, list) else stack)
        stacks[name] = stack
        vocab.update(stack)
    vocab -= vault_schema.TECH_BROAD
    tech_projects, tech_playbooks, tech_decisions = {}, {}, {}
    for name, proj in projects.items():
        found = set(stacks[name]) | set(vault_tech.techs_in(proj["corpus"], vocab))
        for tag in found & vocab:
            tech_projects.setdefault(tag, []).append(name)
    for entry, pb in playbooks.items():
        for tag in pb["tags"]:
            if tag in vocab:
                tech_playbooks.setdefault(tag, []).append(entry)
    for name, entries in decisions.items():
        if name not in projects:
            continue
        for e in entries:
            for tag in vocab:
                if vault_tech.matches(e, tag):
                    tech_decisions.setdefault(tag, []).append((e["date"], name, e["summary"]))
    project_names = {n.lower() for n in projects}
    techs = sorted(tag for tag in vocab
                   if tag not in project_names
                   and len(tech_projects.get(tag, [])) >= 2
                   and (tech_decisions.get(tag) or tech_playbooks.get(tag)))
    proj_techs = {name: [t for t in techs if name in tech_projects.get(t, [])] for name in projects}

    tech_dir = os.path.join(vault, vault_tech.TECH_DIR)
    for tag in techs:
        lines = ["## Proyectos", ""]
        lines += [f"- {link(os.path.join(PROYECTOS, n), n)}"
                  for n in sorted(tech_projects.get(tag, []), key=str.lower)]
        found = sorted(tech_decisions.get(tag, []), key=lambda d: (d[0], d[1]), reverse=True)
        if found:
            lines += ["", "## Decisiones", ""]
            for when, name, summary in found[:MAX_DECISIONS_PER_TECH]:
                lines.append(f"- {link(os.path.join(PROYECTOS, name, 'Decisions'), name)}"
                             f"{' · ' + when if when else ''} — {summary}")
            if len(found) > MAX_DECISIONS_PER_TECH:
                lines.append(f"- … y {len(found) - MAX_DECISIONS_PER_TECH} más antiguas en los "
                             f"Decisions de esos proyectos")
        if tech_playbooks.get(tag):
            lines += ["", "## Playbooks", ""]
            lines += [f"- {link(os.path.join(PLAYBOOKS, e[:-3]), playbook_title(e))}"
                      for e in sorted(tech_playbooks[tag], key=str.lower)]
        path = os.path.join(tech_dir, f"{tag}.md")
        existing = read(path)
        base = existing if existing is not None else (
            f"---\ntags: [tecnologia, recurso]\ntype: tecnologia\ntech: {tag}\n---\n\n# {tag}\n\n"
            f"> Lo que se sabe de `{tag}` en todos los proyectos. El bloque de abajo se genera; "
            f"las notas propias van aquí arriba.\n")
        new = set_block(base, "\n".join(lines))
        if new != existing:
            changes[path] = new
    # Notas de tecnologías que ya no califican: se vacía su bloque y, si no
    # tienen nada escrito a mano, se marcan para borrar.
    removals = []
    for tag in vault_tech.tech_notes(vault):
        if tag in techs or tag == "Tecnologías":
            continue
        path = os.path.join(tech_dir, f"{tag}.md")
        existing = read(path) or ""
        manual = vault_schema.parse_frontmatter(BLOCK_RE.sub("\n", existing))[1]
        own = [l for l in manual.split("\n") if l.strip() and not l.startswith(("#", ">"))]
        if own:
            emptied = set_block(existing, "")
            if emptied != existing:
                changes[path] = emptied
        else:
            removals.append(path)
    if techs:
        index_path = os.path.join(vault, TECH_INDEX)
        existing = read(index_path)
        base = existing if existing is not None else (
            "---\ntags: [recurso, indice, tecnologia]\ntype: recurso\narea: ai\n---\n\n# Tecnologías\n\n"
            "> Capa de conocimiento transversal: una nota por tecnología con los proyectos que la "
            "usan, lo que se decidió sobre ella y los playbooks. Generado por `vault-red`.\n")
        lines = ["## Todas", ""]
        for tag in techs:
            n_p, n_d = len(tech_projects.get(tag, [])), len(tech_decisions.get(tag, []))
            lines.append(f"- {link(os.path.join(vault_tech.TECH_DIR, tag), tag)} — "
                         f"{n_p} proyecto{'s' if n_p != 1 else ''}, {n_d} decisi{'ones' if n_d != 1 else 'ón'}")
        new = set_block(base, "\n".join(lines))
        if new != existing:
            changes[index_path] = new
    changes["__removals__"] = removals

    # Landings
    for name, proj in projects.items():
        lines = ["## Red", ""]
        canon = {title: rel for rel, title, sub in proj["notes"] if sub == "." and title in CANONICAL_ORDER}
        notes = [link(canon[t], t) for t in CANONICAL_ORDER if t in canon]
        if notes:
            lines.append("- Notas: " + " · ".join(notes))
        docs = [link(rel, title if sub == "." else f"{sub}/{title}".replace(os.sep, "/"))
                for rel, title, sub in proj["notes"]
                if not (sub == "." and title in CANONICAL_ORDER)]
        if docs:
            lines.append("- Documentos: " + " · ".join(docs))
        if proj_playbooks[name]:
            lines.append("- Playbooks: " + " · ".join(
                link(os.path.join(PLAYBOOKS, e[:-3]), playbook_title(e)) for e in proj_playbooks[name]))
        if proj_techs[name]:
            lines.append("- Tecnologías: " + " · ".join(
                link(os.path.join(vault_tech.TECH_DIR, t), t) for t in proj_techs[name]))
        if related[name]:
            lines.append("- Relacionados: " + " · ".join(link(os.path.join(PROYECTOS, o), o)
                                                         for o in sorted(related[name], key=str.lower)))
        # Vecinos por stack: proyectos que comparten playbooks. Son las
        # conexiones laterales de la red (no pasan por ningún índice).
        shared = {}
        for entry in proj_playbooks[name]:
            for other in pb_projects[entry]:
                if other != name and other not in related[name]:
                    shared[other] = shared.get(other, 0) + 1
        neighbours = sorted(shared, key=lambda o: (-shared[o], o.lower()))[:MAX_NEIGHBOURS]
        if neighbours:
            lines.append("- Mismo stack: " + " · ".join(link(os.path.join(PROYECTOS, o), o)
                                                       for o in neighbours))
        body = "\n".join(lines) if len(lines) > 2 else ""
        new = set_block(proj["text"], body)
        if new != proj["text"]:
            changes[proj["landing"]] = new

    # Playbooks
    for entry, pb in playbooks.items():
        names = sorted(set(pb_projects[entry]), key=str.lower)
        body = ""
        if names:
            body = "## Proyectos donde aplica\n\n" + "\n".join(
                f"- {link(os.path.join(PROYECTOS, n), n)}" for n in names)
        new = set_block(pb["text"], body)
        if new != pb["text"]:
            changes[pb["path"]] = new

    # Projects Index
    index_path = os.path.join(vault, PROJECTS_INDEX)
    index_text = read(index_path)
    if index_text is not None and projects:
        by_area = {}
        for name, proj in projects.items():
            area = proj["fm"].get("area")
            area = area.strip() if isinstance(area, str) and area.strip() else "sin área"
            by_area.setdefault(area, []).append(name)
        lines = ["## Todos los proyectos", "",
                 "> Enlaces reales (las tablas de arriba son consultas y no cuentan en el grafo)."]
        for area in sorted(by_area, key=str.lower):
            lines += ["", f"### {area}", ""]
            for name in sorted(by_area[area], key=str.lower):
                status = projects[name]["fm"].get("status")
                suffix = f" — {status}" if isinstance(status, str) and status and status != "activo" else ""
                lines.append(f"- {link(os.path.join(PROYECTOS, name), name)}{suffix}")
        new = set_block(index_text, "\n".join(lines))
        if new != index_text:
            changes[index_path] = new

    # Playbooks Index
    pb_index_path = os.path.join(vault, PLAYBOOKS_INDEX)
    pb_index_text = read(pb_index_path)
    if pb_index_text is not None and playbooks:
        by_tech = {}
        for entry, pb in playbooks.items():
            key = pb["tags"][0] if pb["tags"] else "general"
            by_tech.setdefault(key, []).append(entry)
        lines = ["## Todos los playbooks", ""]
        for key in sorted(by_tech, key=str.lower):
            for entry in sorted(by_tech[key], key=str.lower):
                tags = ", ".join(playbooks[entry]["tags"]) or "general"
                lines.append(f"- {link(os.path.join(PLAYBOOKS, entry[:-3]), playbook_title(entry))} ({tags})")
        new = set_block(pb_index_text, "\n".join(lines))
        if new != pb_index_text:
            changes[pb_index_path] = new

    return changes


def main():
    parser = argparse.ArgumentParser(description="Teje los enlaces generados del vault.")
    parser.add_argument("--vault", default=DEFAULT_VAULT, help="Ruta al vault de Obsidian")
    parser.add_argument("--check", action="store_true", help="No escribe; sale con 1 si habría cambios")
    parser.add_argument("--quiet", action="store_true", help="No imprime el resumen")
    args = parser.parse_args()

    if not os.path.isdir(os.path.join(args.vault, PROYECTOS)):
        print(f"Error: no existe '{os.path.join(args.vault, PROYECTOS)}'", file=sys.stderr)
        sys.exit(2)

    changes = build(args.vault)
    removals = changes.pop("__removals__", [])
    if args.check:
        if not args.quiet:
            print(f"vault-red: {len(changes)} nota(s) cambiarían.")
            for path in sorted(changes):
                print(f"  - {os.path.relpath(path, args.vault)}")
            for path in removals:
                print(f"  - (se borraría) {os.path.relpath(path, args.vault)}")
        sys.exit(1 if (changes or removals) else 0)
    for path, content in changes.items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write(path, content)
    for path in removals:
        try:
            os.remove(path)
        except OSError:
            pass
    if not args.quiet:
        print(f"vault-red: {len(changes)} nota(s) actualizadas"
              + (f", {len(removals)} nota(s) de tecnología retiradas." if removals else "."))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
vault-radar: genera `00 - Home/Radar.md`, la vista única de trabajo abierto.

Dataview no puede leer secciones de una nota, así que el Open Work de cada
proyecto quedaba repartido en decenas de State.md sin ninguna vista de
conjunto. Este script lo junta en una sola nota:

  1. En curso: proyectos con sesión reciente, con su foco, bloqueo y Open Work.
  2. Sin documentar: repos con commits posteriores al último handoff.
  3. Sin root válido: proyectos que no reciben context pack automático.

Sin LLM en el loop. Sin dependencias externas. `handoff.py` lo ejecuta al
cerrar cada sesión; también se puede lanzar a mano.

Uso:
    python3 radar.py [--vault RUTA] [--days N] [--stdout] [--quiet]
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vault_schema  # noqa: E402

DEFAULT_VAULT = vault_schema.DEFAULT_VAULT
PROYECTOS_DIR = vault_schema.PROYECTOS
RADAR_REL = os.path.join(vault_schema.HOME_DIR, "Radar.md")
MAX_ITEMS = 6           # ítems de Open Work mostrados por proyecto
MAX_ITEM_CHARS = 220

PLACEHOLDER_RE = re.compile(r"^\(?\s*(pendiente|none|ninguno|n/a|sin\b.*)\s*\)?\.?$", re.I)
DONE_RE = re.compile(r"^\s*[-*]\s*\[[xX]\]")
ITEM_RE = re.compile(r"^\s{0,3}(?:[-*]|\d+[.)])\s+(?:\[\s?\]\s*)?(.*\S)\s*$")


def read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def parse_day(value):
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def open_items(section):
    """Ítems de primer nivel sin marcar de una sección Open Work."""
    items = []
    for line in section.split("\n"):
        if DONE_RE.match(line):
            continue
        m = ITEM_RE.match(line)
        if not m:
            continue
        text = m.group(1).strip()
        if not text or PLACEHOLDER_RE.match(text):
            continue
        if len(text) > MAX_ITEM_CHARS:
            text = text[:MAX_ITEM_CHARS - 1].rstrip() + "…"
        items.append(text)
    return items


def status_field(section, key):
    m = re.search(rf"^\s*[-*]\s*{key}\s*:\s*(.+?)\s*$", section, re.I | re.M)
    return m.group(1).strip() if m else ""


def git_delta(root, source_commit):
    """(commits sin documentar, HEAD corto) del repo en `root` respecto a
    `source_commit`; None si no se puede calcular."""
    if not root or not source_commit or str(source_commit).startswith("-"):
        return None
    path = os.path.expanduser(root)
    if not os.path.isabs(path) or not os.path.isdir(os.path.join(path, ".git")):
        return None
    try:
        count = subprocess.run(["git", "-C", path, "rev-list", "--count", f"{source_commit}..HEAD"],
                               capture_output=True, text=True, timeout=10)
        head = subprocess.run(["git", "-C", path, "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if count.returncode != 0 or head.returncode != 0:
        return None
    try:
        return int(count.stdout.strip()), head.stdout.strip()
    except ValueError:
        return None


def repo_deltas(fm, sfm):
    """[(etiqueta, commits sin documentar, HEAD)] de cada repo del proyecto con desfase."""
    out = []
    marks = vault_schema.repo_markers(sfm)
    for repo in vault_schema.project_repos(fm):
        d = git_delta(repo["path"], marks.get(repo["label"]))
        if d and d[0] > 0:
            out.append((repo["label"], d[0], d[1]))
    return out


def collect(vault, today):
    """Lee landings y States. Devuelve una lista de dicts, uno por proyecto."""
    base = os.path.join(vault, PROYECTOS_DIR)
    projects = []
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return projects
    for entry in entries:
        if not entry.endswith(".md"):
            continue
        text = read(os.path.join(base, entry))
        if text is None:
            continue
        fm, _ = vault_schema.parse_frontmatter(text)
        if fm.get("type") not in vault_schema.PROJECT_LANDING_TYPES:
            continue
        name = entry[:-3]
        status = fm.get("status") if isinstance(fm.get("status"), str) else ""
        root_raw = fm.get("root")
        root = root_raw.strip() if isinstance(root_raw, str) else ""
        state_text = read(os.path.join(base, name, "State.md")) or ""
        sfm, sbody = vault_schema.parse_frontmatter(state_text)
        last = parse_day(fm.get("last_session")) or parse_day(sfm.get("updated"))
        session = vault_schema.extract_section(sbody, "Session Status")
        expanded = os.path.expanduser(root) if root else ""
        projects.append({
            "name": name,
            "status": status,
            "dormant": vault_schema.is_dormant_status(status),
            "last": last,
            "age": (today - last).days if last else None,
            "root": root,
            "root_ok": bool(expanded and os.path.isabs(expanded) and os.path.isdir(expanded)),
            # `host:` = el root vive en otra máquina (`remote:` es la URL de Git).
            "remote": bool(fm.get("host")),
            "kind": fm.get("kind") if isinstance(fm.get("kind"), str) else "",
            "focus": status_field(session, "current_focus"),
            "blocker": status_field(session, "blocker"),
            "items": open_items(vault_schema.extract_section(sbody, "Open Work")),
            "deltas": repo_deltas(fm, sfm),
        })
    return projects


def render(projects, today, days):
    active = sorted((p for p in projects if not p["dormant"] and p["age"] is not None and p["age"] <= days),
                    key=lambda p: (p["age"], p["name"].lower()))
    total_items = sum(len(p["items"]) for p in active)
    out = [
        "---",
        "tags: [home, dashboard, radar]",
        "type: dashboard",
        f"updated: {today.isoformat()}",
        "---",
        "",
        "# Radar",
        "",
        "> Generado por `vault-radar` en cada handoff. No editar a mano: se sobrescribe.",
        f"> {len(active)} proyectos con sesión en los últimos {days} días · {total_items} ítems abiertos.",
        "",
        "## En curso",
        "",
    ]
    if not active:
        out.append("(ningún proyecto con sesión reciente)")
        out.append("")
    for p in active:
        when = "hoy" if p["age"] == 0 else ("ayer" if p["age"] == 1 else f"hace {p['age']} días")
        out.append(f"### [[{p['name']}]] — {when}")
        out.append("")
        if p["focus"] and not PLACEHOLDER_RE.match(p["focus"]):
            out.append(f"- Foco: {p['focus']}")
        if p["blocker"] and p["blocker"].lower() not in ("none", "ninguno", "no", "-"):
            out.append(f"- ⛔ Bloqueo: {p['blocker']}")
        shown = p["items"][:MAX_ITEMS]
        for item in shown:
            out.append(f"- [ ] {item}")
        if len(p["items"]) > len(shown):
            out.append(f"- … y {len(p['items']) - len(shown)} más en [[{p['name']}/State]]")
        if not shown:
            out.append("- (sin trabajo abierto registrado)")
        out.append("")

    undocumented = sorted((p for p in projects if p["deltas"] and not p["dormant"]),
                          key=lambda p: -sum(d[1] for d in p["deltas"]))
    out += ["## Sin documentar", "",
            "> Repos con commits posteriores al último handoff. Revisarlos antes de tocar código.", ""]
    if undocumented:
        for p in undocumented:
            for label, n, head in p["deltas"]:
                where = "" if label == "root" else f" en `{label}`"
                out.append(f"- [[{p['name']}]]: {n} commit{'s' if n != 1 else ''}{where} hasta `{head}`")
    else:
        out.append("(todo documentado)")
    out.append("")

    # Un root vacío solo es un problema si la landing dice que el proyecto es
    # un repo: hay proyectos (un laboratorio, un mantenimiento) sin directorio.
    rootless = sorted((p for p in projects
                       if not p["dormant"] and not p["remote"] and not p["root_ok"]
                       and (p["root"] or vault_schema.is_repo_kind(p["kind"]))),
                      key=lambda p: p["name"].lower())
    out += ["## Sin root válido", "",
            "> Sin `root:` no hay context pack automático ni chequeo de frescura. "
            "Proponer con `lint.py --fix-roots`.", ""]
    if rootless:
        for p in rootless:
            detail = f"`{p['root']}` no existe" if p["root"] else "sin root"
            out.append(f"- [[{p['name']}]] — {detail}")
    else:
        out.append("(todos los proyectos activos tienen root)")
    out.append("")
    return "\n".join(out)


def strip_date(text):
    return re.sub(r"^updated: .*$", "", text, count=1, flags=re.M)


def main():
    parser = argparse.ArgumentParser(description="Genera 00 - Home/Radar.md con el trabajo abierto del vault.")
    parser.add_argument("--vault", default=DEFAULT_VAULT, help="Ruta al vault de Obsidian")
    parser.add_argument("--days", type=int, default=vault_schema.RECENT_SESSION_DAYS,
                        help="Ventana de 'en curso' en días (por defecto la de los dashboards)")
    parser.add_argument("--stdout", action="store_true", help="Imprime el radar en vez de escribirlo")
    parser.add_argument("--quiet", action="store_true", help="No imprime la línea de resumen")
    args = parser.parse_args()

    if not os.path.isdir(os.path.join(args.vault, PROYECTOS_DIR)):
        print(f"Error: no existe '{os.path.join(args.vault, PROYECTOS_DIR)}'", file=sys.stderr)
        sys.exit(2)

    today = date.today()
    content = render(collect(args.vault, today), today, args.days)
    if args.stdout:
        print(content)
        return

    path = os.path.join(args.vault, RADAR_REL)
    previous = read(path)
    # Sin cambios reales no se reescribe: evita ruido en la sincronización.
    if previous is not None and strip_date(previous) == strip_date(content):
        if not args.quiet:
            print(f"Radar sin cambios: {path}")
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".radar-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if not args.quiet:
        print(f"Radar actualizado: {path}")


if __name__ == "__main__":
    main()

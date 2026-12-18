#!/usr/bin/env python3
"""
vault_schema: fuente única del formato del vault (AI Vault Protocol 1.2).

Todos los scripts de `vault-project` (pack, handoff, radar, red, lint,
migrate) importan este módulo para leer y escribir las notas con las mismas
reglas. Si cambia el formato, cambia aquí.

Estructura de un proyecto:

    Proyectos/<Nombre>.md              landing (type: project, root: ruta absoluta del repo)
    Proyectos/<Nombre>/Brief.md        objetivo y alcance
    Proyectos/<Nombre>/Map.md          rutas y componentes
    Proyectos/<Nombre>/State.md        foco, estado, pendientes, relevo, source_commit
    Proyectos/<Nombre>/Decisions.md    decisiones duraderas con su porqué
    Proyectos/<Nombre>/References.md   APIs, documentación y referencias
    Proyectos/<Nombre>/Changelog.md    historial (equivale al Log.md del playbook original)

Sin dependencias externas.
"""

import os
import re
import subprocess
import tempfile

VERSION = "1.2.7"

DEFAULT_VAULT = os.environ.get("OBSIDIAN_VAULT") or os.path.expanduser("~/Documents/Vault")
PROYECTOS = "Proyectos"
HOME_DIR = "00 - Home"
PLAYBOOKS_DIR = os.path.join("Recursos", "Playbooks")
TECH_DIR = os.path.join("Recursos", "Tecnologías")
TEMPLATES_DIR = "_Templates"
START_HERE = "START HERE - AI.md"

PROJECT_LANDING_TYPES = {"project"}
CANONICAL_NOTES = ["Brief", "Map", "State", "Decisions", "References", "Changelog"]
NOTE_TYPES = {
    "Brief": "brief", "Map": "map", "State": "state",
    "Decisions": "decisions", "References": "references", "Changelog": "changelog",
}
LANDING_REQUIRED = ["type", "status", "area", "updated", "root", "kind", "priority"]
# Un proyecto de estos tipos debería tener `root:` (un repo de código).
REPO_KINDS = {"repo", "software"}
DORMANT_STATUSES = {
    "paused", "pausado", "archived", "archivado", "done", "terminado", "completado",
    "completed", "dormant", "inactive", "inactivo", "cancelled", "cancelado",
}
RECENT_SESSION_DAYS = 14
VERIFIED_VALUES = ["verified_passing", "verified_failing", "partial", "not_verified"]
CHANGELOG_SUBSECTIONS = ["Sesiones", "Added", "Changed", "Fixed", "Decided"]

# Vocabulario semilla de tecnologías (vault-red / vault_tech). Se amplía solo
# con las etiquetas de playbooks, el `tech:` de decisiones y el `stack:` de landings.
TECH_SEED = {
    "python", "fastapi", "django", "flask", "pydantic", "sqlalchemy", "celery",
    "javascript", "typescript", "node", "deno", "bun", "react", "nextjs", "vue", "nuxt",
    "svelte", "astro", "angular", "vite", "tailwind",
    "docker", "kubernetes", "nginx", "caddy", "traefik", "terraform", "ansible",
    "postgresql", "mysql", "sqlite", "mongodb", "redis", "supabase", "firebase", "prisma",
    "graphql", "grpc", "kafka", "rabbitmq",
    "aws", "gcp", "azure", "vercel", "netlify", "cloudflare", "github-actions",
    "rust", "golang", "java", "spring", "kotlin", "swift", "swiftui", "flutter", "dart",
    "tauri", "electron", "pandas", "numpy", "pytorch", "tensorflow", "scikit-learn",
    "langchain", "langgraph", "mcp", "n8n", "wordpress", "shopify", "stripe",
    "playwright", "selenium", "scrapy", "latex", "mpi", "openmp", "cuda", "jupyter",
}
# Demasiado genéricas para tener nota propia.
TECH_BROAD = {
    "api", "web", "backend", "frontend", "database", "db", "cloud", "ai", "ia", "ml",
    "git", "http", "json", "sql", "linux", "macos", "docs", "general", "app", "html", "css",
}

# Textos de relleno de las plantillas (1.1 y 1.2): se pueden borrar al escribir contenido real.
PLACEHOLDER_RE = re.compile(
    r"^_(Changes in progress|Status at the end|Open tasks|What the next session|What is the goal|"
    r"What is included|Current state as of|Key paths|Folders or files|Observations about|Repository URLs|"
    r"Relevant documentation|Other vault notes|Record only|Suggested format|Pendiente|Estado a |"
    r"Qué necesita|Rutas clave|Carpetas o archivos|Registra solo)[^\n]*_$")

FM_KEY_RE = re.compile(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
SECRET_RES = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)\b(password|passwd|contraseña|api[_-]?key|secret|token)\s*[:=]\s*['\"]?[^\s'\"`]{8,}"),
]


# ---------------------------------------------------------------- archivos

def read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def atomic_write(path, content):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".vault-", suffix=".tmp", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------- frontmatter

def _scalar(raw):
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[1:-1]
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [_scalar(x) for x in inner.split(",") if x.strip()]
    return raw


def split_frontmatter(text):
    """(líneas del frontmatter, cuerpo). Sin frontmatter: ([], texto)."""
    if not text or not text.startswith("---"):
        return [], text or ""
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return [], text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return lines[1:i], "\n".join(lines[i + 1:])
    return [], text


def parse_frontmatter(text):
    """(dict, cuerpo). Subconjunto de YAML: escalares, listas `[a, b]` y listas en bloque."""
    fm_lines, body = split_frontmatter(text)
    data, key = {}, None
    for line in fm_lines:
        m = FM_KEY_RE.match(line)
        if m and not line.startswith((" ", "\t", "-")):
            key, value = m.group(1), m.group(2)
            data[key] = _scalar(value) if value.strip() else ""
            continue
        item = re.match(r"^\s*-\s+(.*)$", line)
        if item and key is not None:
            if not isinstance(data.get(key), list):
                data[key] = []
            data[key].append(_scalar(item.group(1)))
    return data, body


def format_value(value):
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(str(v) for v in value) + "]"
    value = "" if value is None else str(value)
    if (not value or value != value.strip() or ": " in value or " #" in value
            or value[0] in "[]{}\"'`*&!|>%@,#?:-"):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return value


def set_frontmatter(text, updates):
    """Cambia o añade campos sin reescribir el resto del frontmatter."""
    fm_lines, body = split_frontmatter(text)
    if not fm_lines and not (text or "").startswith("---"):
        fm_lines = []
        body = text or ""
    out, skip_block = [], False
    done = set()
    for line in fm_lines:
        if skip_block:
            if re.match(r"^\s*-\s+", line) or (line.startswith((" ", "\t")) and line.strip()):
                continue
            skip_block = False
        m = FM_KEY_RE.match(line)
        if m and not line.startswith((" ", "\t")) and m.group(1) in updates:
            key = m.group(1)
            out.append(f"{key}: {format_value(updates[key])}")
            done.add(key)
            skip_block = not m.group(2).strip()
            continue
        out.append(line)
    for key, value in updates.items():
        if key not in done:
            out.append(f"{key}: {format_value(value)}")
    if not (text or "").startswith("---") and body:
        body = "\n" + body
    return "---\n" + "\n".join(out) + "\n---\n" + body


# ---------------------------------------------------------------- secciones

def _section_bounds(lines, heading, level=2):
    """(índice del encabezado, índice de fin) de `## heading`, o None."""
    target = heading.strip().lower()
    in_code = False
    start = None
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = HEADING_RE.match(line)
        if not m:
            continue
        lvl = len(m.group(1))
        if start is None:
            if lvl == level and m.group(2).strip().lower() == target:
                start = i
        elif lvl <= level:
            return start, i
    if start is None:
        return None
    return start, len(lines)


def extract_section(body, heading, level=2):
    lines = (body or "").split("\n")
    bounds = _section_bounds(lines, heading, level)
    if not bounds:
        return ""
    return "\n".join(lines[bounds[0] + 1:bounds[1]]).strip("\n")


def replace_section(text, heading, content, level=2):
    """Sustituye el contenido de `## heading`; si no existe, la añade al final
    (antes del bloque generado por vault-red, si lo hay)."""
    lines = text.split("\n")
    bounds = _section_bounds(lines, heading, level)
    block = content.strip("\n")
    if bounds:
        start, end = bounds
        new = lines[:start + 1] + [""] + ([block, ""] if block else []) + lines[end:]
        out = "\n".join(new)
    else:
        marker = text.find("<!-- red:inicio")
        head, tail = (text[:marker], text[marker:]) if marker >= 0 else (text, "")
        out = head.rstrip("\n") + f"\n\n{'#' * level} {heading}\n\n" + (block + "\n" if block else "")
        if tail:
            out += "\n" + tail
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out if out.endswith("\n") else out + "\n"


def strip_generated(text):
    return re.sub(r"\n*<!-- red:inicio.*?<!-- red:fin -->\n?", "\n", text or "", flags=re.S)


# -------------------------------------------------------------- tecnologías

def tech_tags(value):
    if isinstance(value, list):
        value = " ".join(str(v) for v in value)
    if not value:
        return []
    out = []
    for tok in re.split(r"[\s,;]+", str(value).lower()):
        tok = tok.strip("`'\"[]()")
        if tok and "/" not in tok and tok not in out:
            out.append(tok)
    return out


def tech_pattern(tag):
    return r"(?<![\w-])" + re.escape(tag.lower()) + r"(?![\w-])"


# ---------------------------------------------------------------- proyectos

def is_dormant_status(status):
    return isinstance(status, str) and status.strip().lower() in DORMANT_STATUSES


def is_repo_kind(kind):
    return bool(set(tech_tags(kind or "")) & REPO_KINDS) or str(kind or "").strip().lower() in REPO_KINDS


def landing_path(vault, name):
    return os.path.join(vault, PROYECTOS, f"{name}.md")


def note_path(vault, name, note):
    return os.path.join(vault, PROYECTOS, name, f"{note}.md")


def list_projects(vault):
    """Nombres de los proyectos (landings `Proyectos/<X>.md` con type: project)."""
    base = os.path.join(vault, PROYECTOS)
    out = []
    try:
        entries = sorted(os.listdir(base), key=str.lower)
    except OSError:
        return out
    for entry in entries:
        path = os.path.join(base, entry)
        if not entry.endswith(".md") or not os.path.isfile(path):
            continue
        fm, _ = parse_frontmatter(read(path) or "")
        if fm.get("type") in PROJECT_LANDING_TYPES:
            out.append(entry[:-3])
    return out


def expand_root(raw):
    if not isinstance(raw, str) or not raw.strip():
        return ""
    return os.path.abspath(os.path.expanduser(raw.strip()))


def root_ok(raw):
    path = os.path.expanduser(raw.strip()) if isinstance(raw, str) else ""
    return bool(path and os.path.isabs(path) and os.path.isdir(path))


def find_project_for_path(vault, path):
    """Proyecto cuyo `root:` o alguno de sus `repos:` contiene `path` (el más específico)."""
    try:
        target = os.path.realpath(path)
    except OSError:
        return None
    best, best_len = None, -1
    for name in list_projects(vault):
        fm, _ = parse_frontmatter(read(landing_path(vault, name)) or "")
        for repo in project_repos(fm):
            if not os.path.isdir(repo["path"]):
                continue
            root = os.path.realpath(repo["path"])
            if (target == root or target.startswith(root.rstrip(os.sep) + os.sep)) and len(root) > best_len:
                best, best_len = name, len(root)
    return best


# --------------------------------------------------------------------- git

def git(path, *args, timeout=15):
    try:
        r = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r


def is_git_repo(path):
    r = git(path, "rev-parse", "--is-inside-work-tree") if path and os.path.isdir(path) else None
    return bool(r and r.returncode == 0 and r.stdout.strip() == "true")


def git_head(path, short=True):
    r = git(path, "rev-parse", "--short" if short else "--verify", "HEAD")
    return r.stdout.strip() if r and r.returncode == 0 else ""


def sync_status(root_raw, source_commit):
    """('SYNCED'|'DESYNCED'|'UNKNOWN', detalle, commits_pendientes)."""
    root = expand_root(root_raw)
    if not root:
        return "UNKNOWN", "sin root", None
    if not os.path.isdir(root):
        return "UNKNOWN", f"root no existe: {root}", None
    if not is_git_repo(root):
        return "UNKNOWN", "el root no es un repo Git", None
    head = git_head(root)
    sc = str(source_commit or "").strip()
    if not sc or sc.startswith("-"):
        return "UNKNOWN", f"State sin source_commit (HEAD {head})", None
    exists = git(root, "cat-file", "-e", f"{sc}^{{commit}}")
    if not exists or exists.returncode != 0:
        return "UNKNOWN", f"source_commit {sc} no existe en el repo (HEAD {head})", None
    count = git(root, "rev-list", "--count", f"{sc}..HEAD")
    try:
        n = int(count.stdout.strip())
    except (AttributeError, ValueError):
        return "UNKNOWN", "no se pudo contar commits", None
    if n == 0:
        return "SYNCED", f"source_commit {sc} = HEAD", 0
    return "DESYNCED", (f"{n} commits posteriores" if n != 1 else "1 commit posterior") + f" a {sc} (HEAD {head})", n


# ------------------------------------------------------- varios repos por proyecto
#
# Un proyecto tiene un repo principal (`root:` de la landing, marcador
# `source_commit` en el State) y, opcionalmente, repos extra en `repos:` de la
# landing (rutas absolutas o relativas al root). El marcador de cada repo extra
# vive en `repo_commits:` del State como `nombre@hash`, donde nombre es el
# nombre de la carpeta del repo.

def _as_list(value):
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def project_repos(fm):
    """[{label, path, main}] del proyecto: el root y los repos extra de `repos:`."""
    out = []
    root = expand_root(fm.get("root"))
    if root:
        out.append({"label": "root", "path": root, "main": True})
    for raw in _as_list(fm.get("repos")):
        path = os.path.expanduser(raw)
        if not os.path.isabs(path) and root:
            path = os.path.join(root, path)
        path = os.path.abspath(path)
        out.append({"label": os.path.basename(path.rstrip(os.sep)), "path": path, "main": False})
    return out


def repo_markers(sfm):
    """{label: hash} con los marcadores del State (root = source_commit)."""
    marks = {}
    sc = str(sfm.get("source_commit") or "").strip()
    if sc:
        marks["root"] = sc
    for item in _as_list(sfm.get("repo_commits")):
        label, _, sha = item.rpartition("@")
        if label and sha:
            marks[label.strip()] = sha.strip()
    return marks


def format_repo_markers(marks):
    """Lista `nombre@hash` para `repo_commits:` (sin el root)."""
    return [f"{k}@{v}" for k, v in marks.items() if k != "root" and v]


def project_sync(fm, sfm):
    """(estado global, [por repo]) con estado global DESYNCED > UNKNOWN > SYNCED.

    Cada elemento por repo: {label, path, main, status, detail, pending, marker}.
    """
    marks = repo_markers(sfm)
    rows = []
    for repo in project_repos(fm):
        marker = marks.get(repo["label"], "")
        status, detail, pending = sync_status(repo["path"], marker)
        if not repo["main"] and detail.startswith("State sin source_commit"):
            detail = detail.replace("State sin source_commit", f"sin marcador {repo['label']}@… en repo_commits")
        elif not repo["main"]:
            detail = detail.replace("source_commit", "marcador")
        rows.append(dict(repo, status=status, detail=detail, pending=pending, marker=marker))
    if not rows:
        return "UNKNOWN", rows
    states = {r["status"] for r in rows}
    overall = "DESYNCED" if "DESYNCED" in states else ("UNKNOWN" if "UNKNOWN" in states else "SYNCED")
    return overall, rows


def find_secrets(text):
    hits = []
    for rx in SECRET_RES:
        for m in rx.finditer(text or ""):
            snippet = m.group(0)
            hits.append(snippet[:6] + "…")
    return hits

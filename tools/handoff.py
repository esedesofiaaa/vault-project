#!/usr/bin/env python3
"""
handoff: cierra una sesión de trabajo en el vault con un solo comando.

Actualiza las notas canónicas del proyecto y deja todo consistente:

  · State       Session Status (foco, estado, bloqueo, verificación,
                source_commit), Open Work y Handoff.
  · Changelog   una línea en [Unreleased] › Sesiones, más Added/Changed/
                Fixed/Decided si se pasan. (Equivale al Log.md del playbook.)
  · Decisions   cada --decision con su --decision-why, fechada y con `tech:`.
  · Brief/Map/References   --objective, --scope, --path, --reference.
  · Playbook    Recursos/Playbooks/<título>.md con síntoma, causa y solución.
                Todo handoff declara el resultado: --playbook-* o --no-playbook
                "motivo" (la vista previa avisa si falta). Con --playbook-only se
                escribe solo el playbook, sin tocar State ni source_commit.
  · Landing     last_session, updated, root y stack.

Después regenera vault-red y el Radar. No hace commit salvo con --commit: el
commit en el Git del vault se aprueba aparte (sin push nunca). Si el proyecto no existe pero hay carpeta Proyectos/<X>/ o se
pasa --root, lo registra con las notas iniciales.

FLUJO OBLIGATORIO: ejecutar primero con --dry-run, mostrar a la usuaria qué se
escribirá en cada nota y, solo tras su visto bueno, repetir el comando sin
--dry-run y con --approved CÓDIGO (lo imprime la vista previa). Si el resultado ya
no coincide con esa vista previa (cambió el handoff, se editó a mano una nota del
proyecto o avanzó el repo), no se escribe nada: se imprime solo la diferencia y un
código nuevo, que exige otro visto bueno. El commit necesita su propio sí.

Uso:
    python3 handoff.py <proyecto> [--dry-run] --focus "…" --status "…" \\
        --open-work "- [ ] …" --handoff "…" [--decision "…" --decision-why "…"] …
"""

import argparse
import difflib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vault_schema  # noqa: E402

TEMPLATES = os.path.join(HERE, "templates")


def today():
    return date.today().isoformat()


# ------------------------------------------------------------ plantillas

def render_template(note, values):
    text = vault_schema.read(os.path.join(TEMPLATES, f"{note}.md"))
    if text is None:
        raise FileNotFoundError(f"Falta la plantilla templates/{note}.md")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


# ------------------------------------------------------------ utilidades

def multiline(value):
    """Permite pasar saltos de línea como `\\n` literal desde la terminal."""
    return value.replace("\\n", "\n") if isinstance(value, str) else value


def append_bullets(text, heading, bullets, level=2):
    if not bullets:
        return text
    current = vault_schema.extract_section(body_of(text), heading, level)
    lines = [l for l in current.split("\n") if l.strip() and not vault_schema.PLACEHOLDER_RE.match(l.strip())]
    for b in bullets:
        if b not in lines:
            lines.append(b)
    return vault_schema.replace_section(text, heading, "\n".join(lines), level)


def body_of(text):
    return vault_schema.parse_frontmatter(text)[1]


def add_to_changelog(text, entries):
    """entries: {subsección: [viñetas]} dentro de `## [Unreleased]`."""
    entries = {k: v for k, v in entries.items() if v}
    if not entries:
        return text
    body = body_of(text)
    current = vault_schema.extract_section(body, "[Unreleased]")
    subs, order, key = {}, [], None
    preamble = []
    lines = current.split("\n")
    # Separadores `---` al final de la sección se conservan al final.
    trailer = []
    while lines and lines[-1].strip() in ("", "---", "***"):
        if lines[-1].strip():
            trailer.insert(0, lines[-1].strip())
        lines.pop()
    for line in lines:
        m = re.match(r"^###\s+(.*?)\s*$", line)
        if m:
            key = m.group(1)
            subs.setdefault(key, [])
            order.append(key)
            continue
        if key is None:
            if line.strip() and not vault_schema.PLACEHOLDER_RE.match(line.strip()):
                preamble.append(line)
        elif line.strip():
            subs[key].append(line)
    # Se respeta el orden existente; una subsección nueva va al final, salvo
    # Sesiones, que va primero.
    for sub, bullets in entries.items():
        if sub not in subs:
            subs[sub] = []
            if sub == "Sesiones":
                order.insert(0, sub)
            else:
                order.append(sub)
        for b in bullets:
            if b not in subs[sub]:
                subs[sub].append(b)
    ordered = order
    blocks = ["\n".join(preamble)] if preamble else []
    blocks += [f"### {sub}\n" + "\n".join(subs[sub]) for sub in ordered if subs[sub]]
    content = "\n\n".join(blocks + (["\n".join(trailer)] if trailer else []))
    if vault_schema.extract_section(body, "[Unreleased]") == "" and "## [Unreleased]" not in body:
        # Insertar [Unreleased] antes de la primera versión publicada.
        m = re.search(r"^## \[", text, re.M)
        block = f"## [Unreleased]\n\n{content}\n\n"
        if m:
            return text[:m.start()] + block + text[m.start():]
        return text.rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n"
    return vault_schema.replace_section(text, "[Unreleased]", content)


def session_status_block(fields, previous):
    order = ["last_session", "current_focus", "status", "blocker", "verified", "source_commit"]
    lines = [f"- {k}: {fields[k]}" for k in order if fields.get(k)]
    return "\n".join(lines)


def old_session_fields(section):
    fields = {}
    for line in section.split("\n"):
        m = re.match(r"^\s*[-*]\s*(last_session|current_focus|status|blocker|verified|source_commit)\s*:\s*(.*)$",
                     line)
        if m:
            fields[m.group(1)] = m.group(2).strip()
    return fields


def legacy_narrative(section):
    """Contenido de un Session Status anterior a 1.2 (sin campos), para rotarlo."""
    if old_session_fields(section):
        return []
    lines = [l for l in section.split("\n") if not vault_schema.PLACEHOLDER_RE.match(l.strip())]
    return lines if any(l.strip() for l in lines) else []


def insert_rotated(text, lines, when):
    """Guarda en el Changelog, tal cual, un Session Status anterior a 1.2 (historial rotado desde State)."""
    content = "\n".join(re.sub(r"^(#{1,3})(\s)", r"###\2", l) if re.match(r"^#{1,3}\s", l) else l
                        for l in lines).strip("\n")
    block = f"## [Session Status anterior a 1.2] — {when}\n\n> Rotado desde State por handoff.py.\n\n{content}\n\n"
    m = None
    for m2 in re.finditer(r"^## \[(?!Unreleased\])", text, re.M):
        m = m2
        break
    if m:
        return text[:m.start()] + block + text[m.start():]
    marker = text.find("<!-- red:inicio")
    if marker >= 0:
        return text[:marker].rstrip("\n") + "\n\n" + block + text[marker:]
    return text.rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n"


def safe_filename(title):
    title = re.sub(r"[\\/:*?\"<>|#^\[\]]", "-", title).strip()
    return re.sub(r"\s+", " ", title)[:120]


# ------------------------------------------------------------ playbook

def playbook_change(args, vault):
    """(ruta, texto) del playbook pedido por los argumentos."""
    missing = [n for n in ("playbook_symptom", "playbook_cause", "playbook_fix") if not getattr(args, n)]
    if missing:
        raise SystemExit("Error: un playbook necesita --playbook-symptom, --playbook-cause y --playbook-fix.")
    tags = vault_schema.tech_tags(args.playbook_tech or "")
    if args.playbook_tech and "/" in args.playbook_tech:
        raise SystemExit("Error: --playbook-tech va separado por espacios y sin barras.")
    d = today()
    fname = safe_filename(args.playbook_title)
    path = os.path.join(vault, vault_schema.PLAYBOOKS_DIR, f"{fname}.md")
    if os.path.exists(path):
        path = os.path.join(vault, vault_schema.PLAYBOOKS_DIR, f"{fname} ({d}).md")
    return path, render_template("Playbook", {
        "title": args.playbook_title, "date": d, "tech": vault_schema.format_value(tags),
        "project": args.project, "symptom": multiline(args.playbook_symptom),
        "cause": multiline(args.playbook_cause), "fix": multiline(args.playbook_fix),
    })


def playbook_verdict(args, registering):
    """Línea con el resultado de evaluar si la sesión merece un playbook."""
    if args.playbook_title:
        return f"Playbook propuesto: {args.playbook_title}"
    if args.no_playbook:
        return f"Sin playbook: {args.no_playbook}"
    if registering:
        return ""
    return ("! PLAYBOOK SIN EVALUAR: ¿se resolvió algo que costó varios intentos o tuvo una causa no evidente, "
            "con solución comprobada y repetible en otro proyecto? Repite la vista previa con --playbook-* "
            "o con --no-playbook \"motivo\", y díselo a la usuaria.")


def check_playbook_args(args):
    if args.no_playbook is not None and not args.no_playbook.strip():
        raise SystemExit("Error: --no-playbook necesita un motivo.")
    if args.no_playbook and args.playbook_title:
        raise SystemExit("Error: usa --playbook-* o --no-playbook, no ambos.")
    if args.playbook_title and not re.match(r"^\S.* - \S.{9,}$", args.playbook_title.strip()):
        raise SystemExit("Error: el título del playbook debe ser «Herramienta - síntoma concreto» (con el texto literal "
                         "del error si lo hay): se busca por título, sin abrir la nota.")
    details = [n for n in ("playbook_tech", "playbook_symptom", "playbook_cause", "playbook_fix") if getattr(args, n)]
    if details and not args.playbook_title:
        raise SystemExit("Error: falta --playbook-title.")
    if args.playbook_only:
        if not args.playbook_title:
            raise SystemExit("Error: --playbook-only necesita --playbook-title.")
        allowed = {"project", "vault", "dry_run", "commit", "no_commit", "quiet", "playbook_only", "playbook_title", "approved", "since",
                   "playbook_tech", "playbook_symptom", "playbook_cause", "playbook_fix"}
        extra = [k for k, v in vars(args).items() if v and k not in allowed]
        if extra:
            raise SystemExit("Error: --playbook-only no admite otros datos del handoff ("
                             + ", ".join("--" + k.replace("_", "-") for k in extra) + ").")


def check_secrets(vault, changes, originals):
    """Nunca secretos en el vault."""
    for path, text in changes.items():
        old = originals.get(path) or ""
        new_hits = [h for h in vault_schema.find_secrets(text) if h not in vault_schema.find_secrets(old)]
        if new_hits:
            raise SystemExit(f"Error: posible secreto en {os.path.relpath(path, vault)} ({', '.join(new_hits)}). "
                             "Quítalo del texto del handoff.")


# ------------------------------------------------------------ plan de cambios

def plan(args, vault):
    name = args.project
    d = today()
    changes = {}          # ruta → texto nuevo
    originals = {}        # ruta → texto anterior (None si es nuevo)
    warnings = []

    def get(path):
        if path in changes:
            return changes[path]
        text = vault_schema.read(path)
        originals.setdefault(path, text)
        return text

    def put(path, text):
        originals.setdefault(path, vault_schema.read(path))
        changes[path] = text

    landing = vault_schema.landing_path(vault, name)
    if args.playbook_only:
        if vault_schema.read(landing) is None:
            raise SystemExit(f"Error: el proyecto «{name}» no existe.")
        path, text = playbook_change(args, vault)
        put(path, text)
        check_secrets(vault, changes, originals)
        return changes, originals, warnings, False
    folder = os.path.join(vault, vault_schema.PROYECTOS, name)
    landing_text = get(landing)
    registering = landing_text is None
    if registering:
        if not os.path.isdir(folder) and args.root is None:
            raise SystemExit(f"Error: el proyecto «{name}» no existe. Crea la carpeta "
                             f"{vault_schema.PROYECTOS}/{name}/ o pasa --root para registrarlo.")
        root_val = vault_schema.expand_root(args.root) if args.root else ""
        values = {
            "name": name, "date": d, "root": vault_schema.format_value(root_val),
            "area": args.area or "", "kind": args.kind or ("software" if root_val else "research"),
            "priority": args.priority or "media", "remote": vault_schema.format_value(args.remote or ""),
            "objective": multiline(args.objective) or "_Pendiente._",
            "scope": multiline(args.scope) or "_Pendiente._",
        }
        landing_text = render_template("Landing", values)
        for note in vault_schema.CANONICAL_NOTES:
            path = vault_schema.note_path(vault, name, note)
            if vault_schema.read(path) is None:
                put(path, render_template(note, values))
        if root_val and not os.path.isdir(root_val):
            warnings.append(f"--root {root_val} no existe")
    fm, _ = vault_schema.parse_frontmatter(landing_text)
    root = vault_schema.expand_root(args.root) if args.root else vault_schema.expand_root(fm.get("root"))

    # Landing
    updates = {"updated": d, "last_session": d}
    if args.root and not registering:
        updates["root"] = root
    if args.stack:
        updates["stack"] = vault_schema.tech_tags(args.stack)
    if args.repo:
        repos = vault_schema._as_list(fm.get("repos"))
        for r in args.repo:
            if r.strip() and r.strip() not in repos:
                repos.append(r.strip())
        updates["repos"] = repos
        fm = dict(fm, repos=repos)
    put(landing, vault_schema.set_frontmatter(landing_text, updates))

    # State
    state_path = vault_schema.note_path(vault, name, "State")
    state = get(state_path) or render_template("State", {"name": name, "date": d})
    sfm, sbody = vault_schema.parse_frontmatter(state)
    old_section = vault_schema.extract_section(sbody, "Session Status")
    fields = old_session_fields(old_section)
    head = vault_schema.git_head(root) if root and vault_schema.is_git_repo(root) else ""
    if root and not head:
        warnings.append(f"el root {root} no es un repo Git con commits: no se registra source_commit")
    fields.update({"last_session": d})
    if args.focus is not None:
        fields["current_focus"] = args.focus
    if args.status is not None:
        fields["status"] = args.status
    fields["blocker"] = args.blocker if args.blocker is not None else fields.get("blocker", "none")
    fields["verified"] = args.verified or "not_verified"
    if head:
        fields["source_commit"] = head
    rotated = legacy_narrative(old_section)
    state = vault_schema.replace_section(state, "Session Status", session_status_block(fields, old_section))
    if args.open_work is not None:
        state = vault_schema.replace_section(state, "Open Work", multiline(args.open_work))
    if args.handoff is not None:
        state = vault_schema.replace_section(state, "Handoff", multiline(args.handoff))
    s_updates = {"updated": d}
    if head:
        s_updates["source_commit"] = head
    marks = vault_schema.repo_markers(sfm)
    extra_changed = False
    for repo in vault_schema.project_repos(dict(fm, root=root)):
        if repo["main"]:
            continue
        rhead = vault_schema.git_head(repo["path"]) if vault_schema.is_git_repo(repo["path"]) else ""
        if not rhead:
            warnings.append(f"el repo {repo['path']} no es un repo Git con commits: sin marcador")
            continue
        if marks.get(repo["label"]) != rhead:
            marks[repo["label"]] = rhead
            extra_changed = True
    if extra_changed:
        s_updates["repo_commits"] = vault_schema.format_repo_markers(marks)
    put(state_path, vault_schema.set_frontmatter(state, s_updates))

    # Brief
    if args.objective or args.scope:
        bpath = vault_schema.note_path(vault, name, "Brief")
        brief = get(bpath)
        if brief is not None and not registering:
            if args.objective:
                brief = vault_schema.replace_section(brief, "Objective", multiline(args.objective))
            if args.scope:
                brief = vault_schema.replace_section(brief, "Scope", multiline(args.scope))
            put(bpath, vault_schema.set_frontmatter(brief, {"updated": d}))

    # Map
    if args.path:
        mpath = vault_schema.note_path(vault, name, "Map")
        mtext = get(mpath)
        bullets = []
        for item in args.path:
            rel, _, desc = item.partition(" : ")
            rel = rel.strip()
            if root and not os.path.exists(os.path.join(root, rel)):
                warnings.append(f"--path {rel} no existe dentro de {root}")
            if f"`{rel}`" in (mtext or ""):
                continue
            bullets.append(f"- `{rel}` — {desc.strip()}" if desc.strip() else f"- `{rel}`")
        if bullets:
            put(mpath, vault_schema.set_frontmatter(append_bullets(mtext, "Important Paths", bullets),
                                                     {"updated": d}))

    # References
    if args.reference:
        rpath = vault_schema.note_path(vault, name, "References")
        rtext = get(rpath)
        bullets = [f"- {r}" for r in args.reference if r not in (rtext or "")]
        if bullets:
            put(rpath, vault_schema.set_frontmatter(append_bullets(rtext, "Docs", bullets), {"updated": d}))

    # Decisions
    decided = []
    if args.decision:
        whys = args.decision_why or []
        techs = args.decision_tech or []
        if len(whys) < len(args.decision):
            raise SystemExit("Error: cada --decision necesita su --decision-why (en el mismo orden).")
        dpath = vault_schema.note_path(vault, name, "Decisions")
        dtext = get(dpath)
        lines = []
        for i, dec in enumerate(args.decision):
            dec = dec.strip().rstrip(".")
            tech = vault_schema.tech_tags(techs[i]) if i < len(techs) else []
            line = f"- `{d}`: {dec}. **Por qué:** {whys[i].strip()}"
            if tech:
                line += f" `tech: {', '.join(tech)}`"
            lines.append(line)
            decided.append(f"- {dec}")
        marker = dtext.find("<!-- red:inicio")
        head_txt, tail = (dtext[:marker], dtext[marker:]) if marker >= 0 else (dtext, "")
        head_txt = re.sub(r"^_(Record only|Suggested format|Registra).*_\s*$\n?", "", head_txt, flags=re.M)
        new = head_txt.rstrip("\n") + "\n" + "\n".join(lines) + "\n" + ("\n" + tail if tail else "")
        put(dpath, vault_schema.set_frontmatter(new, {"updated": d}))

    # Changelog (equivale a Log.md)
    cpath = vault_schema.note_path(vault, name, "Changelog")
    ctext = get(cpath) or render_template("Changelog", {"name": name, "date": d})
    summary = " — ".join(x for x in [fields.get("current_focus"), fields.get("status")] if x)
    sesiones = []
    if summary:
        sesiones.append(f"- {d}: {summary}" + (f" · verified: {fields['verified']}" if args.verified else ""))
    entries = {
        "Sesiones": sesiones,
        "Added": [f"- {x}" for x in (args.added or [])],
        "Changed": [f"- {x}" for x in (args.changed or [])],
        "Fixed": [f"- {x}" for x in (args.fixed or [])],
        "Decided": decided,
    }
    ctext = add_to_changelog(ctext, entries)
    if rotated:
        ctext = insert_rotated(ctext, rotated, sfm.get("updated") or d)
    put(cpath, vault_schema.set_frontmatter(ctext, {"updated": d}))

    # Playbook
    if args.playbook_title:
        put(*playbook_change(args, vault))

    check_secrets(vault, changes, originals)
    return changes, originals, warnings, registering


# ------------------------------------------------------------ vista previa aprobada

PREVIEWS_KEPT = 10


def preview_dir(vault, name):
    """Carpeta local (fuera del vault) con las vistas previas pendientes de aprobar."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    key = hashlib.sha256(f"{vault}\0{name}".encode()).hexdigest()[:16]
    return os.path.join(base, "vault-project", key)


def preview_content(args, vault, changes):
    """{ruta: texto} tal como quedarían las notas, sin bloques generados. Incluye las
    notas del proyecto que no cambian, para detectar ediciones a mano posteriores."""
    paths = set(changes)
    if not args.playbook_only:
        paths.add(vault_schema.landing_path(vault, args.project))
        paths.update(vault_schema.note_path(vault, args.project, n) for n in vault_schema.CANONICAL_NOTES)
    out = {}
    for path in sorted(paths):
        text = changes[path] if path in changes else vault_schema.read(path)
        if text is not None:
            lines = vault_schema.strip_generated(text).strip().split("\n")
            out[os.path.relpath(path, vault)] = "\n".join(l.rstrip() for l in lines) + "\n"
    return out


def save_preview(vault, name, content):
    code = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
    folder = preview_dir(vault, name)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, f"{code}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(content, f, ensure_ascii=False)
    files = sorted((os.path.join(folder, x) for x in os.listdir(folder)), key=os.path.getmtime)
    for old in files[:-PREVIEWS_KEPT]:
        os.remove(old)
    return code


def load_preview(vault, name, code):
    if not re.fullmatch(r"[0-9a-f]{8}", code or ""):
        return None
    text = vault_schema.read(os.path.join(preview_dir(vault, name), f"{code}.json"))
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def clear_previews(vault, name):
    folder = preview_dir(vault, name)
    for x in os.listdir(folder) if os.path.isdir(folder) else []:
        os.remove(os.path.join(folder, x))


def preview_delta(old, new):
    out = []
    for rel in sorted(set(old) | set(new)):
        a, b = old.get(rel, ""), new.get(rel, "")
        if a != b:
            out.append("\n".join(difflib.unified_diff(a.splitlines(), b.splitlines(), f"aprobado/{rel}",
                                                     f"ahora/{rel}", lineterm="", n=0)))
    return "\n\n".join(out)


def check_approved(args, vault, changes):
    """Sale con error si lo que se escribiría no es lo que mostró la vista previa."""
    if not args.approved:
        raise SystemExit("Error: falta --approved CÓDIGO. Ejecuta --dry-run, muestra a la usuaria qué se escribirá y, "
                         "tras su visto bueno, usa el código que imprime. Nada escrito.")
    content = preview_content(args, vault, changes)
    old = load_preview(vault, args.project, args.approved)
    if old is None:
        raise SystemExit(f"Error: no hay una vista previa con el código {args.approved} para «{args.project}» "
                         "(caducó, ya se escribió o es de otro proyecto). Repite --dry-run. Nada escrito.")
    if old == content:
        return
    code = save_preview(vault, args.project, content)
    print(f"NO SE ESCRIBIÓ: el contenido cambió después de la vista previa {args.approved}. "
          "Muestra a la usuaria SOLO esta diferencia y pide de nuevo su visto bueno:\n")
    print(preview_delta(old, content))
    print(f"\nCódigo de vista previa: {code} (úsalo en --approved solo si aprueba la diferencia)")
    raise SystemExit(3)


# ------------------------------------------------------------ salida

def show_diff(vault, changes, originals):
    out = []
    for path in sorted(changes):
        old, new = originals.get(path), changes[path]
        rel = os.path.relpath(path, vault)
        if old == new:
            continue
        if old is None:
            out.append(f"\n=== NUEVA: {rel}\n{new}")
            continue
        diff = difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{rel}", f"b/{rel}", lineterm="", n=1)
        out.append("\n" + "\n".join(diff))
    return "\n".join(out).strip() + "\n"


def run_tool(script, vault):
    r = subprocess.run([sys.executable, os.path.join(HERE, script), "--vault", vault, "--quiet"],
                       capture_output=True, text=True)
    if r.returncode not in (0,):
        return f"{script}: {r.stderr.strip() or r.stdout.strip()}"
    return ""


def commit(vault, name, summary, label="handoff"):
    if not vault_schema.is_git_repo(vault):
        return "el vault no es un repo Git: no se guardó instantánea (git init en el vault)"
    vault_schema.git(vault, "add", "-A")
    diff = vault_schema.git(vault, "diff", "--cached", "--quiet")
    if diff and diff.returncode == 0:
        return "sin cambios que commitear"
    msg = f"{label}({name}): {summary}"[:200]
    r = vault_schema.git(vault, "commit", "-q", "-m", msg, timeout=60)
    if not r or r.returncode != 0:
        return "commit fallido: " + ((r.stderr or r.stdout).strip() if r else "git no disponible")
    return "instantánea " + vault_schema.git_head(vault)


def main():
    p = argparse.ArgumentParser(description="Cierre de sesión de un proyecto del vault.")
    p.add_argument("project")
    p.add_argument("--vault", default=vault_schema.DEFAULT_VAULT)
    p.add_argument("--dry-run", action="store_true", help="Muestra los cambios sin escribir nada")
    p.add_argument("--approved", metavar="CÓDIGO",
                   help="Código de la vista previa que la usuaria aprobó; obligatorio para escribir")
    p.add_argument("--since", metavar="CÓDIGO", help="Con --dry-run: muestra solo la diferencia con esa vista previa")
    p.add_argument("--commit", action="store_true",
                   help="Hace commit en el Git del vault al terminar (solo si la usuaria ya lo aprobó)")
    p.add_argument("--no-commit", action="store_true", help=argparse.SUPPRESS)  # compatibilidad: ya es el defecto
    p.add_argument("--quiet", action="store_true")
    g = p.add_argument_group("registro / Brief")
    g.add_argument("--root", help="Ruta absoluta del repo del proyecto")
    g.add_argument("--repo", action="append",
                   help="Repo extra del proyecto (absoluto o relativo al root); se añade a `repos:`")
    g.add_argument("--objective")
    g.add_argument("--scope")
    g.add_argument("--area")
    g.add_argument("--kind")
    g.add_argument("--priority")
    g.add_argument("--remote")
    g.add_argument("--stack", help="Tecnologías separadas por espacios")
    s = p.add_argument_group("State")
    s.add_argument("--focus")
    s.add_argument("--status")
    s.add_argument("--blocker")
    s.add_argument("--verified", choices=vault_schema.VERIFIED_VALUES)
    s.add_argument("--open-work", help="Lista COMPLETA de pendientes vigentes (reemplaza la sección)")
    s.add_argument("--handoff")
    o = p.add_argument_group("otras notas")
    o.add_argument("--path", action="append", help="'ruta : descripción' para Map")
    o.add_argument("--reference", action="append")
    o.add_argument("--decision", action="append")
    o.add_argument("--decision-why", action="append")
    o.add_argument("--decision-tech", action="append", help="Tecnologías de la decisión, por espacios")
    o.add_argument("--added", action="append")
    o.add_argument("--changed", action="append")
    o.add_argument("--fixed", action="append")
    b = p.add_argument_group("playbook")
    b.add_argument("--playbook-title", help="«Herramienta - síntoma concreto», con el texto literal del error si lo hay")
    b.add_argument("--playbook-tech")
    b.add_argument("--playbook-symptom")
    b.add_argument("--playbook-cause")
    b.add_argument("--playbook-fix")
    b.add_argument("--no-playbook", metavar="MOTIVO", help="Declara que la sesión no merece playbook y por qué")
    b.add_argument("--playbook-only", action="store_true",
                   help="Escribe solo el playbook (no toca State, Changelog ni source_commit)")
    args = p.parse_args()
    check_playbook_args(args)
    label = "playbook" if args.playbook_only else "handoff"
    summary = args.playbook_title if args.playbook_only else (args.status or "cierre de sesión")

    vault = os.path.abspath(os.path.expanduser(args.vault))
    if not os.path.isdir(os.path.join(vault, vault_schema.PROYECTOS)):
        sys.exit(f"Error: no existe {os.path.join(vault, vault_schema.PROYECTOS)}")

    lock = open(os.path.join(vault, ".vault-handoff.lock"), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        changes, originals, warnings, registering = plan(args, vault)
        if args.dry_run:
            print(f"# Handoff (vista previa) — {args.project}"
                  + (" · REGISTRO DE PROYECTO NUEVO" if registering else ""))
            for w in warnings:
                print(f"! {w}")
            content = preview_content(args, vault, changes)
            since = load_preview(vault, args.project, args.since) if args.since else None
            if args.since and since is None:
                raise SystemExit(f"Error: no hay una vista previa con el código {args.since}.")
            if since is None:
                print(show_diff(vault, changes, originals))
            else:
                print(f"Diferencia con la vista previa {args.since}:\n")
                print((preview_delta(since, content) or "(ninguna)") + "\n")
            verdict = playbook_verdict(args, registering)
            if verdict:
                print(verdict)
            print("Además se regenerarán los bloques de vault-red y 00 - Home/Radar.md"
                  + (", y se hará commit en el Git del vault" if args.commit
                     else ". No se hará commit (necesita su propio sí)") + ".")
            print("Nada escrito (--dry-run).")
            print(f"Código de vista previa: {save_preview(vault, args.project, content)} "
                  "(para escribir, tras el visto bueno: el mismo comando con --approved CÓDIGO en vez de --dry-run; "
                  "si cambia algo después, hay que volver a pedirlo)")
            return
        check_approved(args, vault, changes)
        for path, text in changes.items():
            if originals.get(path) != text:
                vault_schema.atomic_write(path, text)
        clear_previews(vault, args.project)
        problems = [x for x in (run_tool("red.py", vault), run_tool("radar.py", vault)) if x]
        if args.commit:
            result = commit(vault, args.project, summary, label)
        else:
            msg = f"{label}({args.project}): {summary}"[:200].replace('"', "'")
            result = ("Sin commit. Para guardarlo, tras el visto bueno: "
                      f"git -C \"{vault}\" add -A && git -C \"{vault}\" commit -m \"{msg}\"")
        if not args.quiet:
            written = [os.path.relpath(pth, vault) for pth in sorted(changes) if originals.get(pth) != changes[pth]]
            print(f"Handoff de {args.project}: {len(written)} nota(s) escritas")
            for w in written:
                print(f"  - {w}")
            for w in warnings + problems:
                print(f"! {w}")
            verdict = playbook_verdict(args, registering)
            if verdict:
                print(verdict)
            print(result)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


if __name__ == "__main__":
    main()

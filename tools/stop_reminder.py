#!/usr/bin/env python3
"""
Hook Stop de Claude Code: recuerda proponer el handoff tras un bloque de trabajo grande.

Cuando Claude termina un turno en un proyecto registrado en el vault, cuenta en la
transcripción el trabajo hecho desde el último handoff (cualquier llamada a
handoff.py) o desde el último recordatorio de esta sesión. Si supera alguno de los
umbrales, bloquea el cierre del turno una sola vez y le pide a Claude que pregunte a
la usuaria si es momento de hacer el handoff. No ejecuta nada ni escribe en el vault:
si ella dice que sí, Claude sigue el flujo normal (--dry-run y dos aprobaciones).

Umbrales (variables de entorno opcionales):
    VAULT_HANDOFF_COMMITS  commits de git hechos en la sesión   (por defecto 3)
    VAULT_HANDOFF_EDITS    ediciones con Edit/Write/NotebookEdit (por defecto 15)
    VAULT_HANDOFF_ACTIONS  ediciones + comandos Bash             (por defecto 60)

Configuración en ~/.claude/settings.json:
    "Stop": [{"hooks": [{"type": "command",
      "command": "python3 \"$HOME/.claude/tools/vault/stop_reminder.py\"", "timeout": 10}]}]

Si algo falla, no imprime nada y sale con 0: el hook nunca debe bloquear por error.
"""

import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

STATE_DIR = os.path.expanduser("~/.claude/vault-state/handoff-reminder")
EDIT_TOOLS = {"Edit", "Write", "NotebookEdit", "MultiEdit"}
COMMIT_RE = re.compile(r"\bgit\b[^|;&\n]*\bcommit\b")
STATE_TTL_DAYS = 30


def threshold(name, default):
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


def tool_uses(entry):
    if entry.get("type") != "assistant":
        return []
    content = (entry.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]


def scan(transcript, start):
    """Trabajo hecho después de la línea `start` y después del último handoff.py."""
    with open(transcript, encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()
    if start > len(lines):          # la transcripción se rehízo: empezar de cero
        start = 0
    edits = bash = commits = 0
    for line in lines[start:]:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        for use in tool_uses(entry):
            name = use.get("name", "")
            command = (use.get("input") or {}).get("command", "") if name == "Bash" else ""
            if "handoff.py" in command:
                edits = bash = commits = 0   # ya hubo handoff (o está en curso)
                continue
            if name in EDIT_TOOLS:
                edits += 1
            elif name == "Bash":
                bash += 1
                if COMMIT_RE.search(command):
                    commits += 1
    return len(lines), edits, bash, commits


def load_state(session):
    try:
        with open(os.path.join(STATE_DIR, f"{session}.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(session, data):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, f"{session}.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    cutoff = time.time() - STATE_TTL_DAYS * 86400
    for name in os.listdir(STATE_DIR):
        path = os.path.join(STATE_DIR, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


def main():
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        data = json.loads(raw) if raw.strip() else {}
        if data.get("stop_hook_active"):
            return
        transcript = data.get("transcript_path") or ""
        session = re.sub(r"[^\w.-]", "_", str(data.get("session_id") or ""))
        if not transcript or not session or not os.path.isfile(transcript):
            return

        import vault_schema
        vault = vault_schema.DEFAULT_VAULT
        name = vault_schema.find_project_for_path(vault, data.get("cwd") or os.getcwd())
        if not name:
            return

        state = load_state(session)
        total, edits, bash, commits = scan(transcript, int(state.get("line", 0)))
        limits = (threshold("VAULT_HANDOFF_COMMITS", 3),
                  threshold("VAULT_HANDOFF_EDITS", 15),
                  threshold("VAULT_HANDOFF_ACTIONS", 60))
        if commits < limits[0] and edits < limits[1] and edits + bash < limits[2]:
            return

        save_state(session, {"line": total, "project": name, "at": time.strftime("%Y-%m-%d %H:%M")})
        work = f"{commits} commits, {edits} ediciones de archivos y {bash} comandos"
        reason = (
            f"[vault-project] Recordatorio de handoff: desde el último handoff de «{name}» "
            f"en esta sesión van {work}. Antes de terminar, pregúntale a la usuaria en una "
            f"línea si es momento de hacer el handoff del vault. No ejecutes handoff.py "
            f"todavía. Si ya habías dejado una pregunta pendiente en este turno, mantenla y "
            f"añade esta. Si dice que sí, sigue el flujo normal: handoff.py \"{name}\" "
            f"--dry-run, vista previa nota por nota y dos aprobaciones (contenido y commit). "
            f"Si dice que no, sigue con lo que pida; este recordatorio volverá solo cuando "
            f"se acumule otro bloque de trabajo."
        )
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    except Exception:
        return


if __name__ == "__main__":
    main()
    sys.exit(0)

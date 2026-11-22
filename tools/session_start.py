#!/usr/bin/env python3
"""
Hook SessionStart de Claude Code: inyecta el Context Pack del proyecto.

Si el vault va detrás del repo (DESYNCED), antepone una instrucción para que el
agente se lo recuerde a la usuaria al empezar y le pregunte cómo abordarlo.
Conviene activarlo también al retomar (resume) y tras compactar (compact).

Lee el JSON del hook por stdin, toma `cwd`, busca el proyecto del vault cuyo
`root:` (o alguno de sus `repos:`) contiene ese directorio e imprime su pack (stdout se añade al contexto
de la sesión). Si no hay proyecto o algo falla, no imprime nada y sale con 0:
un hook de arranque nunca debe bloquear la sesión.

Configuración en ~/.claude/settings.json:
    "SessionStart": [{"matcher": "startup|resume|clear|compact", "hooks": [{"type": "command",
      "command": "python3 \"$HOME/.claude/tools/vault/session_start.py\"", "timeout": 10}]}]
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MAX_OUTPUT = 9500       # el contexto de un hook se recorta cerca de 10k caracteres
NOTE_LIMIT = 2600


def main():
    try:
        import pack
        import vault_schema
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        data = json.loads(raw) if raw.strip() else {}
        cwd = data.get("cwd") or os.getcwd()
        vault = vault_schema.DEFAULT_VAULT
        name = vault_schema.find_project_for_path(vault, cwd)
        if not name:
            return
        text = pack.build_pack(vault, name, full=False, note_limit=NOTE_LIMIT)
        reminder = ""
        fm, _ = vault_schema.parse_frontmatter(vault_schema.read(vault_schema.landing_path(vault, name)) or "")
        sfm, _ = vault_schema.parse_frontmatter(vault_schema.read(vault_schema.note_path(vault, name, "State")) or "")
        label, rows = vault_schema.project_sync(fm, sfm)
        if label == "DESYNCED":
            reminder = pack.desync_reminder(name, pack.sync_detail(rows)) + "\n\n"
        header = reminder + (f"[vault-project] Context Pack de «{name}» inyectado por SessionStart "
                  f"(vault: {vault}). Para el pack completo: "
                  f"python3 ~/.claude/tools/vault/pack.py \"{name}\" --full\n\n")
        text = header + text
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT].rstrip() + "\n\n… (pack recortado; ejecuta pack.py para verlo entero)\n"
        sys.stdout.write(text)
    except Exception:
        return


if __name__ == "__main__":
    main()
    sys.exit(0)

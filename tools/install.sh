#!/usr/bin/env bash
# Instala las herramientas de vault-project en ~/.claude/tools/vault/ (ruta estable
# que usan el hook SessionStart y las reglas del CLAUDE.md). Reejecutar tras
# actualizar el plugin.
set -euo pipefail
src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${VAULT_TOOLS_DIR:-$HOME/.claude/tools/vault}"
mkdir -p "$dest/templates"
cp "$src"/*.py "$dest/"
cp "$src"/templates/*.md "$dest/templates/"
python3 -c "import sys; sys.path.insert(0, '$dest'); import vault_schema; print(vault_schema.VERSION)" > "$dest/VERSION"
echo "vault-project tools $(cat "$dest/VERSION") instaladas en $dest"

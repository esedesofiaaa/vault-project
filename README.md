# claude-skills

A collection of custom skills for [Claude Code](https://claude.ai/code) — reusable, composable prompts that extend Claude's behavior for recurring workflows.

Each skill lives in its own folder and follows the Claude plugin format: a `SKILL.md` with metadata and instructions, plus an optional `plugin.json` for registration.

---

## Skills

### `vault-project` — AI Vault Protocol Manager

A skill that scaffolds and manages a structured Markdown note system designed as shared long-term memory for AI agents — with minimum token cost.

The core idea: instead of relying on conversation history, each project lives as a set of purpose-built notes that an agent can read in a defined order to reconstruct full context from scratch.

**Version 1.2 — scripts instead of hand edits.** The notes are kept consistent by dependency-free Python tools in `tools/` (installed to `~/.claude/tools/vault/` by `tools/install.sh`):

| Tool | What it does |
|------|--------------|
| `pack.py` + `session_start.py` | Context Pack (Brief, Map, State) with `SYNCED` / `DESYNCED` / `UNKNOWN` against the repo's commits; the SessionStart hook injects it when Claude opens inside a registered `root:` |
| `stop_reminder.py` | Stop hook: when a turn ends in a registered project after a large block of work with no handoff (3 commits, 15 file edits or 60 actions by default), Claude asks the user whether it is time for the handoff. It never writes anything itself |
| `handoff.py` | One-command session close: State, Changelog, Decisions, Map, References, playbooks, Radar and links. `--dry-run` shows every change for approval first; the vault commit is a separate approval (`--commit` only when already approved). Writing requires `--approved CODE` from the preview |
| `radar.py` | `00 - Home/Radar.md`: open work across projects, repos with undocumented commits, projects without a valid root |
| `red.py` + `vault_tech.py` | Generated wikilink blocks (project ↔ notes ↔ playbooks ↔ technologies) and `Recursos/Tecnologías/` notes with decisions grouped by technology |
| `lint.py` | Diagnostics: frontmatter, roots, missing notes, broken links, secrets |
| `migrate_v12.py` | Migrates a 1.1 vault (`X/X Brief.md`) to the 1.2 layout (`X.md` + `X/Brief.md`) and rewrites wikilinks |

**Layout:** `Proyectos/{Name}.md` (landing, `root:` = absolute path of the repo) and `Proyectos/{Name}/` with `Brief`, `Map`, `State`, `Decisions`, `References` and `Changelog` (which plays the role of a session log).

**Commands:** `init`, `new`, `handoff`, `update`, `pack`, `migrate`, `radar` / `lint`.

---

## Usage

Install a skill by pointing Claude Code to this repo as a plugin source, or copy the skill folder into your local `.claude/skills/` directory.

Invoke with:
```
/vault-project init
/vault-project new
/vault-project handoff
/vault-project update
/vault-project migrate
```

---

## Structure

```
claude-skills/
└── vault-project/
    ├── .claude-plugin/
    │   └── plugin.json
    ├── tools/            # Python scripts + templates/ + install.sh
    └── skills/
        └── vault-project/
            └── SKILL.md
```

---

## Versioning

| Version | Date       | Notes                                           |
|---------|------------|-------------------------------------------------|
| 1.0.0   | 2026-04-22 | Initial release — vault-project skill           |
| 1.1.0   | 2026-04-23 | Added Changelog note (7th file) to `new` phase  |
| 1.1.1   | 2026-11-11 | `Proyectos/` folder; START HERE lists the 7 notes |
| 1.2.6   | 2026-11-30 | `handoff.py` solo escribe con `--approved CÓDIGO` y se niega si el contenido cambió tras la vista previa (muestra la diferencia); `--dry-run --since CÓDIGO` |
| 1.2.5   | 2026-11-30 | El título de un playbook debe ser `Herramienta - síntoma concreto`; `handoff.py` rechaza los demás |
| 1.2.4   | 2026-11-30 | Consulta de playbooks por título: se listan los nombres y solo se abre el que coincide con herramienta y síntoma |
| 1.2.3   | 2026-11-30 | Playbooks: criterio explícito, propuesta en el momento (`--playbook-only`) y veredicto en cada handoff (`--playbook-*` o `--no-playbook`); consulta previa de `Recursos/Playbooks`. Cierre y playbooks al inicio del pack para que el hook no los recorte |
| 1.2.2   | 2026-11-22 | Varios repos por proyecto: `repos:` en la landing y `repo_commits:` en el State; pack, hook, handoff (`--repo`), Radar y linter los vigilan. Radar omite proyectos culminados en "Sin documentar" |
| 1.2.1   | 2026-11-22 | Handoff no commitea (commit aprobado aparte, `--commit`); recordatorio de DESYNCED con lista de commits al abrir/retomar chat; hook también en `resume` y `compact` |
| 1.2.0   | 2026-11-21 | Python tools (pack, hook, handoff, radar, red, lint, migrate); layout `X.md` + `X/Brief.md`; Git-backed vault |

---

*Last updated: 2026-11-30*

---
name: vault-project
description: >
  Creates and manages an interconnected markdown note system (AI Vault Protocol 1.2)
  for project management and long-term memory of AI agents, backed by Python tools:
  context pack + SessionStart hook, one-command handoff, Radar, link network, linter.
  Use it when the user wants to initialize a vault, register or create a project
  (Landing, Brief, Map, State, Decisions, References, Changelog), close a session with
  a handoff, update a project note, or migrate a 1.1 vault.
  Trigger with: "create a vault", "new project in the vault", "handoff", "update project state",
  "migrate the vault", "/vault-project".
tools: Read, Write, Edit, Glob, Bash
user-invocable: true
---

# vault-project — AI Vault Protocol 1.2

Markdown notes as long-term memory for AI agents, kept consistent by scripts instead of hand edits.

- Vault: `$OBSIDIAN_VAULT`, or `~/Documents/Vault` if unset.
- Tools: `~/.claude/tools/vault/` (copied from this plugin's `tools/` folder by `tools/install.sh`).
- Layout:
  - `Proyectos/{Name}.md` — Landing (`root:` = absolute path of the code repo or working folder; optional `repos:` = extra Git repos of the project, absolute or relative to `root`, e.g. a code repo nested inside a planning folder)
  - `Proyectos/{Name}/Brief.md · Map.md · State.md · Decisions.md · References.md · Changelog.md`
  - `00 - Home/Radar.md`, `00 - Home/Projects Index.md`, `Recursos/Playbooks/`, `Recursos/Tecnologías/`, `_Templates/`
- `Changelog.md` plays the role of the `Log.md` of the original playbook: each handoff appends the session under `[Unreleased] › Sesiones`, and a pre-1.2 Session Status is rotated there.
- The whole vault is one Git repository (local snapshots, no automatic push).

---

## Phase 0 — Preflight (always)

1. Resolve the vault: `echo "${OBSIDIAN_VAULT:-$HOME/Documents/Vault}"`.
2. Check the tools: `cat ~/.claude/tools/vault/VERSION`. If missing or different from this plugin's version (`1.2.6`), run `bash "<base directory of this skill>/../../tools/install.sh"` and say so.
3. If the vault still has the 1.1 layout (`Proyectos/X/X.md` or `X Brief.md` files), offer Phase 2F (migration) before anything else.

## Phase 1 — Detect intent

| Argument / intent | Action |
|---|---|
| `init`, "initialize vault" | → 2A |
| `new`, "new project", "register project" | → 2B |
| `handoff`, "close the session", "document what we did" | → 2C |
| `update`, "update the Brief/Map/…" | → 2D |
| `pack`, "load the project context" | → 2E |
| `migrate`, "migrate the vault" | → 2F |
| `radar`, `lint`, "check the vault" | → 2G |
| "create a playbook", or a reusable problem was just solved | → 2H |
| unclear | ask which action and wait |

---

## Phase 2A — Initialize vault (`init`)

1. Ask for the vault path (default `~/Documents/Vault`). If it is not the default, tell the user to export `OBSIDIAN_VAULT` in the environment that launches Claude Code (or `env` in `~/.claude/settings.json`).
2. Create the structure and scaffolding (folders, indexes, `_Templates/`, `START HERE - AI.md`, `.gitignore`):
   ```bash
   mkdir -p "{vault}/Proyectos"
   python3 ~/.claude/tools/vault/migrate_v12.py --vault "{vault}" --apply
   git -C "{vault}" init && git -C "{vault}" add -A && git -C "{vault}" commit -m "Vault: inicio"
   ```
3. Offer the SessionStart hook if `~/.claude/settings.json` does not have it (show the JSON, add it only after a yes):
   ```json
   {"matcher": "startup|resume|clear|compact", "hooks": [{"type": "command",
     "command": "python3 \"$HOME/.claude/tools/vault/session_start.py\"", "timeout": 10}]}
   ```
   Offer the Stop hook the same way (handoff reminder after a large block of work, see Phase 2C):
   ```json
   {"hooks": [{"type": "command",
     "command": "python3 \"$HOME/.claude/tools/vault/stop_reminder.py\"", "timeout": 10}]}
   ```

## Phase 2B — New project (`new`)

1. Ask (if not given): **name**, **root** (absolute path of the repo or working folder; may be empty for research without a folder), **objective**, **scope**, **area**, **kind** (`software`, `research`, …), **priority**, **remote**, **stack** (space-separated, no slashes).
2. Show the user what will be created (dry run) and wait for approval:
   ```bash
   mkdir -p "{vault}/Proyectos/{Name}"
   python3 ~/.claude/tools/vault/handoff.py "{Name}" --dry-run --root "{root}" \
     --objective "…" --scope "…" --area "…" --kind "…" --priority "…" --remote "…" --stack "…" \
     --focus "Arranque del proyecto" --status "Proyecto registrado en el vault" \
     --open-work "- [ ] Definir el siguiente entregable" --handoff "Continuar por el entregable pendiente"
   ```
3. After a yes, run the same command with `--approved CODE` (printed by the dry run) instead of `--dry-run`. It creates the Landing and the 6 notes from the templates, records `source_commit` and regenerates Radar and links. Then ask separately whether to commit the vault (the script prints the command).
4. Show the created files and `python3 ~/.claude/tools/vault/pack.py "{Name}"`.

## Phase 2C — Handoff (`handoff`)

Session close. **Propose it proactively** when a relevant block of work ends (not after every small task). **Never write without the user's explicit approval, and never commit without its own explicit yes.** Both may be asked in one message as long as the user can answer each one separately.

**Handoff reminder (Stop hook).** When the `stop_reminder.py` hook blocks the end of a turn with a `[vault-project] Recordatorio de handoff`, only ask the user, in one line, whether it is time for the handoff; run nothing yet. On a yes, follow the steps below. On a no, carry on; the hook asks again only after another block of work.

1. Gather from the session: focus, status, blocker, verification (`verified_passing` only if actually verified), the **full** list of current pending items, the handoff note, durable decisions with their why (and `tech`), structural paths, references, scope changes, Changelog items (Added / Changed / Fixed), and the playbook verdict (Phase 2H): either the playbook flags or `--no-playbook "reason"`. The dry run warns if neither is given; never leave it unevaluated.
2. Run the dry run:
   ```bash
   python3 ~/.claude/tools/vault/handoff.py "{Name}" --dry-run \
     --focus "…" --status "…" --blocker "none" --verified not_verified \
     --open-work "- [ ] …\n- [ ] …" --handoff "…" \
     [--decision "…" --decision-why "…" --decision-tech "a b"] [--path "ruta : descripción"] \
     [--reference "…"] [--scope "…"] [--added "…"] [--changed "…"] [--fixed "…"] \
     [--playbook-title "…" --playbook-tech "a b" --playbook-symptom "…" --playbook-cause "…" --playbook-fix "…" | --no-playbook "reason"]
   ```
3. Show the user, note by note, exactly what will be added or replaced (State sections, Changelog lines, Decisions, Map, References, new playbook or the reason there is none; and, the first time on a 1.1 State, the old Session Status being rotated to the Changelog). Ask for approval.
4. Only after a clear yes, run the same command with `--approved CODE` (printed by the dry run) instead of `--dry-run` and report the written notes. What gets written must be what was approved: if anything changes after the approval (new pending items, results, manual edits to the project's notes, new repo commits), the tool refuses, prints only the difference and a new code. Show the user **only that difference**, ask again, and use the new code only after their yes; never reuse a code to push through content they have not seen. Make manual edits to project notes **before** the dry run and show them too. `--dry-run --since CODE` shows just what changed since a preview.
5. Commit the vault only after its own yes: run the command the script printed (`git -C "{vault}" add -A && git -C "{vault}" commit -m "handoff({Name}): …"`). Never push.

## Phase 2D — Update one note (`update`)

For a one-off change outside a session close (e.g. rewrite the Scope):
1. Ask project, note (Brief / Map / State / Decisions / References / Changelog) and the new content.
2. Show the change and wait for approval. Edit only that section (`## Heading` up to the next `##`) and set `updated:` to today. Never edit inside `<!-- red:inicio … red:fin -->` blocks or `00 - Home/Radar.md`.
3. Prefer `handoff.py` flags when one exists (`--scope`, `--objective`, `--path`, `--reference`, `--decision`).
4. Then run `python3 ~/.claude/tools/vault/red.py --quiet && python3 ~/.claude/tools/vault/radar.py --quiet` and ask separately before committing in the vault (`git -C "{vault}" add -A && git -C "{vault}" commit -m "…"`).

## Phase 2E — Context pack (`pack`)

```bash
python3 ~/.claude/tools/vault/pack.py "{Name}" [--full]
python3 ~/.claude/tools/vault/pack.py --from-cwd "$PWD"
```
- `SYNCED`: the last handoff documented the repo's HEAD.
- `DESYNCED`: review `git log <source_commit>..HEAD` in the repo before editing code. The pack lists those commits; when the hook injects a DESYNCED pack, remind the user of the gap in your first reply and ask how they want to handle it (review + handoff dry-run, or later). Never resolve it on your own.
- `UNKNOWN`: no root, no Git repo or no `source_commit` yet.
- With `repos:`, every repo is compared with its own marker (`repo_commits: [name@hash]` in State, written by the handoff); one repo ahead is enough for `DESYNCED`. Add a repo with `handoff.py "{Name}" --repo <path> …`.

## Phase 2F — Migrate a 1.1 vault (`migrate`)

1. Preview: `python3 ~/.claude/tools/vault/migrate_v12.py --vault "{vault}"`. It lists renames (`X/X.md` → `X.md`, `X/X Brief.md` → `X/Brief.md`…), wikilink rewrites (`[[X Brief]]` → `[[X/Brief]]`), proposed `root:` values and the approximate `source_commit`.
2. Show the preview; fix roots with `--root "X=/path"` (or `--root "X="` for none). Ask for approval.
3. With Obsidian closed and the vault committed in Git: run with `--apply`, then `red.py`, `radar.py`, `lint.py --quiet`, and commit.
4. Warn about files outside the vault that reference the old note names (`CLAUDE.md`, `AGENTS.md`, `.harness-mine/vault_ref.md` in project repos).

## Phase 2G — Radar and lint

```bash
python3 ~/.claude/tools/vault/radar.py          # 00 - Home/Radar.md
python3 ~/.claude/tools/vault/red.py            # generated link blocks, technology notes, indexes
python3 ~/.claude/tools/vault/lint.py --quiet   # diagnostics; --fix-roots proposes roots
```

## Phase 2H — Playbooks

- **Consult first**: on an environment or tool error, before debugging from scratch look in `{vault}/Recursos/Playbooks/`: only list the titles (`ls`), without opening the notes. Open a playbook only if its title matches both the tool and the symptom; if none matches, open none and debug normally.
- **Propose without being asked**, as soon as you solve a problem that (1) took several attempts or had a non-obvious cause, (2) has a verified fix, and (3) can recur in another project. If an existing playbook covers it, propose updating that one instead of adding a near-duplicate.
- **Title**: `Tool - concrete symptom` (required by `handoff.py`): name the tool first, then what the user sees failing, with the literal error text if there is one; not the cause and not a generic topic. Others must recognize it without opening the note. Check that no existing title already covers it.
- **Outside a handoff** write it alone (State, Changelog and `source_commit` stay untouched). Dry run first, then approval (`--approved CODE`), and the commit only with its own yes:
  ```bash
  python3 ~/.claude/tools/vault/handoff.py "{Name}" --dry-run --playbook-only --playbook-title "…" \
    --playbook-tech "a b" --playbook-symptom "…" --playbook-cause "…" --playbook-fix "…"
  ```
- **In a handoff** always state the verdict to the user: the proposed playbook, or none and why.

---

## General rules

- Use `[[WikiLinks]]`; inside a project, link with the folder: `[[{Name}/Brief]]`.
- Decisions format: - `YYYY-MM-DD`: decision. **Por qué:** reason `tech: a, b`.
- Never write credentials or secrets in the vault (`handoff.py` refuses them).
- Never edit generated blocks or the Radar by hand.
- Ask before overwriting an existing file and before any write to the vault.
- Use today's date in `YYYY-MM-DD` format.

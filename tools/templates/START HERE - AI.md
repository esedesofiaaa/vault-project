---
type: meta
updated: {{date}}
protocol: vault-project 1.2.0
---

# START HERE - AI

## Goal
Use this vault as shared long-term memory for AI agents with minimum token cost.

## First Step
Read this note before exploring or writing anything else in the vault. If a Context Pack arrived via the SessionStart hook, start from it instead of opening notes one by one.

## Layout
- `Proyectos/{Name}.md` — Landing (frontmatter `root:` = absolute path of the code repo; optional `repos:` = extra Git repos, each tracked with its own marker in State `repo_commits:`)
- `Proyectos/{Name}/` — the 6 canonical notes: `Brief`, `Map`, `State`, `Decisions`, `References`, `Changelog`
- `00 - Home/Radar.md` — open work across all projects (generated, do not edit)
- `00 - Home/Projects Index.md` — all projects by area (generated block)
- `Recursos/Playbooks/` — reusable fixes: symptom, cause, verified fix
- `Recursos/Tecnologías/` — decisions and playbooks grouped by technology (generated)
- `_Templates/` — templates for the canonical notes

`Changelog` plays the role of the `Log` note of the original playbook: every handoff appends the session under `[Unreleased] › Sesiones`.

## Tools
Installed in `~/.claude/tools/vault/` (source: skill `vault-project`, folder `tools/`).
- `pack.py "<Name>" [--full]` / `pack.py --from-cwd "$PWD"` — Context Pack with SYNCED / DESYNCED / UNKNOWN.
- `handoff.py "<Name>" --dry-run …` — session close (State, Changelog, Decisions, Map, References, playbook, Radar, links). Commits only with `--commit`.
- `radar.py`, `red.py` — regenerate Radar and generated link blocks (handoff runs both).
- `lint.py --quiet` — diagnostics; `lint.py --fix-roots` proposes `root:` values.

## Playbooks
- On an environment or tool error, look in `Recursos/Playbooks/` first: only list the titles (`ls`), without opening the notes. Open a playbook only if its title matches both the tool and the symptom; if none matches, open none and debug normally.
- Propose a playbook as soon as you solve a problem that (1) took several attempts or had a non-obvious cause, (2) has a verified fix, and (3) can recur in another project. Do not wait to be asked. Write it only after approval: in the handoff (`--playbook-*`) or alone (`--playbook-only`, which leaves State and `source_commit` untouched).
- Title each playbook `Tool - concrete symptom` (required by `handoff.py`): name the tool first, then what the user sees failing, with the literal error text if there is one; not the cause and not a generic topic. Others must recognize it without opening the note.
- Every handoff states the outcome: the proposed playbook or `--no-playbook "reason"`.

## Project Entry Order
1. Context Pack (hook) or `pack.py "<Name>"`
2. If DESYNCED: review `git log <source_commit>..HEAD` in the repo before editing code
3. `--full` only when Decisions / References / Changelog are needed
4. Only then inspect code, docs, or repo paths referenced there

## Closing Rule
When a relevant block of work ends (not every small task), proactively propose the handoff: run `handoff.py … --dry-run`, show the user exactly what will be written in each note, and run it for real only after their explicit approval, with `--approved CODE` (printed by the dry run). If anything changes after the approval, the tool refuses and prints only the difference: show it and ask again. The vault commit needs its own yes (`git -C <vault> add -A && git -C <vault> commit -m "handoff(<Name>): …"`); never push. Keep `--open-work` as the full list of current pending items. Use `--verified verified_passing` only if the result was actually verified.

## Rules
- Write short, explicit notes. Prefer updating existing notes over near-duplicates.
- Keep frontmatter stable; never write credentials or secrets.
- Decisions format: - `YYYY-MM-DD`: decision. **Por qué:** reason `tech: a, b`
- Never edit inside `<!-- red:inicio … red:fin -->` blocks or `00 - Home/Radar.md`: scripts regenerate them.
- Link with `[[{Name}/Note]]` (several projects have a `Brief`, so the folder disambiguates).
- Do not use daily notes as canonical project state.

## Standard Shapes
- Landing — frontmatter: `type: project`, `status`, `area`, `updated`, `root`, `kind`, `remote`, `priority`, `stack`, `related`, `last_session` · body: Entry · Quick Facts · Related
- Brief — Objective · Scope · Current State · Next Actions
- Map — Important Paths · Ignore By Default · Notes
- State — frontmatter `source_commit` · Session Status (`last_session`, `current_focus`, `status`, `blocker`, `verified`, `source_commit`) · Open Work · Handoff
- Decisions — only durable, still-relevant choices, one dated bullet each
- References — Remotes · Docs · Related Notes
- Changelog — [Keep a Changelog](https://keepachangelog.com/en/1.1.0/): `[Unreleased]` with Sesiones / Added / Changed / Fixed / Decided, then `[{Sprint/version}] — date`

## Token Discipline
- Avoid long narrative dumps; summaries shorter than the source.
- One note answers one retrieval question.
- Move stale detail to Changelog or References.

#!/usr/bin/env python3
"""
vault_tech: la capa de conocimiento por tecnología del vault.

El vault está organizado por proyecto, así que lo aprendido en uno (por qué
se eligió X, qué se descartó) no llegaba al siguiente. Este módulo lee las
decisiones de TODOS los proyectos y las agrupa por tecnología:

  · vault-red genera `Recursos/Tecnologías/<tec>.md` con los proyectos, las
    decisiones y los playbooks de cada tecnología.
  · pack.py añade al context pack las decisiones de OTROS proyectos sobre
    las tecnologías que usa el proyecto actual.

Módulo compartido (lo importan pack.py y red.py). Sin LLM, sin dependencias.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vault_schema  # noqa: E402

PROYECTOS = vault_schema.PROYECTOS
TECH_DIR = vault_schema.TECH_DIR
PLACEHOLDER_RE = re.compile(r"no durable decisions recorded yet", re.I)
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
# Etiquetas explícitas de una decisión: `tech: tauri, webkitgtk`
EXPLICIT_TECH_RE = re.compile(r"`tech:\s*([^`]+)`", re.I)
GENERATED_BLOCK_RE = re.compile(r"<!-- red:inicio.*?<!-- red:fin -->", re.S)
SUMMARY_CHARS = 220


def _clean(text):
    text = EXPLICIT_TECH_RE.sub("", text)
    text = re.sub(r"^\s*[-*]\s+", "", text.strip())
    text = re.sub(r"^`?\*{0,2}\d{4}-\d{2}-\d{2}\*{0,2}`?\s*[:—-]?\s*", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _summary(text):
    text = _clean(text)
    return text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS - 1].rstrip() + "…"


def _entry(raw, title=None):
    explicit = []
    for m in EXPLICIT_TECH_RE.finditer(raw):
        explicit += vault_schema.tech_tags(m.group(1).replace(",", " "))
    date = DATE_RE.search(raw[:40] if title is None else title + " " + raw[:200])
    return {"date": date.group(1) if date else "",
            "summary": _summary(title if title else raw),
            "text": ((title or "") + "\n" + raw).lower(),
            "tech": explicit}


def parse_decisions(text):
    """Entradas de un Decisions.md: [{date, summary, text, tech}].

    Formato canónico, una decisión por viñeta:
        - `2026-11-10`: <decisión>. **Por qué:** … **Descartado:** … `tech: a, b`
    Se toleran los formatos antiguos: viñetas sin fecha y secciones con
    encabezado (`## D1. …`), que cuentan como una entrada cada una.
    """
    _, body = vault_schema.parse_frontmatter(text)
    body = GENERATED_BLOCK_RE.sub("", body)
    lines = body.split("\n")

    bullets, current = [], None
    for line in lines:
        if re.match(r"^[-*]\s+\S", line):
            current = [line]
            bullets.append(current)
        elif current is not None and line.startswith((" ", "\t")) and line.strip():
            current.append(line)
        else:
            current = None
    bullets = ["\n".join(b) for b in bullets if not PLACEHOLDER_RE.search(b[0])]
    dated = [b for b in bullets if DATE_RE.search(b[:40])]

    sections, current = [], None
    for line in lines:
        m = re.match(r"^#{2,3}\s+(.*\S)\s*$", line)
        if m:
            current = [m.group(1), []]
            sections.append(current)
        elif current is not None:
            current[1].append(line)

    # Viñetas con fecha = formato canónico. Si no las hay y la nota está
    # escrita por secciones, cada sección es una decisión.
    if dated or not sections:
        return [_entry(b) for b in bullets]
    return [_entry("\n".join(content), title=title) for title, content in sections
            if "\n".join(content).strip() or title]


def matches(entry, tag):
    return tag in entry["tech"] or bool(re.search(vault_schema.tech_pattern(tag), entry["text"]))


def project_decisions(vault):
    """{proyecto: [entradas]} leyendo `Proyectos/<X>/Decisions.md`."""
    base = os.path.join(vault, PROYECTOS)
    out = {}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for name in names:
        path = os.path.join(base, name, "Decisions.md")
        try:
            with open(path, "r", encoding="utf-8") as f:
                entries = parse_decisions(f.read())
        except (OSError, UnicodeDecodeError):
            continue
        if entries:
            out[name] = entries
    return out


def tech_notes(vault):
    """Etiquetas que ya tienen nota en `Recursos/Tecnologías/` (las genera vault-red)."""
    try:
        return sorted(f[:-3] for f in os.listdir(os.path.join(vault, TECH_DIR)) if f.endswith(".md"))
    except OSError:
        return []


def techs_in(text, tags):
    low = text.lower()
    return [t for t in tags if re.search(vault_schema.tech_pattern(t), low)]


def cross_project_decisions(vault, project_name, corpus, limit=5):
    """Para el pack: (tecnologías del proyecto con nota, decisiones de OTROS
    proyectos sobre ellas). Cada decisión: (proyecto, fecha, tecnología, resumen).
    Las más recientes primero; como mucho una por proyecto y tecnología."""
    techs = techs_in(corpus, tech_notes(vault))
    if not techs:
        return [], []
    found = []
    for other, entries in project_decisions(vault).items():
        if other == project_name:
            continue
        for tag in techs:
            hits = [e for e in entries if matches(e, tag)]
            if hits:
                best = max(hits, key=lambda e: e["date"])
                found.append((other, best["date"], tag, best["summary"]))
    found.sort(key=lambda x: (x[1], x[0]), reverse=True)
    seen, out = set(), []
    for item in found:
        if (item[0], item[3]) in seen:
            continue
        seen.add((item[0], item[3]))
        out.append(item)
    return techs, out[:limit]

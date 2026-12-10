#!/usr/bin/env python3
"""Zero-dependency citation consistency checker for academic-reference-matcher.

Reconciles three artifacts in either single-report mode or split-file
(Markdown/Obsidian/Butterpaper) mode:
  1. Cited Pandoc [@citekey] tokens in body text (ignoring code, math, and links)
  2. Accepted citekeys in a Markdown Claim-Reference / literature planning table
  3. BibTeX entries in .bib file(s) or an embedded ```bibtex block

Only uses the Python 3.9+ standard library.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Protected Markdown regions where [@...] must not be treated as citations.
PROTECTED_MD_RE = re.compile(
    r"(?ms)"
    r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$"  # fenced code blocks
    r"|(`+)(?!`)(?:(?!\2).)+?\2"  # inline code spans
    r"|\$\$.*?\$\$"  # display math
    r"|(?<!\\)\$[^$\n]+\$"  # inline math
    r"|!?\[[^\]\n]*\]\([^\n)]*\)"  # inline links and images
    r"|\[[^\]\n]*\]\[[^\]\n]*\]"  # reference links
    r"|^[ \t]*\[[^\]\n]+\]:[^\n]*$"  # reference link definitions
)

FENCED_BLOCK_RE = re.compile(
    r"(?ms)^[ \t]*(`{3,}|~{3,})([A-Za-z0-9_-]*)[^\n]*\n(.*?)^[ \t]*\1[ \t]*$"
)

CITE_BRACKET_RE = re.compile(r"(?<![!\\])\[([^\[\]\n]+)\](?![(\[])")
CITEKEY_IN_BRACKET_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-+])(?:-(?=@))?@([A-Za-z0-9_][A-Za-z0-9_:.#$%&+?<>~/-]*)"
)
VALID_CITEKEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_:.#$%&+?<>~/-]*$")

PIPE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")

CITEKEY_HEADERS = ("citekey", "cite_key", "cite-key", "引用键")
PLACEHOLDER_EXACT = {"", "-", "—", "–", "无", "none", "n/a", "tbd", "todo"}
PLACEHOLDER_PREFIXES = ("待填", "待补充", "示例", "tbd", "todo", "n/a", "example")

CITED_TEXT_HEADINGS = {
    "copy-ready cited text",
    "cited text",
    "可直接复制的正文",
    "带引用的正文",
}

META_BIB_TYPES = {"comment", "preamble", "string"}

BIB_FIELD_PLACEHOLDER_RE = re.compile(
    r"""(?ix)
    \b([a-zA-Z][a-zA-Z0-9_-]*)\s*=\s*
    (?:\{\s*(TBD|TODO|\?{2,}|X{3,}|UNKNOWN|MISSING|待填|待补充)\s*\}
     |"\s*(TBD|TODO|\?{2,}|X{3,}|UNKNOWN|MISSING|待填|待补充)\s*")
    """
)


def _fenced_line_mask(lines: list[str]) -> list[bool]:
    """Return a per-line boolean mask marking lines inside fenced code blocks."""
    in_fence = False
    fence_char = ""
    fence_len = 0
    mask: list[bool] = []
    for line in lines:
        stripped = line.lstrip(" \t")
        if not in_fence:
            m = re.match(r"^(`{3,}|~{3,})", stripped)
            if m:
                in_fence = True
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                mask.append(True)
                continue
            mask.append(False)
        else:
            mask.append(True)
            m_end = re.match(rf"^{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", stripped)
            if m_end:
                in_fence = False
                fence_char = ""
                fence_len = 0
    return mask


def _strip_frontmatter(markdown: str) -> str:
    """Remove leading YAML front matter if present."""
    if not markdown.startswith("---"):
        return markdown
    lines = markdown.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return markdown
    for idx in range(1, len(lines)):
        if lines[idx].strip() in {"---", "..."}:
            return "".join(lines[idx + 1 :])
    return markdown


def extract_cited_section(report_markdown: str) -> tuple[str | None, str | None]:
    """Extract the 'Copy-Ready Cited Text' section from a reference-match-report.md."""
    body = _strip_frontmatter(report_markdown)
    lines = body.splitlines()
    mask = _fenced_line_mask(lines)

    start_idx: int | None = None
    start_level = 0
    heading_title: str | None = None

    for idx, line in enumerate(lines):
        if mask[idx]:
            continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if not m:
            continue
        level = len(m.group(1))
        title = m.group(2).strip()
        if start_idx is None:
            if title.casefold() in CITED_TEXT_HEADINGS:
                start_idx = idx + 1
                start_level = level
                heading_title = title
        else:
            if level <= start_level:
                return heading_title, "\n".join(lines[start_idx:idx]).strip()

    if start_idx is not None:
        return heading_title, "\n".join(lines[start_idx:]).strip()
    return None, None


def extract_embedded_bibtex(markdown: str) -> list[str]:
    """Extract ```bibtex or ```bib fenced code blocks from Markdown."""
    blocks: list[str] = []
    for m in FENCED_BLOCK_RE.finditer(markdown):
        lang = (m.group(2) or "").strip().lower()
        if lang in {"bibtex", "bib"}:
            blocks.append(m.group(3))
    return blocks


def extract_markdown_citations(markdown: str) -> tuple[list[str], dict[str, int]]:
    """Extract unique Pandoc [@citekey] keys in order of appearance and total counts."""
    body = _strip_frontmatter(markdown)
    protected = [m.span() for m in PROTECTED_MD_RE.finditer(body)]
    order: list[str] = []
    counts: dict[str, int] = {}

    for match in CITE_BRACKET_RE.finditer(body):
        pos = match.start()
        if any(start <= pos < end for start, end in protected):
            continue
        inner = match.group(1)
        for key_match in CITEKEY_IN_BRACKET_RE.finditer(inner):
            key = key_match.group(1).rstrip(".,;:!?")
            if not key:
                continue
            if key not in counts:
                order.append(key)
                counts[key] = 0
            counts[key] += 1
    return order, counts


def _split_md_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    cells = re.split(r"(?<!\\)\|", stripped)
    return [cell.replace("\\|", "|").strip() for cell in cells]


def _is_citekey_header(header: str) -> bool:
    low = header.strip().lower()
    return any(token in low for token in CITEKEY_HEADERS)


def _clean_citekey_cell(raw: str) -> tuple[str | None, str]:
    """Parse a table citekey cell.

    Returns (cleaned_key, status) where status is 'ok', 'placeholder', or 'invalid'.
    """
    text = raw.strip().strip("`").strip()
    if text.lower() in PLACEHOLDER_EXACT:
        return None, "placeholder"

    unwrapped = text
    if unwrapped.startswith("[") and unwrapped.endswith("]"):
        unwrapped = unwrapped[1:-1].strip()
    if unwrapped.startswith("@"):
        unwrapped = unwrapped[1:].strip()

    low = unwrapped.lower()
    if low in PLACEHOLDER_EXACT or any(low.startswith(p) for p in PLACEHOLDER_PREFIXES):
        return None, "placeholder"

    if VALID_CITEKEY_RE.fullmatch(unwrapped):
        return unwrapped, "ok"
    return None, "invalid"


def parse_citekey_tables(markdown: str, *, source_name: str = "<memory>") -> dict[str, Any]:
    """Parse all Markdown tables with a `citekey` column, ignoring fenced code blocks."""
    lines = markdown.splitlines()
    mask = _fenced_line_mask(lines)
    total = len(lines)

    order: list[str] = []
    occurrences: dict[str, list[int]] = {}
    invalid_rows: list[dict[str, Any]] = []
    skipped_placeholders = 0
    tables_found = 0

    i = 0
    while i < total - 1:
        if mask[i] or mask[i + 1]:
            i += 1
            continue
        if "|" in lines[i] and PIPE_SEP_RE.match(lines[i + 1]):
            headers = _split_md_row(lines[i])
            citekey_idx = next(
                (idx for idx, h in enumerate(headers) if _is_citekey_header(h)),
                None,
            )
            if citekey_idx is None:
                i += 2
                continue
            tables_found += 1
            i += 2
            while i < total and not mask[i] and "|" in lines[i] and lines[i].strip():
                cells = _split_md_row(lines[i])
                raw_cell = cells[citekey_idx] if citekey_idx < len(cells) else ""
                cleaned, status = _clean_citekey_cell(raw_cell)
                if status == "ok" and cleaned is not None:
                    if cleaned not in occurrences:
                        order.append(cleaned)
                        occurrences[cleaned] = []
                    occurrences[cleaned].append(i + 1)
                elif status == "placeholder":
                    skipped_placeholders += 1
                else:
                    reason = (
                        "Multiple citekeys or invalid separator in one cell; split into one row per citekey for Butterpaper compatibility."
                        if any(sep in raw_cell for sep in (";", ",", " "))
                        else "Invalid Pandoc citekey format."
                    )
                    invalid_rows.append(
                        {
                            "file": source_name,
                            "line": i + 1,
                            "raw_citekey": raw_cell,
                            "reason": reason,
                        }
                    )
                i += 1
            continue
        i += 1

    by_lower: dict[str, list[str]] = {}
    for key in order:
        by_lower.setdefault(key.lower(), []).append(key)
    case_conflicts = [
        {"canonical": low, "variants": variants}
        for low, variants in by_lower.items()
        if len(variants) > 1
    ]

    return {
        "tables_found": tables_found,
        "keys": order,
        "occurrences": occurrences,
        "skipped_placeholders": skipped_placeholders,
        "invalid_rows": invalid_rows,
        "case_conflicts": case_conflicts,
    }


def _advance_bib_entry(text: str, open_pos: int, open_char: str) -> int:
    """Return index immediately after matching closing delimiter of a BibTeX entry."""
    close_char = "}" if open_char == "{" else ")"
    depth = 1
    in_quote = False
    i = open_pos + 1
    n = len(text)
    while i < n and depth > 0:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if in_quote:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == '"' and depth == 1:
                in_quote = False
            i += 1
            continue
        if ch == '"' and depth == 1:
            in_quote = True
        elif ch == open_char:
            depth += 1
        elif ch == close_char:
            depth -= 1
        elif open_char == "(" and ch == "{":
            depth += 1
        elif open_char == "(" and ch == "}" and depth > 1:
            depth -= 1
        i += 1
    return i


def parse_bibtex_text(text: str, *, source_name: str = "<memory>") -> dict[str, Any]:
    """Scan BibTeX keys, duplicates, case conflicts, and placeholder fields."""
    n = len(text)
    i = 0
    entries: list[dict[str, Any]] = []
    occurrences: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    placeholder_fields: list[dict[str, Any]] = []

    while i < n:
        at_pos = text.find("@", i)
        if at_pos < 0:
            break
        pos = at_pos + 1
        while pos < n and text[pos].isalpha():
            pos += 1
        if pos == at_pos + 1:
            i = at_pos + 1
            continue
        entry_type = text[at_pos + 1 : pos].lower()

        probe = pos
        while probe < n and text[probe].isspace():
            probe += 1
        if probe >= n or text[probe] not in {"{", "("}:
            i = probe
            continue

        open_char = text[probe]
        end_pos = _advance_bib_entry(text, probe, open_char)
        if entry_type in META_BIB_TYPES:
            i = end_pos
            continue

        line_no = text.count("\n", 0, at_pos) + 1
        body_slice = text[probe + 1 : max(probe + 1, end_pos - 1)]
        comma_idx = body_slice.find(",")
        raw_key = body_slice[:comma_idx] if comma_idx >= 0 else body_slice
        citekey = raw_key.strip()
        if citekey:
            rec = {
                "citekey": citekey,
                "entry_type": entry_type,
                "line": line_no,
                "file": source_name,
            }
            entries.append(rec)
            if citekey not in occurrences:
                order.append(citekey)
                occurrences[citekey] = []
            occurrences[citekey].append(rec)

            fields_slice = body_slice[comma_idx + 1 :] if comma_idx >= 0 else ""
            for pm in BIB_FIELD_PLACEHOLDER_RE.finditer(fields_slice):
                val = pm.group(2) or pm.group(3) or ""
                placeholder_fields.append(
                    {
                        "file": source_name,
                        "line": line_no,
                        "citekey": citekey,
                        "field": pm.group(1),
                        "value": val,
                    }
                )
        i = end_pos

    duplicate_keys = [
        {
            "citekey": key,
            "count": len(recs),
            "locations": [{"file": r["file"], "line": r["line"]} for r in recs],
        }
        for key, recs in occurrences.items()
        if len(recs) > 1
    ]

    by_lower: dict[str, list[str]] = {}
    for key in order:
        by_lower.setdefault(key.lower(), []).append(key)
    case_conflicts = [
        {"canonical": low, "variants": variants}
        for low, variants in by_lower.items()
        if len(variants) > 1
    ]

    return {
        "keys": order,
        "total_entries": len(entries),
        "entries": entries,
        "duplicate_keys": duplicate_keys,
        "case_conflicts": case_conflicts,
        "placeholder_fields": placeholder_fields,
    }


def load_bibtex_sources(
    bib_paths: list[Path],
    *,
    embedded_blocks: list[str] | None = None,
    embedded_source_name: str = "<embedded>",
) -> dict[str, Any]:
    """Combine one or more .bib files or embedded BibTeX blocks."""
    all_entries: list[dict[str, Any]] = []
    occurrences: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    placeholder_fields: list[dict[str, Any]] = []
    sources: list[str] = []

    raw_sources: list[tuple[str, str]] = []
    if bib_paths:
        for path in bib_paths:
            resolved = path.expanduser().resolve()
            if not resolved.is_file():
                raise ValueError(f"BibTeX file does not exist: {resolved}")
            sources.append(str(resolved))
            raw_sources.append((resolved.name, resolved.read_text(encoding="utf-8")))
    elif embedded_blocks:
        sources.append(f"{embedded_source_name} (embedded bibtex)")
        for idx, block in enumerate(embedded_blocks, 1):
            raw_sources.append((f"{embedded_source_name}#bibtex-{idx}", block))

    for name, content in raw_sources:
        parsed = parse_bibtex_text(content, source_name=name)
        placeholder_fields.extend(parsed["placeholder_fields"])
        for rec in parsed["entries"]:
            all_entries.append(rec)
            key = str(rec["citekey"])
            if key not in occurrences:
                order.append(key)
                occurrences[key] = []
            occurrences[key].append(rec)

    duplicate_keys = [
        {
            "citekey": key,
            "count": len(recs),
            "locations": [{"file": r["file"], "line": r["line"]} for r in recs],
        }
        for key, recs in occurrences.items()
        if len(recs) > 1
    ]

    by_lower: dict[str, list[str]] = {}
    for key in order:
        by_lower.setdefault(key.lower(), []).append(key)
    case_conflicts = [
        {"canonical": low, "variants": variants}
        for low, variants in by_lower.items()
        if len(variants) > 1
    ]

    return {
        "sources": sources,
        "keys": order,
        "total_entries": len(all_entries),
        "duplicate_keys": duplicate_keys,
        "case_conflicts": case_conflicts,
        "placeholder_fields": placeholder_fields,
    }


def check_bundle(
    *,
    report_path: Path | None = None,
    text_paths: list[Path] | None = None,
    matrix_path: Path | None = None,
    bib_paths: list[Path] | None = None,
) -> dict[str, Any]:
    """Run deterministic reconciliation across cited text, table, and BibTeX."""
    if report_path is None and not text_paths:
        raise ValueError("Provide either --report <report.md> or at least one --text <file.md>.")

    mode = "report" if report_path is not None and not text_paths else "split"
    if report_path is not None and text_paths:
        mode = "hybrid"

    report_text: str | None = None
    resolved_report: Path | None = None
    if report_path is not None:
        resolved_report = report_path.expanduser().resolve()
        if not resolved_report.is_file():
            raise ValueError(f"Report file does not exist: {resolved_report}")
        report_text = resolved_report.read_text(encoding="utf-8")

    # 1. Collect cited keys from body text
    cited_order: list[str] = []
    cited_counts: dict[str, int] = {}
    cited_files: dict[str, list[dict[str, Any]]] = {}
    scanned_text_sources: list[str] = []
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    text_inputs: list[tuple[str, str]] = []
    if text_paths:
        for tp in text_paths:
            resolved = tp.expanduser().resolve()
            if not resolved.is_file():
                raise ValueError(f"Text file does not exist: {resolved}")
            scanned_text_sources.append(str(resolved))
            text_inputs.append((resolved.name, resolved.read_text(encoding="utf-8")))
    elif report_text is not None and resolved_report is not None:
        heading, section = extract_cited_section(report_text)
        if section is None:
            errors.append(
                {
                    "code": "missing_cited_section",
                    "message": (
                        f"No '## Copy-Ready Cited Text' section found in {resolved_report.name}; "
                        "pass --text <file.md> explicitly if cited text lives in a separate file."
                    ),
                }
            )
        else:
            scanned_text_sources.append(f"{resolved_report}#{heading}")
            text_inputs.append((f"{resolved_report.name}#{heading}", section))

    for label, content in text_inputs:
        keys, counts = extract_markdown_citations(content)
        for key in keys:
            if key not in cited_counts:
                cited_order.append(key)
                cited_counts[key] = 0
                cited_files[key] = []
            cited_counts[key] += counts[key]
            cited_files[key].append({"source": label, "count": counts[key]})

    # 2. Collect table citekeys (from --matrix or --report)
    table_data: dict[str, Any] | None = None
    table_source: str | None = None
    if matrix_path is not None:
        resolved_matrix = matrix_path.expanduser().resolve()
        if not resolved_matrix.is_file():
            raise ValueError(f"Matrix file does not exist: {resolved_matrix}")
        table_source = str(resolved_matrix)
        table_data = parse_citekey_tables(
            resolved_matrix.read_text(encoding="utf-8"),
            source_name=resolved_matrix.name,
        )
        if table_data["tables_found"] == 0:
            errors.append(
                {
                    "code": "missing_citekey_table",
                    "message": f"No Markdown table with a `citekey` column found in {resolved_matrix.name}.",
                }
            )
    elif report_text is not None and resolved_report is not None:
        table_source = str(resolved_report)
        table_data = parse_citekey_tables(report_text, source_name=resolved_report.name)
        if table_data["tables_found"] == 0:
            errors.append(
                {
                    "code": "missing_citekey_table",
                    "message": f"No Markdown table with a `citekey` column found in {resolved_report.name}.",
                }
            )

    # 3. Collect BibTeX keys (from --bib or embedded bibtex block in --report)
    embedded_blocks = extract_embedded_bibtex(report_text) if (not bib_paths and report_text) else []
    bib_data: dict[str, Any] | None = None
    if bib_paths or embedded_blocks:
        bib_data = load_bibtex_sources(
            bib_paths or [],
            embedded_blocks=embedded_blocks,
            embedded_source_name=resolved_report.name if resolved_report else "<report>",
        )

    cited_set = set(cited_order)
    table_keys = list(table_data["keys"]) if table_data else []
    table_set = set(table_keys)
    bib_keys = list(bib_data["keys"]) if bib_data else []
    bib_set = set(bib_keys)

    # 4. Cross-checks
    cited_not_in_table: list[str] = []
    table_not_cited: list[str] = []
    if table_data is not None and table_data["tables_found"] > 0:
        cited_not_in_table = [k for k in cited_order if k not in table_set]
        table_not_cited = [k for k in table_keys if k not in cited_set]
        if table_data["invalid_rows"]:
            errors.append(
                {
                    "code": "invalid_table_citekeys",
                    "count": len(table_data["invalid_rows"]),
                    "items": table_data["invalid_rows"],
                }
            )
        if table_data["case_conflicts"]:
            errors.append(
                {
                    "code": "table_case_conflicts",
                    "count": len(table_data["case_conflicts"]),
                    "items": table_data["case_conflicts"],
                }
            )
        if cited_not_in_table:
            errors.append(
                {
                    "code": "cited_not_in_table",
                    "count": len(cited_not_in_table),
                    "items": cited_not_in_table,
                }
            )
        if table_not_cited:
            warnings.append(
                {
                    "code": "table_not_cited",
                    "count": len(table_not_cited),
                    "items": table_not_cited,
                }
            )

    cited_missing_in_bib: list[str] = []
    table_missing_in_bib: list[str] = []
    bib_unused_in_text: list[str] = []
    bib_unused_in_table: list[str] = []
    if bib_data is not None:
        cited_missing_in_bib = [k for k in cited_order if k not in bib_set]
        if table_data is not None and table_data["tables_found"] > 0:
            table_missing_in_bib = [k for k in table_keys if k not in bib_set]
            bib_unused_in_table = [k for k in bib_keys if k not in table_set]
        bib_unused_in_text = [k for k in bib_keys if k not in cited_set]

        if bib_data["duplicate_keys"]:
            errors.append(
                {
                    "code": "duplicate_bib_keys",
                    "count": len(bib_data["duplicate_keys"]),
                    "items": bib_data["duplicate_keys"],
                }
            )
        if bib_data["case_conflicts"]:
            errors.append(
                {
                    "code": "case_conflict_bib_keys",
                    "count": len(bib_data["case_conflicts"]),
                    "items": bib_data["case_conflicts"],
                }
            )
        if cited_missing_in_bib:
            errors.append(
                {
                    "code": "cited_missing_in_bib",
                    "count": len(cited_missing_in_bib),
                    "items": cited_missing_in_bib,
                }
            )
        if table_missing_in_bib:
            errors.append(
                {
                    "code": "table_missing_in_bib",
                    "count": len(table_missing_in_bib),
                    "items": table_missing_in_bib,
                }
            )
        if bib_unused_in_text:
            warnings.append(
                {
                    "code": "bib_unused_in_text",
                    "count": len(bib_unused_in_text),
                    "items": bib_unused_in_text,
                }
            )
        if bib_data["placeholder_fields"]:
            warnings.append(
                {
                    "code": "placeholder_bib_fields",
                    "count": len(bib_data["placeholder_fields"]),
                    "items": bib_data["placeholder_fields"],
                }
            )
    else:
        warnings.append(
            {
                "code": "no_bibtex_provided",
                "message": "No --bib file or embedded ```bibtex block found; BibTeX checks were skipped.",
            }
        )

    if not cited_order and not any(e["code"] == "missing_cited_section" for e in errors):
        warnings.append(
            {
                "code": "no_citekeys_in_text",
                "message": "No Pandoc [@citekey] citations were found in the scanned text.",
            }
        )

    status = "fail" if errors else ("warn" if warnings else "pass")

    return {
        "mode": mode,
        "status": status,
        "sources": {
            "report": str(resolved_report) if resolved_report else None,
            "texts": scanned_text_sources,
            "table": table_source,
            "bibtex": bib_data["sources"] if bib_data else [],
        },
        "summary": {
            "cited_unique": len(cited_order),
            "cited_total": sum(cited_counts.values()),
            "table_unique": len(table_keys) if table_data else None,
            "table_placeholders_skipped": table_data["skipped_placeholders"] if table_data else None,
            "bib_unique": len(bib_keys) if bib_data else None,
            "bib_entries": bib_data["total_entries"] if bib_data else None,
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
        "errors": errors,
        "warnings": warnings,
        "details": {
            "cited_keys": cited_order,
            "cited_locations": cited_files,
            "table_keys": table_keys if table_data else None,
            "bib_keys": bib_keys if bib_data else None,
            "cited_not_in_table": cited_not_in_table,
            "table_not_cited": table_not_cited,
            "cited_missing_in_bib": cited_missing_in_bib,
            "table_missing_in_bib": table_missing_in_bib,
            "bib_unused_in_text": bib_unused_in_text,
            "bib_unused_in_table": bib_unused_in_table,
        },
    }


def format_human_report(result: dict[str, Any]) -> str:
    """Render a compact, readable summary for terminal / agent inspection."""
    s = result["summary"]
    lines = [
        f"Citation bundle check: {result['status'].upper()} (mode={result['mode']})",
        (
            f"  Cited keys: {s['cited_unique']} unique ({s['cited_total']} occurrences)"
            + (f" | Table keys: {s['table_unique']}" if s["table_unique"] is not None else "")
            + (f" | BibTeX keys: {s['bib_unique']} ({s['bib_entries']} entries)" if s["bib_unique"] is not None else "")
        ),
    ]
    if result["errors"]:
        lines.append("Errors:")
        for err in result["errors"]:
            if "items" in err:
                lines.append(f"  - {err['code']} ({err['count']}): {err['items']}")
            else:
                lines.append(f"  - {err['code']}: {err['message']}")
    if result["warnings"]:
        lines.append("Warnings:")
        for warn in result["warnings"]:
            if "items" in warn:
                lines.append(f"  - {warn['code']} ({warn['count']}): {warn['items']}")
            else:
                lines.append(f"  - {warn['code']}: {warn['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_citation_bundle.py",
        description=(
            "Deterministically check consistency across Markdown [@citekey] text, "
            "Claim-Reference / literature planning tables, and BibTeX files."
        ),
    )
    parser.add_argument(
        "--report",
        type=Path,
        help="Path to reference-match-report.md (extracts Copy-Ready Cited Text, citekey table, and optional embedded ```bibtex block).",
    )
    parser.add_argument(
        "--text",
        action="append",
        type=Path,
        default=None,
        help="Markdown body/chapter file(s) containing [@citekey] citations (repeatable).",
    )
    parser.add_argument(
        "--matrix",
        type=Path,
        help="Standalone Claim-Reference or Butterpaper literature planning table Markdown file (e.g. 00-文献规划表.md).",
    )
    parser.add_argument(
        "--bib",
        action="append",
        type=Path,
        default=None,
        help="BibTeX file(s) to verify against (repeatable; optional if --report embeds a ```bibtex block).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero on warnings as well as errors (e.g., unused .bib entries or uncited table rows).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print structured JSON output.",
    )

    args = parser.parse_args(argv)
    try:
        result = check_bundle(
            report_path=args.report,
            text_paths=args.text,
            matrix_path=args.matrix,
            bib_paths=args.bib,
        )
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_human_report(result))

    if result["status"] == "fail":
        return 1
    if args.strict and result["status"] == "warn":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

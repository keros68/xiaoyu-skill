# Output Formats

Follow the user's requested style. If no style is requested, use author-year inline citations and a compact reference list.

## Copy-Ready File Bundle

When the runtime can write files, create file outputs for Standard, Deep, or Audit tasks if the user asks for copy/paste, export, a citation package, or explicit citation formats. Format mode converts supplied references only and does not add search results.

Default file:

- `reference-match-report.md`

Optional files when requested:

- `references-apa.md`
- `references-gbt7714.md`
- `references-vancouver.md`
- `references-ieee.md`
- `references.bib`
- `references.ris`
- `cited-text.md` and `literature-matrix.md` (when delivering split files for Pandoc / Obsidian / Butterpaper workflows)

Keep chat output short: list the created files, summarize the strongest matches, and mention unverified claims or access limits. Do not paste the whole report in chat when the file exists.

Use this `reference-match-report.md` order:

````markdown
# Reference Match Report

## Citation Style

Requested style: ...

## Copy-Ready Cited Text

...

## Claim-Reference Table

| Segment | Claim | Accepted reference | Evidence basis | Confidence | Notes |
|---|---|---|---|---|---|

## References

### APA

...

### GB/T 7714

...

### BibTeX

```bibtex
...
```

## Could Not Verify

...

## Search Audit

...
````

Omit unused style sections unless the user asked for multiple styles. Put BibTeX/RIS in separate files when there are more than 5 references or when the user asks for manager import.

## Multi-Claim Table

| Claim | Mode | Best reference | Support | Evidence basis | Confidence | Notes |
|---|---|---|---|---|---|---|
| Short claim text | Add/Verify/Replace | Author et al., year, title, DOI/URL | One-sentence support rationale | Discovery-only / Abstract-supported / Snippet-supported / Fulltext-supported / Bibliographic-only | High/Medium/Low | Access limits or caveats |

Use `Discovery-only` in the Evidence basis column when a paywalled paper looks relevant from title, keywords, or metadata but has not been verified through abstract, official snippet, full text, user PDF, or another adequate source; add the access limitation in the Notes column.

## Reference Fields

Capture these fields when available:

- Authors
- Year
- Title
- Venue
- DOI
- Stable URL
- PMID, arXiv ID, ISBN, standard number, or dataset accession when relevant

## Style Notes

- APA: author-year inline citations; reference list with DOI URL when available.
- GB/T 7714: numeric or author-year form based on user request; preserve Chinese punctuation if the surrounding text is Chinese.
- Vancouver: numbered citations in order of appearance.
- IEEE: bracketed numbered citations in order of appearance.
- BibTeX/RIS: output machine-readable entries only when requested, and avoid placeholder fields.

## Unverified Claims

Use this section when no reliable match is found:

```text
Could not verify:
- Claim: ...
  Checked: source and query summary
  Best candidates rejected: title/year/why rejected
  Reason: no direct scholarly support found / access unavailable / candidates only weakly related
  Next step: ask user for bibliography/PDF/corpus or revise the claim
```

## Verification Summary

For larger tasks, end with:

```text
Mode and depth: ...
Bounded scope: ...
Source status: see the compact table from `search-audit.md`
Query intent: ...
Accepted references: N
Weak or partial matches: N
Unverified claims: N
Access limits: ...
```

For Deep or Audit tasks, include segment IDs. The sole source for search-audit structure and statuses is `search-audit.md`:

| Segment | Claim | Query families | Accepted reference | Evidence basis | Confidence | Notes |
|---|---|---|---|---|---|---|

## Citekey Bundle (Markdown / Pandoc / Butterpaper)

Keep the default author-year behavior unless the user asks for `[@citekey]`, Pandoc/Obsidian Markdown, BibTeX-linked drafts, or downstream Word/Zotero handoff (such as Butterpaper).

### Rules

1. **Inline syntax**: use Pandoc citekeys in body text (`[@smith2024reproducible]`, `[@key1; @key2]`, or `[-@key]` when the author is named in prose).
2. **Deterministic citekey format**: prefer lowercase ASCII keys (`firstauthorYYYYkeyword`, e.g., `smith2024reproducible`; disambiguate collisions with `a`/`b` or a distinct keyword). Never mix case variants for the same key.
3. **One citekey per table row**: add a `citekey` column to the Claim-Reference Table (or standalone `literature-matrix.md` / `00-文献规划表.md`). If one segment cites multiple papers, write one row per paper reusing the same `Segment` ID. Use `-` in the `citekey` cell for unverified or placeholder rows; never pack `@key1; @key2` into one cell.
4. **BibTeX alignment**: emit every accepted key in `references.bib` (or an embedded ```` ```bibtex ```` block for small bundles) with no duplicate keys, no case conflicts, and no placeholder values (`TBD`, `TODO`, `???`).

```markdown
| Segment | Claim | citekey | Accepted reference | Evidence basis | Confidence | Notes |
|---|---|---|---|---|---|---|
| S001 | Deterministic pipelines reduce rework | `@smith2024reproducible` | Smith & Lee (2024), DOI: 10.1000/j.jor.2024.001 | Fulltext-supported | High | Direct support |
| S001 | Live fields aid revision | `@chen2025live` | Chen (2025), Proc. DocEng | Abstract-supported | Medium | Scope matches |
| S002 | Unverified claim | `-` | — | — | — | Listed in Could Not Verify |
```

### Deterministic Verification (`scripts/check_citation_bundle.py`)

When Python 3.9+ is available, run the bundled zero-dependency checker before delivering a citekey bundle:

```bash
# Single-report mode (reads ## Copy-Ready Cited Text, citekey table, and external or embedded BibTeX)
python scripts/check_citation_bundle.py --report reference-match-report.md --bib references.bib

# Split-file / Butterpaper mode (repeatable --text and --bib)
python scripts/check_citation_bundle.py --text 01-引言.md --matrix 00-文献规划表.md --bib references.bib --strict
```

Use `--json` for machine-readable output. Fix all hard errors (`cited_missing_in_bib`, `table_missing_in_bib`, `cited_not_in_table`, `duplicate_bib_keys`, `case_conflict_bib_keys`, `invalid_table_citekeys`) before returning the bundle.

### Optional Downstream Handoff (Butterpaper)

This skill does not bundle `pandoc`, Zotero Local API calls, or DOCX rendering. If the user wants a formatted Word document or live Zotero fields and has [Butterpaper](https://github.com/wst-ki/butterpaper) (`bp`) installed, the split-file bundle (`cited-text.md` / chapter `.md`, `literature-matrix.md` or `00-文献规划表.md`, and `references.bib`) can be handed off directly:

```bash
bp matrix check 00-总控.md --matrix literature-matrix.md --bib references.bib
bp build 00-总控.md --plain          # offline static DOCX
bp build 00-总控.md --zotero-live    # live Zotero fields (requires Zotero + Better BibTeX)
```

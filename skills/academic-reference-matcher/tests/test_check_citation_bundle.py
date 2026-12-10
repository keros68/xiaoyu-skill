#!/usr/bin/env python3
"""Unit tests for scripts/check_citation_bundle.py."""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "check_citation_bundle.py"
)
SPEC = importlib.util.spec_from_file_location("check_citation_bundle", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


SAMPLE_BIB = """@article{smith2024reproducible,
  author  = {Smith, Alice and Lee, Bob},
  title   = {Reproducible Academic Publishing Pipelines},
  journal = {Journal of Open Research},
  year    = {2024},
  doi     = {10.1000/j.jor.2024.001}
}

@inproceedings{chen2025live,
  author    = {Chen, Wei},
  title     = {Live Citation Field Preservation},
  booktitle = {Proceedings of DocEng},
  year      = {2025}
}
"""

SAMPLE_REPORT = """# Reference Match Report

## Citation Style

Requested style: Pandoc citekey + BibTeX (Butterpaper-compatible)

## Copy-Ready Cited Text

Reproducible pipelines reduce formatting rework [@smith2024reproducible; -@chen2025live, p. 12].
Inline code `[@notacite]` and math `$x[@mathkey]$` plus email [contact user@example.com] should be ignored.

```markdown
[@fenced_ignored]
```

## Claim-Reference Table

| Segment | Claim | citekey | Accepted reference | Evidence basis | Confidence | Notes |
|---|---|---|---|---|---|---|
| S001 | Reproducible pipelines reduce rework | `@smith2024reproducible` | Smith & Lee (2024), DOI: 10.1000/j.jor.2024.001 | Fulltext-supported | High | Direct support |
| S001 | Live fields aid multi-round revision | `@chen2025live` | Chen (2025), Proc. DocEng | Abstract-supported | Medium | Scope matches |
| S002 | Unverified secondary claim | `-` | — | — | — | Listed in Could Not Verify |

## References

### BibTeX

```bibtex
@article{smith2024reproducible,
  author  = {Smith, Alice and Lee, Bob},
  title   = {Reproducible Academic Publishing Pipelines},
  journal = {Journal of Open Research},
  year    = {2024}
}

@inproceedings{chen2025live,
  author    = {Chen, Wei},
  title     = {Live Citation Field Preservation},
  booktitle = {Proceedings of DocEng},
  year      = {2025}
}
```
"""


class TestCheckCitationBundle(unittest.TestCase):
    def test_single_report_mode_with_embedded_bibtex_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "reference-match-report.md"
            report.write_text(SAMPLE_REPORT, encoding="utf-8")

            res = MOD.check_bundle(report_path=report)
            self.assertEqual(res["status"], "pass")
            self.assertEqual(res["summary"]["cited_unique"], 2)
            self.assertEqual(res["summary"]["table_unique"], 2)
            self.assertEqual(res["summary"]["table_placeholders_skipped"], 1)
            self.assertEqual(res["summary"]["bib_unique"], 2)
            self.assertEqual(res["details"]["cited_keys"], ["smith2024reproducible", "chen2025live"])

    def test_split_butterpaper_mode_multi_chapters_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ch1 = root / "01-引言.md"
            ch2 = root / "02-方法.md"
            matrix = root / "00-文献规划表.md"
            bib = root / "references.bib"

            ch1.write_text(
                "---\ntitle: 引言\n---\n\n第一段引入确定性管线[@smith2024reproducible]。\n",
                encoding="utf-8",
            )
            ch2.write_text(
                "第二章对比活动域机制[见@chen2025live; @smith2024reproducible]。\n",
                encoding="utf-8",
            )
            matrix.write_text(
                "# 文献规划表\n\n"
                "| citekey | 题名与年份 | 核心证据 | 拟落位 |\n"
                "|---|---|---|---|\n"
                "| `@smith2024reproducible` | Smith (2024) | [全文] 管线结论 | 01-引言 |\n"
                "| `@chen2025live` | Chen (2025) | [摘要] 活动域结论 | 02-方法 |\n"
                "| `待填` | 示例行 | — | — |\n",
                encoding="utf-8",
            )
            bib.write_text(SAMPLE_BIB, encoding="utf-8")

            res = MOD.check_bundle(text_paths=[ch1, ch2], matrix_path=matrix, bib_paths=[bib])
            self.assertEqual(res["status"], "pass")
            self.assertEqual(res["summary"]["cited_unique"], 2)
            self.assertEqual(res["summary"]["cited_total"], 3)
            self.assertEqual(res["summary"]["table_placeholders_skipped"], 1)

    def test_detects_missing_in_bib_and_unlisted_table_citekey(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            draft = root / "draft.md"
            matrix = root / "matrix.md"
            bib = root / "references.bib"

            draft.write_text(
                "Body cites [@smith2024reproducible; @ghost2026].\n",
                encoding="utf-8",
            )
            matrix.write_text(
                "| citekey | Claim |\n|---|---|\n| `@smith2024reproducible` | OK |\n| `@missingbib2023` | Missing in bib |\n",
                encoding="utf-8",
            )
            bib.write_text(SAMPLE_BIB, encoding="utf-8")

            res = MOD.check_bundle(text_paths=[draft], matrix_path=matrix, bib_paths=[bib])
            self.assertEqual(res["status"], "fail")
            error_codes = {e["code"] for e in res["errors"]}
            self.assertIn("cited_not_in_table", error_codes)
            self.assertIn("cited_missing_in_bib", error_codes)
            self.assertIn("table_missing_in_bib", error_codes)
            self.assertEqual(res["details"]["cited_not_in_table"], ["ghost2026"])
            self.assertEqual(res["details"]["cited_missing_in_bib"], ["ghost2026"])
            self.assertEqual(res["details"]["table_missing_in_bib"], ["missingbib2023"])

            warn_codes = {w["code"] for w in res["warnings"]}
            self.assertIn("table_not_cited", warn_codes)
            self.assertIn("bib_unused_in_text", warn_codes)

    def test_detects_duplicate_and_case_conflict_bib_keys_and_placeholders(self) -> None:
        bad_bib = """@article{Smith2024,
  author = {Smith, A.},
  title  = {First},
  year   = {TBD}
}
@article{smith2024,
  author = {Smith, A.},
  title  = {Case conflict},
  year   = {2024}
}
@article{Smith2024,
  author = {Smith, A.},
  title  = {Exact duplicate},
  year   = {2024}
}
@string{jor = "Journal of Research"}
@comment{ignored comment @article{fake2020, title={No}}}
"""
        parsed = MOD.parse_bibtex_text(bad_bib)
        self.assertEqual(len(parsed["duplicate_keys"]), 1)
        self.assertEqual(parsed["duplicate_keys"][0]["citekey"], "Smith2024")
        self.assertEqual(len(parsed["case_conflicts"]), 1)
        self.assertEqual(parsed["case_conflicts"][0]["variants"], ["Smith2024", "smith2024"])
        self.assertEqual(len(parsed["placeholder_fields"]), 1)
        self.assertEqual(parsed["placeholder_fields"][0]["field"], "year")
        self.assertEqual(parsed["placeholder_fields"][0]["value"], "TBD")

    def test_rejects_multi_citekey_in_single_table_cell(self) -> None:
        md = (
            "| Segment | citekey | Reference |\n"
            "|---|---|---|\n"
            "| S001 | `@smith2024; @chen2025` | Two refs in one cell |\n"
        )
        parsed = MOD.parse_citekey_tables(md)
        self.assertEqual(len(parsed["invalid_rows"]), 1)
        self.assertIn("one row per citekey", parsed["invalid_rows"][0]["reason"])

    def test_protected_regions_are_ignored(self) -> None:
        md = (
            "Text with link [see @linkref](https://example.com) and image ![alt @imgref](a.png).\n"
            "Display math:\n$$\nA[@math1] = B[@math2]\n$$\n"
            "Inline code ``[@code1]`` and `[@code2]` and $x[@math3]$.\n"
            "Real citation: [@real2024].\n"
        )
        keys, counts = MOD.extract_markdown_citations(md)
        self.assertEqual(keys, ["real2024"])
        self.assertEqual(counts, {"real2024": 1})

    def test_cli_exit_codes_and_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            draft = root / "draft.md"
            bib = root / "references.bib"
            draft.write_text("Only cites [@smith2024reproducible].\n", encoding="utf-8")
            bib.write_text(SAMPLE_BIB, encoding="utf-8")

            # Warning (unused bib entry chen2025live): exit 0 normally, exit 1 with --strict
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_normal = MOD.main(["--text", str(draft), "--bib", str(bib), "--json"])
            self.assertEqual(rc_normal, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "warn")

            buf_strict = io.StringIO()
            with redirect_stdout(buf_strict):
                rc_strict = MOD.main(["--text", str(draft), "--bib", str(bib), "--strict"])
            self.assertEqual(rc_strict, 1)

            # Missing required input returns exit 2
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad = MOD.main(["--bib", str(bib)])
            self.assertEqual(rc_bad, 2)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Unit tests for Android Detection SDK size PR comment renderer."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from render_comment import (  # noqa: E402
    COMMENT_MARKER,
    build_combined_report,
    fmt_bytes,
    fmt_compact_bytes,
    fmt_kib,
    fmt_kib_and_bytes,
    fmt_ratio,
    render_comment,
)


def sample_head(*, brotli_available: bool = True) -> dict:
    return {
        "mode": "direct-r8",
        "version": "0.1.0",
        "sha": "1da942b61ab732c4b093add2ecebb4b090044e22",
        "dependencies": {
            "okhttp": "3.12.13",
            "okio": "1.15.0",
        },
        "invariants": {
            "native_so_bytes": 0,
            "assets_bytes": 0,
        },
        "timing_ms": {
            "r8_b0_ms": 620,
            "r8_with_okhttp_ms": 1240,
            "r8_without_okhttp_ms": 2310,
            "total_ms": 4520,
        },
        "with_okhttp": {
            "install_bytes": 8412,
            "dex_raw_bytes": 8412,
            "gzip_bytes": 4210,
            "brotli_bytes": 3510 if brotli_available else None,
            "publicsuffixes_raw_bytes": 0,
            "publicsuffixes_gzip_bytes": 0,
            "publicsuffixes_brotli_bytes": 0,
            "dex_counts": {"classes": 12, "methods": 85, "fields": 34, "strings": 148},
            "breakdown": {
                "io_adshield_android_code_bytes": 4620,
                "okhttp3_code_bytes": 0,
                "okio_code_bytes": 0,
                "publicsuffixes_bytes": 0,
                "stub_overhead_bytes": 112,
                "other_classes_code_bytes": 0,
                "dex_pools_and_headers_bytes": 3680,
            },
        },
        "without_okhttp": {
            "install_bytes": 191240,
            "dex_raw_bytes": 157240,
            "gzip_bytes": 108410,
            "brotli_bytes": 96210 if brotli_available else None,
            "publicsuffixes_raw_bytes": 34000,
            "publicsuffixes_gzip_bytes": 34020,
            "publicsuffixes_brotli_bytes": 34005 if brotli_available else None,
            "dex_counts": {"classes": 132, "methods": 940, "fields": 580, "strings": 1190},
            "breakdown": {
                "io_adshield_android_code_bytes": 4710,
                "okhttp3_code_bytes": 78200,
                "okio_code_bytes": 18400,
                "publicsuffixes_bytes": 34000,
                "stub_overhead_bytes": 112,
                "other_classes_code_bytes": 0,
                "dex_pools_and_headers_bytes": 55818,
            },
        },
    }


def sample_report(
    *,
    base_gzip_with: int | None = 4210,
    base_gzip_without: int | None = 108410,
    base_brotli_with: int | None = 3510,
    base_brotli_without: int | None = 96210,
    base_install_with: int | None = 8412,
    base_install_without: int | None = 191240,
) -> dict:
    head = sample_head()
    base = None
    if base_gzip_with is not None and base_gzip_without is not None:
        base = {
            "mode": "direct-r8",
            "version": "0.1.0",
            "sha": "b3069cec643511c3b07769bb1e3c60597e739bf8",
            "with_okhttp": {
                "gzip_bytes": base_gzip_with,
                "brotli_bytes": base_brotli_with,
                "install_bytes": base_install_with if base_install_with is not None else 8412,
            },
            "without_okhttp": {
                "gzip_bytes": base_gzip_without,
                "brotli_bytes": base_brotli_without,
                "install_bytes": base_install_without if base_install_without is not None else 191240,
            },
        }
    return build_combined_report(head=head, base=base)


class RenderCommentTests(unittest.TestCase):
    def test_formatters(self) -> None:
        self.assertEqual(fmt_kib(0), "0 B")
        self.assertEqual(fmt_kib(1024), "+1.00 KiB")
        self.assertEqual(fmt_kib(-2048), "-2.00 KiB")
        self.assertEqual(fmt_bytes(0), "0 B")
        self.assertEqual(fmt_bytes(1234), "+1,234 B")
        self.assertEqual(fmt_kib_and_bytes(None), "N/A")
        self.assertEqual(fmt_kib_and_bytes(0), "0 B")
        self.assertEqual(fmt_compact_bytes(512), "+512 B")
        self.assertEqual(fmt_compact_bytes(2048), "+2.00 KiB (+2,048 B)")
        self.assertEqual(fmt_ratio(500, 1000), "0.500 (50.0%)")
        self.assertEqual(fmt_ratio(None, 1000), "N/A")

    def test_top_table_is_compact_5_columns_and_valid_gfm(self) -> None:
        md = render_comment(sample_report())
        lines = md.splitlines()
        self.assertEqual(lines[0], COMMENT_MARKER)
        self.assertEqual(lines[1], "### Android Detection SDK Size Report (`0.1.0` @ `1da942b`)")

        top_section = md.split("<details>", 1)[0]
        self.assertIn("Fast Direct-R8 (`isMinifyEnabled=true`, `minSdk 21`, `4.5s`)", top_section)
        self.assertIn("**0 B** native `.so` libs or assets", top_section)
        self.assertIn("~1–5% `gzip` download, ~5–10% install", top_section)
        self.assertIn(
            "| Host Profile | Download (`gzip -9`) | Download (`brotli -q 11`) | Install (uncomp.) | `PR Δ (gzip)` |",
            top_section,
        )
        self.assertIn("| `With OkHttp` |", top_section)
        self.assertIn("| `Without OkHttp` |", top_section)
        self.assertEqual(top_section.count("| 0 B |"), 2)
        self.assertNotIn("⚠️", top_section)
        self.assertNotIn("PR Δ (brotli / install)", top_section)

        # Verify every GFM table row has matching pipe count inside top section
        table_lines = [line for line in top_section.splitlines() if line.startswith("|")]
        self.assertEqual(len(table_lines), 4)
        for row in table_lines:
            self.assertEqual(row.count("|"), 6)

        self.assertIn("Install Breakdown — Detection SDK (with &amp; without OkHttp)", md)
        self.assertIn("Definitions &amp; Methodology", md)
        self.assertIn("`12` classes · `85` methods · `34` fields · `148` strings", md)

    def test_nonzero_pr_deltas_appear_in_detail_line(self) -> None:
        md = render_comment(
            sample_report(
                base_gzip_with=4210 - 1024,
                base_brotli_with=3510 - 768,
                base_install_with=8412 - 2048,
            )
        )
        top_section = md.split("<details>", 1)[0]
        self.assertIn("+1.00 KiB (+1,024 B)", top_section)
        self.assertIn(
            "PR Δ (brotli / install) — `With OkHttp`: `brotli` +768 B, install +2.00 KiB (+2,048 B).",
            top_section,
        )

    def test_warn_threshold_triggers_above_10kib(self) -> None:
        at_limit = sample_report(base_gzip_with=4210 - 10240, base_gzip_without=108410)
        at_limit_top = render_comment(at_limit).split("<details>", 1)[0]
        self.assertNotIn("⚠️", at_limit_top)

        over_limit = sample_report(base_gzip_with=4210 - 10241, base_gzip_without=108410)
        md_over = render_comment(over_limit)
        self.assertIn("⚠️ +10.00 KiB (+10,241 B)", md_over.split("<details>", 1)[0])
        self.assertIn("exceeds +10 KiB", md_over)

    def test_same_sdk_tree_short_circuit_shows_zero_and_note(self) -> None:
        rep = build_combined_report(
            head=sample_head(),
            base=None,
            same_sdk_tree=True,
            base_sha="b3069cec643511c3b07769bb1e3c60597e739bf8",
        )
        md = render_comment(rep)
        top_section = md.split("<details>", 1)[0]
        self.assertIn("(identical `adshield` tree)", top_section)
        self.assertEqual(top_section.count("| 0 B |"), 2)

    def test_base_cache_miss_and_no_brotli(self) -> None:
        rep = build_combined_report(
            head=sample_head(brotli_available=False),
            base=None,
            base_cache_miss=True,
            head_sha="abcdef1234567890",
        )
        md = render_comment(rep)
        top_section = md.split("<details>", 1)[0]
        self.assertIn("Base cache populates on `main`", top_section)
        self.assertEqual(top_section.count("| N/A |"), 4)  # 2 brotli + 2 PR Δ
        self.assertNotIn("⚠️", top_section)

    def test_base_failed_renders_na_with_note(self) -> None:
        rep = build_combined_report(head=sample_head(), base=None, base_failed=True)
        md = render_comment(rep)
        top_section = md.split("<details>", 1)[0]
        self.assertIn("Base measurement failed (`PR Δ` unavailable)", top_section)
        self.assertEqual(top_section.count("| N/A |"), 2)

    def test_missing_breakdown_renders_safely(self) -> None:
        head = sample_head()
        del head["with_okhttp"]["breakdown"]
        del head["without_okhttp"]["breakdown"]
        md = render_comment(build_combined_report(head=head, base=None))
        self.assertIn("`With OkHttp`", md)
        self.assertNotIn("Install Breakdown — Detection SDK", md)
        self.assertIn("Definitions &amp; Methodology", md)

    def test_nonzero_invariant_flags_warning(self) -> None:
        rep = copy.deepcopy(sample_report())
        rep["head"]["invariants"]["native_so_bytes"] = 4096
        md = render_comment(rep)
        self.assertIn("⚠️ Non-zero unexpected AAR payload: native `.so` (+4,096 B)", md)


if __name__ == "__main__":
    unittest.main()

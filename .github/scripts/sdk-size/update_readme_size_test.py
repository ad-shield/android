#!/usr/bin/env python3
"""Unit tests for README.md SDK Size auto-updater."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from update_readme_size import (  # noqa: E402
    END_MARKER,
    START_MARKER,
    format_kb,
    format_version_tag,
    main,
    render_sdk_size_block,
    replace_marker_block,
    update_readme_file,
)


def sample_metrics_0_1_0(*, version: str = "0.1.0") -> dict:
    return {
        "mode": "direct-r8",
        "version": version,
        "with_okhttp": {
            "gzip_bytes": 7818,
            "install_bytes": 15004,
        },
        "without_okhttp": {
            "gzip_bytes": 122502,
            "install_bytes": 210624,
        },
    }


EXPECTED_0_1_0_BLOCK = "\n".join(
    [
        "| Host App Profile | Download Size | Install Size |",
        "| --- | ---: | ---: |",
        "| With OkHttp (typical Android app) | ~8 KB | ~15 KB |",
        "| Without OkHttp | ~120 KB | ~206 KB |",
        "",
        (
            "- Measured for `v0.1.0` (`isMinifyEnabled = true`, release build). "
            "Pure bytecode: **0 KB** native `.so` libraries or assets."
        ),
        (
            "- **Download size** is the conservative `gzip` Google Play transfer estimate "
            "(modern Play Store Brotli delivery is typically smaller); "
            "**install size** is the uncompressed DEX footprint."
        ),
        (
            "- Measured via automated release R8 sizing; actual `.aab` delta in a full "
            "publisher app is typically slightly smaller due to shared DEX pools and host "
            "R8 optimization. If the host app does not already include OkHttp, this SDK "
            "adds `okhttp` and `okio` at runtime."
        ),
    ]
)


def sample_readme(inner: str = "old content") -> str:
    return (
        "# AdShield Android SDK\n\n"
        "## SDK Size\n\n"
        f"{START_MARKER}\n"
        f"{inner}\n"
        f"{END_MARKER}\n\n"
        "## License\n\n"
        "Copyright (c) 2026-present Ad-Shield Inc.\n"
    )


class UpdateReadmeSizeTests(unittest.TestCase):
    def test_format_kb_exact_0_1_0_values(self) -> None:
        self.assertEqual(format_kb(7818), "~8 KB")
        self.assertEqual(format_kb(15004), "~15 KB")
        self.assertEqual(format_kb(122502), "~120 KB")
        self.assertEqual(format_kb(210624), "~206 KB")

    def test_render_block_exact_0_1_0_output(self) -> None:
        rendered = render_sdk_size_block(sample_metrics_0_1_0(), version="0.1.0")
        self.assertEqual(rendered, EXPECTED_0_1_0_BLOCK)

    def test_idempotency_running_twice_produces_identical_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            metrics_path = tmp_path / "detection-sdk-size.json"
            readme_path = tmp_path / "README.md"

            metrics_path.write_text(json.dumps(sample_metrics_0_1_0()), encoding="utf-8")
            readme_path.write_text(sample_readme(), encoding="utf-8")

            first = update_readme_file(
                metrics_path=metrics_path,
                readme_path=readme_path,
                version="0.1.0",
            )
            second = update_readme_file(
                metrics_path=metrics_path,
                readme_path=readme_path,
                version="0.1.0",
            )

            self.assertEqual(first, second)
            self.assertEqual(readme_path.read_text(encoding="utf-8"), first)
            self.assertIn(EXPECTED_0_1_0_BLOCK, first)
            self.assertTrue(first.startswith("# AdShield Android SDK\n\n## SDK Size\n\n"))
            self.assertTrue(first.endswith("\n\n## License\n\nCopyright (c) 2026-present Ad-Shield Inc.\n"))

    def test_missing_or_duplicate_markers_fail(self) -> None:
        cases = [
            ("missing_both", "# README\n\nNo markers here.\n"),
            ("missing_start", f"# README\n{END_MARKER}\n"),
            ("missing_end", f"# README\n{START_MARKER}\n"),
            (
                "duplicate_start",
                f"{START_MARKER}\n{START_MARKER}\nbody\n{END_MARKER}\n",
            ),
            (
                "duplicate_end",
                f"{START_MARKER}\nbody\n{END_MARKER}\n{END_MARKER}\n",
            ),
            (
                "reversed_markers",
                f"{END_MARKER}\nbody\n{START_MARKER}\n",
            ),
        ]
        for name, content in cases:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    replace_marker_block(content, EXPECTED_0_1_0_BLOCK)

    def test_cli_returns_nonzero_on_missing_or_duplicate_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            metrics_path = tmp_path / "detection-sdk-size.json"
            metrics_path.write_text(json.dumps(sample_metrics_0_1_0()), encoding="utf-8")

            missing_readme = tmp_path / "README-missing.md"
            missing_readme.write_text("# README without markers\n", encoding="utf-8")
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main(
                    [
                        "--metrics",
                        str(metrics_path),
                        "--readme",
                        str(missing_readme),
                        "--version",
                        "0.1.0",
                    ]
                )
            self.assertNotEqual(code, 0)
            self.assertIn("Missing start marker", stderr.getvalue())

            dup_readme = tmp_path / "README-dup.md"
            dup_readme.write_text(
                f"{START_MARKER}\n{START_MARKER}\nbody\n{END_MARKER}\n",
                encoding="utf-8",
            )
            stderr_dup = io.StringIO()
            with redirect_stderr(stderr_dup):
                code_dup = main(
                    [
                        "--metrics",
                        str(metrics_path),
                        "--readme",
                        str(dup_readme),
                        "--version",
                        "0.1.0",
                    ]
                )
            self.assertNotEqual(code_dup, 0)
            self.assertIn("Duplicate start marker", stderr_dup.getvalue())

    def test_version_override(self) -> None:
        metrics = sample_metrics_0_1_0(version="0.0.0-dev")

        # CLI --version overrides metrics JSON version (without 'v' prefix)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            metrics_path = tmp_path / "detection-sdk-size.json"
            readme_path = tmp_path / "README.md"
            metrics_path.write_text(json.dumps(metrics), encoding="utf-8")
            readme_path.write_text(sample_readme(), encoding="utf-8")

            exit_code = main(
                [
                    "--metrics",
                    str(metrics_path),
                    "--readme",
                    str(readme_path),
                    "--version",
                    "0.2.0",
                ]
            )
            self.assertEqual(exit_code, 0)
            updated = readme_path.read_text(encoding="utf-8")
            self.assertIn("- Measured for `v0.2.0` (`isMinifyEnabled = true`, release build).", updated)
            self.assertNotIn("0.0.0-dev", updated)

            # With leading 'v' prefix does not double-prefix
            exit_code_v = main(
                [
                    "--metrics",
                    str(metrics_path),
                    "--readme",
                    str(readme_path),
                    "--version",
                    "v0.3.1",
                ]
            )
            self.assertEqual(exit_code_v, 0)
            updated_v = readme_path.read_text(encoding="utf-8")
            self.assertIn("- Measured for `v0.3.1` (`isMinifyEnabled = true`, release build).", updated_v)
            self.assertNotIn("vv0.3.1", updated_v)

        # Fallback to metrics JSON version when --version is omitted
        fallback_rendered = render_sdk_size_block(sample_metrics_0_1_0(version="1.2.3"))
        self.assertIn("- Measured for `v1.2.3`", fallback_rendered)

        self.assertEqual(format_version_tag("0.1.0"), "v0.1.0")
        self.assertEqual(format_version_tag("v0.1.0"), "v0.1.0")
        with self.assertRaises(ValueError):
            format_version_tag("  ")
        with self.assertRaises(ValueError):
            format_version_tag("v")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Render the sticky GitHub PR comment for Android Detection SDK Size.

Consumes the JSON output produced by `:adshield:measureDetectionSdkSize`
(fast in-process Direct-R8 measurement for `With OkHttp` and `Without OkHttp`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

COMMENT_MARKER = "<!-- adshield-detection-sdk-size-report -->"
WARN_THRESHOLD_BYTES = 10 * 1024  # +10 KiB gzip download increase


def fmt_kib(num_bytes: int, signed: bool = True) -> str:
    kib = num_bytes / 1024.0
    if signed:
        if num_bytes == 0:
            return "0 B"
        sign = "+" if num_bytes > 0 else "-"
        return f"{sign}{abs(kib):.2f} KiB"
    return f"{kib:.2f} KiB"


def fmt_bytes(num_bytes: int, signed: bool = True) -> str:
    if signed:
        if num_bytes == 0:
            return "0 B"
        sign = "+" if num_bytes > 0 else "-"
        return f"{sign}{abs(num_bytes):,} B"
    return f"{num_bytes:,} B"


def fmt_kib_and_bytes(num_bytes: int | None, signed: bool = True) -> str:
    if num_bytes is None:
        return "N/A"
    if num_bytes == 0:
        return "0 B"
    return f"{fmt_kib(num_bytes, signed=signed)} ({fmt_bytes(num_bytes, signed=signed)})"


def fmt_compact_bytes(num_bytes: int | None) -> str:
    """Compact cell format for breakdown tables and secondary delta lines."""
    if num_bytes is None:
        return "N/A"
    if num_bytes == 0:
        return "0 B"
    if abs(num_bytes) >= 1024:
        return f"{fmt_kib(num_bytes)} ({fmt_bytes(num_bytes)})"
    return fmt_bytes(num_bytes)


def fmt_ratio(download_bytes: int | None, install_bytes: int) -> str:
    if download_bytes is None or install_bytes <= 0:
        return "N/A"
    ratio = download_bytes / install_bytes
    return f"{ratio:.3f} ({ratio * 100:.1f}%)"


def _profile_metrics(profile: dict[str, Any]) -> tuple[int, int | None, int]:
    """Return (gzip_bytes, brotli_bytes_or_none, install_bytes)."""
    return (
        int(profile["gzip_bytes"]),
        int(profile["brotli_bytes"]) if profile.get("brotli_bytes") is not None else None,
        int(profile["install_bytes"]),
    )


def compute_pr_delta(
    head_profile: dict[str, Any],
    base_profile: dict[str, Any] | None,
) -> tuple[str, bool, int | None, int]:
    """Return (cell_text, exceeds_warn, brotli_diff_or_none, install_diff)."""
    if base_profile is None:
        return "N/A", False, None, 0
    h_gz, h_br, h_inst = _profile_metrics(head_profile)
    b_gz, b_br, b_inst = _profile_metrics(base_profile)
    gzip_diff = h_gz - b_gz
    brotli_diff = (h_br - b_br) if (h_br is not None and b_br is not None) else None
    install_diff = h_inst - b_inst
    exceeds = gzip_diff > WARN_THRESHOLD_BYTES
    if gzip_diff == 0:
        return "0 B", False, brotli_diff, install_diff
    label = fmt_kib_and_bytes(gzip_diff)
    if exceeds:
        return f"⚠️ {label}", True, brotli_diff, install_diff
    return label, False, brotli_diff, install_diff


def _zero_artifact_summary(invariants: dict[str, int]) -> str:
    non_zero: list[str] = []
    checks = [
        ("native_so_bytes", "native `.so`"),
        ("assets_bytes", "`assets/`"),
    ]
    for key, label in checks:
        val = int(invariants.get(key, 0))
        if val != 0:
            non_zero.append(f"{label} ({fmt_bytes(val)})")
    if not non_zero:
        return "**0 B** native `.so` libs or assets"
    return "⚠️ Non-zero unexpected AAR payload: " + ", ".join(non_zero)


def _render_breakdown(
    with_okhttp: dict[str, Any],
    without_okhttp: dict[str, Any],
    *,
    okhttp_version: str,
    okio_version: str,
) -> list[str]:
    b1 = with_okhttp.get("breakdown")
    b2 = without_okhttp.get("breakdown")
    if not isinstance(b1, dict) and not isinstance(b2, dict):
        return []

    lines: list[str] = [
        "",
        "<details>",
        "<summary>Install Breakdown — Detection SDK (with &amp; without OkHttp)</summary>",
    ]

    if isinstance(b1, dict):
        c1 = with_okhttp.get("dex_counts") or {}
        c_gz = fmt_ratio(with_okhttp.get("gzip_bytes"), int(with_okhttp["install_bytes"]))
        c_br = fmt_ratio(with_okhttp.get("brotli_bytes"), int(with_okhttp["install_bytes"]))
        other1 = int(b1.get("other_classes_code_bytes", 0))
        lines.extend(
            [
                "",
                "#### With OkHttp (`Direct-R8` DEX breakdown)",
                "",
                "| Component | Uncompressed Bytes |",
                "| --- | ---: |",
                (
                    f"| `io.ad-shield:adshield-android` (code + `class_data`) | "
                    f"{fmt_compact_bytes(int(b1.get('io_adshield_android_code_bytes', 0)))} |"
                ),
                (
                    f"| Synthetic host stub overhead (`DetectionSizeHostStub`) | "
                    f"{fmt_compact_bytes(int(b1.get('stub_overhead_bytes', 0)))} |"
                ),
            ]
        )
        if other1 != 0:
            lines.append(f"| Other classes (code + `class_data`) | {fmt_compact_bytes(other1)} |")
        lines.extend(
            [
                (
                    f"| DEX shared pools & headers (`string`/`type`/`method`/`field`/`proto` tables) | "
                    f"{fmt_compact_bytes(int(b1.get('dex_pools_and_headers_bytes', 0)))} |"
                ),
                f"| **Total (`Direct-R8` vs `B0` stub)** | **{fmt_compact_bytes(int(with_okhttp['install_bytes']))}** |",
                "",
                (
                    f"- DEX counts: `{c1.get('classes', 0):,}` classes · "
                    f"`{c1.get('methods', 0):,}` methods · "
                    f"`{c1.get('fields', 0):,}` fields · "
                    f"`{c1.get('strings', 0):,}` strings."
                ),
                f"- Compression ratio `c = ΔDownload / ΔInstall`: `gzip -9` = `{c_gz}` · `brotli -q 11` = `{c_br}`.",
            ]
        )

    if isinstance(b2, dict):
        c2 = without_okhttp.get("dex_counts") or {}
        c_gz = fmt_ratio(without_okhttp.get("gzip_bytes"), int(without_okhttp["install_bytes"]))
        c_br = fmt_ratio(without_okhttp.get("brotli_bytes"), int(without_okhttp["install_bytes"]))
        other2 = int(b2.get("other_classes_code_bytes", 0))
        lines.extend(
            [
                "",
                "#### Without OkHttp (`Direct-R8` DEX + `publicsuffixes.gz`)",
                "",
                "| Component | Uncompressed Bytes |",
                "| --- | ---: |",
                (
                    f"| `io.ad-shield:adshield-android` (code + `class_data`) | "
                    f"{fmt_compact_bytes(int(b2.get('io_adshield_android_code_bytes', 0)))} |"
                ),
                (
                    f"| `okhttp:{okhttp_version}` (transitive dependency) | "
                    f"{fmt_compact_bytes(int(b2.get('okhttp3_code_bytes', 0)))} |"
                ),
                (
                    f"| `okio:{okio_version}` (transitive via OkHttp) | "
                    f"{fmt_compact_bytes(int(b2.get('okio_code_bytes', 0)))} |"
                ),
                (
                    f"| `publicsuffixes.gz` (bundled via OkHttp) | "
                    f"{fmt_compact_bytes(int(b2.get('publicsuffixes_bytes', 0)))} |"
                ),
                (
                    f"| Synthetic host stub overhead (`DetectionSizeHostStub`) | "
                    f"{fmt_compact_bytes(int(b2.get('stub_overhead_bytes', 0)))} |"
                ),
            ]
        )
        if other2 != 0:
            lines.append(f"| Other classes (code + `class_data`) | {fmt_compact_bytes(other2)} |")
        lines.extend(
            [
                (
                    f"| DEX shared pools & headers | "
                    f"{fmt_compact_bytes(int(b2.get('dex_pools_and_headers_bytes', 0)))} |"
                ),
                f"| **Total (`Direct-R8` vs `B0` stub)** | **{fmt_compact_bytes(int(without_okhttp['install_bytes']))}** |",
                "",
                (
                    f"- DEX counts: `{c2.get('classes', 0):,}` classes · "
                    f"`{c2.get('methods', 0):,}` methods · "
                    f"`{c2.get('fields', 0):,}` fields · "
                    f"`{c2.get('strings', 0):,}` strings."
                ),
                f"- Compression ratio `c = ΔDownload / ΔInstall`: `gzip -9` = `{c_gz}` · `brotli -q 11` = `{c_br}`.",
            ]
        )

    lines.extend(["", "</details>"])
    return lines


def render_comment(report: dict[str, Any]) -> str:
    head = report["head"]
    base = report.get("base")
    same_sdk_tree = bool(report.get("same_sdk_tree", False))
    base_failed = bool(report.get("base_failed", False))
    base_cache_miss = bool(report.get("base_cache_miss", False))

    version = head["version"]
    short_sha = head["sha"][:7] if head.get("sha") else "local"
    deps = head.get("dependencies") or {}
    okhttp_version = str(deps.get("okhttp", "3.12.13"))
    okio_version = str(deps.get("okio", "1.15.0"))

    with_okhttp = head["with_okhttp"]
    without_okhttp = head["without_okhttp"]
    base_with_okhttp = base["with_okhttp"] if isinstance(base, dict) else None
    base_without_okhttp = base["without_okhttp"] if isinstance(base, dict) else None

    h_with_gz, h_with_br, h_with_inst = _profile_metrics(with_okhttp)
    h_without_gz, h_without_br, h_without_inst = _profile_metrics(without_okhttp)

    delta_with, warn_with, br_diff_with, inst_diff_with = compute_pr_delta(
        with_okhttp, base_with_okhttp
    )
    delta_without, warn_without, br_diff_without, inst_diff_without = compute_pr_delta(
        without_okhttp, base_without_okhttp
    )
    any_warn = warn_with or warn_without

    invariants = head.get("invariants") or {}
    zero_summary = _zero_artifact_summary(invariants)

    base_note = ""
    if base:
        base_sha = base["sha"][:7] if base.get("sha") else "base"
        base_ver = base.get("version", "?")
        if same_sdk_tree:
            base_note = f" · Base: `{base_ver}` @ `{base_sha}` (identical `adshield` tree)"
        else:
            base_note = f" · Base: `{base_ver}` @ `{base_sha}`"
    elif base_failed:
        base_note = " · Base measurement failed (`PR Δ` unavailable)"
    elif base_cache_miss:
        base_note = " · Base cache populates on `main` (`PR Δ` pending)"

    total_ms = (head.get("timing_ms") or {}).get("total_ms")
    timing_str = f", `{total_ms / 1000.0:.1f}s`" if isinstance(total_ms, (int, float)) else ""

    ps_raw = int(without_okhttp.get("publicsuffixes_raw_bytes", 34000))

    lines: list[str] = [
        COMMENT_MARKER,
        f"### Android Detection SDK Size Report (`{version}` @ `{short_sha}`)",
        "",
        (
            f"> Fast Direct-R8 (`isMinifyEnabled=true`, `minSdk 21`{timing_str}), "
            f"{zero_summary}{base_note}."
        ),
        (
            "> Note: Fast Direct-R8 estimates may differ slightly from full `.aab` `bundletool` / Spotify Ruler "
            "profiling in a complete host app (~1–5% `gzip` download, ~5–10% install on larger payloads, plus a "
            "fixed standalone DEX pool floor on small `With OkHttp` builds); PR-to-PR deltas remain deterministic."
        ),
        "",
        "| Host Profile | Download (`gzip -9`) | Download (`brotli -q 11`) | Install (uncomp.) | `PR Δ (gzip)` |",
        "| --- | ---: | ---: | ---: | ---: |",
        (
            f"| `With OkHttp` | "
            f"{fmt_kib_and_bytes(h_with_gz)} | "
            f"{fmt_kib_and_bytes(h_with_br)} | "
            f"{fmt_kib_and_bytes(h_with_inst)} | "
            f"{delta_with} |"
        ),
        (
            f"| `Without OkHttp` | "
            f"{fmt_kib_and_bytes(h_without_gz)} | "
            f"{fmt_kib_and_bytes(h_without_br)} | "
            f"{fmt_kib_and_bytes(h_without_inst)} | "
            f"{delta_without} |"
        ),
    ]

    if base:
        pr_detail_parts: list[str] = []
        if (br_diff_with is not None and br_diff_with != 0) or inst_diff_with != 0:
            br_part = f"`brotli` {fmt_compact_bytes(br_diff_with)}, " if br_diff_with is not None else ""
            pr_detail_parts.append(
                f"`With OkHttp`: {br_part}install {fmt_compact_bytes(inst_diff_with)}"
            )
        if (br_diff_without is not None and br_diff_without != 0) or inst_diff_without != 0:
            br_part = f"`brotli` {fmt_compact_bytes(br_diff_without)}, " if br_diff_without is not None else ""
            pr_detail_parts.append(
                f"`Without OkHttp`: {br_part}install {fmt_compact_bytes(inst_diff_without)}"
            )
        if pr_detail_parts:
            lines.extend(["", f"> PR Δ (brotli / install) — {' · '.join(pr_detail_parts)}."])

    if any_warn and base:
        base_sha = base["sha"][:7] if base.get("sha") else "base"
        lines.extend(
            [
                "",
                (
                    f"> ⚠️ **Size increase exceeds +10 KiB (`gzip` download)** "
                    f"compared to base `{base_sha}`."
                ),
            ]
        )

    lines.extend(
        _render_breakdown(
            with_okhttp,
            without_okhttp,
            okhttp_version=okhttp_version,
            okio_version=okio_version,
        )
    )

    lines.extend(
        [
            "",
            "<details>",
            "<summary>Definitions &amp; Methodology</summary>",
            "",
            (
                "- **Direct-R8 fast measurement (`:adshield:measureDetectionSdkSize`):** "
                "Runs AGP R8 full-mode shrinking in-process (`minSdk 21`, release mode) against "
                "`adshield-release.aar!/classes.jar` using a synthetic host stub (`DetectionSizeHostStub`) "
                "that invokes all public `io.adshield.android.AdShield` entry points (`setEnabled`, `configure`, "
                "`measure`, `enabled`). Subtracted against a matching `B0` stub baseline."
            ),
            (
                f"- **Install delta (uncompressed):** Raw `classes.dex` byte delta (+ `{ps_raw:,} B` for "
                "`okhttp3/internal/publicsuffix/publicsuffixes.gz` in `Without OkHttp`). Because standalone DEX "
                "does not share common `java.*`/`android.*`/`kotlin.*`/`okhttp3.*` pools with a full host app, "
                "absolute numbers include an unshared DEX pool floor (most visible on small `With OkHttp` builds; "
                "~1–5% `gzip` / ~5–10% install on larger payloads) while PR-to-PR deltas remain deterministic."
            ),
            (
                "- **Download delta (`gzip -9` / `brotli -q 11`):** `gzip -9` (`Deflater.BEST_COMPRESSION`) and "
                "`brotli -q 11 -w 24` over `classes.dex` (+ `publicsuffixes.gz` for `Without OkHttp`)."
            ),
            (
                "- **`PR Δ (gzip)`:** Change vs cached `main` Direct-R8 baseline keyed by PR merge parent "
                "(`HEAD^1`) `adshield` git tree SHA (`⚠️` shown when increase exceeds `+10 KiB`; non-zero "
                "`brotli`/install PR deltas are listed directly below the table). Short-circuits to `0 B` when "
                "`adshield` tree is unchanged; shows `N/A` until `main` populates the cache."
            ),
            (
                "- **Why `Without OkHttp` is larger:** `io.ad-shield:adshield-android` declares "
                f"`com.squareup.okhttp3:okhttp:{okhttp_version}` as an `implementation` dependency. Host apps "
                "that already ship OkHttp (`With OkHttp`) only add Detection SDK bytecode (`okhttp` + `okio` on "
                "`--lib`), whereas host apps without OkHttp (`Without OkHttp`) also pull in minified `okhttp3`, "
                f"`okio:{okio_version}`, and OkHttp's bundled `publicsuffixes.gz`."
            ),
            "",
            "</details>",
            "",
        ]
    )

    return "\n".join(lines)


def build_combined_report(
    *,
    head: dict[str, Any],
    base: dict[str, Any] | None = None,
    same_sdk_tree: bool = False,
    base_failed: bool = False,
    base_cache_miss: bool = False,
    head_sha: str = "",
    base_sha: str = "",
) -> dict[str, Any]:
    head_copy = dict(head)
    if head_sha and not head_copy.get("sha"):
        head_copy["sha"] = head_sha

    if same_sdk_tree and base is None:
        base = {
            "mode": "direct-r8",
            "version": head_copy["version"],
            "sha": base_sha or head_copy.get("sha", ""),
            "with_okhttp": {
                "gzip_bytes": head_copy["with_okhttp"]["gzip_bytes"],
                "brotli_bytes": head_copy["with_okhttp"].get("brotli_bytes"),
                "install_bytes": head_copy["with_okhttp"]["install_bytes"],
            },
            "without_okhttp": {
                "gzip_bytes": head_copy["without_okhttp"]["gzip_bytes"],
                "brotli_bytes": head_copy["without_okhttp"].get("brotli_bytes"),
                "install_bytes": head_copy["without_okhttp"]["install_bytes"],
            },
        }
    elif isinstance(base, dict) and base_sha and not base.get("sha"):
        base = dict(base)
        base["sha"] = base_sha

    return {
        "head": head_copy,
        "base": base,
        "same_sdk_tree": same_sdk_tree,
        "base_failed": base_failed,
        "base_cache_miss": base_cache_miss,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Render Android Detection SDK size PR comment.")
    parser.add_argument("--input-json", default="", help="Path to combined measurement JSON")
    parser.add_argument("--head-json", default="", help="Path to head revision JSON")
    parser.add_argument("--base-json", default="", help="Optional path to base revision JSON")
    parser.add_argument(
        "--same-sdk-tree",
        action="store_true",
        help="Short-circuit base == head when adshield git tree SHA matches PR base",
    )
    parser.add_argument(
        "--base-failed",
        action="store_true",
        help="Indicate that base measurement failed (renders PR Δ as N/A with note)",
    )
    parser.add_argument(
        "--base-cache-miss",
        action="store_true",
        help="Indicate that cached main Direct-R8 baseline is not yet populated",
    )
    parser.add_argument("--head-sha", default="", help="PR head commit SHA for display")
    parser.add_argument("--base-sha", default="", help="PR base commit SHA for display")
    parser.add_argument("--output-json", default="", help="Optional path to write combined JSON")
    parser.add_argument("--output-md", required=True, help="Path to output Markdown file")
    args = parser.parse_args()

    if args.input_json:
        report = json.loads(Path(args.input_json).read_text(encoding="utf-8"))
    elif args.head_json:
        head = json.loads(Path(args.head_json).read_text(encoding="utf-8"))
        base = None
        if args.base_json and Path(args.base_json).is_file():
            base = json.loads(Path(args.base_json).read_text(encoding="utf-8"))
        report = build_combined_report(
            head=head,
            base=base,
            same_sdk_tree=args.same_sdk_tree,
            base_failed=args.base_failed and base is None,
            base_cache_miss=args.base_cache_miss and base is None,
            head_sha=args.head_sha,
            base_sha=args.base_sha,
        )
    else:
        raise ValueError("Provide either --input-json or --head-json")

    if args.output_json:
        out_json = Path(args.output_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    markdown = render_comment(report)
    out_md = Path(args.output_md)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Update the auto-generated SDK Size block in README.md.

Consumes the JSON output produced by `:adshield:measureDetectionSdkSize`
and replaces only the content between `<!-- sdk-size:start -->` and
`<!-- sdk-size:end -->`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

START_MARKER = "<!-- sdk-size:start -->"
END_MARKER = "<!-- sdk-size:end -->"


def _require_non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Expected non-negative integer for {field_name}, got {value!r}")
    return value


def format_kb(num_bytes: int) -> str:
    """Round byte count to nearest KiB and format as `~N KB`."""
    validated = _require_non_negative_int(num_bytes, "num_bytes")
    return f"~{round(validated / 1024)} KB"


def format_version_tag(version: str) -> str:
    """Normalize a version string to `vX.Y.Z` display form."""
    cleaned = version.strip()
    if not cleaned:
        raise ValueError("Version must be a non-empty string")
    if cleaned.startswith("v"):
        if len(cleaned) == 1:
            raise ValueError("Version must include a version number after 'v'")
        return cleaned
    return f"v{cleaned}"


def _extract_profile_bytes(metrics: dict[str, Any], profile_name: str) -> tuple[int, int]:
    profile = metrics.get(profile_name)
    if not isinstance(profile, dict):
        raise ValueError(f"Missing or invalid '{profile_name}' object in metrics JSON")
    gzip_bytes = _require_non_negative_int(
        profile.get("gzip_bytes"), f"{profile_name}.gzip_bytes"
    )
    install_bytes = _require_non_negative_int(
        profile.get("install_bytes"), f"{profile_name}.install_bytes"
    )
    return gzip_bytes, install_bytes


def render_sdk_size_block(metrics: dict[str, Any], version: str | None = None) -> str:
    """Render the Markdown body that goes between the SDK size markers."""
    if not isinstance(metrics, dict):
        raise ValueError("Metrics JSON root must be an object")

    raw_version = version if version is not None else metrics.get("version")
    if not isinstance(raw_version, str):
        raise ValueError("Version must be provided via --version or metrics JSON 'version'")
    version_tag = format_version_tag(raw_version)

    with_gzip, with_install = _extract_profile_bytes(metrics, "with_okhttp")
    without_gzip, without_install = _extract_profile_bytes(metrics, "without_okhttp")

    lines = [
        "| Host App Profile | Download Size | Install Size |",
        "| --- | ---: | ---: |",
        f"| With OkHttp (typical Android app) | {format_kb(with_gzip)} | {format_kb(with_install)} |",
        f"| Without OkHttp | {format_kb(without_gzip)} | {format_kb(without_install)} |",
        "",
        (
            f"- Measured for `{version_tag}` (`isMinifyEnabled = true`, release build). "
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
    return "\n".join(lines)


def replace_marker_block(readme_text: str, new_body: str) -> str:
    """Replace only the text between START_MARKER and END_MARKER."""
    start_count = readme_text.count(START_MARKER)
    end_count = readme_text.count(END_MARKER)

    if start_count == 0:
        raise ValueError(f"Missing start marker: {START_MARKER}")
    if start_count > 1:
        raise ValueError(f"Duplicate start marker ({start_count} occurrences): {START_MARKER}")
    if end_count == 0:
        raise ValueError(f"Missing end marker: {END_MARKER}")
    if end_count > 1:
        raise ValueError(f"Duplicate end marker ({end_count} occurrences): {END_MARKER}")

    start_idx = readme_text.index(START_MARKER)
    end_idx = readme_text.index(END_MARKER)
    if end_idx < start_idx:
        raise ValueError(f"End marker appears before start marker: {END_MARKER}")

    before = readme_text[: start_idx + len(START_MARKER)]
    after = readme_text[end_idx:]
    return f"{before}\n{new_body}\n{after}"


def update_readme_file(
    *,
    metrics_path: Path,
    readme_path: Path,
    version: str | None = None,
) -> str:
    """Read metrics JSON, update README.md in place, and return the updated content."""
    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    readme_text = readme_path.read_text(encoding="utf-8")
    body = render_sdk_size_block(metrics, version=version)
    updated = replace_marker_block(readme_text, body)
    readme_path.write_text(updated, encoding="utf-8")
    return updated


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update the <!-- sdk-size:start --> ... <!-- sdk-size:end --> block in README.md."
    )
    parser.add_argument(
        "--metrics",
        required=True,
        type=Path,
        help="Path to detection-sdk-size.json produced by :adshield:measureDetectionSdkSize.",
    )
    parser.add_argument(
        "--readme",
        required=True,
        type=Path,
        help="Path to README.md to update in place.",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="Release version override (e.g. 0.1.0 or v0.1.0). Defaults to metrics JSON 'version'.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        update_readme_file(
            metrics_path=args.metrics,
            readme_path=args.readme,
            version=args.version,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error updating README SDK size: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

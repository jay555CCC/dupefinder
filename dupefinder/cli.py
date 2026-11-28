"""Command line interface for dupefinder."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .core import (
    DeleteResult,
    ScanResult,
    delete_duplicates,
    find_duplicates,
    format_size,
    parse_size,
)

_KEEP_CHOICES = ("first", "oldest", "newest")


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser (exposed separately to make testing easy)."""
    parser = argparse.ArgumentParser(
        prog="dupefinder",
        description=(
            "Find duplicate files by content (SHA-256) and optionally delete "
            "the redundant copies."
        ),
        epilog='examples:\n'
        "  dupefinder ~/Pictures\n"
        "  dupefinder . --min-size 1M --exclude '*.tmp' --json\n"
        "  dupefinder D:/backup --delete --keep oldest\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("paths", nargs="+", metavar="PATH", help="files or directories to scan")
    parser.add_argument(
        "--min-size",
        default="1",
        metavar="SIZE",
        help="ignore files smaller than SIZE, e.g. 1K, 10M (default: 1 byte)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="skip files/directories matching GLOB; repeatable",
    )
    parser.add_argument(
        "--follow-symlinks",
        action="store_true",
        help="follow symbolic links while walking directories",
    )
    parser.add_argument(
        "--json", action="store_true", help="print machine-readable JSON instead of text"
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="delete redundant copies, keeping one file per group (asks for confirmation)",
    )
    parser.add_argument(
        "--keep",
        choices=_KEEP_CHOICES,
        default="first",
        help="which copy to keep when deleting (default: first)",
    )
    parser.add_argument(
        "--yes", action="store_true", help="do not ask for confirmation (only with --delete)"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _payload(result: ScanResult) -> dict[str, Any]:
    return {
        "groups": [
            {
                "sha256": group.digest,
                "size": group.size,
                "copies": group.count,
                "wasted_bytes": group.wasted_bytes,
                "files": [str(path) for path in group.paths],
            }
            for group in result.groups
        ],
        "summary": {
            "groups": len(result.groups),
            "duplicate_files": result.duplicate_files,
            "wasted_bytes": result.wasted_bytes,
            "files_scanned": result.files_scanned,
            "bytes_scanned": result.bytes_scanned,
        },
    }


def _print_report(result: ScanResult, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(_payload(result), ensure_ascii=False, indent=2))
        return

    print(f"Scanned {result.files_scanned} file(s), {format_size(result.bytes_scanned)}.")
    if not result.groups:
        print("No duplicate files found.")
        return

    print(
        f"Found {len(result.groups)} duplicate group(s): "
        f"{result.duplicate_files} redundant file(s), "
        f"{format_size(result.wasted_bytes)} reclaimable.\n"
    )
    for index, group in enumerate(result.groups, start=1):
        print(f"[{index}] {format_size(group.size)} x {group.count} copies  sha256:{group.digest[:12]}...")
        for path in group.paths:
            print(f"    {path}")
        print()


def _delete(args: argparse.Namespace, result: ScanResult, on_error: Any) -> int:
    if not result.groups:
        _print_report(result, as_json=args.json)
        return 0

    if not args.yes:
        if args.json or not sys.stdin.isatty():
            print(
                "error: refusing to delete without --yes when no interactive terminal is available",
                file=sys.stderr,
            )
            return 2
        prompt = (
            f"Delete {result.duplicate_files} file(s) and free "
            f"{format_size(result.wasted_bytes)}? [y/N] "
        )
        try:
            answer = input(prompt)
        except EOFError:
            print("\nAborted.", file=sys.stderr)
            return 130
        if answer.strip().lower() not in {"y", "yes"}:
            print("Aborted.")
            return 130

    deletion: DeleteResult = delete_duplicates(result.groups, keep=args.keep, on_error=on_error)

    if args.json:
        payload = _payload(result)
        payload["deleted"] = [str(path) for path in deletion.deleted]
        payload["freed_bytes"] = deletion.freed_bytes
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"Deleted {len(deletion.deleted)} file(s), "
            f"freed {format_size(deletion.freed_bytes)}."
        )
        if deletion.errors:
            print(f"{len(deletion.errors)} file(s) could not be deleted.", file=sys.stderr)

    return 1 if deletion.errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        min_size = parse_size(args.min_size)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    missing = [path for path in args.paths if not Path(path).exists()]
    if missing:
        for path in missing:
            print(f"error: no such file or directory: {path}", file=sys.stderr)
        return 2

    def on_error(path: Path, exc: OSError) -> None:
        print(f"warning: skipping {path}: {exc}", file=sys.stderr)

    try:
        result = find_duplicates(
            args.paths,
            min_size=min_size,
            exclude=args.exclude,
            follow_symlinks=args.follow_symlinks,
            on_error=on_error,
        )
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.delete:
        return _delete(args, result, on_error)

    _print_report(result, as_json=args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

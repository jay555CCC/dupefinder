"""End-to-end tests for the command line interface."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from dupefinder.cli import main


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.a = write(self.root / "a.txt", b"hello")
        self.b = write(self.root / "b.txt", b"hello")
        self.c = write(self.root / "c.txt", b"world")

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_text_report(self) -> None:
        code, out, err = self.run_cli([str(self.root)])

        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("Scanned 3 file(s)", out)
        self.assertIn("Found 1 duplicate group(s): 1 redundant file(s)", out)
        self.assertIn(str(self.a), out)
        self.assertIn(str(self.b), out)

    def test_json_report(self) -> None:
        code, out, _ = self.run_cli([str(self.root), "--json"])

        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["groups"], 1)
        self.assertEqual(payload["summary"]["duplicate_files"], 1)
        self.assertEqual(payload["summary"]["wasted_bytes"], 5)
        self.assertEqual(payload["groups"][0]["copies"], 2)
        self.assertEqual(payload["groups"][0]["files"], [str(self.a), str(self.b)])

    def test_plain_scan_does_not_delete(self) -> None:
        code, _, _ = self.run_cli([str(self.root)])
        self.assertEqual(code, 0)
        self.assertTrue(self.a.exists())
        self.assertTrue(self.b.exists())
        self.assertTrue(self.c.exists())

    def test_delete_with_yes(self) -> None:
        code, out, err = self.run_cli([str(self.root), "--delete", "--yes"])

        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("Deleted 1 file(s), freed 5 B.", out)
        self.assertTrue(self.a.exists())
        self.assertFalse(self.b.exists())

    def test_delete_without_terminal_requires_yes(self) -> None:
        with mock.patch.object(sys, "stdin") as stdin:
            stdin.isatty.return_value = False
            code, _, err = self.run_cli([str(self.root), "--delete"])

        self.assertEqual(code, 2)
        self.assertIn("refusing to delete without --yes", err)
        self.assertTrue(self.b.exists())

    def test_no_duplicates(self) -> None:
        code, out, _ = self.run_cli([str(self.c)])
        self.assertEqual(code, 0)
        self.assertIn("No duplicate files found.", out)

    def test_missing_path(self) -> None:
        code, _, err = self.run_cli([str(self.root / "nope")])
        self.assertEqual(code, 2)
        self.assertIn("no such file or directory", err)

    def test_invalid_min_size(self) -> None:
        code, _, err = self.run_cli([str(self.root), "--min-size", "huge"])
        self.assertEqual(code, 2)
        self.assertIn("invalid size", err)

    def test_exclude_option(self) -> None:
        code, out, _ = self.run_cli([str(self.root), "--exclude", "b.txt", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["groups"], 0)


if __name__ == "__main__":
    unittest.main()

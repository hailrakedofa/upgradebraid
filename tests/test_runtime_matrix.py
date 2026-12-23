"""Smoke the maintainer tool as a separate process, without nested test runs."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def call(*args):
    return subprocess.run([sys.executable, "-B", str(ROOT / "tools/verify_runtimes.py"), *args],
                          cwd=ROOT, capture_output=True, text=True, timeout=30)


class RuntimeMatrixTests(unittest.TestCase):
    def test_source_runs_both_examples_and_coalesces_duplicate_executable(self):
        p = call("--python", sys.executable, "--python", sys.executable)
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(len(d["runtimes"]), 1)
        self.assertEqual(d["runtimes"][0]["cli_runs"], 8)
        self.assertEqual(d["runtimes"][0]["requested_paths"], [sys.executable] * 2)
        self.assertTrue(d["normalized_reports_equal"])
        self.assertRegex(d["artifact"]["sha256"], "^[0-9a-f]{64}$")
        self.assertRegex(d["example_inputs_sha256"], "^[0-9a-f]{64}$")

    def test_duplicate_is_not_a_second_engine(self):
        p = call("--python", sys.executable, "--python", sys.executable, "--min-engines", "2")
        self.assertEqual(p.returncode, 1)
        self.assertIn("observed 1", p.stderr)

    def test_bogus_executable_and_invalid_preflight(self):
        for args, error in (
            (["--python", "not-an-absolute-exe"], "absolute executable"),
            (["--python", sys.executable, "--archive", str(ROOT / "LICENSE")], "local ZIP"),
            (["--python", sys.executable, "--min-engines", "0"], "must be positive"),
        ):
            with self.subTest(args=args):
                p = call(*args)
                self.assertEqual(p.returncode, 1)
                self.assertIn(error, p.stderr)

    def test_archive_executes_and_reports_exact_sha256(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "application.pyz"
            subprocess.run([sys.executable, "-B", str(ROOT / "tools/build_portable.py"),
                            "--output", str(archive)], check=True, capture_output=True, timeout=30)
            p = call("--python", sys.executable, "--archive", str(archive))
            self.assertEqual(p.returncode, 0, p.stderr)
            d = json.loads(p.stdout)
            self.assertEqual(d["artifact"]["mode"], "archive")
            self.assertEqual(d["artifact"]["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertEqual(d["runtimes"][0]["cli_runs"], 8)

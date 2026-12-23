"""Protocol bytes must not depend on a user's terminal or redirection encoding."""
from __future__ import annotations

import codecs
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree

from upgradebraid.cli import main

ROOT = Path(__file__).resolve().parents[1]
# utf-16 catches accidental text-wrapper transcoding, even for ASCII-only JSON.
CODECS = ("cp1252", "ascii", "utf-8", "utf-16")


class ProtocolEncodingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.project = self.work / "fixture"
        shutil.copytree(ROOT / "examples" / "listen-later", self.project)

    def environment(self, encoding):
        return {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONIOENCODING": encoding}

    def cli(self, encoding, variant, fmt, *args):
        # Do not use -I/-E: those would silently ignore the very codec under test.
        return subprocess.run(
            [sys.executable, "-B", "-m", "upgradebraid", "check",
             str(self.project / (variant + ".toml")), "--format", fmt, *args],
            env=self.environment(encoding), cwd=self.work, capture_output=True, timeout=20,
        )

    def test_unicode_junit_roundtrips_as_raw_bytes_and_preserves_verdict(self):
        for enc in CODECS:
            probe = subprocess.run(
                [sys.executable, "-B", "-c",
                 "import sys;sys.stdout.buffer.write(sys.stdout.encoding.encode('ascii'))"],
                env=self.environment(enc), cwd=self.work, capture_output=True, check=True, timeout=10)
            self.assertEqual(codecs.lookup(probe.stdout.decode("ascii")).name, codecs.lookup(enc).name)
        source = ROOT / "examples" / "listen-later"
        for title, fixture_name, contract_name in (
            ("Café & retours", "Été <matin>", "Repère"),
            ("Склад 東京", "Заказ №7", "Позиция"),
        ):
            for variant, code, failures in (("fixed", 0, "0"), ("broken", 1, "2")):
                text = (source / (variant + ".toml")).read_text(encoding="utf-8")
                text = text.replace('name = "Listen Later"', f'name = "{title}"')
                text = text.replace('name = "at-the-beginning"', f'name = "{fixture_name}"')
                text = text.replace('name = "resume-position"', f'name = "{contract_name}"')
                (self.project / (variant + ".toml")).write_text(text, encoding="utf-8")
                first = None
                for enc in CODECS:
                    with self.subTest(title=title, variant=variant, stdout_codec=enc):
                        p = self.cli(enc, variant, "junit")
                        self.assertEqual(p.returncode, code, (p.stdout, p.stderr))
                        self.assertEqual(p.stderr, b"")
                        self.assertTrue(p.stdout.startswith(b"<?xml"))
                        self.assertIn(b"encoding='utf-8'", p.stdout.splitlines()[0].lower())
                        p.stdout.decode("utf-8", errors="strict")
                        suite = ElementTree.fromstring(p.stdout)
                        self.assertEqual((suite.get("name"), suite.get("failures"), suite.get("errors")),
                                         (title, failures, "0"))
                        self.assertTrue(any(el.get("classname") == fixture_name and
                                            contract_name in el.get("name", "") for el in suite))
                        if first is not None:
                            self.assertEqual(p.stdout, first)
                        first = p.stdout

    def test_structured_configuration_error_keeps_unicode_and_exit_two(self):
        for enc in CODECS:
            with self.subTest(stdout_codec=enc):
                unknown = "Секция café"
                proc = self.cli(enc, "fixed", "junit", "--fixture", unknown)
                self.assertEqual((proc.returncode, proc.stderr), (2, b""))
                err = ElementTree.fromstring(proc.stdout).find("testcase/error")
                self.assertIsNotNone(err)
                self.assertIn(unknown, err.get("message", ""))
                raw = self.cli(enc, "fixed", "json", "--fixture", unknown)
                self.assertEqual((raw.returncode, raw.stderr), (2, b""))
                data = json.loads(raw.stdout.decode("utf-8", errors="strict"))
                self.assertEqual(data["kind"], "error")
                self.assertIn(unknown, data["message"])

    def test_stringio_embedding_remains_supported(self):
        target = io.StringIO()
        with redirect_stdout(target):
            code = main(["check", str(self.project / "fixed.toml"), "--format", "junit"])
        self.assertEqual(code, 0)
        self.assertEqual(ElementTree.fromstring(target.getvalue()).get("tests"), "9")


if __name__ == "__main__":
    unittest.main()

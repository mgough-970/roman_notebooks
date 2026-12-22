"""Regression tests for release_version_update.py."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from release_version_update import (  # noqa: E402
    TEMPLATE,
    plan_updates,
    update_citation,
    update_notebook,
    validate_calver,
    previous_commit,
)

CITATION = """cff-version: 1.2.0
title: Example
version: 2026.3.4 # Keep this comment
date-released: 2026-12-11
authors:
  - given-names: Example
    version: 1.2.3
"""


def notebook(display="RomanNexus-2026.3", name="romannexus-2026.3"):
    return {
        "cells": [
            {
                "cell_type": "markdown",
                "source": [
                    'Use "Roman Research Nexus {VERSION}".\n',
                    'Example: "Roman Research Nexus 2026.3".\n',
                    "**Updated On:** November 2026 <br>\n",
                    "Unrelated scientific text: μm.",
                ],
                "metadata": {},
            },
            {
                "cell_type": "code",
                "source": ["# Roman Research Nexus 2026.3"],
                "metadata": {},
                "execution_count": None,
                "outputs": [],
            },
        ],
        "metadata": {
            "kernelspec": {"display_name": display, "name": name, "language": "python"},
            "ci_publish_assets": ["figure.png"],
        },
        "nbformat": 4,
        "nbformat_minor": 4,
    }


def git(root, *args, env=None):
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True,
        capture_output=True, text=True, env=env,
    ).stdout


class MetadataTests(unittest.TestCase):
    def test_citation_preserves_other_fields_and_comments(self):
        updated = update_citation(CITATION, "2027.1.0", "2027-01-02")
        self.assertEqual(
            updated,
            CITATION.replace("2026.3.4", "2027.1.0").replace("2026-12-11", "2027-01-02"),
        )

    def test_citation_quoted_values_and_crlf(self):
        raw = CITATION.replace("version: 2026.3.4", 'version: "2026.3.4"')
        raw = raw.replace("\n", "\r\n")
        updated = update_citation(raw, "2026.3.5", "2026-12-22")
        self.assertIn('version: "2026.3.5" # Keep this comment\r\n', updated)
        self.assertEqual(updated.count("\r\n"), raw.count("\r\n"))

    def test_citation_missing_and_duplicate_keys_fail(self):
        for raw in (
            CITATION.replace("date-released: 2026-12-11\n", ""),
            CITATION + "version: 2026.3.5\n",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                update_citation(raw, "2026.3.5", "2026-12-22")

    def test_major_release_and_no_unrelated_json_changes(self):
        raw = json.dumps(notebook(), indent=2, ensure_ascii=True) + "\r\n"
        result = update_notebook(raw, "2027.1.0", "2026-12-18")
        expected = raw.replace("RomanNexus-2026.3", "RomanNexus-2027.1")
        expected = expected.replace("romannexus-2026.3", "romannexus-2027.1")
        expected = expected.replace("Roman Research Nexus {VERSION}", "RomanNexus-{VERSION}")
        # The matching code-cell string must remain exactly unchanged.
        expected = expected.replace('Example: \\"Roman Research Nexus 2026.3', 'Example: \\"RomanNexus-2027.1')
        expected = expected.replace("November 2026 <br>", "2026-12-18 <br>")
        self.assertEqual(result, expected)

    def test_minor_release_keeps_kernel_version(self):
        result = json.loads(update_notebook(json.dumps(notebook()), "2026.3.5"))
        self.assertEqual(result["metadata"]["kernelspec"], notebook()["metadata"]["kernelspec"])
        self.assertIn("RomanNexus-{VERSION}", result["cells"][0]["source"][0])
        self.assertIn("November 2026", result["cells"][0]["source"][2])

    def test_foreign_kernel_is_never_overwritten(self):
        raw = json.dumps(notebook("Python 3", "python3"))
        self.assertEqual(update_notebook(raw, "2027.1.0"), raw)

    def test_idempotent(self):
        raw = json.dumps(notebook(), indent=1)
        updated = update_notebook(raw, "2027.1.0", "2026-12-18")
        self.assertEqual(update_notebook(updated, "2027.1.0", "2026-12-18"), updated)

    def test_string_source(self):
        nb = notebook()
        nb["cells"][0]["source"] = "".join(nb["cells"][0]["source"])
        result = json.loads(update_notebook(json.dumps(nb), "2027.1.0", "2026-12-18"))
        self.assertIn("**Updated On:** 2026-12-18 <br>", result["cells"][0]["source"])

    def test_missing_date_label_not_added(self):
        nb = notebook()
        del nb["cells"][0]["source"][2]
        result = update_notebook(json.dumps(nb), "2027.1.0", "2026-12-18")
        self.assertNotIn("Updated On", result)

    def test_invalid_versions(self):
        for value in ["v1.2.0", "2026.3", "2026.03.2", "2026.3.4-rc"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_calver(value)


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        git(self.root, "init", "-b", "main")
        git(self.root, "config", "user.name", "Test")
        git(self.root, "config", "user.email", "test@example.invalid")
        self.path = Path("notebooks/deep/subdir/example.ipynb")
        self.unchanged = Path("notebooks/unchanged.ipynb")
        for path in (self.path, self.unchanged, TEMPLATE):
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(notebook(), indent=1), encoding="utf-8")
        (self.root / "CITATION.cff").write_text(CITATION, encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "Previous release")
        git(self.root, "tag", "2026.3.4")

    def test_changed_dates_and_first_release(self):
        p = self.root / self.path
        nb = json.loads(p.read_text())
        nb["cells"][1]["source"] = ["print('changed')"]
        p.write_text(json.dumps(nb, indent=1), encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "Change one notebook", "--date=2026-12-18T12:00:00Z")
        expected_date = git(self.root, "log", "-1", "--format=%cs").strip()
        # Untracked generated notebooks are deliberately excluded.
        (self.root / "notebooks" / "untracked.ipynb").write_text("not json")
        updates = plan_updates(self.root, "2027.1.0", "2026.3.4", "2027-01-02")
        self.assertIn(f"**Updated On:** {expected_date}", updates[p])
        self.assertIn("November 2026", updates[self.root / self.unchanged])
        self.assertIn("November 2026", updates[self.root / TEMPLATE])
        self.assertNotIn(self.root / "notebooks" / "untracked.ipynb", updates)
        # No previous release: preserve every existing Updated On value.
        first = plan_updates(self.root, "2027.1.0", "", "2027-01-02")
        self.assertIn("November 2026", first[p])
        for path, content in updates.items():
            path.write_bytes(content.encode("utf-8"))
        self.assertFalse(plan_updates(self.root, "2027.1.0", "2026.3.4", "2027-01-02"))

    def test_missing_tag_fails(self):
        with self.assertRaises(subprocess.CalledProcessError):
            previous_commit(self.root, "2026.3.5")


if __name__ == "__main__":
    unittest.main()

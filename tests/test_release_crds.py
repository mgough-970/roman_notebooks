"""Exercise the release manifest handoff without network access."""

import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

from shared import refdata_snapshot


ROOT = Path(__file__).resolve().parents[1]
pin = runpy.run_path(str(ROOT / ".github/scripts/pin_crds_context.py"))["pin"]


class ReleaseContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "source.yaml"
        self.output = Path(temp.name) / "release.yaml"
        self.original = (ROOT / "refdata_dependencies.yaml").read_bytes()
        self.source.write_bytes(self.original)

    def test_pin_reaches_lock_and_preserves_other_settings(self):
        lookup = Mock(return_value="roman_1234.pmap")
        pin(self.source, self.output, lookup)
        self.assertEqual(self.source.read_bytes(), self.original)
        expected = yaml.safe_load(self.original)
        lookup.assert_called_once_with(expected["other_variables"]["CRDS_SERVER_URL"])
        expected["other_variables"]["CRDS_CONTEXT"] = "roman_1234.pmap"
        self.assertEqual(yaml.safe_load(self.output.read_bytes()), expected)
        with patch.object(refdata_snapshot, "download",
                          side_effect=lambda url, path: path.write_bytes(b"fixture")):
            lock = refdata_snapshot.prepare(self.output, self.source.parent / "assets",
                                            "owner/repo", "test")
        self.assertEqual(json.loads(lock.read_bytes())["other_variables"],
                         expected["other_variables"])
        pin(self.output, self.source, lookup)
        lookup.assert_called_once()

    def test_bad_or_unavailable_context_stops_release(self):
        for value in ("roman-edit", "jwst_1234.pmap", None, "../roman_0001.pmap"):
            with self.assertRaises(ValueError):
                pin(self.source, self.output, Mock(return_value=value))
        with self.assertRaises(ConnectionError):
            pin(self.source, self.output, Mock(side_effect=ConnectionError))
        self.assertFalse(self.output.exists())

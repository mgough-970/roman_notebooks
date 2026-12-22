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
        lookup = Mock()
        api = lookup.return_value
        api.get_server_info.return_value = {"edit_context": "roman_1234.pmap"}
        api.list_mappings.return_value = ["roman_1234.pmap"]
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
        api.get_server_info.assert_called_once_with()
        self.assertEqual(api.list_mappings.call_count, 2)
        api.list_mappings.assert_called_with("roman", "roman_1234.pmap")
        self.assertEqual(yaml.safe_load(self.source.read_bytes()), expected)

    def test_missing_mapping_stops_both_paths_before_write(self):
        missing = "roman_999999999.pmap"
        for requested in (missing, "roman-edit"):
            with self.subTest(requested=requested):
                doc = yaml.safe_load(self.original)
                doc["other_variables"]["CRDS_CONTEXT"] = requested
                self.source.write_text(yaml.safe_dump(doc), encoding="utf-8")
                client = Mock()
                api = client.return_value
                api.get_server_info.return_value = {"edit_context": missing}
                api.list_mappings.return_value = []
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    pin(self.source, self.output, client)
                api.list_mappings.assert_called_once_with("roman", missing)
                if requested == missing:
                    api.get_server_info.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_invalid_context_stops_release(self):
        for value in ("roman-edit", "jwst_1234.pmap", None, "../roman_0001.pmap"):
            client = Mock()
            client.return_value.get_server_info.return_value = {"edit_context": value}
            with self.assertRaises(ValueError):
                pin(self.source, self.output, client)
        self.assertFalse(self.output.exists())

    def test_server_errors_stop_release(self):
        for method in ("get_server_info", "list_mappings"):
            with self.subTest(method=method):
                client = Mock()
                api = client.return_value
                api.get_server_info.return_value = {"edit_context": "roman_1234.pmap"}
                getattr(api, method).side_effect = ConnectionError
                with self.assertRaises(ConnectionError):
                    pin(self.source, self.output, client)
                self.assertFalse(self.output.exists())

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons/script.tacto"))
from resources.lib.state import StateError, StateStore


class SkinKioskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = Path(self.temp.name)
        self.store = StateStore(self.profile)

    def test_new_and_legacy_profiles_start_in_normal_kodi(self):
        self.assertFalse(self.store.enabled())
        legacy = self.profile / "kiosk.json"
        old = json.dumps({"version": 1, "root": {"kind": "show", "id": 1, "label": "Bluey"}})
        legacy.write_text(old)
        self.assertFalse(self.store.enabled())
        self.store.lock("0009")
        self.assertEqual(legacy.read_text(), old)
        self.assertTrue(StateStore(self.profile).unlock("0009"))

    def test_pin_is_salted_and_hash_compared_without_storing_cleartext(self):
        self.store.lock("00481973")
        raw = self.store.path.read_text()
        self.assertNotIn("00481973", raw)
        self.assertNotIn("root", json.loads(raw))
        other = StateStore(self.profile)
        self.assertTrue(other.enabled())
        with self.assertRaises(StateError):
            other.lock("9999")
        self.assertFalse(other.unlock("481973"))
        self.assertTrue(other.unlock("00481973"))
        self.assertFalse(self.store.enabled())

    def test_lock_and_unlock_are_independent_for_each_profile(self):
        other = StateStore(self.profile / "child")
        self.store.lock("1234")
        self.assertFalse(other.enabled())
        self.assertFalse(other.unlock("1234"))
        self.assertTrue(self.store.enabled())

    def test_pin_format_and_corrupted_state(self):
        for pin in ("", "123", "123x", "1234567891234", "１２３４"):
            with self.assertRaises(ValueError):
                self.store.lock(pin)
        self.store.path.write_text("broken")
        with self.assertRaises(StateError):
            self.store.enabled()
        with self.assertRaises(StateError):
            self.store.lock("1234")
        with self.assertRaises(StateError):
            self.store.unlock("1234")
        self.assertEqual("broken", self.store.path.read_text())

    def test_throttle_survives_relaunch(self):
        self.store.lock("1234")
        with patch("resources.lib.state.time.time", return_value=100):
            for _ in range(5):
                self.assertFalse(self.store.unlock("0000"))
            self.assertFalse(StateStore(self.profile).unlock("1234"))
        with patch("resources.lib.state.time.time", return_value=131):
            self.assertTrue(StateStore(self.profile).unlock("1234"))

    def test_failed_atomic_update_preserves_existing_lock(self):
        self.store.lock("1234")
        old = self.store.path.read_bytes()
        with patch("resources.lib.state.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(StateError):
                self.store.unlock("9999")
        self.assertEqual(self.store.path.read_bytes(), old)
        self.assertTrue(self.store.unlock("1234"))

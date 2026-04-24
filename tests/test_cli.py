import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from timeweb_ip_picker.cli import _ensure_input_files
from timeweb_ip_picker.errors import PickerError


class CliSetupTestCase(unittest.TestCase):
    def test_creates_missing_rules_file_and_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            rules_path = Path(tmp_dir) / "rules.txt"

            with self.assertRaises(PickerError) as ctx:
                _ensure_input_files(str(rules_path), None)

            self.assertTrue(rules_path.exists())
            self.assertIn("Rules file was created", str(ctx.exception))

    def test_stops_when_rules_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            rules_path = Path(tmp_dir) / "rules.txt"
            rules_path.write_text("# comment only\n", encoding="utf-8")

            with self.assertRaises(PickerError) as ctx:
                _ensure_input_files(str(rules_path), None)

            self.assertIn("Rules file is empty", str(ctx.exception))

    def test_creates_missing_zones_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            rules_path = Path(tmp_dir) / "rules.txt"
            zones_path = Path(tmp_dir) / "zones.txt"
            rules_path.write_text("185.39.206.0/24\n", encoding="utf-8")

            _ensure_input_files(str(rules_path), str(zones_path))

            self.assertTrue(zones_path.exists())
            self.assertIn("Leave empty to use all available zones", zones_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

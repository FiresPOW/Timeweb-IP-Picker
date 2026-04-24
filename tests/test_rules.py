import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from timeweb_ip_picker.errors import ConfigError
from timeweb_ip_picker.models import CIDRRule, PrefixRule
from timeweb_ip_picker.rules import load_rules, load_zone_preferences, match_rule


class RulesTestCase(unittest.TestCase):
    def test_load_rules_supports_prefixes_and_cidr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            rules_path = Path(tmp_dir) / "rules.txt"
            rules_path.write_text(
                "# comment\n185.17.\n\n185.18.0.0/16\n2a03:f80::/32\n",
                encoding="utf-8",
            )

            rules = load_rules(rules_path)

            self.assertEqual(
                rules,
                [
                    PrefixRule(raw="185.17.", prefix="185.17."),
                    CIDRRule(raw="185.18.0.0/16", cidr="185.18.0.0/16"),
                    CIDRRule(raw="2a03:f80::/32", cidr="2a03:f80::/32"),
                ],
            )

    def test_load_rules_rejects_invalid_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            rules_path = Path(tmp_dir) / "rules.txt"
            rules_path.write_text("hello world\n", encoding="utf-8")

            with self.assertRaises(ConfigError):
                load_rules(rules_path)

    def test_match_rule_checks_prefix_before_cidr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            rules_path = Path(tmp_dir) / "rules.txt"
            rules_path.write_text("185.17.\n185.17.0.0/16\n", encoding="utf-8")
            rules = load_rules(rules_path)

            matched = match_rule("185.17.2.3", rules)

            self.assertIsNotNone(matched)
            self.assertEqual(matched.raw, "185.17.")

    def test_load_zone_preferences_empty_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            self.assertEqual(load_zone_preferences(Path(tmp_dir) / "missing.txt"), [])

    def test_load_zone_preferences_ignores_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            zones_path = Path(tmp_dir) / "zones.txt"
            zones_path.write_text("# comment\nspb-3\n\nru-1a\n", encoding="utf-8")

            self.assertEqual(load_zone_preferences(zones_path), ["spb-3", "ru-1a"])


if __name__ == "__main__":
    unittest.main()

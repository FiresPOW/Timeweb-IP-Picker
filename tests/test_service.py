import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from timeweb_ip_picker.errors import (
    ApiError,
    ConfigError,
    DailyLimitExceededError,
    InsufficientBalanceError,
    InvalidAvailabilityZoneError,
)
from timeweb_ip_picker.history import HistoryWriter
from timeweb_ip_picker.models import FloatingIP
from timeweb_ip_picker.rules import load_rules
from timeweb_ip_picker.service import IPPickerService


class FakeAPIClient:
    def __init__(self, zones, create_results, delete_should_fail_for=None):
        self._zones = zones
        self._create_results = list(create_results)
        self.deleted_ids = []
        self.delete_should_fail_for = delete_should_fail_for or set()

    def list_availability_zones(self):
        return list(self._zones)

    def create_floating_ip(self, zone: str):
        if not self._create_results:
            raise AssertionError("No more fake create results configured")
        result = self._create_results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def delete_floating_ip(self, floating_ip_id: str):
        if floating_ip_id in self.delete_should_fail_for:
            raise ApiError(f"Could not delete {floating_ip_id}")
        self.deleted_ids.append(floating_ip_id)

    def get_floating_ip(self, floating_ip_id: str):
        raise AssertionError("Unexpected get_floating_ip call in service test")


def _rules(tmp_path: Path):
    rules_path = tmp_path / "rules.txt"
    rules_path.write_text("185.17.\n185.19.0.0/16\n", encoding="utf-8")
    return load_rules(rules_path)

class ServiceTestCase(unittest.TestCase):
    def test_resolve_zones_uses_all_when_file_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            service = IPPickerService(
                FakeAPIClient(["spb-3", "ru-1a"], []),
                HistoryWriter(tmp_path / "history"),
            )

            zones = service.resolve_zones(str(tmp_path / "missing.txt"))

            self.assertEqual(zones, ["spb-3", "ru-1a"])

    def test_resolve_zones_rejects_unknown_zone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            zones_path = tmp_path / "zones.txt"
            zones_path.write_text("unknown-zone\n", encoding="utf-8")
            service = IPPickerService(FakeAPIClient(["spb-3"], []), HistoryWriter(tmp_path / "history"))

            with self.assertRaises(ConfigError):
                service.resolve_zones(str(zones_path))

    def test_pick_ip_rotates_zones_and_logs_attempts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            api_client = FakeAPIClient(
                ["spb-3", "ru-1a"],
                [
                    FloatingIP(id="1", ip="10.0.0.1", availability_zone="spb-3"),
                    FloatingIP(id="2", ip="185.17.5.6", availability_zone="ru-1a"),
                ],
            )
            history_dir = tmp_path / "history"
            service = IPPickerService(api_client, HistoryWriter(history_dir))

            result = service.pick_ip(
                rules=_rules(tmp_path),
                zones=["spb-3", "ru-1a"],
                max_attempts=3,
                history_dir=str(history_dir),
            )

            self.assertEqual(result.status, "success")
            self.assertEqual(result.matched_ip, "185.17.5.6")
            self.assertEqual(api_client.deleted_ids, ["1"])
            self.assertTrue((history_dir / "spb-3.jsonl").exists())
            self.assertTrue((history_dir / "ru-1a.jsonl").exists())

    def test_pick_ip_returns_not_found_after_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            api_client = FakeAPIClient(
                ["spb-3"],
                [FloatingIP(id="1", ip="10.0.0.1", availability_zone="spb-3")],
            )
            history_dir = tmp_path / "history"
            service = IPPickerService(api_client, HistoryWriter(history_dir))

            result = service.pick_ip(
                rules=_rules(tmp_path),
                zones=["spb-3"],
                max_attempts=1,
                history_dir=str(history_dir),
            )

            self.assertEqual(result.status, "not_found")
            self.assertEqual(api_client.deleted_ids, ["1"])

    def test_pick_ip_stops_when_cleanup_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            api_client = FakeAPIClient(
                ["spb-3"],
                [FloatingIP(id="1", ip="10.0.0.1", availability_zone="spb-3")],
                delete_should_fail_for={"1"},
            )
            history_dir = tmp_path / "history"
            service = IPPickerService(api_client, HistoryWriter(history_dir))

            result = service.pick_ip(
                rules=_rules(tmp_path),
                zones=["spb-3"],
                max_attempts=1,
                history_dir=str(history_dir),
            )

            self.assertEqual(result.status, "error")
            self.assertIn("cleanup failed", result.last_error or "")

    def test_pick_ip_stops_immediately_on_insufficient_balance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            api_client = FakeAPIClient(
                ["spb-3"],
                [InsufficientBalanceError("balance error", required_balance=900)],
            )
            history_dir = tmp_path / "history"
            service = IPPickerService(api_client, HistoryWriter(history_dir))

            result = service.pick_ip(
                rules=_rules(tmp_path),
                zones=["spb-3"],
                max_attempts=5,
                history_dir=str(history_dir),
            )

            self.assertEqual(result.status, "error")
            self.assertIn("Required balance: 900", result.last_error or "")

    def test_pick_ip_excludes_invalid_zone_and_continues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            zones_file = tmp_path / "zones.txt"
            zones_file.write_text("ru-1\nspb-3\n", encoding="utf-8")
            api_client = FakeAPIClient(
                ["ru-1", "spb-3"],
                [
                    InvalidAvailabilityZoneError("ru-1", "bad zone"),
                    FloatingIP(id="1", ip="10.0.0.1", availability_zone="spb-3"),
                ],
            )
            history_dir = tmp_path / "history"
            service = IPPickerService(api_client, HistoryWriter(history_dir))

            result = service.pick_ip(
                rules=_rules(tmp_path),
                zones=["ru-1", "spb-3"],
                max_attempts=2,
                history_dir=str(history_dir),
                zones_file=str(zones_file),
            )

            self.assertEqual(result.status, "not_found")
            self.assertEqual(result.selected_zones, ["spb-3"])
            self.assertEqual(zones_file.read_text(encoding="utf-8"), "spb-3\n")

    def test_pick_ip_stops_immediately_on_daily_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            api_client = FakeAPIClient(
                ["spb-3"],
                [
                    DailyLimitExceededError(
                        "daily limit",
                        limit=10,
                        available_date_for_creation="2026-04-25T19:15:05.000Z",
                    )
                ],
            )
            history_dir = tmp_path / "history"
            service = IPPickerService(api_client, HistoryWriter(history_dir))

            result = service.pick_ip(
                rules=_rules(tmp_path),
                zones=["spb-3"],
                max_attempts=5,
                history_dir=str(history_dir),
            )

            self.assertEqual(result.status, "error")
            self.assertIn("Limit: 10.", result.last_error or "")
            self.assertIn("2026-04-25T19:15:05.000Z", result.last_error or "")


if __name__ == "__main__":
    unittest.main()

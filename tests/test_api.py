import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from timeweb_ip_picker.api import APIConfig, TimewebAPIClient, _extract_floating_ips
from timeweb_ip_picker.models import FloatingIP


class FakeCreateClient(TimewebAPIClient):
    def __init__(self) -> None:
        super().__init__(APIConfig(token="token", insecure_skip_tls_verify=True))
        self._responses = [
            {
                "meta": {"total": 0},
                "floating_ips": [],
            },
            {
                "result": "ok",
            },
            {
                "floating_ips": [
                    {
                        "id": "new-id",
                        "ip": "81.200.148.10",
                        "availability_zone": "spb-3",
                    }
                ]
            },
        ]

    def _request_json(self, method, path, payload=None):
        return self._responses.pop(0)


class ApiParsingTestCase(unittest.TestCase):
    def test_extract_floating_ips_from_nested_payload(self) -> None:
        payload = {
            "floating_ips": [
                {"id": "1", "ip": "1.1.1.1", "availability_zone": "spb-3"},
                {"id": "2", "ip": "2.2.2.2", "availability_zone": "msk-1"},
            ]
        }
        ips = _extract_floating_ips(payload)
        self.assertEqual(
            ips,
            [
                FloatingIP(id="1", ip="1.1.1.1", availability_zone="spb-3", location=None, status=None),
                FloatingIP(id="2", ip="2.2.2.2", availability_zone="msk-1", location=None, status=None),
            ],
        )

    def test_create_floating_ip_falls_back_to_list_diff(self) -> None:
        client = FakeCreateClient()

        floating_ip = client.create_floating_ip("spb-3")

        self.assertEqual(floating_ip.id, "new-id")
        self.assertEqual(floating_ip.ip, "81.200.148.10")
        self.assertEqual(floating_ip.availability_zone, "spb-3")


if __name__ == "__main__":
    unittest.main()

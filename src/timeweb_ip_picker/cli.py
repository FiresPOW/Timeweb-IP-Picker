from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

from .api import APIConfig, TimewebAPIClient
from .errors import PickerError
from .history import HistoryWriter
from .rules import load_rules
from .service import IPPickerService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="timeweb-ip-picker",
        description="Pick a Timeweb floating IP that matches prefixes or CIDR rules.",
    )
    parser.add_argument("--rules-file", required=True, help="Path to rules file")
    parser.add_argument("--zones-file", help="Optional path to zones file")
    parser.add_argument("--max-attempts", type=int, required=True, help="Maximum number of attempts")
    parser.add_argument("--history-dir", default="history", help="Directory for per-zone JSONL history")
    parser.add_argument("--token", help="Timeweb API token. Defaults to TIMEWEB_CLOUD_TOKEN or TWC_TOKEN")
    parser.add_argument("--base-url", default="https://api.timeweb.cloud", help="Timeweb API base URL")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    parser.add_argument("--insecure", action="store_true", help="Skip TLS certificate verification")
    parser.add_argument("--ddos-guard", action="store_true", help="Request floating IP with DDoS Guard enabled")
    parser.add_argument("--dry-run", action="store_true", help="Validate config and resolve zones without creating IPs")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        _ensure_input_files(args.rules_file, args.zones_file)

        token = args.token or os.getenv("TIMEWEB_CLOUD_TOKEN") or os.getenv("TWC_TOKEN")
        if not token:
            raise PickerError("Timeweb API token is required via --token, TIMEWEB_CLOUD_TOKEN, or TWC_TOKEN")

        rules = load_rules(args.rules_file)
        history_writer = HistoryWriter(args.history_dir)
        api_client = TimewebAPIClient(
            APIConfig(
                token=token,
                base_url=args.base_url,
                timeout=args.timeout,
                insecure_skip_tls_verify=args.insecure,
                is_ddos_guard=args.ddos_guard,
            )
        )
        service = IPPickerService(api_client=api_client, history_writer=history_writer)

        if args.dry_run:
            result = service.dry_run(args.zones_file, args.history_dir)
            _print_copy_ready_zones(result.selected_zones)
            _print_result(result.asdict(), as_json=True)
            return 0

        zones = service.resolve_zones(args.zones_file)
        with redirect_stdout(sys.stderr):
            result = service.pick_ip(
                rules=rules,
                zones=zones,
                max_attempts=args.max_attempts,
                history_dir=args.history_dir,
                zones_file=args.zones_file,
            )
        payload = result.asdict()
        if result.status == "error" and result.last_error:
            print(result.last_error, file=sys.stderr)
        _print_result(payload, as_json=True)
        return 0 if result.status == "success" else 2
    except PickerError as exc:
        payload = {"status": "error", "error": str(exc)}
        _print_result(payload, as_json=True, stream=sys.stderr)
        return 1


def _print_result(payload: dict[str, object], as_json: bool, stream: object = sys.stdout) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) if as_json else str(payload)
    print(text, file=stream)


def _print_copy_ready_zones(zones: list[str]) -> None:
    if not zones:
        return
    print("Copy these lines into zones.txt:", file=sys.stderr)
    for zone in zones:
        print(zone, file=sys.stderr)
    print("", file=sys.stderr)


def _ensure_input_files(rules_file: str, zones_file: str | None) -> None:
    rules_path = Path(rules_file)
    if not rules_path.exists():
        _write_file_if_missing(
            rules_path,
            "# Fill this file with one prefix or CIDR per line.\n"
            "# Example:\n"
            "# 185.39.206.0/24\n"
            "# 81.200.148.0/24\n",
        )
        raise PickerError(
            f"Rules file was created at {rules_path}. "
            "Fill it with prefixes or CIDR ranges and run the command again."
        )

    if not _has_non_comment_lines(rules_path):
        raise PickerError(
            f"Rules file is empty: {rules_path}. "
            "Fill it with prefixes or CIDR ranges and run the command again."
        )

    if zones_file is None:
        return

    zones_path = Path(zones_file)
    if not zones_path.exists():
        _write_file_if_missing(
            zones_path,
            "# Optional: one availability zone per line.\n"
            "# Leave empty to use all available zones from the API.\n",
        )
        print(
            f"Zones file was created at {zones_path}. "
            "It is optional; while it stays empty, all available zones will be used.",
            file=sys.stderr,
        )


def _write_file_if_missing(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _has_non_comment_lines(path: Path) -> bool:
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        if raw_line.split("#", 1)[0].strip():
            return True
    return False


if __name__ == "__main__":
    raise SystemExit(main())

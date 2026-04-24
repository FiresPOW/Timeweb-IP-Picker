from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .api import TimewebAPIClient
from .errors import (
    ApiError,
    ConfigError,
    DailyLimitExceededError,
    InsufficientBalanceError,
    InvalidAvailabilityZoneError,
)
from .history import HistoryWriter
from .models import AttemptLogRecord, PickerResult, Rule
from .rules import load_zone_preferences, match_rule


class IPPickerService:
    def __init__(self, api_client: TimewebAPIClient, history_writer: HistoryWriter) -> None:
        self.api_client = api_client
        self.history_writer = history_writer

    def resolve_zones(self, zones_file: str | None) -> list[str]:
        available_zones = self.api_client.list_availability_zones()
        if not available_zones:
            raise ConfigError("Timeweb API returned an empty availability zone list")

        preferred_zones = load_zone_preferences(zones_file)
        if not preferred_zones:
            return available_zones

        unknown = [zone for zone in preferred_zones if zone not in available_zones]
        if unknown:
            raise ConfigError(
                "Zones file contains unknown zones: "
                + ", ".join(unknown)
                + f". Available zones: {', '.join(available_zones)}"
            )
        return preferred_zones

    def dry_run(self, zones_file: str | None, history_dir: str) -> PickerResult:
        zones = self.resolve_zones(zones_file)
        return PickerResult(
            status="dry_run",
            attempts_used=0,
            selected_zones=zones,
            history_dir=history_dir,
        )

    def pick_ip(
        self,
        rules: list[Rule],
        zones: list[str],
        max_attempts: int,
        history_dir: str,
        zones_file: str | None = None,
    ) -> PickerResult:
        if max_attempts <= 0:
            raise ConfigError("--max-attempts must be greater than 0")
        if not zones:
            raise ConfigError("No zones available for iteration")

        active_zones = list(zones)
        attempt = 0
        while attempt < max_attempts and active_zones:
            zone = active_zones[attempt % len(active_zones)]
            attempt += 1
            timestamp = _utc_now()
            created_ip = None
            matched_rule = None
            deleted_after_check = None
            error_message = None
            try:
                created_ip = self.api_client.create_floating_ip(zone)
                matched = match_rule(created_ip.ip, rules)
                matched_rule = matched.raw if matched else None
                if matched:
                    self.history_writer.append(
                        AttemptLogRecord(
                            timestamp=timestamp,
                            attempt=attempt,
                            zone=zone,
                            ip=created_ip.ip,
                            floating_ip_id=created_ip.id,
                            matched=True,
                            matched_rule=matched_rule,
                            deleted_after_check=False,
                            error=None,
                        )
                    )
                    return PickerResult(
                        status="success",
                        attempts_used=attempt,
                        selected_zones=zones,
                        history_dir=history_dir,
                        matched_ip=created_ip.ip,
                        floating_ip_id=created_ip.id,
                        zone=zone,
                        matched_rule=matched_rule,
                        created_at=timestamp,
                    )

                self.api_client.delete_floating_ip(created_ip.id)
                deleted_after_check = True
                self.history_writer.append(
                    AttemptLogRecord(
                        timestamp=timestamp,
                        attempt=attempt,
                        zone=zone,
                        ip=created_ip.ip,
                        floating_ip_id=created_ip.id,
                        matched=False,
                        matched_rule=None,
                        deleted_after_check=deleted_after_check,
                        error=None,
                    )
                )
            except Exception as exc:
                error_message = str(exc)
                if created_ip is not None and deleted_after_check is not True:
                    try:
                        self.api_client.delete_floating_ip(created_ip.id)
                        deleted_after_check = True
                    except ApiError as delete_exc:
                        deleted_after_check = False
                        error_message = (
                            f"{error_message}; cleanup failed for floating IP {created_ip.id}: {delete_exc}"
                        )

                self.history_writer.append(
                    AttemptLogRecord(
                        timestamp=timestamp,
                        attempt=attempt,
                        zone=zone,
                        ip=None if created_ip is None else created_ip.ip,
                        floating_ip_id=None if created_ip is None else created_ip.id,
                        matched=False,
                        matched_rule=matched_rule,
                        deleted_after_check=deleted_after_check,
                        error=error_message,
                    )
                )
                if isinstance(exc, InsufficientBalanceError):
                    if exc.required_balance is not None:
                        error_message = (
                            f"Insufficient Timeweb account balance. "
                            f"Required balance: {exc.required_balance}"
                        )
                    return PickerResult(
                        status="error",
                        attempts_used=attempt,
                        selected_zones=zones,
                        history_dir=history_dir,
                        last_error=error_message,
                    )
                if isinstance(exc, DailyLimitExceededError):
                    if exc.limit is not None or exc.available_date_for_creation is not None:
                        parts = ["Timeweb daily floating IP limit reached."]
                        if exc.limit is not None:
                            parts.append(f"Limit: {exc.limit}.")
                        if exc.available_date_for_creation is not None:
                            parts.append(
                                f"Available again after: {exc.available_date_for_creation}."
                            )
                        error_message = " ".join(parts)
                    return PickerResult(
                        status="error",
                        attempts_used=attempt,
                        selected_zones=active_zones,
                        history_dir=history_dir,
                        last_error=error_message,
                    )
                if isinstance(exc, InvalidAvailabilityZoneError):
                    if zone in active_zones:
                        active_zones.remove(zone)
                    if zones_file:
                        removed = _remove_zone_from_file(zones_file, zone)
                        if removed:
                            print(
                                f"Skipping unavailable zone: {zone}. "
                                f"Timeweb rejected it for floating IP creation. "
                                f"Removed from {zones_file}.",
                            )
                        else:
                            print(
                                f"Skipping unavailable zone: {zone}. "
                                "Timeweb rejected it for floating IP creation.",
                            )
                    else:
                        print(
                            f"Skipping unavailable zone: {zone}. "
                            "Timeweb rejected it for floating IP creation.",
                        )
                    continue
                if created_ip is not None and deleted_after_check is False:
                    return PickerResult(
                        status="error",
                        attempts_used=attempt,
                        selected_zones=active_zones,
                        history_dir=history_dir,
                        last_error=error_message,
                    )

        if not active_zones:
            return PickerResult(
                status="error",
                attempts_used=attempt,
                selected_zones=[],
                history_dir=history_dir,
                last_error="No valid availability zones left for floating IP creation",
            )

        return PickerResult(
            status="not_found",
            attempts_used=max_attempts,
            selected_zones=active_zones,
            history_dir=history_dir,
            last_error="Maximum number of attempts reached without a matching IP",
        )


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _remove_zone_from_file(zones_file: str, zone: str) -> bool:
    path = Path(zones_file)
    if not path.exists():
        return False

    original_lines = path.read_text(encoding="utf-8").splitlines()
    updated_lines: list[str] = []
    removed = False

    for line in original_lines:
        cleaned = line.split("#", 1)[0].strip()
        if cleaned == zone and not removed:
            removed = True
            continue
        updated_lines.append(line)

    if removed:
        path.write_text("\n".join(updated_lines) + ("\n" if updated_lines else ""), encoding="utf-8")
    return removed

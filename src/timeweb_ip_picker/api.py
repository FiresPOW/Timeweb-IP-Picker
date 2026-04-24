from __future__ import annotations

import json
import os
import re
import ssl
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from typing import Any
from urllib import error, request

from .errors import (
    ApiError,
    DailyLimitExceededError,
    InsufficientBalanceError,
    InvalidAvailabilityZoneError,
    RateLimitError,
)
from .models import FloatingIP


_ZONE_ENDPOINT_CANDIDATES = (
    "/api/v1/locations",
    "/api/v2/locations",
    "/api/v1/availability-zones",
    "/api/v1/regions",
)

_ZONE_NAME_PATTERN = re.compile(r"^[a-z]{2,8}-\d+[a-z0-9-]*$")


@dataclass(frozen=True)
class APIConfig:
    token: str
    base_url: str = "https://api.timeweb.cloud"
    timeout: int = 30
    max_retries_on_429: int = 5
    insecure_skip_tls_verify: bool = False
    is_ddos_guard: bool = False


class TimewebAPIClient:
    def __init__(self, config: APIConfig) -> None:
        self.config = config
        self.ssl_context = _build_ssl_context(config.insecure_skip_tls_verify)

    def list_availability_zones(self) -> list[str]:
        errors_seen: list[str] = []
        for path in _ZONE_ENDPOINT_CANDIDATES:
            try:
                response = self._request_json("GET", path)
            except ApiError as exc:
                errors_seen.append(f"{path}: {exc}")
                continue
            zones = sorted(set(_extract_zone_names(response)))
            if zones:
                return zones
        raise ApiError(
            "Could not resolve availability zones from API. "
            f"Tried endpoints: {', '.join(_ZONE_ENDPOINT_CANDIDATES)}. "
            f"Last errors: {' | '.join(errors_seen) if errors_seen else 'none'}"
        )

    def create_floating_ip(self, zone: str) -> FloatingIP:
        existing_ips_before = {floating_ip.id for floating_ip in self.list_floating_ips()}
        payload = {
            "availability_zone": zone,
            "is_ddos_guard": self.config.is_ddos_guard,
        }
        response = self._request_json("POST", "/api/v1/floating-ips", payload)
        try:
            floating_ip = _extract_floating_ip(response, allow_partial=True)
        except ApiError:
            floating_ip = self._find_new_floating_ip(existing_ips_before, zone)

        if floating_ip.ip is None:
            floating_ip = self.get_floating_ip(floating_ip.id)
        if floating_ip.availability_zone is None:
            floating_ip = FloatingIP(
                id=floating_ip.id,
                ip=floating_ip.ip,
                availability_zone=zone,
                location=floating_ip.location,
                status=floating_ip.status,
            )
        return floating_ip

    def delete_floating_ip(self, floating_ip_id: str) -> None:
        self._request_json("DELETE", f"/api/v1/floating-ips/{floating_ip_id}", None)

    def get_floating_ip(self, floating_ip_id: str) -> FloatingIP:
        response = self._request_json("GET", f"/api/v1/floating-ips/{floating_ip_id}")
        return _extract_floating_ip(response)

    def list_floating_ips(self) -> list[FloatingIP]:
        response = self._request_json("GET", "/api/v1/floating-ips")
        return _extract_floating_ips(response)

    def _find_new_floating_ip(self, existing_ids_before: set[str], zone: str) -> FloatingIP:
        current_ips = self.list_floating_ips()
        new_ips = [floating_ip for floating_ip in current_ips if floating_ip.id not in existing_ids_before]
        zone_ips = [
            floating_ip
            for floating_ip in new_ips
            if floating_ip.availability_zone in (None, zone)
        ]
        candidates = zone_ips or new_ips
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            # Prefer the newest-looking ID by list order if API already returns recency.
            return candidates[-1]
        raise ApiError("Floating IP was created but could not be identified from API responses")

    def _request_json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        url = self.config.base_url.rstrip("/") + path
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.config.token}",
            "Accept": "application/json",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"

        for attempt in range(self.config.max_retries_on_429 + 1):
            req = request.Request(url=url, method=method, headers=headers, data=data)
            try:
                with request.urlopen(req, timeout=self.config.timeout, context=self.ssl_context) as response:
                    raw_body = response.read().decode("utf-8").strip()
                    if not raw_body:
                        return {}
                    return json.loads(raw_body)
            except error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")
                error_payload = _try_parse_json(body)
                if exc.code == HTTPStatus.TOO_MANY_REQUESTS and attempt < self.config.max_retries_on_429:
                    time.sleep(_retry_delay_seconds(exc.headers.get("Retry-After"), attempt))
                    continue
                if exc.code == HTTPStatus.TOO_MANY_REQUESTS:
                    raise RateLimitError(f"Timeweb API rate limit exceeded for {method} {path}: {body}") from exc
                if (
                    exc.code == HTTPStatus.FORBIDDEN
                    and isinstance(error_payload, dict)
                    and error_payload.get("error_code") == "no_balance_for_month"
                ):
                    details = error_payload.get("details")
                    required_balance = None
                    if isinstance(details, dict):
                        required_balance = details.get("required_balance")
                    raise InsufficientBalanceError(
                        f"Insufficient Timeweb balance for {method} {path}",
                        required_balance=required_balance,
                    ) from exc
                if (
                    exc.code == HTTPStatus.FORBIDDEN
                    and isinstance(error_payload, dict)
                    and error_payload.get("error_code") == "daily_limit_exceeded"
                ):
                    details = error_payload.get("details")
                    limit = None
                    available_date_for_creation = None
                    if isinstance(details, dict):
                        limit = details.get("limit")
                        available_date_for_creation = details.get("available_date_for_creation")
                    raise DailyLimitExceededError(
                        f"Daily Timeweb limit exceeded for {method} {path}",
                        limit=limit,
                        available_date_for_creation=available_date_for_creation,
                    ) from exc
                if (
                    exc.code == HTTPStatus.BAD_REQUEST
                    and path == "/api/v1/floating-ips"
                    and isinstance(error_payload, dict)
                    and _error_mentions_invalid_availability_zone(error_payload)
                    and isinstance(payload, dict)
                    and isinstance(payload.get("availability_zone"), str)
                ):
                    zone = payload["availability_zone"]
                    raise InvalidAvailabilityZoneError(
                        zone=zone,
                        message=f"Availability zone '{zone}' is not valid for floating IP creation",
                    ) from exc
                raise ApiError(f"Timeweb API error for {method} {path}: HTTP {exc.code}: {body}") from exc
            except error.URLError as exc:
                raise ApiError(f"Network error for {method} {path}: {exc.reason}") from exc
            except json.JSONDecodeError as exc:
                raise ApiError(f"Invalid JSON response for {method} {path}") from exc

        raise RateLimitError(f"Timeweb API rate limit exceeded for {method} {path}")


def _retry_delay_seconds(retry_after: str | None, attempt: int) -> float:
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            try:
                retry_date = parsedate_to_datetime(retry_after)
            except (TypeError, ValueError):
                retry_date = None
            if retry_date is not None:
                return max(0.0, retry_date.timestamp() - time.time())
    return min(8.0, 0.5 * (2**attempt))


def _try_parse_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _error_mentions_invalid_availability_zone(payload: dict[str, Any]) -> bool:
    message = payload.get("message")
    if isinstance(message, list):
        combined = " ".join(str(item) for item in message)
    else:
        combined = str(message)
    return "availability_zone" in combined and "valid enum value" in combined


def _build_ssl_context(insecure_skip_tls_verify: bool) -> ssl.SSLContext:
    if insecure_skip_tls_verify:
        return ssl._create_unverified_context()

    explicit_ca_file = os.getenv("SSL_CERT_FILE")
    explicit_ca_dir = os.getenv("SSL_CERT_DIR")
    if explicit_ca_file or explicit_ca_dir:
        return ssl.create_default_context(cafile=explicit_ca_file, capath=explicit_ca_dir)

    try:
        import certifi  # type: ignore
    except ImportError:
        certifi = None

    if certifi is not None:
        return ssl.create_default_context(cafile=certifi.where())

    return ssl.create_default_context()


def _extract_floating_ip(payload: Any, allow_partial: bool = False) -> FloatingIP:
    if not isinstance(payload, dict):
        raise ApiError("Unexpected floating IP response shape")

    candidate = None
    if isinstance(payload.get("floating_ip"), dict):
        candidate = payload["floating_ip"]
    elif isinstance(payload.get("floating_ips"), list) and payload["floating_ips"]:
        candidate = payload["floating_ips"][0]
    elif isinstance(payload.get("data"), dict):
        candidate = payload["data"]
    elif isinstance(payload, dict):
        candidate = payload

    if not isinstance(candidate, dict):
        raise ApiError("Floating IP payload is missing object data")

    floating_ip_id = _first_present(candidate, "id", "floating_ip_id")
    ip = _first_present(candidate, "ip", "floating_ip", "address")
    if not floating_ip_id:
        raise ApiError("Floating IP payload is missing id")
    if not ip and not allow_partial:
        raise ApiError("Floating IP payload is missing id or ip")

    return FloatingIP(
        id=str(floating_ip_id),
        ip=None if ip is None else str(ip),
        availability_zone=_optional_str(candidate, "availability_zone", "availabilityZone"),
        location=_optional_str(candidate, "location", "region"),
        status=_optional_str(candidate, "status"),
    )


def _extract_floating_ips(payload: Any) -> list[FloatingIP]:
    candidates: list[dict[str, Any]] = []

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            if _first_present(node, "id", "floating_ip_id") is not None:
                candidates.append(node)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(payload)

    results: list[FloatingIP] = []
    seen_ids: set[str] = set()
    for candidate in candidates:
        try:
            floating_ip = _extract_floating_ip(candidate, allow_partial=True)
        except ApiError:
            continue
        if floating_ip.id in seen_ids:
            continue
        seen_ids.add(floating_ip.id)
        results.append(floating_ip)
    return results


def _extract_zone_names(payload: Any) -> list[str]:
    zones: list[str] = []
    seen: set[str] = set()

    def add_zone(value: Any) -> None:
        if not isinstance(value, str):
            return
        candidate = value.strip()
        if not candidate:
            return
        if _looks_like_zone_name(candidate) and candidate not in seen:
            seen.add(candidate)
            zones.append(candidate)

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for nested_key in (
                "availability_zones",
                "availabilityZones",
                "zones",
                "zone",
                "availability_zone",
                "availabilityZone",
            ):
                if nested_key in node:
                    visit(node[nested_key])

            add_zone(_optional_str(node, "availability_zone", "availabilityZone"))

            candidate = _optional_str(node, "name", "slug", "code")
            if candidate and _looks_like_zone_name(candidate):
                add_zone(candidate)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)
        else:
            add_zone(node)

    visit(payload)
    return [zone for zone in zones if zone]


def _looks_like_zone_name(value: str) -> bool:
    lowered = value.strip().lower()
    return bool(_ZONE_NAME_PATTERN.match(lowered))


def _optional_str(data: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return str(value)
    return None


def _first_present(data: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return None

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class PrefixRule:
    raw: str
    prefix: str

    @property
    def kind(self) -> str:
        return "prefix"


@dataclass(frozen=True)
class CIDRRule:
    raw: str
    cidr: str

    @property
    def kind(self) -> str:
        return "cidr"


Rule = PrefixRule | CIDRRule


@dataclass(frozen=True)
class FloatingIP:
    id: str
    ip: str | None
    availability_zone: str | None = None
    location: str | None = None
    status: str | None = None


@dataclass
class AttemptLogRecord:
    timestamp: str
    attempt: int
    zone: str
    ip: str | None
    floating_ip_id: str | None
    matched: bool
    matched_rule: str | None
    deleted_after_check: bool | None
    error: str | None

    def asdict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PickerResult:
    status: str
    attempts_used: int
    selected_zones: list[str]
    history_dir: str
    matched_ip: str | None = None
    floating_ip_id: str | None = None
    zone: str | None = None
    matched_rule: str | None = None
    created_at: str | None = None
    last_error: str | None = None

    def asdict(self) -> dict[str, Any]:
        return asdict(self)

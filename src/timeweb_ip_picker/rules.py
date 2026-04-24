from __future__ import annotations

import ipaddress
from pathlib import Path

from .errors import ConfigError
from .models import CIDRRule, PrefixRule, Rule


def _clean_lines(path: Path) -> list[str]:
    if not path.exists():
        raise ConfigError(f"File does not exist: {path}")

    lines: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def load_rules(path: str | Path) -> list[Rule]:
    file_path = Path(path)
    lines = _clean_lines(file_path)
    if not lines:
        raise ConfigError(f"Rules file is empty: {file_path}")

    rules: list[Rule] = []
    for line in lines:
        if "/" in line:
            try:
                ipaddress.ip_network(line, strict=False)
            except ValueError as exc:
                raise ConfigError(f"Invalid CIDR rule '{line}' in {file_path}") from exc
            rules.append(CIDRRule(raw=line, cidr=line))
            continue

        try:
            ipaddress.ip_address(_normalize_prefix_candidate(line))
        except ValueError as exc:
            raise ConfigError(
                f"Invalid prefix rule '{line}' in {file_path}. "
                "Use a textual IP prefix like '185.17.' or a CIDR like '185.17.0.0/16'."
            ) from exc
        rules.append(PrefixRule(raw=line, prefix=line))

    return rules


def load_zone_preferences(path: str | Path | None) -> list[str]:
    if path is None:
        return []

    file_path = Path(path)
    if not file_path.exists():
        return []

    return _clean_lines(file_path)


def match_rule(ip: str, rules: list[Rule]) -> Rule | None:
    ip_obj = ipaddress.ip_address(ip)
    for rule in rules:
        if isinstance(rule, PrefixRule) and ip.startswith(rule.prefix):
            return rule
        if isinstance(rule, CIDRRule) and ip_obj in ipaddress.ip_network(rule.cidr, strict=False):
            return rule
    return None


def _normalize_prefix_candidate(prefix: str) -> str:
    if ":" in prefix:
        return prefix.rstrip(":") + "::1"

    trimmed = prefix.rstrip(".")
    if not trimmed:
        raise ValueError("empty prefix")

    segments = trimmed.split(".")
    if len(segments) > 4:
        raise ValueError("too many IPv4 octets")
    if any(not segment.isdigit() for segment in segments):
        raise ValueError("non-numeric IPv4 prefix")

    padded_segments = segments + (["0"] * (4 - len(segments)))
    return ".".join(padded_segments)

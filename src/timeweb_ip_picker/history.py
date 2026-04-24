from __future__ import annotations

import json
from pathlib import Path

from .errors import HistoryWriteError
from .models import AttemptLogRecord


class HistoryWriter:
    def __init__(self, history_dir: str | Path) -> None:
        self.history_dir = Path(history_dir)
        try:
            self.history_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HistoryWriteError(f"Could not create history directory: {self.history_dir}") from exc

    def append(self, record: AttemptLogRecord) -> None:
        zone_file = self.history_dir / f"{_safe_zone_name(record.zone)}.jsonl"
        payload = json.dumps(record.asdict(), ensure_ascii=False)
        try:
            with zone_file.open("a", encoding="utf-8") as fh:
                fh.write(payload)
                fh.write("\n")
        except OSError as exc:
            raise HistoryWriteError(f"Could not write history file: {zone_file}") from exc


def _safe_zone_name(zone: str) -> str:
    allowed = []
    for char in zone:
        allowed.append(char if char.isalnum() or char in ("-", "_", ".") else "_")
    return "".join(allowed)

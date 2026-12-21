from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Optional


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DiskCache:
    """Simple content-addressed disk cache (one JSON file per key).

    - `get`/`set` are atomic (write to a temp file, then replace).
    - Missing/corrupt entries are treated as a miss (never raises).
    - Tracks hit/miss counters for observability.
    """

    def __init__(self, directory: Path, enabled: bool = True) -> None:
        self.dir = Path(directory)
        self.enabled = enabled
        self.hits = 0
        self.misses = 0
        if self.enabled:
            self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        safe = key.replace(":", "_").replace("/", "_").replace("\\", "_")
        return self.dir / f"{safe}.json"

    def get(self, key: str) -> Optional[Any]:
        if not self.enabled:
            self.misses += 1
            return None
        p = self._path(key)
        if not p.exists():
            self.misses += 1
            return None
        try:
            with p.open("r", encoding="utf-8") as f:
                value = json.load(f)
            self.hits += 1
            return value
        except Exception:
            self.misses += 1
            return None

    def set(self, key: str, value: Any) -> None:
        if not self.enabled:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self._path(key)
        tmp = p.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(value, f, ensure_ascii=False)
            os.replace(tmp, p)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass

    def stats(self) -> dict:
        return {"enabled": self.enabled, "hits": self.hits, "misses": self.misses}

    def clear(self) -> None:
        if self.dir.exists():
            for p in self.dir.glob("*.json"):
                p.unlink(missing_ok=True)

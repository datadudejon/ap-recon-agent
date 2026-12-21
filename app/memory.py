from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from app.config import settings

_FIELDS = [
    "vendor_name",
    "invoice_number",
    "po_number",
    "invoice_date",
    "due_date",
    "currency",
    "total_amount",
]


def _norm(value) -> str:
    if isinstance(value, (int, float)):
        try:
            return f"{float(value):.2f}"
        except Exception:
            pass
    return str(value or "").strip().lower()


def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


class Memory:
    """Learns from human corrections and applies them on future invoices."""

    def __init__(self, path: Path = settings.MEMORY_JSON) -> None:
        self.path = Path(path)
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("aliases", [])
                    data.setdefault("corrections", [])
                    return data
            except Exception:
                pass
        return {"aliases": [], "corrections": []}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def reload(self) -> None:
        self.data = self._load()

    def fingerprint(self) -> str:
        if not self.path.exists():
            return "0"
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()[:16]
        except Exception:
            return "0"

    def apply_vendor_alias(self, vendor_name: str) -> tuple[str, bool]:
        key = _norm(vendor_name)
        if not key:
            return vendor_name, False
        for alias in self.data.get("aliases", []):
            if _norm(alias.get("from")) == key:
                target = str(alias.get("to") or "").strip()
                if target:
                    return target, True
        return vendor_name, False

    def learn_vendor_alias(
        self, original: str, corrected: str, invoice_number: str = ""
    ) -> Optional[dict]:
        if not original or not corrected or _norm(original) == _norm(corrected):
            return None
        alias = next(
            (
                a
                for a in self.data.setdefault("aliases", [])
                if _norm(a.get("from")) == _norm(original)
            ),
            None,
        )
        if alias:
            alias["to"] = corrected
            alias["learned_at"] = _now()
            alias["invoice_number"] = invoice_number
        else:
            alias = {
                "from": original,
                "to": corrected,
                "learned_at": _now(),
                "invoice_number": invoice_number,
            }
            self.data["aliases"].append(alias)
        self._save()
        return alias

    def record_corrections(
        self, invoice_number: str, original: dict, corrected: dict
    ) -> list[dict]:
        learned: list[dict] = []
        for field in _FIELDS:
            before = original.get(field)
            after = corrected.get(field)
            if _norm(before) == _norm(after):
                continue
            entry = {
                "timestamp": _now(),
                "invoice_number": corrected.get("invoice_number") or invoice_number,
                "field": field,
                "was": before,
                "now": after,
            }
            self.data.setdefault("corrections", []).append(entry)
            learned.append({"type": "field", "field": field, "was": before, "now": after})
            if field == "vendor_name":
                alias = self.learn_vendor_alias(
                    str(before or ""), str(after or ""), str(entry["invoice_number"] or "")
                )
                if alias:
                    learned.append(
                        {"type": "vendor_alias", "from": alias["from"], "to": alias["to"]}
                    )
        if learned:
            self._save()
        return learned

    def snapshot(self, correction_limit: int = 100) -> dict:
        corrections = list(self.data.get("corrections", []))
        corrections.reverse()
        return {
            "aliases": list(self.data.get("aliases", [])),
            "corrections": corrections[:correction_limit],
        }

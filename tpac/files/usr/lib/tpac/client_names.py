"""Persist friendly names for Wi-Fi clients (tpac_client_names.json)."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from threading import Lock

from .persist import atomic_write_json

LOG = logging.getLogger("tpac.client_names")


class ClientNameStore:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = Lock()
        self._names: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            LOG.warning("ignoring unreadable client name store %s: %s", self._path, exc)
            return
        if not isinstance(raw, dict):
            raise ValueError(f"{self._path} must contain a JSON object")
        self._names = {str(k).lower(): str(v) for k, v in raw.items() if v}

    def _save(self) -> None:
        atomic_write_json(self._path, self._names)

    def list(self) -> dict[str, str]:
        with self._lock:
            return dict(self._names)

    def get(self, mac: str) -> str | None:
        with self._lock:
            return self._names.get(mac.lower())

    def set(self, mac: str, name: str) -> None:
        mac = mac.lower()
        with self._lock:
            if name:
                self._names[mac] = name
            else:
                self._names.pop(mac, None)
            self._save()

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomllib

import json


@dataclass(slots=True)
class PTSLConnectionConfig:
    address: str = "localhost:31416"
    company_name: str = "Your Company"
    application_name: str = "Marker Analysis Tool"
    version: int = 2025
    version_minor: int = 6
    version_revision: int = 0


@dataclass(slots=True)
class AppConfig:
    ptsl: PTSLConnectionConfig

    @classmethod
    def load(cls, path: str | Path | None = None) -> "AppConfig":
        if path is None:
            return cls(ptsl=PTSLConnectionConfig())

        cfg_path = Path(path)
        if not cfg_path.exists():
            raise FileNotFoundError(f"Config file not found: {cfg_path}")

        suffix = cfg_path.suffix.lower()
        data: dict[str, Any]
        if suffix in {".json", ".jsn"}:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        elif suffix in {".toml", ".tml"}:
            data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        else:
            raise ValueError("Unsupported config format. Use JSON or TOML.")

        ptsl_data = data.get("ptsl", {}) if isinstance(data, dict) else {}
        config = PTSLConnectionConfig(**ptsl_data)
        return cls(ptsl=config)

"""Read only the explicit project .env; never return credential values to the UI."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values


@dataclass(frozen=True)
class Settings:
    root: Path
    mode: str
    api_key: str = field(default="", repr=False)
    api_secret: str = field(default="", repr=False)

    @property
    def configured(self):
        return bool(self.api_key and self.api_secret)


def read_settings(root: Path, mode: str | None = None) -> Settings:
    values = dotenv_values(root / ".env", interpolate=False, encoding="utf-8-sig")

    def get(name, default=""):
        return str(os.environ.get(name, values.get(name) or default)).strip()

    selected = mode or get("APP_MODE", "live")
    if selected not in {"live", "demo"}:
        raise ValueError("APP_MODE must be live or demo.")
    return Settings(root, selected, get("KITE_API_KEY"), get("KITE_API_SECRET"))

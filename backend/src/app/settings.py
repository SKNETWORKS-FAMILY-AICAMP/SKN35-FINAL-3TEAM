"""서버 공통 설정 (config/app.yaml). 위치는 APP_CONFIG 로 바꾼다. 처음 읽은 값을 계속 쓴다."""

import os
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "app.yaml"


@dataclass(frozen=True)
class AuthSettings:
    max_failed_logins: int
    lock: timedelta
    session: timedelta
    remember: timedelta
    password_reset: timedelta


@dataclass(frozen=True)
class AppSettings:
    timezone: ZoneInfo
    auth: AuthSettings
    stats: timedelta
    audit_csv_max_rows: int
    audit_csv_max_days: int
    doc_categories: tuple[str, ...]


@cache
def settings(path: str | None = None) -> AppSettings:
    raw = yaml.safe_load(Path(path or os.environ.get("APP_CONFIG") or DEFAULT_CONFIG).read_text(encoding="utf-8"))
    auth, csv = raw["auth"], raw["audit_csv"]
    return AppSettings(
        timezone=ZoneInfo(raw["timezone"]),
        auth=AuthSettings(max_failed_logins=auth["max_failed_logins"], lock=timedelta(minutes=auth["lock_minutes"]),
                          session=timedelta(hours=auth["session_hours"]), remember=timedelta(days=auth["remember_days"]),
                          password_reset=timedelta(minutes=auth["password_reset_minutes"])),
        stats=timedelta(days=raw["stats_days"]),
        audit_csv_max_rows=csv["max_rows"],
        audit_csv_max_days=csv["max_days"],
        doc_categories=tuple(raw["doc_categories"]),
    )

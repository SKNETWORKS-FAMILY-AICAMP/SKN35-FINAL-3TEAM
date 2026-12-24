"""서버 공통 설정 (config/app.yaml, core/config.py 가 찾는다). 처음 읽은 값을 계속 쓴다."""

from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from zoneinfo import ZoneInfo

from core.config import load_yaml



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
    ingest_lanes: int


@cache
def settings(path: str | None = None) -> AppSettings:
    raw = load_yaml("app.yaml", path)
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
        ingest_lanes=raw["ingest"]["lanes"],
    )

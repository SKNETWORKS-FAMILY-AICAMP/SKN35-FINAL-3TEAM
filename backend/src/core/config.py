"""설정 읽기: 공통 설정(config/) 위에 업종 프로필(config/profiles/<CONFIG_PROFILE>/)을 덮어쓴다.

- yaml 파일: 프로필에 같은 이름 파일이 있으면 키 단위로 합친다. 표(dict)는 안쪽까지 합치고,
  목록·글·숫자는 프로필 값으로 바꾼다. 프로필에는 바꿀 항목만 적는다.
- 폴더(document_forms, file_forms, report_templates): 프로필에 있으면 프로필 폴더를, 없으면 공통 폴더를 쓴다.

환경변수
  CONFIG_DIR      공통 설정 위치 (비우면 backend/config)
  CONFIG_PROFILE  업종 프로필 이름 (비우면 공통 설정만). 적었는데 폴더가 없으면 바로 실패한다
                  (다른 업종 설정으로 조용히 뜨지 않게).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
PROFILES = "profiles"


def config_dir() -> Path:
    return Path(os.environ.get("CONFIG_DIR") or DEFAULT_CONFIG_DIR)


def profile_dir() -> Path | None:
    name = os.environ.get("CONFIG_PROFILE")
    if not name:
        return None
    path = config_dir() / PROFILES / name
    if not path.is_dir():
        raise FileNotFoundError(f"설정 프로필 폴더가 없습니다: {path} (CONFIG_PROFILE={name})")
    return path


def config_path(name: str) -> Path:
    """파일·폴더 하나의 위치. 프로필에 있으면 프로필 것을 쓴다 (합치지 않는다)."""
    profile = profile_dir()
    if profile is not None and (profile / name).exists():
        return profile / name
    return config_dir() / name


def merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


def _read(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_yaml(name: str, path: str | Path | None = None) -> dict[str, Any]:
    """name: config 안의 파일 이름 (예: tools.yaml). path 를 주면 그 파일만 읽는다 (시험용)."""
    if path is not None:
        return _read(Path(path))
    profile = profile_dir()
    files = [config_dir() / name, *([profile / name] if profile is not None else [])]
    found = [file for file in files if file.is_file()]
    if not found:
        raise FileNotFoundError(f"설정 파일이 없습니다: {files[0]}")
    result: dict[str, Any] = {}
    for file in found:
        result = merge(result, _read(file))
    return result

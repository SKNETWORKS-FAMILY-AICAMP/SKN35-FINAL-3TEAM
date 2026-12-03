"""직원 개인 Google 계정의 Drive 읽기 권한 OAuth 인증.

- credentials.json : Google Cloud 의 OAuth 클라이언트(데스크톱 앱). Gmail 과 같은 파일을 쓰려면 GDRIVE_CREDENTIALS_FILE 로 지정.
- tokens/<user_id>.json : 직원이 `drive-mcp-auth --user <사번>` 으로 자기 계정에 로그인하면 생성.
- tokens/<user_id>.account : 그 토큰이 어느 Google 계정인지 (이메일 한 줄). 계정이 겹치는 실수를 막는 데 쓴다.

모두 저장소에 커밋하지 않는다. 서버는 브라우저를 띄우지 않는다. 토큰이 없거나 만료되면 AccountNotConnected.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
from pathlib import Path

from .config import Settings

# 읽기 전용. 범위를 바꾸면 토큰을 지우고 다시 인증해야 한다.
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class DriveAuthError(RuntimeError):
    pass


class AccountNotConnected(DriveAuthError):
    """이 직원은 Drive 를 연결하지 않았거나 인증이 만료됐다."""


def token_path(settings: Settings, user_id: str) -> Path:
    if not USER_ID_RE.fullmatch(user_id or ""):  # 경로 조작 방지
        raise DriveAuthError("잘못된 사용자 ID 입니다.")
    return settings.tokens_dir / f"{user_id}.json"


def load_credentials(settings: Settings, user_id: str):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = token_path(settings, user_id)
    creds = Credentials.from_authorized_user_file(str(path), SCOPES) if path.exists() else None
    if creds and creds.valid:
        return creds
    if not (creds and creds.expired and creds.refresh_token):
        raise AccountNotConnected("Drive 계정이 연결되지 않았습니다. drive-mcp-auth 로 먼저 연결하세요.")
    try:
        creds.refresh(Request())
    except RefreshError as exc:
        raise AccountNotConnected("Drive 인증이 만료됐습니다. drive-mcp-auth --force 로 다시 인증하세요.") from exc
    _save_token(path, creds.to_json())
    return creds


def _save_token(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    with contextlib.suppress(OSError):  # Windows 에서는 효과가 제한적
        os.chmod(path, 0o600)


def authorize(settings: Settings, *, email: str | None = None, open_browser: bool = True):
    """브라우저 로그인. 토큰은 저장하지 않고 돌려준다 (계정을 확인한 뒤 저장한다)."""
    if not settings.credentials_file.exists():
        raise DriveAuthError(f"{settings.credentials_file} 가 없습니다. mcp-servers/drive/README.md 를 보세요.")
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(settings.credentials_file), SCOPES)
    # 이미 로그인돼 있던 다른 계정이 조용히 쓰이지 않도록 항상 계정 선택 화면을 띄운다.
    options = {"prompt": "select_account consent"}
    if email:
        options["login_hint"] = email
    return flow.run_local_server(port=0, open_browser=open_browser, **options)


def account_email(creds) -> str:
    from googleapiclient.discovery import build

    about = build("drive", "v3", credentials=creds, cache_discovery=False).about()
    return about.get(fields="user(emailAddress)").execute()["user"]["emailAddress"]


def connected_users(settings: Settings) -> list[str]:
    return sorted(p.stem for p in settings.tokens_dir.glob("*.json") if USER_ID_RE.fullmatch(p.stem))


def saved_email(settings: Settings, user_id: str) -> str:
    """연결 때 적어 둔 계정. 기록이 없는 예전 토큰은 Google 에 물어보고, 못 물어보면 빈 값."""
    record = token_path(settings, user_id).with_suffix(".account")
    if record.exists():
        return record.read_text(encoding="utf-8").strip()
    try:
        email = account_email(load_credentials(settings, user_id))
    except Exception:  # 만료·네트워크 오류: 알 수 없음
        return ""
    _save_token(record, email)
    return email


def connect(settings: Settings, user_id: str, *, email: str | None = None, open_browser: bool = True,
            shared: bool = False) -> str:
    """로그인 → 계정 확인 → 저장. 확인에 걸리면 아무것도 바꾸지 않는다."""
    path = token_path(settings, user_id)
    creds = authorize(settings, email=email, open_browser=open_browser)
    actual = account_email(creds)
    if email and actual.casefold() != email.casefold():
        raise DriveAuthError(f"로그인한 계정({actual})이 지정한 계정({email})과 다릅니다. 저장하지 않았습니다.")
    others = [u for u in connected_users(settings)
              if u != user_id and saved_email(settings, u).casefold() == actual.casefold()]
    if others and not shared:
        raise DriveAuthError(f"{actual} 은 이미 {', '.join(others)} 에 연결돼 있어 저장하지 않았습니다. "
                             "직원마다 본인 계정을 써야 합니다. 의도한 공용 계정이면 --allow-shared 를 붙이세요.")
    _save_token(path, creds.to_json())
    _save_token(path.with_suffix(".account"), actual)
    return actual


def disconnect(settings: Settings, user_id: str) -> bool:
    path = token_path(settings, user_id)
    found = path.exists()
    path.unlink(missing_ok=True)
    path.with_suffix(".account").unlink(missing_ok=True)
    return found


def status(settings: Settings) -> list[tuple[str, str, str]]:
    """(사번, 계정, 상태). 상태는 토큰을 실제로 써서 확인한다."""
    rows = []
    for user_id in connected_users(settings):
        try:
            account_email(load_credentials(settings, user_id))
            state = "정상"
        except AccountNotConnected:
            state = "다시 인증 필요"
        except Exception as exc:
            state = f"확인 실패 ({type(exc).__name__})"
        rows.append((user_id, saved_email(settings, user_id) or "(알 수 없음)", state))
    return rows


def setup_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="drive-mcp-auth", description="직원별 Google Drive 계정 연결")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--user", help="연결할 직원 사번 (플랫폼 로그인 아이디)")
    action.add_argument("--list", action="store_true", help="연결된 직원과 계정 보기")
    action.add_argument("--remove", metavar="사번", help="이 직원의 연결 해제 (이 PC 의 토큰 삭제)")
    parser.add_argument("--email", help="로그인해야 할 Google 계정. 다른 계정이면 저장하지 않는다")
    parser.add_argument("--force", action="store_true", help="이미 연결된 직원을 다시 인증")
    parser.add_argument("--no-browser", action="store_true", help="주소만 출력 (시크릿 창에 붙여넣기)")
    parser.add_argument("--allow-shared", action="store_true", help="한 계정을 여러 사번에 연결 허용")
    args = parser.parse_args(argv)
    settings = Settings.from_env()

    try:
        if args.list:
            rows = status(settings)
            print("\n".join(f"{user}  {email}  {state}" for user, email, state in rows) or "연결된 직원이 없습니다.")
        elif args.remove:
            removed = disconnect(settings, args.remove)
            print(f"연결 해제: {args.remove}" if removed else f"연결돼 있지 않습니다: {args.remove}")
        elif token_path(settings, args.user).exists() and not args.force:
            print(f"이미 연결돼 있습니다: {args.user}  (다시 인증하려면 --force)")
        else:
            actual = connect(settings, args.user, email=args.email, open_browser=not args.no_browser,
                             shared=args.allow_shared)
            print(f"연결 완료: {args.user} ↔ {actual}")
    except DriveAuthError as exc:
        print(str(exc))
        sys.exit(1)

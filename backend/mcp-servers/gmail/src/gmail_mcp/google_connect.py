"""Gmail·Drive 를 한 번의 로그인으로 연결한다.

    uv run --package gmail-mcp google-auth --user E1001 [--force] [--email 본인@gmail.com] [--no-browser] [--allow-shared]

브라우저 동의 한 번으로 Gmail(읽기·발송)과 Drive(읽기) 권한을 함께 받고, 같은 토큰을
Gmail 토큰 폴더(GMAIL_TOKENS_DIR)와 Drive 토큰 폴더(GDRIVE_TOKENS_DIR)에 각각 저장한다.
두 서버는 지금처럼 자기 폴더의 토큰을 자기 권한 범위로만 읽는다. 서버 코드는 바뀌지 않는다.

OAuth 클라이언트는 GMAIL_CREDENTIALS_FILE 을 쓴다 (Drive 도 같은 Google Cloud 프로젝트).
Drive 쪽 저장 형식·중복 계정 검사는 drive-mcp 패키지의 함수를 그대로 쓴다
(uv sync --all-packages 로 함께 설치돼 있어야 한다).
기존 gmail-mcp-auth / drive-mcp-auth 도 그대로 쓸 수 있다.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Callable

from . import google_auth as gmail_auth
from .config import Settings

DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
SCOPES = [*gmail_auth.SCOPES, *DRIVE_SCOPES]


class ConnectError(RuntimeError):
    pass


def _drive():
    try:
        from drive_mcp import config, google_auth
    except ImportError as exc:  # gmail-mcp 만 설치된 환경
        raise ConnectError("drive-mcp 패키지가 없습니다. backend/ 에서 uv sync --all-packages 를 먼저 실행하세요.") from exc
    if google_auth.SCOPES != DRIVE_SCOPES:
        raise ConnectError("Drive 서버의 권한 범위가 바뀌었습니다. google_connect.DRIVE_SCOPES 를 맞추세요.")
    return config, google_auth


def authorize(settings: Settings, *, email: str | None = None, open_browser: bool = True):
    """브라우저 로그인 한 번. 토큰은 저장하지 않고 돌려준다 (계정·권한을 확인한 뒤 저장한다)."""
    if not settings.credentials_file.exists():
        raise ConnectError(f"{settings.credentials_file} 가 없습니다. GMAIL_CREDENTIALS_FILE 을 확인하세요.")
    from google_auth_oauthlib.flow import InstalledAppFlow

    # 동의 화면에서 일부 권한을 빼고 승인해도 예외 대신 아래에서 알기 쉬운 메시지로 멈춘다.
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    flow = InstalledAppFlow.from_client_secrets_file(str(settings.credentials_file), SCOPES)
    # 이미 로그인돼 있던 다른 계정이 조용히 쓰이지 않도록 항상 계정 선택 화면을 띄운다.
    options = {"prompt": "select_account consent"}
    if email:
        options["login_hint"] = email
    return flow.run_local_server(port=0, open_browser=open_browser, **options)


def account_email(creds) -> str:
    from googleapiclient.discovery import build

    profile = build("gmail", "v1", credentials=creds, cache_discovery=False).users().getProfile(userId="me").execute()
    return profile["emailAddress"].lower()


def connect(gmail_settings: Settings, drive_settings, user_id: str, *, email: str | None = None,
            open_browser: bool = True, shared: bool = False,
            login: Callable = authorize, email_of: Callable = account_email) -> str:
    """로그인 → 권한·계정 확인 → 두 폴더에 저장 → 메일 계정 기록. 확인에 걸리면 아무것도 바꾸지 않는다."""
    _, drive_auth = _drive()
    gmail_path = gmail_auth.token_path(gmail_settings, user_id)  # 사번 형식 검사 포함
    drive_path = drive_auth.token_path(drive_settings, user_id)

    creds = login(gmail_settings, email=email, open_browser=open_browser)
    granted = set(getattr(creds, "granted_scopes", None) or creds.scopes or [])
    missing = [s.rsplit("/", 1)[-1] for s in SCOPES if s not in granted]
    if missing:
        raise ConnectError(f"동의 화면에서 빠진 권한이 있어 저장하지 않았습니다: {', '.join(missing)}. "
                           "--force 로 다시 로그인하고 모든 항목을 선택하세요.")

    actual = email_of(creds)
    if email and actual.casefold() != email.casefold():
        raise ConnectError(f"로그인한 계정({actual})이 지정한 계정({email})과 다릅니다. 저장하지 않았습니다.")
    others = [u for u in drive_auth.connected_users(drive_settings)
              if u != user_id and drive_auth.saved_email(drive_settings, u).casefold() == actual.casefold()]
    if others and not shared:
        raise ConnectError(f"{actual} 은 이미 {', '.join(others)} 에 연결돼 있어 저장하지 않았습니다. "
                           "직원마다 본인 계정을 써야 합니다. 의도한 공용 계정이면 --allow-shared 를 붙이세요.")

    asyncio.run(_save_account(gmail_settings, user_id, actual))  # PostgreSQL 에 없는 사번이면 여기서 멈춘다
    token = creds.to_json()
    gmail_auth._save_token(gmail_path, token)
    drive_auth._save_token(drive_path, token)
    drive_auth._save_token(drive_path.with_suffix(".account"), actual)
    return actual


async def _save_account(settings: Settings, user_id: str, email: str) -> None:
    from .store import open_store

    store = open_store(settings)
    try:
        await store.set_account(user_id, email)
    finally:
        await store.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="google-auth", description="직원별 Gmail·Drive 계정을 한 번에 연결")
    parser.add_argument("--user", required=True, help="연결할 직원 사번 (플랫폼 로그인 아이디)")
    parser.add_argument("--email", help="로그인해야 할 Google 계정. 다른 계정이면 저장하지 않는다")
    parser.add_argument("--force", action="store_true", help="이미 연결된 직원을 다시 인증")
    parser.add_argument("--no-browser", action="store_true", help="주소만 출력 (시크릿 창에 붙여넣기)")
    parser.add_argument("--allow-shared", action="store_true", help="한 계정을 여러 사번에 연결 허용")
    args = parser.parse_args(argv)

    gmail_settings = Settings.from_env()
    try:
        drive_config, drive_auth = _drive()
        drive_settings = drive_config.Settings.from_env()
        done = [gmail_auth.token_path(gmail_settings, args.user).exists(),
                drive_auth.token_path(drive_settings, args.user).exists()]
        if all(done) and not args.force:
            print(f"이미 연결돼 있습니다: {args.user}  (다시 인증하려면 --force)")
            return
        actual = connect(gmail_settings, drive_settings, args.user, email=args.email,
                         open_browser=not args.no_browser, shared=args.allow_shared)
    except (RuntimeError, ValueError) as exc:  # 인증 오류들 · ValueError: users 에 없는 로그인 ID
        print(f"연결하지 못했습니다: {exc}")
        sys.exit(1)
    print(f"연결 완료: {args.user} ↔ {actual} (Gmail·Drive)")
    print("본인 계정이 맞는지 확인하세요. 아니라면 --force 로 다시 인증합니다.")


if __name__ == "__main__":
    main()

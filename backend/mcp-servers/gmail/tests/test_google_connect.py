"""Gmail·Drive 한 번 로그인 (google-auth). 브라우저·Google 호출 없이 로그인 결과만 바꿔 끼운다."""

import asyncio
import datetime as dt

import pytest

pytest.importorskip("drive_mcp")
from drive_mcp import config as drive_config  # noqa: E402
from drive_mcp import google_auth as drive_auth  # noqa: E402
from google.oauth2.credentials import Credentials  # noqa: E402

from gmail_mcp import google_auth as gmail_auth  # noqa: E402
from gmail_mcp import google_connect  # noqa: E402
from gmail_mcp.config import Settings  # noqa: E402
from gmail_mcp.store import open_store  # noqa: E402


def make_creds(scopes=google_connect.SCOPES):
    return Credentials(token="t", refresh_token="r", client_id="c", client_secret="s",
                       token_uri="https://oauth2.googleapis.com/token", scopes=scopes,
                       expiry=dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(hours=1))


@pytest.fixture
def env(tmp_path):
    gmail = Settings(tokens_dir=tmp_path / "gmail", db_path=tmp_path / "mail.sqlite3",
                     credentials_file=tmp_path / "credentials.json")
    drive = drive_config.Settings(tokens_dir=tmp_path / "drive")
    return gmail, drive


def run(env, user="E1001", *, scopes=google_connect.SCOPES, actual="kim@gmail.com", **kw):
    gmail, drive = env
    return google_connect.connect(gmail, drive, user, login=lambda *a, **k: make_creds(scopes),
                                  email_of=lambda c: actual, **kw)


async def stored_email(settings, user):
    store = open_store(settings)
    try:
        return await store.get_account_email(user)
    finally:
        await store.close()


def test_one_login_connects_both_servers(env):
    gmail, drive = env
    assert run(env) == "kim@gmail.com"
    # 두 서버가 각자 자기 권한 범위로 같은 토큰을 읽는다
    assert gmail_auth.load_credentials(gmail, "E1001").valid
    assert drive_auth.load_credentials(drive, "E1001").valid
    assert drive_auth.saved_email(drive, "E1001") == "kim@gmail.com"
    assert asyncio.run(stored_email(gmail, "E1001")) == "kim@gmail.com"


def test_missing_scope_saves_nothing(env):
    gmail, drive = env
    with pytest.raises(google_connect.ConnectError, match="drive.readonly"):
        run(env, scopes=gmail_auth.SCOPES)
    assert not gmail_auth.has_token(gmail, "E1001")
    assert not drive_auth.token_path(drive, "E1001").exists()


def test_wrong_account_saves_nothing(env):
    gmail, _ = env
    with pytest.raises(google_connect.ConnectError, match="다릅니다"):
        run(env, email="lee@gmail.com")
    assert not gmail_auth.has_token(gmail, "E1001")


def test_same_account_on_two_users_needs_allow_shared(env):
    gmail, _ = env
    run(env, "E1001")
    with pytest.raises(google_connect.ConnectError, match="이미 E1001"):
        run(env, "E1002")
    assert not gmail_auth.has_token(gmail, "E1002")
    run(env, "E1002", shared=True)
    assert gmail_auth.has_token(gmail, "E1002")


def test_bad_user_id_rejected_before_login(env):
    called = []
    gmail, drive = env
    with pytest.raises(gmail_auth.GmailAuthError):
        google_connect.connect(gmail, drive, "../x", login=lambda *a, **k: called.append(1))
    assert not called

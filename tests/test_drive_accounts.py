"""직원별 Drive 계정 연결: 계정 확인, 중복 방지, 해제. 실제 Google 로그인은 하지 않는다."""

import pytest

from drive_mcp import google_auth
from drive_mcp.config import Settings
from drive_mcp.google_auth import DriveAuthError, connect, connected_users, disconnect, setup_main


class Creds:
    def __init__(self, email):
        self.email = email

    def to_json(self):
        return "{}"


@pytest.fixture
def login(monkeypatch, tmp_path):
    """로그인하면 who 에 적힌 계정이 돌아온다."""
    who = {"email": "a@gmail.com"}
    monkeypatch.setattr(google_auth, "authorize", lambda settings, **_: Creds(who["email"]))
    monkeypatch.setattr(google_auth, "account_email", lambda creds: creds.email)
    return Settings(tokens_dir=tmp_path), who


def test_each_employee_gets_their_own_token(login):
    settings, who = login
    assert connect(settings, "E1001", email="A@gmail.com") == "a@gmail.com"
    who["email"] = "b@gmail.com"
    connect(settings, "E1002")
    assert connected_users(settings) == ["E1001", "E1002"]


def test_wrong_account_is_not_saved(login):
    settings, _ = login
    with pytest.raises(DriveAuthError):
        connect(settings, "E1001", email="other@gmail.com")
    assert connected_users(settings) == []


def test_same_account_cannot_serve_two_employees_by_accident(login):
    settings, _ = login
    connect(settings, "E1001")
    with pytest.raises(DriveAuthError, match="E1001"):
        connect(settings, "E1002")
    assert connected_users(settings) == ["E1001"]
    connect(settings, "E1001")  # 본인 재인증은 된다
    connect(settings, "E1002", shared=True)
    assert connected_users(settings) == ["E1001", "E1002"]


def test_failed_reauth_keeps_the_old_token(login):
    settings, who = login
    connect(settings, "E1001")
    who["email"] = "wrong@gmail.com"
    with pytest.raises(DriveAuthError):
        connect(settings, "E1001", email="a@gmail.com")
    assert (settings.tokens_dir / "E1001.account").read_text(encoding="utf-8") == "a@gmail.com"


def test_disconnect_and_command_line(login, monkeypatch, capsys):
    settings, _ = login
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: settings))
    setup_main(["--user", "E1001"])
    setup_main(["--user", "E1001"])
    assert "이미 연결" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        setup_main(["--user", "../x"])
    setup_main(["--remove", "E1001"])
    assert connected_users(settings) == [] and not list(settings.tokens_dir.iterdir())
    assert not disconnect(settings, "E1001")

import pytest

from core.config import config_path, load_yaml


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    base, profile = tmp_path, tmp_path / "profiles" / "p"
    (profile / "forms").mkdir(parents=True)
    (base / "forms").mkdir()
    (base / "a.yaml").write_text("x: 1\nnested: {keep: 1, change: 1}\nitems: [1, 2]\n", encoding="utf-8")
    (profile / "a.yaml").write_text("nested: {change: 2}\nitems: [3]\n", encoding="utf-8")
    (base / "only_base.yaml").write_text("y: 1\n", encoding="utf-8")
    monkeypatch.setenv("CONFIG_DIR", str(base))
    monkeypatch.setenv("CONFIG_PROFILE", "p")
    return base, profile


def test_profile_merges_over_base(dirs):
    assert load_yaml("a.yaml") == {"x": 1, "nested": {"keep": 1, "change": 2}, "items": [3]}  # 표는 합치고 목록은 바꾼다
    assert load_yaml("only_base.yaml") == {"y": 1}


def test_without_profile_uses_base_only(dirs, monkeypatch):
    monkeypatch.delenv("CONFIG_PROFILE")
    assert load_yaml("a.yaml")["items"] == [1, 2]
    assert config_path("forms") == dirs[0] / "forms"


def test_folder_comes_from_profile(dirs):
    assert config_path("forms") == dirs[1] / "forms"


def test_unknown_profile_fails(dirs, monkeypatch):
    monkeypatch.setenv("CONFIG_PROFILE", "nope")
    with pytest.raises(FileNotFoundError):
        load_yaml("a.yaml")

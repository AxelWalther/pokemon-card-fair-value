import pytest

from src import settings


def test_secret_is_read_from_env_file_and_environment_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    monkeypatch.delenv("SOME_KEY", raising=False)
    (tmp_path / ".env").write_text('# note\nSOME_KEY = "abc=1"\n', encoding="utf-8-sig")
    assert settings.secret("SOME_KEY") == "abc=1"
    monkeypatch.setenv("SOME_KEY", "from-github")
    assert settings.secret("SOME_KEY") == "from-github"


def test_empty_secret_gives_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    monkeypatch.delenv("SOME_KEY", raising=False)
    (tmp_path / ".env").write_text("SOME_KEY=\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="SOME_KEY is empty"):
        settings.secret("SOME_KEY")

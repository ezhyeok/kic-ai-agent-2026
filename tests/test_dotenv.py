import os

from diligent import _load_dotenv


def test_load_dotenv_sets_missing_and_keeps_existing(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\nDG_TEST_A='Name a@example.com'\nDG_TEST_B=from_file\nDG_TEST_EMPTY=\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("DG_TEST_A", raising=False)
    monkeypatch.setenv("DG_TEST_B", "from_env")
    monkeypatch.delenv("DG_TEST_EMPTY", raising=False)
    _load_dotenv(env)
    assert os.environ["DG_TEST_A"] == "Name a@example.com"
    assert os.environ["DG_TEST_B"] == "from_env"
    assert "DG_TEST_EMPTY" not in os.environ
    monkeypatch.delenv("DG_TEST_A", raising=False)

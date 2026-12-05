import pytest


@pytest.fixture(autouse=True)
def _no_access_token(monkeypatch):
    """diligent 패키지는 .env 를 읽어 환경 변수로 올린다(diligent/__init__.py). 그 안의 DILIGENT_ACCESS_TOKEN(공개 주소의 접근 코드)이
    공개용 포트를 흉내 내는 시험에 섞이지 않게 시험마다 지운다. 접근 코드를 보는 시험(test_access_token.py)은 직접 정한다."""
    monkeypatch.delenv("DILIGENT_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("DILIGENT_ACCESS_ALL_PORTS", raising=False)
    # 공개용 포트를 흉내 내는 시험이 운영 접속 기록(runs/logs/access)에 줄을 남기지 않게 끈다. 접속 기록 시험(test_accesslog.py)은 임시 폴더로 다시 켠다
    monkeypatch.setenv("DILIGENT_ACCESS_LOG", "0")
    # .env 에 OpenAI API 키를 넣은 뒤에도 시험은 기본(구독) 경로로 돈다. API 키 경로 시험(test_openai_key.py)은 직접 정한다
    monkeypatch.delenv("DILIGENT_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DILIGENT_CODEX_AUTH", raising=False)

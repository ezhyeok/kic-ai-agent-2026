import pytest


@pytest.fixture(autouse=True)
def _no_access_token(monkeypatch):
    """diligent 패키지는 .env 를 읽어 환경 변수로 올린다(diligent/__init__.py). 그 안의 DILIGENT_ACCESS_TOKEN(공개 주소의 접근 코드)이
    공개용 포트를 흉내 내는 시험에 섞이지 않게 시험마다 지운다. 접근 코드를 보는 시험(test_access_token.py)은 직접 정한다."""
    monkeypatch.delenv("DILIGENT_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("DILIGENT_ACCESS_ALL_PORTS", raising=False)

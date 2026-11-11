"""운용사 자동완성에서 고른 법인 번호(CIK·CRD)가 실행 요청 → 조사 에이전트 프롬프트 → 실행 기록으로 이어지는지."""

import pytest
from pydantic import ValidationError

from diligent import agents, server
from diligent.sources import FixtureSource
from diligent.tools import Investigation

FIXTURE = "tests/fixtures/dev_manager"


def _inv(**kw):
    return Investigation(source=FixtureSource(FIXTURE), manager_query="Dev Manager", thesis="선정 논리", **kw)


def test_selected_ids_appear_in_investigator_prompt():
    p = agents.prompt_investigate(_inv(manager_hint={"cik": 999000, "crd": 12345}))
    assert "[담당자가 고른 법인] CIK 999000 · CRD 12345" in p
    assert "검색 결과에서 같은 번호를 확인한 뒤" in p


def test_no_selection_adds_no_line():
    assert "담당자가 고른 법인" not in agents.prompt_investigate(_inv())


def test_run_request_accepts_ids_and_rejects_non_positive():
    r = server.RunRequest(manager="Akre Capital Management", thesis="t", manager_cik=1112520, manager_crd=109242)
    assert (r.manager_cik, r.manager_crd) == (1112520, 109242)
    assert server.RunRequest(manager="A", thesis="t").manager_cik is None
    with pytest.raises(ValidationError):
        server.RunRequest(manager="A", thesis="t", manager_cik=0)

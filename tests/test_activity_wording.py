"""조사 과정 화면의 말(브라우저 없이 node 로 부른다): 검증기가 돌려보낸 제출은 '어느 점검에서 무엇 때문에 돌려보냈는지' 한 문장으로,
GPT(Codex)의 영어 추론 요약은 화면에 내보내지 않는다. 돌려보낸 사유는 서버가 실제로 내는 문장(diligent/tools.py, mcp_bridge.py)으로
시험한다: 서버 문구가 바뀌어 화면이 알아보지 못하면 여기서 걸린다.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from diligent.mcp_bridge import SchemaError, rejection_text, validate
from diligent.sources import FixtureSource
from diligent.tools import LABEL_MAX, Investigation, ToolInputError

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
FX = ROOT / "tests" / "fixtures" / "dev_manager"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE or not (JS / "wording.js").exists(), reason="node 또는 web 화면이 없음")
HANGUL = re.compile(r"[가-힣]")
ENGLISH_WORD = re.compile(r"[A-Za-z]{3,}")


def _node(script: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def _returned(messages: dict) -> dict:
    return _node(f"""
      const W = await import({json.dumps((JS / 'wording.js').as_uri())});
      const msgs = {json.dumps(messages, ensure_ascii=False)};
      console.log(JSON.stringify(Object.fromEntries(Object.entries(msgs).map(([k, m]) => [k, W.returnedSubmit(m)]))));""")


def _label_rejection() -> str:
    inv = Investigation(source=FixtureSource(FX), manager_query="Sample Value", thesis="옵션을 쓰지 않는다.")
    item = {"id": "A1", "label": "가" * (LABEL_MAX + 1), "statement": "옵션을 쓰지 않는다.", "metric": "option_rows",
            "operator": "==", "threshold": 0, "threshold_high": None, "importance": 3, "evidence_needed": "13F 옵션 행",
            "falsifier": "13F에 옵션 행이 나타난다.", "falsifiable_by": "public_data"}
    with pytest.raises(ToolInputError) as e:
        inv.submit_assumptions({"assumptions": [item]})
    return str(e.value)


def _schema_rejection() -> str:
    schema = {"type": "object", "properties": {"assumptions": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "falsifier": {"type": "string"}},
        "required": ["id", "falsifier"], "additionalProperties": False}}}, "required": ["assumptions"]}
    with pytest.raises(SchemaError) as e:
        validate({"assumptions": [{"id": "A1", "falsifier": "x"}, {"id": "A2"}]}, schema)
    return rejection_text(e.value)


def test_returned_submissions_read_as_a_check_with_a_short_reason():
    msgs = {
        "label": _label_rejection(),
        "schema": _schema_rejection(),
        "grounding": "수치 대조 실패: 아래 숫자가 근거 데이터에서 확인되지 않습니다. 도구 결과의 수치로 고치거나 숫자를 빼고, 빠진 근거 ID를 "
                     "붙여 다시 제출하세요: 가정 A8 상태 설명의 '50%'(근거 데이터에 없는 값); 신호 S6 중요한 이유의 '25.9%' (수치 대조 "
                     "반려 1/2회. 세 번째 제출은 불일치가 남아도 접수되지만 맞지 않은 숫자는 '근거 미확인 수치'로 표시되어 담당자에게 그대로 "
                     "보인다.)",
        "old_grounding": "수치 대조 실패: 아래 숫자가 근거 데이터에서 확인되지 않습니다. 도구 결과의 수치로 고치거나 숫자를 빼고 다시 "
                         "제출하세요: assumption[A5] → '13'; discarded[S2] → '48'",
        "evidence": "S1: 근거 ID가 필요합니다.",
        "missing": "판정하지 않은 신호가 있습니다: ['S3', 'S4']. 모든 후보 신호를 판정하세요(선정 논리와 무관하면 IRRELEVANT).",
    }
    got = _returned(msgs)
    assert got["label"]["check"] == "형식 점검"
    assert got["label"]["reason"].startswith("A1 가정: 짧은 이름이 21자로 20자를 넘습니다")
    assert "줄여야 합니다" in got["label"]["detail"]                  # 에이전트에게 한 말(줄이세요)은 규칙 설명으로
    assert got["schema"] == {"check": "형식 점검", "reason": "필수 항목이 빠졌습니다: 2번째 가정의 반증 조건.", "detail": "",
                             "rows": None, "round": ""}
    assert got["grounding"]["check"] == "숫자 대조" and got["grounding"]["round"] == "1/2"
    assert got["grounding"]["reason"] == "근거 자료에서 확인되지 않는 숫자 2개"
    assert [(r["field"], r["text"], r["reason"]) for r in got["grounding"]["rows"]] == [
        ("가정 A8 상태 설명", "50%", "근거 데이터에 없는 값"), ("신호 S6 중요한 이유", "25.9%", "")]
    assert [r["text"] for r in got["old_grounding"]["rows"]] == ["13", "48"]   # 예전 실행의 문구도 읽는다
    assert got["evidence"]["check"] == "근거 점검" and got["evidence"]["reason"] == "신호 S1: 근거 번호가 필요합니다."
    assert got["missing"]["check"] == "누락 점검" and got["missing"]["reason"] == "판정하지 않은 신호가 있습니다(S3, S4)."
    for k, v in got.items():                                          # 사유에는 내부 필드 이름·영어가 없다
        assert HANGUL.search(v["reason"]) and not ENGLISH_WORD.search(v["reason"]), (k, v["reason"])
        assert not ENGLISH_WORD.search(v["detail"] or ""), (k, v["detail"])


def test_lookup_errors_hide_addresses_and_program_names():
    got = _node(f"""
      const W = await import({json.dumps((JS / 'wording.js').as_uri())});
      console.log(JSON.stringify([
        "HTTPStatusError: Server error '500 Internal Server Error' for url 'https://efts.sec.gov/LATEST/search-index?q=x'",
        "SecAccessError: 오프라인 모드인데 캐시에 없음: https://api.adviserinfo.sec.gov/search/firm/1",
        "이 세션에서 쓸 수 없는 도구입니다(update_plan). 쓸 수 있는 도구: ['adviser_profile', 'trend']",
      ].map(W.errorText)));""")
    assert got[0] == got[1] == "SEC 공시 서버에서 자료를 받지 못했습니다(일시적인 접근 문제일 수 있습니다)."
    assert got[2] == "이 단계에서 쓸 수 없는 도구를 불렀습니다."


def test_codex_failures_read_without_the_api_english():
    """Codex 실행 실패 문구에는 API 의 영어 원문이 괄호로 붙는다(codex_backend.explain_failure). 화면 문장에는 보이지 않는다."""
    from diligent.codex_backend import explain_failure

    raws = [f"CodexError: Codex 실행 실패(종료 코드 1): {explain_failure(x)}" for x in (
        "You've hit your usage limit. Upgrade to Pro or try again later.", "401 Unauthorized: token expired",
        "The model 'gpt-9' does not exist or you do not have access to it.")]
    raws += ["CodexError: Codex 실행 실패(종료 코드 1): stream disconnected before completion: error sending request",
             "RuntimeError: 조사·판정 단계가 제출 없이 끝남"]
    got = _node(f"""
      const W = await import({json.dumps((JS / 'wording.js').as_uri())});
      console.log(JSON.stringify({json.dumps(raws, ensure_ascii=False)}.map(r => W.failureText(r))));""")
    texts = [g["text"] for g in got]
    assert texts[0].startswith("모델 사용 한도에 걸려") and texts[1].startswith("모델 로그인이 만료되어")
    assert texts[2].startswith("설정된 모델을 쓸 수 없어") and texts[3].startswith("외부 서버에 연결하지 못해")
    assert texts[4] == "조사·판정 단계가 제출 없이 끝남."
    assert all(not ENGLISH_WORD.search(t.replace("Codex", "")) for t in texts), texts
    assert all(g["detail"] for g in got)                                # 원문은 '자세히'에 남는다


def test_english_reasoning_summaries_never_reach_the_activity_view():
    """GPT 추론 요약('**Clarifying 13F count scope**')은 예전 실행에 thinking 으로 남아 있다: 발화로 그리지 않는다.
    새 실행의 reasoning_summary 기록은 화면이 모르는 기록이라 그리지 않는다. 한국어 발화(Claude 의 thinking 포함)는 그대로."""
    events = [
        {"t": 1, "agent": "harness", "kind": "phase", "name": "decompose", "title": "①"},
        {"t": 2, "agent": "decomposer", "kind": "thinking", "text": "**Clarifying 13F count scope**"},
        {"t": 3, "agent": "decomposer", "kind": "reasoning_summary", "text": "**Checking A1/A4/A5 persistence**"},
        {"t": 4, "agent": "decomposer", "kind": "thinking", "text": "지난 점검의 가정 번호와 맞춰 보겠습니다."},
        {"t": 5, "agent": "decomposer", "kind": "text", "text": "Submitting the assumptions now."},
        {"t": 6, "agent": "decomposer", "kind": "text", "text": "가정 7개를 제출했다."},
    ]
    got = _node(f"""
      const M = await import({json.dumps((JS / 'model.js').as_uri())});
      const phases = M.buildActivity({json.dumps(events, ensure_ascii=False)});
      console.log(JSON.stringify(phases.flatMap(p => p.items).map(x => x.text)));""")
    assert got == ["지난 점검의 가정 번호와 맞춰 보겠습니다.", "가정 7개를 제출했다."]

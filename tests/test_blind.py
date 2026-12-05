"""운용사명을 가린 실행(diligent/blind.py): 별칭으로 가리기·되돌리기, 도구 왕복(숫자는 그대로), 실행 전체(가짜 실행 계층과 가짜
Codex CLI), 누출 점검, 지난 점검·재사용에서 빼기, 화면·내보내기. 모델과 SEC 는 부르지 않는다(가상 데이터 tests/fixtures/dev_manager)."""

import asyncio
import copy
import json
import re
import shutil
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from diligent import agents, blind, report, reuse, run
from diligent.sources import FixtureSource
from diligent.tools import Investigation, ToolInputError, ToolSpec
from test_agent_design import _asm, _questions, _top, _verdict
from test_codex_backend import _backend, fake_cli  # noqa: F401 - 가짜 Codex CLI 픽스처

FX = Path(__file__).parent / "fixtures" / "dev_manager"
CIK, CRD = 9990001, 999001
MANAGER = "Sample Value Partners"
TERMS = "샘플 밸류 파트너스"  # 선정 논리에 한글로 적은 운용사명(--blind-terms 로 함께 가린다)
THESIS = ("샘플 밸류 파트너스(Sample Value Partners LLC)는 미국 대형 가치주 위탁운용사로 선정되었다. 선정 사유는 다음과 같다.\n"
          "(1) 40~60개 종목에 집중 투자하는 확신형 포트폴리오\n"
          "(3) 운용 규모가 안정적이어서 자금 유출에 따른 강제 매도 위험이 낮음\n"
          "(6) 창업자 Alex A. Sample이 직접 운용하는 안정적인 운용 인력")
QUOTE = "운용 규모가 안정적이어서 자금 유출에 따른 강제 매도 위험이 낮음"
# 가상 운용사의 신원: 모델이 보는 글에 하나도 남으면 안 된다(대소문자 무시. 'sample' 은 낱말 경계로. 번호는 앞에 글자가 붙은
# 시리즈 ID(S000999001) 속 숫자는 빼고)
IDENTITY = re.compile(r"(?<![A-Za-z])sample(?![a-z])|샘플|(?<![0-9A-Za-z])0*(?:9990001|999001)(?!\d)|801-99999"
                      r"|Alex|Casey|Riley|Jordan|SVPNX", re.I)  # SVPNX: 가상 운용사 펀드의 티커(운용사명이 들어 있지 않다)


def _identity(text: str) -> list[str]:
    return [m.group(0) for m in IDENTITY.finditer(text)]


def _akre_like() -> blind.Mask:
    m = blind.Mask("Akre Capital Management")
    m.add_firm("AKRE CAPITAL MANAGEMENT, LLC")
    m.add_id("cik", 1112520, target=True)
    m.add_id("crd", 109242, target=True)
    m.add_person("John Neff", "pm")
    m.add_person("Charles T. Akre, Jr", "pm")
    m.add_person("SABERHAGEN, THOMAS, M", "person")
    m.add_literal("801-57156", "file")
    m.add_literal("2 West Marshall Street", "address")
    return m


# ================================================================ 이름 읽기
def test_firm_stem_and_person_names():
    assert blind.firm_parts("AKRE CAPITAL MANAGEMENT, LLC") == ("AKRE", ["AKRE"])
    assert blind.firm_parts("Sample Value Partners LLC") == ("Sample", ["Sample"])
    assert blind.firm_parts("Dodge & Cox") == ("Dodge & Cox", ["Dodge", "Cox"])
    assert blind.firm_parts("T. Rowe Price Associates, Inc.") == ("T. Rowe Price", ["Rowe"])  # 'Price' 홀로는 가리지 않는다
    assert blind.parse_person("NEFF, JOHN, P") == ("JOHN", ["P"], "NEFF")  # Form ADV 표기
    assert blind.parse_person("Charles T. Akre, Jr") == ("Charles", ["T."], "Akre")
    assert blind.parse_person("AKRE CAPITAL MANAGEMENT HOLDINGS, LLC") is None  # 법인 주주
    assert blind.parse_person("Neff") is None


# ================================================================ 가리기
def test_text_masking_covers_names_ids_people_addresses_and_tickers():
    m = _akre_like()
    text = ("AKRE CAPITAL MANAGEMENT, LLC (CIK 1112520, CRD #109242, SEC 801-57156), 2 West Marshall Street. "
            "Charles T. Akre, Jr founded the firm; John Neff is CIO. Mr. Neff joined in 2009. Saberhagen, Thomas M. signs. "
            "Accession 0001112520-25-000029, https://www.sec.gov/Archives/edgar/data/1112520/000111252025000029/x.xml, "
            "www.akrecapital.com, Akre Focus Fund (AKREX), 아크레는 Akre's 운용사다.")
    out = m.text(text)
    assert not re.search(r"akre|1112520|109242|57156|neff|saberhagen|marshall", out, re.I), out
    for alias in ("운용사 A", "CIK-A", "CRD-A", "SEC 파일번호 가", "[주소 가림]", "운용역 가", "운용역 나", "인물 가",
                  "CIK-A-25-000029", "티커 가"):
        assert alias in out, alias
    assert "운용역 나 founded" in out  # 창업자 이름(운용사 이름이 든)은 사람 별칭으로
    assert "운용사 A's" in out and "아크레는" in out  # 한글 표기는 담당자가 준 말로만 가린다(아래)
    assert "아크레" not in blind.Mask("Akre Capital Management", ["아크레"]).text("아크레는 운용사다")
    # JSON 숫자: 법인 번호 키만 별칭으로, 우연히 같은 다른 숫자(주식 수 등)는 그대로
    assert json.loads(m.text(json.dumps({"shares": 109242, "cik": 1112520, "crd": "109242"}))) == \
        {"shares": 109242, "cik": "CIK-A", "crd": "CRD-A"}
    # 시리즈 ID(S + 9자리) 속 숫자는 법인 번호가 아니다
    assert blind.Mask("x").text("S000109242") == "S000109242"


def test_all_class_tickers_of_the_firms_own_fund_are_masked():
    m = _akre_like()
    rows = [{"series_name": "Akre Focus Fund", "registrant_name": "PROFESSIONALLY MANAGED PORTFOLIOS",
             "tickers": ["AKREX", "AKRIX", "AKRSX"]},
            {"series_name": "Other Growth Fund", "registrant_name": "OTHER TRUST", "tickers": ["OTGRX"]}]
    m.learn({"candidates": rows})
    out = m.obj({"candidates": rows, "classes": [{"class_id": "C000001", "ticker": "AKRIX"}],
                 "rows": [{"issuer": "MASTERCARD INC", "ticker": "MA"}]})
    assert [c["tickers"] for c in out["candidates"]] == [["티커 가", "티커 나", "티커 다"], ["OTGRX"]]
    assert out["classes"][0]["ticker"] == "티커 나"  # 펀드 성과 자료의 클래스 티커 칸(보유 종목 티커와 같은 키)
    assert out["rows"][0] == {"issuer": "MASTERCARD INC", "ticker": "MA"}  # 보유 종목은 그대로
    assert m.unmask_args({"series": "티커 다"}) == {"series": "AKRSX"}
    # 누출 점검은 근거 자료(운용사 펀드 검색)에서 티커를 다시 뽑아, 가리지 않은 티커를 찾는다
    doc = {"result": {"blind": {"enabled": True, "aliases": []}, "input": {"manager": "Akre Capital Management"},
                      "evidence": [{"type": "fund_search", "data": {"candidates": rows}}]},
           "events": [{"kind": "model_input", "part": "prompt", "text": "운용사 A"},
                      {"kind": "tool_result", "tool": "fund_flows_search", "ok": True, "output": {"candidates": rows[:1]}},
                      {"kind": "tool_result", "tool": "fund_flows", "ok": True, "output": {"classes": [{"ticker": "AKRSX"}]}}]}
    scan = blind.scan_leaks(doc)
    assert scan["pass"] is False and {x["text"] for x in scan["leaks"] if x["kind"] == "ticker"} >= {"AKRIX", "AKRSX"}


def test_ordinary_lowercase_words_and_holdings_are_left_alone():
    m = blind.Mask(MANAGER)
    assert m.text("a sample of 40 stocks") == "a sample of 40 stocks"  # 전부 소문자인 보통 낱말
    assert m.text("SAMPLE VALUE PARTNERS LLC") == "운용사 A VALUE PARTNERS LLC"
    out = m.obj({"issuer": "SAMPLE HOLDINGS INC", "cusip": "123456789", "name": "Sample Value", "value_usd": 9990001,
                 "rows": [{"issuer": "SAMPLE CORP", "weight": 0.1}]})
    assert out == {"issuer": "SAMPLE HOLDINGS INC", "cusip": "123456789", "name": "운용사 A Value", "value_usd": 9990001,
                   "rows": [{"issuer": "SAMPLE CORP", "weight": 0.1}]}


def test_aliases_round_trip_back_to_real_values():
    m = _akre_like()
    m.text("AKREX")  # 티커는 처음 볼 때 별칭을 얻는다
    assert m.unmask_args({"cik": "CIK-A", "crd": "CRD-A", "period_old": "2025-06-30"}) == \
        {"cik": 1112520, "crd": 109242, "period_old": "2025-06-30"}
    assert m.unmask_args({"name": "운용사 A"}) == {"name": "Akre Capital Management"}  # 운용사 검색: 입력한 이름
    assert m.unmask_args({"name": "운용사 A Focus"}) == {"name": "Akre Focus"}
    assert m.unmask_args({"series": "티커 가"}) == {"series": "AKREX"}
    assert m.unmask_args({"cik": 1112520}) == {"cik": 1112520}  # 숫자는 그대로(도구가 이번 실행에서 나온 번호인지 본다)
    for alias in ("운용역 가", "CIK-A", "SEC 파일번호 가"):
        assert m.text(m.unmask_text(alias)) == alias
    with pytest.raises(ToolInputError, match="CIK-A"):
        m.unmask_args({"cik": "CIK-Q"})
    schema = blind.blind_schema({"type": "object", "properties": {"cik": {"type": "integer"}, "n": {"type": "integer"}}})
    assert schema["properties"]["cik"]["type"] == ["string", "integer"] and schema["properties"]["n"] == {"type": "integer"}


def test_tool_errors_are_masked_and_keep_their_kind():
    m = _akre_like()

    def bad_input(a):
        raise ToolInputError("AKRE CAPITAL MANAGEMENT LLC(CIK 1112520)와 다른 법인이 함께 나왔습니다.")

    def bad_data(a):
        raise RuntimeError("https://www.sec.gov/cgi-bin/browse-edgar?CIK=1112520 응답 없음")

    with pytest.raises(ToolInputError) as e:
        m.wrap_tool(ToolSpec("lookup", "조회", {"type": "object"}, bad_input)).handler({})
    assert str(e.value) == "운용사 A CAPITAL MANAGEMENT LLC(CIK-A)와 다른 법인이 함께 나왔습니다."
    with pytest.raises(RuntimeError) as e:
        m.wrap_tool(ToolSpec("lookup", "조회", {"type": "object"}, bad_data)).handler({})
    assert "1112520" not in str(e.value) and "[주소 가림]" in str(e.value)


# ================================================================ 도구 왕복(가상 데이터)
def _numbers(v, key=None, out=None):
    out = [] if out is None else out
    if isinstance(v, dict):
        for k, x in v.items():
            _numbers(x, k, out)
    elif isinstance(v, list):
        for x in v:
            _numbers(x, key, out)
    elif isinstance(v, (int, float)) and not isinstance(v, bool) and key not in blind.ID_KEYS:
        out.append((key, v))
    return out


def test_fixture_tools_take_aliases_and_return_the_same_numbers():
    plain = Investigation(source=FixtureSource(FX), manager_query=MANAGER, thesis=THESIS)
    masked_inv = Investigation(source=FixtureSource(FX), manager_query=MANAGER, thesis=THESIS)
    m = blind.prepare(masked_inv, [TERMS])
    assert masked_inv.thesis.startswith("운용사 A(운용사 A Value Partners LLC)는") and "운용역 가이" in masked_inv.thesis
    assert masked_inv.runs_dirs == () and m.original_thesis == THESIS
    p = {t.name: t for t in plain.specs("investigator")}
    b = {t.name: m.wrap_tool(t) for t in masked_inv.specs("investigator")}
    p["search_manager"].handler({"name": MANAGER})
    found = b["search_manager"].handler({"name": "운용사 A"})
    assert found["edgar_entities"][0]["cik"] == "CIK-A" and found["iapd_firms"][0]["crd"] == "CRD-A"
    calls = [("list_quarters", {"cik": CIK}), ("compare_quarters", {"cik": CIK, "period_old": "2026-03-31", "period_new": "2026-06-30"}),
             ("trend", {"cik": CIK, "n_quarters": 4}), ("form_adv", {"crd": CRD, "cik": CIK}), ("adv_brochure", {"crd": CRD}),
             ("fund_flows_search", {"name": "Sample Value"})]
    alias = {"cik": "CIK-A", "crd": "CRD-A", "name": "운용사 A Value"}
    for name, args in calls:
        real = p[name].handler(args)
        hidden = b[name].handler({k: alias.get(k, v) for k, v in args.items()})
        assert _numbers(hidden) == _numbers(real), name  # 숫자는 하나도 바뀌지 않는다
        assert not _identity(json.dumps(hidden, ensure_ascii=False)), (name, _identity(json.dumps(hidden, ensure_ascii=False)))
    brochure = b["adv_brochure"].handler({"crd": "CRD-A"})
    assert [x["name"] for x in brochure["key_personnel"]] == ["운용역 가", "운용역 나"]
    assert "운용역 다, a portfolio manager, left the firm" in brochure["material_changes"]


# ================================================================ 실행 전체(가짜 실행 계층)
class ScriptedSession:
    def __init__(self, agent, tools, emit, steps):
        self.agent, self.tools, self.emit, self.steps = agent, {t.name: t for t in tools}, emit, list(steps)

    async def send(self, prompt, done=None, nudge="", max_nudges=2):
        self.steps.pop(0)(self, prompt)

    def say(self, text):
        self.emit(self.agent, "text", text=text)

    def call(self, name, args):
        self.emit(self.agent, "tool_call", tool=name, input=args)
        out = self.tools[name].handler(args)
        self.emit(self.agent, "tool_result", tool=name, ok=True, ms=0, output=out)
        return out


class ScriptedBackend:
    name, model = "scripted", "scripted-model"

    def __init__(self, steps):
        self.steps, self.prompts, self.systems, self.schemas = steps, [], [], {}

    @asynccontextmanager
    async def session(self, *, agent, system, tools, emit, max_turns=40):
        self.systems.append(system)
        self.schemas.update({t.name: t.schema for t in tools})
        s = ScriptedSession(agent, tools, emit, self.steps[agent])
        original = s.send

        async def send(prompt, **kw):
            self.prompts.append((agent, prompt))
            await original(prompt, **kw)
        s.send = send
        yield s


def _decompose(s, prompt):
    s.call("submit_assumptions", {"assumptions": _asm(), "thesis_bias_flags": [
        {"bias": "overconfidence", "quote": QUOTE, "why": "기준 없이 단정한다.", "question": "운용 규모가 얼마나 줄면 판단을 바꾸겠는가?"},
        {"bias": "representativeness", "quote": "운용사 A(운용사 A Value Partners LLC)는 미국 대형 가치주 위탁운용사로", "why": "이름값에 기댄다.",
         "question": "이름을 지우면 무엇이 남는가?"}]})
    s.say("가정 4개를 제출했다.")


def _investigate(s, prompt):
    s.say("조사 계획: 운용사 A의 종목 수(A1)와 순매도(A2)부터 확인한다.")
    found = s.call("search_manager", {"name": "운용사 A"})
    cik, crd = found["edgar_entities"][0]["cik"], found["iapd_firms"][0]["crd"]
    args = {"cik": cik, "period_old": "2026-03-31", "period_new": "2026-06-30", "crd": crd}
    s.call("adv_brochure", {"crd": crd})
    s.checks = s.call("evaluate_assumptions", args)["checks"]
    signals = s.call("screen_signals", args)["signals"]
    js = [{"signal_id": x["id"], "assumption_ids": ["A1"], "label": "CONTRADICTS", "magnitude": 0.5, "confidence": 0.6,
           "rationale": "운용사 A의 공시로 본 사유", "evidence_ids": x["evidence_ids"]} for x in signals]
    s.call("submit_assessment", {"judgments": js, "investigation_summary": "요약"})
    s.signals = signals


def _redteam(s, prompt):
    s.say("검증 계획: 근거부터 다시 본다.")
    judged = json.loads(prompt.split("[검증 대상 신호]\n")[1].split("\n\n[")[0])
    s.call("submit_verdicts", {"verdicts": [_verdict(x["id"], "UPHOLD", x["evidence_ids"]) for x in judged]})


def _brief(s, prompt):
    a1 = next(c for c in s.checks if c["assumption_id"] == "A1")
    eid = a1["evidence_ids"][0]
    status = [{"assumption_id": a, "status": st, "summary": f"보유 종목 수는 {int(a1['value'])}개다." if a == "A1" else "설명이다.",
               "evidence_ids": [eid]} for a, st in (("A1", "BROKEN"), ("A2", "WEAKENED"), ("A3", "BROKEN"), ("A4", "UNVERIFIABLE"))]
    s.call("submit_brief", {
        "overall": {"recommendation": "WATCH", "headline": "운용사 A의 종목 수가 기준을 넘어 관찰대상 편입 검토를 권고한다.",
                    "summary": "운용역 가가 이끄는 운용사 A의 종목 수가 기준을 벗어났다.",
                    # 권고 기준표로는 심층 점검(중요도 4 이상 훼손): 한 단계 낮춘 이유를 남긴다(diligent/guardrails.py)
                    "rule_deviation_reason": "훼손된 가정이 운용사 전체 값이라 위탁 계좌 자료를 받기 전까지 관찰로 둔다."},
        "assumption_status": status, "top_signals": [_top(x) for x in s.signals], "discarded": [],
        "changes_since_last": [], "ddq_questions": _questions()})


def _blind_run(tmp_path, monkeypatch, *extra):
    monkeypatch.chdir(tmp_path)  # demo_runs 가 없는 곳에서
    backend = ScriptedBackend({"decomposer": [_decompose], "investigator": [_investigate, _brief], "redteam": [_redteam]})
    result = run.main(["--source", "fixture", "--fixture-dir", str(FX), "--manager", MANAGER, "--thesis", THESIS,
                       "--manager-cik", str(CIK), "--manager-crd", str(CRD),  # 화면의 운용사 목록에서 고른 것과 같다
                       "--out", str(tmp_path / "runs"), "--blind", "--blind-terms", TERMS, *extra], backend=backend)
    doc = json.loads((tmp_path / "runs" / f"{result['run_id']}.json").read_text(encoding="utf-8"))
    return result, doc, backend


def test_blind_run_hides_identity_from_every_model_input_and_records_the_alias_map(tmp_path, monkeypatch):
    result, doc, backend = _blind_run(tmp_path, monkeypatch)
    assert result["status"] == "completed", result["error"]
    # 모델이 받은 글: 시스템 지시문, 도구 설명, 요청 글(분해·조사·반대 측·브리프)
    assert [a for a, _ in backend.prompts] == ["decomposer", "investigator", "redteam", "investigator"]
    for agent, prompt in backend.prompts:
        assert not _identity(str(prompt)), (agent, _identity(str(prompt)))
    assert all(isinstance(p, agents.Prompt) for _, p in backend.prompts)  # Codex 경로가 쓰는 지시문 구분은 그대로
    assert "[담당자가 고른 법인] CIK-A · CRD-A" in backend.prompts[1][1] and "[대상 운용사] 운용사 A Value Partners" in backend.prompts[1][1]
    assert "CIK-A" in backend.prompts[2][1] and "CRD-A" in backend.prompts[2][1]  # 반대 측의 조사 대상
    assert backend.schemas["list_quarters"]["properties"]["cik"]["type"] == ["string", "integer"]
    for e in doc["events"]:  # 모델이 본 도구 결과·반려 문구
        if e["kind"] == "tool_result":
            assert not _identity(json.dumps(e.get("output") or e.get("error"), ensure_ascii=False)), e["tool"]
    # 판단은 그대로 돈다: 가린 선정 논리의 인용 검증, 숫자 대조
    assert [f["quote"] for f in result["thesis_bias_flags"]][0] == QUOTE
    g = result["grounding"]
    assert g["pass"] is True and g["numbers_checked"] >= 1
    assert result["brief"]["overall"]["summary"] == "운용역 가가 이끄는 운용사 A의 종목 수가 기준을 벗어났다."  # 모델이 쓴 그대로
    # 실행 결과: 가린 실행 표시, 별칭표(사람이 되돌릴 수 있게), 선정 논리 원문, 누출 점검
    b = result["blind"]
    assert b["enabled"] is True and b["original_thesis"] == THESIS and result["input"]["thesis"].startswith("운용사 A(")
    table = {a["alias"]: a["real"] for a in b["aliases"]}
    assert table["운용사 A"] == MANAGER and table["CIK-A"] == str(CIK) and table["CRD-A"] == str(CRD)
    assert table["운용역 가"] == "Alex A. Sample" and table["SEC 파일번호 가"] == "801-99999"
    assert b["leak_scan"]["pass"] is True and b["leak_scan"]["leak_count"] == 0 and b["leak_scan"]["model_inputs"] >= 7
    assert result["previous_review"] is None
    assert run.verify_integrity(doc["events"], doc["result"]["integrity"]) is True


def test_leak_scan_reads_a_saved_run_and_catches_planted_leaks(tmp_path, monkeypatch):
    _, doc, _ = _blind_run(tmp_path, monkeypatch)
    clean = blind.scan_leaks(doc)
    assert clean["pass"] is True and clean["terms"]["ids"] >= 2 and clean["terms"]["people"] >= 3
    # 도구 결과에 실제 이름·번호를 심으면 찾는다(별칭표와 따로 근거 자료에서 다시 뽑은 말로)
    leaked = copy.deepcopy(doc)
    leaked["result"]["blind"]["aliases"] = []  # 별칭표 없이도 근거 자료에서 찾는다
    out = next(e for e in leaked["events"] if e["kind"] == "tool_result" and e["tool"] == "adv_brochure")["output"]
    out["note"] += " SAMPLE VALUE PARTNERS LLC, CRD 999001, Casey C. Sample"
    prompt = next(e for e in leaked["events"] if e["kind"] == "model_input" and e["part"] == "prompt")
    prompt["text"] += '\n{"cik": 9990001}'
    scan = blind.scan_leaks(leaked)
    assert scan["pass"] is False and scan["leak_count"] >= 4
    assert {x["kind"] for x in scan["leaks"]} >= {"firm", "id", "person"}
    # 모델이 쓴 글의 실제 이름은 누출이 아니라 '알아본 흔적'으로 센다
    guessed = copy.deepcopy(doc)
    guessed["events"].append({"t": 0, "agent": "investigator", "kind": "text", "text": "운용사 A는 Sample Value Partners로 보인다."})
    scan = blind.scan_leaks(guessed)
    assert scan["pass"] is True and scan["model_mention_count"] == 1
    assert "모델이 쓴 글의 실제 이름 1건" in blind.leak_summary(scan)
    # 블라인드가 아닌 실행은 점검할 수 없다고 알린다
    plain = {"result": {"input": {"manager": MANAGER}}, "events": [{"kind": "tool_result", "ok": True, "output": {}}]}
    assert blind.scan_leaks(plain)["pass"] is False and blind.scan_leaks(plain)["note"]


def test_blind_runs_are_neither_reused_nor_read_as_previous_reviews(tmp_path, monkeypatch):
    _, doc, _ = _blind_run(tmp_path, monkeypatch)
    assert reuse.summarize(doc)["reusable"] is False
    assert reuse.summarize({**doc, "result": {k: v for k, v in doc["result"].items() if k != "blind"}})["reusable"] is True  # 대조군

    def previous():
        inv = Investigation(source=FixtureSource(FX), manager_query=MANAGER, thesis=THESIS, runs_dirs=(tmp_path / "runs",))
        return [r["run_id"] for r in inv._previous_runs(CIK)]
    assert previous() == []
    plain = {**doc, "result": {**{k: v for k, v in doc["result"].items() if k != "blind"}, "run_id": "plain"}}
    (tmp_path / "runs" / "plain.json").write_text(json.dumps(plain, ensure_ascii=False), encoding="utf-8")
    assert previous() == ["plain"]  # 같은 문서라도 가린 실행이 아니면 지난 점검으로 읽힌다(대조군)


def test_leak_scan_script_and_case_file_options(tmp_path, monkeypatch, capsys):
    import importlib.util
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("blind_leak_scan", root / "scripts" / "blind_leak_scan.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    _, doc, _ = _blind_run(tmp_path, monkeypatch)
    path = tmp_path / "runs" / f"{doc['result']['run_id']}.json"
    assert script.main([str(path)]) == 0 and "누출 없음" in capsys.readouterr().out
    assert script.main([str(path), "--terms", "가치주"]) == 1  # 선정 논리에 있는 말을 더하면 찾는다
    assert "누출 [firm] '가치주'" in capsys.readouterr().out
    spec = importlib.util.spec_from_file_location("run_cases", root / "scripts" / "run_cases.py")
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)
    _, args = cases._case_args({"manager": "Akre Capital Management", "blind": True}, {"id": "x", "blind_terms": ["아크레", "AKREX"]})
    assert args[-3:] == ["--blind", "--blind-terms", "아크레,AKREX"]
    s = cases.summarize_run(doc)["blind"]
    assert s == {"leak_pass": True, "leaks": 0, "model_mentions": 0, "aliases": len(doc["result"]["blind"]["aliases"])}


def test_blind_is_manager_mode_only(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        run.main(["--mode", "fund", "--source", "fixture", "--fund", "SVPFX", "--blind"], backend=ScriptedBackend({}))
    assert "운용사 모드에서만" in capsys.readouterr().err


def test_exports_and_screen_model_handle_a_blind_run(tmp_path, monkeypatch):
    _, doc, _ = _blind_run(tmp_path, monkeypatch)
    for kind in ("docx", "xlsx"):
        body, name, _, _ = report.export(doc, kind)
        assert body and name.endswith(kind)
    node = shutil.which("node")
    js = Path(__file__).resolve().parent.parent / "web" / "assets" / "js" / "model.js"
    if not node or not js.exists():
        pytest.skip("node 또는 web 화면이 없음")
    path = tmp_path / "doc.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    script = (f"import {{ buildModel }} from {json.dumps(js.as_uri())};\n"
              f"import {{ readFileSync }} from 'node:fs';\n"
              f"const m = buildModel(JSON.parse(readFileSync({json.dumps(str(path))}, 'utf8')));\n"
              "console.log(JSON.stringify({ blind: m.blind, rec: m.recommendation, n: m.assumptions.length }));")
    out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout)
    assert got["rec"] == "WATCH" and got["n"] == 4
    assert got["blind"]["leakPass"] is True and {"alias": "운용사 A", "real": MANAGER} in got["blind"]["aliases"]


# ================================================================ 가짜 Codex CLI(MCP 다리)를 거친 왕복
def test_blind_session_through_the_codex_bridge(fake_cli, tmp_path):  # noqa: F811
    fake_cli.scenario([[
        {"call": "search_manager", "args": {"name": "운용사 A"}},
        {"call": "list_quarters", "args": {"cik": "CIK-A"}},
        {"call": "adv_brochure", "args": {"crd": "CRD-A"}},
        {"call": "list_quarters", "args": {"cik": "CIK-Z"}},
        {"say": "조사 계획: 운용사 A의 13F 분기부터 본다."}]])
    inv = Investigation(source=FixtureSource(FX), manager_query=MANAGER, thesis=THESIS)
    backend = blind.BlindBackend(_backend(fake_cli, tmp_path), blind.prepare(inv, [TERMS]))
    events = []

    async def go():
        async with backend.session(agent="investigator", system=agents.SYSTEMS["manager"]["investigator"],
                                   tools=inv.specs("investigator"), emit=lambda a, k, **d: events.append({"agent": a, "kind": k, **d}),
                                   max_turns=10) as s:
            await s.send(agents.prompt_investigate(inv))

    asyncio.run(go())
    (call,) = fake_cli.log()
    assert not _identity(call["stdin"]) and "운용사 A" in call["stdin"]  # Codex 에 표준 입력으로 간 요청 글
    results = [e for e in events if e["kind"] == "tool_result"]
    assert [(e["tool"], e["ok"]) for e in results] == [("search_manager", True), ("list_quarters", True),
                                                       ("adv_brochure", True), ("list_quarters", False)]
    assert results[1]["output"]["quarters"][0]["accession"].startswith("CIK-A-")  # 별칭으로 부른 조회가 실제 자료를 읽었다
    assert "CIK-A)을 그대로" in results[3]["error"]
    for e in results:
        assert not _identity(json.dumps(e.get("output") or e.get("error"), ensure_ascii=False)), e["tool"]
    assert blind.scan_leaks({"result": {"blind": {"aliases": backend.mask.record()}, "input": {"manager": MANAGER}},
                             "events": events})["pass"] is True


def test_lookalike_firm_names_are_masked_so_the_hidden_name_cannot_be_guessed():
    # 사후 적중 시험 시범(Brown Capital 가림 실행): 운용사 검색의 다른 법인 'BROWNING CAPITAL MANAGEMENT LLC' 가 그대로 보였다
    m = blind.Mask("Brown Capital Management")
    assert m.text("BROWNING CAPITAL MANAGEMENT LLC") == "비슷한 이름 CAPITAL MANAGEMENT LLC"
    assert m.text("BROWN CAPITAL MANAGEMENT, LLC") == "운용사 A CAPITAL MANAGEMENT, LLC"
    assert m.text("a brownish tint") == "a brownish tint"  # 전부 소문자인 보통 낱말
    out = m.obj({"other_firms": [{"name": "BROWNING CAPITAL MANAGEMENT LLC"}], "rows": [{"issuer": "BROWNSTONE INC"}]})
    assert out == {"other_firms": [{"name": "비슷한 이름 CAPITAL MANAGEMENT LLC"}], "rows": [{"issuer": "BROWNSTONE INC"}]}
    assert ("firm", "BROWNING") in m.find("BROWNING CAPITAL")  # 누출 점검도 같은 규칙으로 잡는다

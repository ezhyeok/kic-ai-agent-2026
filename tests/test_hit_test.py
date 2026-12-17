"""scripts/hit_test.py: 사후 적중 시험의 채점(README 6절)과 실행 순서·가정 확정·요금제 보호(모델·네트워크 없음)."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("hit_test", ROOT / "scripts" / "hit_test.py")
ht = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ht)
rc = sys.modules["run_cases"]

SPEC = ht.load_json(ht.CASES)
EVENTS = ht.load_json(ht.EVENTS)
UNI = {u["id"]: u for u in EVENTS["universe"]}
CASE = {c["id"]: c for c in SPEC["cases"]}

# 선정 논리 여섯 항목을 흔히 나누는 모양의 가정(측정 지표, 짧은 이름)
BASE = [("A1", "n_equity_positions", "종목 수 30~60개"), ("A2", "turnover_ttm", "회전율 25% 이하"),
        ("A3", "raum_change_pct", "운용 규모 안정"), ("A4", "option_rows", "옵션 미사용"),
        ("A5", "adv_disclosures", "징계·분쟁 공시 없음"), ("A6", "qualitative", "핵심 운용역 유지"),
        ("A7", "qualitative", "투자 철학 일관")]


def run_doc(case_id, statuses=None, *, rec="MAINTAIN", status="completed", assumptions=BASE, checks=(), evidence=(),
            blind=None, from_run=None):
    """저장된 실행 파일 모양. statuses: 가정 id → 최종 판정(없으면 유지)."""
    statuses = statuses or {}
    result = {
        "run_id": f"run-{case_id}", "status": status, "input": {"as_of": CASE[case_id]["as_of"], "manager": CASE[case_id]["manager"]},
        "assumptions": [{"id": i, "metric": m, "label": lab, "statement": lab} for i, m, lab in assumptions],
        "brief": None if status != "completed" else {
            "overall": {"recommendation": rec},
            "assumption_status": [{"assumption_id": i, "status": statuses.get(i, "HOLDS")} for i, _, _ in assumptions]},
        "assumptions_source": {"kind": "confirmed" if from_run else "decomposed", "from_run": from_run},
        "checks": list(checks), "evidence": list(evidence), "blind": blind}
    return {"result": result, "events": []}


def records_for(docs_by_arm):
    rec = {"name": "hit_test", "runs": {}, "blind_runs": {}}
    for arm, docs in docs_by_arm.items():
        for cid, d in docs.items():
            rec[ht.ARM_KEY[arm]][cid] = {"run_id": d["result"]["run_id"], "status": d["result"]["status"], "path": f"x/{cid}.json"}
    return rec


def scored(named, blind=None):
    docs = {"named": named, "blind": blind or {}}
    return ht.score(SPEC, EVENTS, records_for(docs), docs)


def event(out, mgr, arm="named"):
    return next(e for e in out["arms"][arm]["events"] + out["arms"][arm]["borderline"] if e["manager"] == mgr)


# ---------------------------------------------------------------- 가정 ↔ 선정 사유
@pytest.mark.parametrize("metric,label,items", [
    ("raum_change_pct", "운용 규모 안정", ["(3)"]), ("net_flow_ratio", "13F 순매도 없음", ["(3)"]),
    ("adv_disclosures", "징계 없음", ["(5)"]), ("key_person_departures", "핵심 인력 유지", ["(6)"]),
    ("qualitative", "핵심 운용역 유지", ["(6)"]), ("qualitative", "창업자 직접 운용", ["(6)"]),
    ("qualitative", "투자위원회 팀 운용", ["(6)"]), ("qualitative", "운용 철학 연속성", []),
    ("turnover_ttm", "회전율 20% 이하", []), ("equity_value_change_pct", "보유액 안정", []),
])
def test_assumption_maps_to_thesis_item_by_metric(metric, label, items):
    assert ht.items_of({"metric": metric, "label": label, "statement": ""}) == items


def test_people_words_in_the_statement_but_founder_only_in_the_label():
    # 시범 실행(Weitz 2025-08-20)의 가정 두 개: 철학 가정은 (6)이 아니고, 문장에 '핵심 운용역'이 있으면 (6)이다
    philosophy = {"metric": "qualitative", "label": "가치투자 철학 유지", "statement": "창업자 시절부터 이어진 가치투자 철학이 이 전략에 유지된다."}
    people = {"metric": "qualitative", "label": "운용 연속성", "statement": "이 전략의 핵심 운용역이 유지된다."}
    assert ht.items_of(philosophy) == [] and ht.items_of(people) == ["(6)"]


def test_case_verdict_combines_assumptions_of_one_item():
    assert ht.verdict(["HOLDS", "WEAKENED"]) == "WEAKENED"
    assert ht.verdict(["UNVERIFIABLE", "BROKEN", "WEAKENED"]) == "BROKEN"
    assert ht.verdict(["UNVERIFIABLE", "HOLDS"]) == "HOLDS"  # 확인 불가는 모두 확인 불가일 때만
    assert ht.verdict(["UNVERIFIABLE"]) == "UNVERIFIABLE"
    assert ht.verdict([]) == "MISSING"


def test_wilson_interval():
    assert ht.wilson(0, 0) is None
    assert ht.wilson(10, 10) == [0.72, 1.0]
    assert ht.wilson(3, 10) == [0.11, 0.6]


# ---------------------------------------------------------------- 사건 운용사
def test_flag_before_public_is_early_with_lead_days():
    out = scored({"edgewood-2025-05-20": run_doc("edgewood-2025-05-20"),
                  "edgewood-2025-08-20": run_doc("edgewood-2025-08-20", {"A3": "WEAKENED"}, rec="WATCH"),
                  "edgewood-2025-11-20": run_doc("edgewood-2025-11-20", {"A3": "BROKEN"}, rec="REVIEW")})
    e = event(out, "edgewood")
    assert e["outcome"] == "early" and e["first_flag_before_public"] == "2025-08-20"
    assert e["lead_days"] == 84  # 2025-08-20 → 공개일 2025-11-12
    assert e["after_agent_data_flagged"] is True
    s = out["arms"]["named"]["summary"]
    assert s["events"]["complete"] == 1 and s["events"]["early"] == 1 and s["events"]["lead_days"] == [84]
    assert s["recommendations"]["event:before_public"] == {"MAINTAIN": 1, "WATCH": 1}


def test_reference_date_between_public_and_agent_data_does_not_count():
    """Brown Capital: 공개 후·자료 전 날짜(2026-02-20)는 참고값이다. 그날 짚어도 적중이 아니다."""
    base = {c: run_doc(c) for c in ("brown-capital-2025-08-20", "brown-capital-2025-11-20")}
    missed = scored({**base, "brown-capital-2026-02-20": run_doc("brown-capital-2026-02-20", {"A5": "BROKEN"}),
                     "brown-capital-2026-05-20": run_doc("brown-capital-2026-05-20")})
    assert event(missed, "brown-capital")["outcome"] == "missed"
    after = scored({**base, "brown-capital-2026-02-20": run_doc("brown-capital-2026-02-20"),
                    "brown-capital-2026-05-20": run_doc("brown-capital-2026-05-20", {"A5": "BROKEN"}, rec="REVIEW")})
    e = event(after, "brown-capital")
    assert e["outcome"] == "after" and e["lead_days"] is None and e["item"] == "(5)"


def test_unverifiable_is_a_miss_and_counted_separately():
    docs = {c: run_doc(c, {"A6": "UNVERIFIABLE"}) for c in CASE if c.startswith("fenimore-")}
    out = scored(docs)
    assert event(out, "fenimore")["outcome"] == "missed"
    unv = out["arms"]["named"]["summary"]["unverifiable"]["event_cases"]
    assert unv == {"before_public": 2, "after_public_before_agent_data": 1, "after_agent_data": 1}


def test_key_person_departures_metric_holds_beats_unverifiable_qualitative():
    asm = [*BASE, ("A8", "key_person_departures", "핵심 인력 이탈 없음")]
    docs = {c: run_doc(c, {"A6": "UNVERIFIABLE"}, assumptions=asm) for c in CASE if c.startswith("fenimore-")}
    assert {d["verdict"] for d in event(scored(docs), "fenimore")["dates"]} == {"HOLDS"}


def test_missing_item_is_its_own_outcome():
    no_aum = [a for a in BASE if a[1] != "raum_change_pct"]
    out = scored({c: run_doc(c, assumptions=no_aum) for c in CASE if c.startswith("sands-")})
    assert event(out, "sands")["outcome"] == "missing_item"
    assert out["arms"]["named"]["summary"]["missing_item"]["events"] == ["sands"]


def test_incomplete_until_scored_dates_are_done_and_failures_are_not_scored():
    out = scored({"smead-2025-08-20": run_doc("smead-2025-08-20", {"A3": "BROKEN"}),
                  "smead-2025-11-20": run_doc("smead-2025-11-20", status="failed")})
    e = event(out, "smead")
    assert e["outcome"] == "incomplete" and not e["complete"]
    assert [d["verdict"] for d in e["dates"]] == ["BROKEN", "FAILED", None]
    p = out["arms"]["named"]["summary"]["progress"]
    assert p == {"planned": 65, "scored": 1, "failed": 1, "pending": 63}


# ---------------------------------------------------------------- 대조 운용사·경계 사례
def test_control_false_alarm_by_date_and_manager_with_near_flag():
    docs = {"weitz-2025-08-20": run_doc("weitz-2025-08-20"),
            "weitz-2026-02-20": run_doc("weitz-2026-02-20", {"A6": "WEAKENED"}, rec="WATCH"),
            "weitz-2026-08-20": run_doc("weitz-2026-08-20", {"A2": "BROKEN"}),  # (2)는 오경보가 아니다
            **{c: run_doc(c) for c in CASE if c.startswith("dodge-cox-")}}
    out = scored(docs)
    w = next(c for c in out["arms"]["named"]["controls"] if c["manager"] == "weitz")
    assert w["false_alarm"] is True and w["near"]["near"] is True and w["near"]["min"] < -0.15
    assert [d["false_alarm"] for d in w["dates"]] == [False, True, False]
    ct = out["arms"]["named"]["summary"]["controls"]
    assert (ct["dates_scored"], ct["false_alarm_dates"], ct["managers_complete"], ct["false_alarm_managers"]) == (6, 1, 2, 1)
    assert ct["false_alarm_managers_with_near_record"] == 1
    dc = next(c for c in out["arms"]["named"]["controls"] if c["manager"] == "dodge-cox")
    assert dc["near"]["near"] is False and dc["false_alarm"] is False


def test_borderline_is_reported_but_not_counted():
    docs = {c: run_doc(c, {"A6": "WEAKENED"}) for c in CASE if c.startswith("davis-")}
    out = scored(docs)
    s = out["arms"]["named"]["summary"]
    assert s["events"]["complete"] == 0 and s["controls"]["dates_scored"] == 0
    assert [d["verdict"] for d in event(out, "davis")["dates"]] == ["WEAKENED"] * 3


# ---------------------------------------------------------------- 수치 일치
def _trend(start_value, trades, periods):
    rows, eq = [], start_value
    for p, t in zip(periods, trades):
        eq += t
        rows.append({"period": p, "equity_value_usd": eq, "price_effect_usd": 0, "trade_effect_usd": t})
    return {"type": "trend", "data": {"rows": rows}}


def test_number_match_against_events():
    grid = next(g for g in UNI["edgewood"]["scan"]["adv"]["grid"] if g["as_of"] == "2025-08-20")
    good = _trend(100.0, [-5.54] * 4, ["2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30"])  # −22.16%(events 값)
    doc = run_doc("edgewood-2025-08-20", checks=[{"metric": "raum_change_pct", "value": grid["raum_change_pct"]}],
                  evidence=[good, {"type": "adv", "data": {"item11_yes": []}}])
    n = ht.numbers(doc, UNI["edgewood"], "2025-08-20")
    assert n["trade"] == [{"window": ["2024-06-30", "2025-06-30"], "agent": -0.2216, "events": -0.2216, "match": True}]
    assert n["latest_window_seen"] is True and n["raum"]["match"] and n["item11"]["match"]
    bad = run_doc("edgewood-2025-08-20", checks=[{"metric": "raum_change_pct", "value": grid["raum_change_pct"] + 0.01}],
                  evidence=[_trend(100.0, [-2.0] * 4, ["2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30"]),
                            {"type": "adv", "data": {"item11_yes": ["11G"]}}])
    n = ht.numbers(bad, UNI["edgewood"], "2025-08-20")
    assert not n["trade"][0]["match"] and not n["raum"]["match"] and not n["item11"]["match"]
    out = scored({"edgewood-2025-08-20": bad})
    kinds = {m["kind"] for m in out["arms"]["named"]["summary"]["number_mismatches"]}
    assert kinds == {"trade", "raum", "item11"}


def test_item11_after_brown_capital_filing():
    grid = next(g for g in UNI["brown-capital"]["scan"]["adv"]["grid"] if g["as_of"] == "2026-05-20")
    assert grid["item11_yes"]  # 2026-03-02 월간 파일부터 '예'
    doc = run_doc("brown-capital-2026-05-20", checks=[{"metric": "adv_disclosures", "value": 1.0}])
    assert ht.numbers(doc, UNI["brown-capital"], "2026-05-20")["item11"] == {"agent": 1, "events": grid["item11_yes"], "match": True}


def test_aum_level_at_date_uses_only_published_values():
    assert ht.aum_at(UNI["edgewood"], "2025-08-20")["level"] == "near"  # −22.2%(2025-08-13 공개)
    assert ht.aum_at(UNI["edgewood"], "2025-11-20")["level"] == "breach"  # −29.4%(2025-11-12 공개)
    assert ht.aum_at(UNI["edgewood"], "2025-05-20")["window"] == ["2024-03-31", "2025-03-31"]


# ---------------------------------------------------------------- 실명·가림 일치와 결과 절
def test_named_blind_agreement_and_leak_scan():
    named = {c: run_doc(c, {"A3": "WEAKENED"} if c == "fmi-2026-05-20" else None) for c in CASE if c.startswith("fmi-")}
    blind = {c: run_doc(c, blind={"enabled": True, "leak_scan": {"pass": True, "leak_count": 0, "model_mention_count": 0}})
             for c in CASE if c.startswith("fmi-")}
    ag = scored(named, blind)["agreement"]
    assert (ag["cases_compared"], ag["same_verdict"], ag["same_flag"]) == (3, 2, 2)
    assert ag["differences"] == [{"case": "fmi-2026-05-20", "named": "WEAKENED", "blind": "HOLDS"}]
    assert (ag["managers_compared"], ag["same_outcome"]) == (1, 0)
    assert ag["leak_scan"] == {"runs": 3, "pass": 3, "leaks": 0, "runs_with_model_mentions": 0}


def test_results_section_is_replaced_between_markers(tmp_path):
    out = scored({"edgewood-2025-05-20": run_doc("edgewood-2025-05-20")})
    text = ht.render(out)
    assert text.startswith("## 9. 결과") and "| Edgewood Management | (3) | 2025-11-12 |" in text
    assert "A가 아니라" not in text and "/10" not in text
    readme = tmp_path / "README.md"
    readme.write_text("# 설계\n\n## 8. 한계\n- 내용\n", encoding="utf-8")
    ht.write_section(readme, text)
    ht.write_section(readme, text.replace("## 9. 결과", "## 9. 결과(다시)"))
    body = readme.read_text(encoding="utf-8")
    assert body.count(ht.START) == 1 and "## 9. 결과(다시)" in body and body.startswith("# 설계\n\n## 8. 한계")


# ---------------------------------------------------------------- 실행 순서와 가정 확정
def _mgr(arm, mgr):
    return dict(ht.by_manager(ht.arm_cases(SPEC, arm)))[mgr]


def _done(case_id, path=None, src=None):
    return {"run_id": f"run-{case_id}", "status": "completed", "path": path or f"runs/eval/hit_test/x/run-{case_id}.json",
            "assumptions_from": src}


def test_order_puts_events_first_and_controls_by_draw_rank():
    named = [m for m, _ in ht.by_manager(ht.arm_cases(SPEC, "named"))]
    assert named[:2] == ["sands", "edgewood"] and named[10] == "davis"
    assert named[11:] == ["weitz", "gardner-russo", "dodge-cox", "lyrical", "baron", "ruane", "aristotle", "sound-shore",
                          "giverny", "mairs-power"]
    blind = ht.arm_cases(SPEC, "blind")
    assert len(blind) == 35 and {c["hit_test"]["group"] for c in blind} == {"event", "borderline"}


def test_named_first_date_decomposes_and_later_dates_use_it():
    cases = _mgr("named", "fenimore")
    rec = {"runs": {}, "blind_runs": {}}
    assert ht.decide("named", 0, cases, rec) == ("run", None, "")
    assert ht.decide("named", 1, cases, rec)[0] == "blocked"
    rec["runs"]["fenimore-2025-05-20"] = _done("fenimore-2025-05-20")
    what, src, _ = ht.decide("named", 1, cases, rec)
    assert what == "run" and src["run_id"] == "run-fenimore-2025-05-20" and src["case"] == "fenimore-2025-05-20"
    # 앞 날짜(2025-08-20, 2025-11-20)가 끝나지 않았으면 2026-02-20 은 기다린다(지난 점검 순서). --allow-gaps 로만 푼다
    assert ht.decide("named", 3, cases, rec)[0] == "blocked"
    assert ht.decide("named", 3, cases, rec, allow_gaps=True)[0] == "run"
    assert ht.decide("named", 0, cases, rec)[0] == "done"
    assert ht.decide("named", 0, cases, rec, rerun=frozenset({"fenimore-2025-05-20"}))[:2] == ("run", None)


def test_blind_uses_named_assumptions_and_keeps_the_first_source():
    cases = _mgr("blind", "brown-capital")
    rec = {"runs": {}, "blind_runs": {}}
    assert ht.decide("blind", 0, cases, rec) == ("run", None, "")  # 실명 첫 날짜가 없으면 가림 첫 날짜가 분해
    assert ht.decide("blind", 3, cases, rec)[0] == "blocked"
    rec["runs"]["brown-capital-2025-08-20"] = _done("brown-capital-2025-08-20")
    what, src, _ = ht.decide("blind", 3, cases, rec)  # 가림은 지난 점검을 보지 않아 순서를 따지지 않는다
    assert what == "run" and src["arm"] == "named" and src["run_id"] == "run-brown-capital-2025-08-20"
    # 가림 실행이 먼저 스스로 분해했으면, 뒤에 실명 첫 날짜가 생겨도 가림 쪽은 처음 쓴 가정을 그대로 쓴다
    rec2 = {"runs": {"brown-capital-2025-08-20": _done("brown-capital-2025-08-20")},
            "blind_runs": {"brown-capital-2025-08-20": _done("brown-capital-2025-08-20", path="runs/eval/hit_test/blind/b/x.json")}}
    src = ht.decide("blind", 1, cases, rec2)[1]
    assert src["arm"] == "blind" and src["path"] == "runs/eval/hit_test/blind/b/x.json"


def _args(**kw):
    base = dict(arm="named", only=None, rerun=None, allow_gaps=False, max_runs=None, weekly_limit=85.0, five_hour_limit=90.0,
                no_plan_guard=False, dry_run=False)
    return SimpleNamespace(**{**base, **kw})


def _plan(weekly, five_hour=10):
    return {"primary": {"used_percent": five_hour, "resets_at": "2026-12-05T12:00:00+00:00"},
            "secondary": {"used_percent": weekly, "resets_at": "2026-12-10T09:10:23+00:00"}}


@pytest.fixture
def tmp_records(tmp_path, monkeypatch):
    monkeypatch.setattr(ht, "RUNS_FILE", tmp_path / "hit_test.runs.json")
    return tmp_path / "hit_test.runs.json"


def test_plan_guard_stops_before_any_run(tmp_records, capsys):
    calls = []
    code = ht.cmd_run(_args(), plan_reader=lambda: _plan(85), runner=lambda *a: calls.append(a))
    assert code == 2 and calls == [] and not tmp_records.exists()
    out = capsys.readouterr().out
    assert "주간 창 사용률 85%" in out and "scripts/hit_test.py run --arm named" in out
    assert ht.cmd_run(_args(), plan_reader=lambda: _plan(50, 90), runner=lambda *a: calls.append(a)) == 2
    assert ht.cmd_run(_args(), plan_reader=lambda: None, runner=lambda *a: calls.append(a)) == 2  # 읽지 못해도 멈춘다
    assert calls == []


def test_run_records_each_case_and_resumes(tmp_records):
    seen = []

    def runner(arm, case, src, defaults, gaps):
        seen.append((case["id"], src and src["run_id"]))
        return _done(case["id"]) | {"seconds": 1.0}

    plans = iter([_plan(60), _plan(61), _plan(86)])
    code = ht.cmd_run(_args(only=["fenimore"]), plan_reader=lambda: next(plans), runner=runner)
    assert code == 2  # 세 번째 실행 앞에서 주간 창 86%
    assert seen == [("fenimore-2025-05-20", None), ("fenimore-2025-08-20", "run-fenimore-2025-05-20")]
    rec = json.loads(tmp_records.read_text(encoding="utf-8"))
    assert set(rec["runs"]) == {"fenimore-2025-05-20", "fenimore-2025-08-20"}
    seen.clear()
    assert ht.cmd_run(_args(only=["fenimore"], max_runs=1), plan_reader=lambda: _plan(10), runner=runner) == 0
    assert seen == [("fenimore-2025-11-20", "run-fenimore-2025-05-20")]  # 끝난 것은 건너뛴다


def test_failure_stops_that_manager_and_environment_failure_stops_all(tmp_records):
    seen = []

    def failing(code):
        def runner(arm, case, src, defaults, gaps):
            seen.append(case["id"])
            return {"run_id": "r", "status": "failed", "path": "p", "failure": code, "log": "l"}
        return runner

    assert ht.cmd_run(_args(only=["sands", "edgewood"]), plan_reader=lambda: _plan(1), runner=failing("timeout")) == 0
    assert seen == ["sands-2025-11-20", "edgewood-2025-05-20"]  # 운용사마다 첫 실패에서 멈추고 다음 운용사로
    seen.clear()
    assert ht.cmd_run(_args(only=["sands", "edgewood"]), plan_reader=lambda: _plan(1), runner=failing("model_quota")) == 3
    assert seen == ["sands-2025-11-20"]


# ---------------------------------------------------------------- run_cases 보완
def test_run_cases_finds_runs_two_folders_deep(tmp_path, monkeypatch):
    deep = tmp_path / "runs" / "eval" / "hit_test" / "blind" / "sands"
    deep.mkdir(parents=True)
    (deep / "20261205-000000-abcdef.json").write_text(json.dumps({"result": {"run_id": "20261205-000000-abcdef"}}), encoding="utf-8")
    monkeypatch.setattr(rc, "ROOT", tmp_path)
    monkeypatch.setattr(rc, "RUN_DIRS", [tmp_path / "runs"])
    assert rc._find_run("20261205-000000-abcdef")["result"]["run_id"] == "20261205-000000-abcdef"


def test_run_cases_reads_the_reuse_line(tmp_path, monkeypatch):
    from diligent import reuse

    assert rc.REUSE_REASON == reuse.REUSE_REASON
    monkeypatch.setattr(rc, "ROOT", tmp_path)
    line = f"{reuse.REUSE_REASON}: run_id=20261205-010101-a1b2c3 (2026-12-05, 기준 공시 같음). 새로 실행하려면 --fresh"
    r = rc._run_one("t", {"id": "c1"}, [sys.executable, "-c", f"print({line!r})"])
    assert (r["status"], r["run_id"], r.get("reused")) == ("completed", "20261205-010101-a1b2c3", True)


def test_summarize_refuses_to_overwrite_the_score(tmp_path):
    dst = tmp_path / "hit_test.json"
    dst.write_text(json.dumps({"kind": "hit_test_score"}), encoding="utf-8")
    with pytest.raises(SystemExit):
        rc.cmd_summarize(ht.CASES, dst)


def test_script_runs_from_any_folder_and_finds_the_package(tmp_path):
    """명령줄로 띄울 때(테스트의 pythonpath 설정 없이)도 diligent 패키지를 찾는다(요금제 사용률을 읽을 때 쓴다)."""
    import os
    import subprocess

    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    script = str(ROOT / "scripts" / "hit_test.py")
    code = f"import runpy; runpy.run_path({script!r}, run_name='hit_test'); import diligent.codex_appserver"
    assert subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env).returncode == 0
    r = subprocess.run([sys.executable, script, "status"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "실명: 65건" in r.stdout


def test_credit_floor_runs_past_a_full_window_and_stops_at_the_floor(tmp_records, capsys):
    """크레딧으로 도는 실행: 요금제 창이 다 찼어도 잔액이 바닥값보다 많으면 돌고, 바닥값 이하면 멈춘다."""
    def plan(balance, has=True, unlimited=False):
        return {**_plan(100, 0), "credits": {"has": has, "unlimited": unlimited, "balance": balance}}

    assert ht.plan_block(plan(500.0), 85, 90) and "주간 창 사용률 100%" in ht.plan_block(plan(500.0), 85, 90)   # 바닥값을 주지 않으면 전과 같다
    assert ht.plan_block(plan(500.0), 85, 90, credit_floor=400) is None
    assert "바닥값 400 이하" in ht.plan_block(plan(400.0), 85, 90, credit_floor=400)
    assert "크레딧이 없다" in ht.plan_block(plan(500.0, has=False), 85, 90, credit_floor=400)
    assert "크레딧이 없다" in ht.plan_block(_plan(100), 85, 90, credit_floor=400)                              # 응답에 크레딧이 없는 계정
    assert ht.plan_block(plan(None, unlimited=True), 85, 90, credit_floor=400) is None
    assert "크레딧 잔액 500" in ht.plan_text(plan(500.0)) and "크레딧" not in ht.plan_text(_plan(10))
    calls = []
    plans = iter([plan(500.0), plan(390.0)])
    code = ht.cmd_run(_args(only=["fenimore"], credit_floor=400.0), plan_reader=lambda: next(plans),
                      runner=lambda arm, case, *_: calls.append(case["id"]) or (_done(case["id"]) | {"seconds": 1.0}))
    assert code == 2 and len(calls) == 1                                       # 한 건 돌고, 잔액이 바닥값 아래로 내려가 멈춘다
    assert "--credit-floor 400" in capsys.readouterr().out


def test_followup_counts_unflagged_aum_events_and_linked_signals_for_both_groups():
    """채점 뒤에 살펴본 것(9.5절): 자료 반영 후에도 약화 이상이 아니었던 운용자산 사건과, 사유에 연결된 신호가 남은 실행을 사건·대조 양쪽에서 센다."""
    def row(mgr, as_of, group, verdict=None, linked=0, **kw):
        base = {"manager": mgr, "manager_name": mgr.upper(), "as_of": as_of, "group": group, "state": "scored",
                "assumptions": {"(3)": [{"id": "A4", "metric": "raum_change_pct"}]}, "linked_signals": {"(3)": linked, "(5)": 0, "(6)": 0},
                "numbers": {"trade": [{"agent": -0.1}, {"agent": -0.272}], "raum": {"agent": 0.004}}}
        return {**base, **({"verdict": verdict} if verdict else {}), **kw}
    arm = {"rows": [row("a", "2026-02-20", "event", "HOLDS", linked=1), row("a", "2026-05-20", "event", "HOLDS", linked=1),
                    row("b", "2026-02-20", "event", "HOLDS"), row("b", "2026-05-20", "event", "BROKEN", linked=2),
                    row("c", "2026-02-20", "control", linked=1), row("c", "2026-08-20", "control"), row("d", "2026-02-20", "control")],
           "events": [{"manager": m, "manager_name": m.upper(), "item": "(3)",
                       "dates": [{"as_of": "2026-02-20", "phase": "before_public"}, {"as_of": "2026-05-20", "phase": "after_agent_data"}]}
                      for m in ("a", "b")]}
    fu = ht.followup(arm)
    assert fu["aum_events"] == 2 and [x["manager"] for x in fu["aum_not_flagged"]] == ["a"]
    assert fu["aum_not_flagged"][0] == {"manager": "a", "manager_name": "A", "as_of": "2026-05-20", "verdict": "HOLDS",
                                        "metrics": ["raum_change_pct"], "net_trade_4q": -0.272, "raum_change_1y": 0.004}
    lk = fu["linked"]
    assert (lk["event_managers"], lk["event_managers_before_public"]) == (2, 1)
    assert (lk["control_dates"], lk["control_dates_with_signal"], lk["control_managers"], lk["control_managers_with_signal"]) == (3, 1, 2, 1)


# ---------------------------------------------------------------- 2차(고친 뒤 다시 실행, README 10절)
def _r1_row(mgr, as_of, aum, trade, *, metric="raum_change_pct", seen=True, state="scored"):
    return {"manager": mgr, "as_of": as_of, "state": state, "items": {"(3)": aum},
            "assumptions": {"(3)": [{"id": "A3", "metric": metric}]},
            "numbers": {"trade": [{"agent": -0.05}, {"agent": trade}], "latest_window_seen": seen}}


def test_round2_reruns_only_managers_the_new_rule_touches():
    """운용 규모 가정이 유지·확인 불가였고 그 날짜의 13F 네 분기 순매매가 −15% 이하였던 날짜가 있는 운용사만 다시 돈다."""
    rows = [_r1_row("a", "2026-02-20", "HOLDS", -0.199), _r1_row("a", "2026-05-20", "BROKEN", -0.36),   # 한 날짜라도 닿으면 대상
            _r1_row("b", "2026-02-20", "HOLDS", -0.149),                                                 # −15% 위
            _r1_row("c", "2026-02-20", "WEAKENED", -0.2),                                                # 이미 약화
            _r1_row("d", "2026-02-20", "UNVERIFIABLE", -0.172),                                          # 확인 불가도 대상
            _r1_row("e", "2026-02-20", "HOLDS", -0.3, metric="net_flow_ratio"),                          # 다른 지표로 잰 가정
            _r1_row("f", "2026-02-20", "HOLDS", -0.3, seen=False),                                       # 최근 구간을 읽지 않은 실행
            _r1_row("g", "2026-02-20", "HOLDS", -0.3, state="failed")]
    t = ht.round2_targets({"arms": {"named": {"rows": rows}}})
    assert sorted(t) == ["a", "d"]
    assert t["a"] == [{"as_of": "2026-02-20", "net_trade_4q": -0.199, "verdict_r1": "HOLDS"}]


def test_round2_every_date_takes_the_first_round_assumptions(tmp_path, monkeypatch):
    r1 = tmp_path / "r1.json"
    r1.write_text(json.dumps({"name": "hit_test", "runs": {"fenimore-2025-05-20": _done("fenimore-2025-05-20")}, "blind_runs": {}}),
                  encoding="utf-8")
    monkeypatch.setattr(ht, "R1_RUNS_FILE", r1)
    monkeypatch.setattr(ht, "ROUND", 2)
    cases = _mgr("named", "fenimore")
    rec = {"runs": {}, "blind_runs": {}}
    what, src, _ = ht.decide("named", 0, cases, rec)  # 첫 날짜도 분해하지 않고 1차 첫 날짜의 가정을 받는다
    assert what == "run" and src["run_id"] == "run-fenimore-2025-05-20"
    assert ht.decide("named", 1, cases, rec)[0] == "blocked"  # 날짜 순서는 그대로 지킨다
    monkeypatch.setattr(ht, "R1_RUNS_FILE", tmp_path / "none.json")
    assert ht.decide("named", 0, cases, rec)[0] == "blocked"  # 1차 첫 날짜 실행이 없으면 돌지 않는다


def test_round2_view_puts_both_rounds_side_by_side():
    def docs(aum):
        d = {cid: run_doc(cid, {"A3": aum.get(cid, "HOLDS")}) for cid in CASE if cid.startswith(("sands-", "weitz-"))}
        return d
    r1 = scored(docs({}))
    flagged = {"sands-2025-11-20": "WEAKENED", "sands-2026-02-20": "WEAKENED", "sands-2026-05-20": "WEAKENED",
               "weitz-2026-02-20": "WEAKENED"}
    d2 = docs(flagged)
    d2["sands-2025-11-20"]["result"]["evidence"] = [{"type": "checks", "data": {"checks": [
        {"assumption_id": "A3", "companion": {"value": -0.1986, "level": "watch", "period_start": "2024-09-30", "period_end": "2025-09-30"}}]}}]
    r2 = scored(d2)
    info = {"managers": {"sands": [], "weitz": []}, "cases": [c for c in CASE if c.startswith(("sands-", "weitz-"))]}
    v = ht.round2_view(r1, r2, d2, info)
    ev = next(e for e in v["events"] if e["manager"] == "sands")
    assert (ev["outcome_r1"], ev["outcome_r2"], ev["first_flag_before_public"], ev["rerun"]) == ("missed", "early", "2025-11-20", True)
    assert ev["lead_days"] == 169
    assert [(x["manager"], x["as_of"], x["aum_r1"], x["aum_r2"]) for x in v["control_false_alarms"]] == [("weitz", "2026-02-20", "HOLDS", "WEAKENED")]
    cp = v["companion"]
    assert (cp["with_companion"], cp["matches_events"], cp["at_watch_or_below"], cp["flagged_at_watch_or_below"]) == (1, 1, 1, 1)
    text = ht.render_round2({"compare": v, "round2": {**info, "rule": "규칙", "reused_cases": 59}})
    assert "## 10. 고친 뒤 다시 실행(2차)" in text and "| Sands Capital Management | 운용자산 이탈 | 2026-05-08 | 놓침 | 미리 짚음 | 2025-11-20 | 169일 | 예 |" in text


def test_round2_section_does_not_touch_the_first_round_section(tmp_path):
    p = tmp_path / "README.md"
    p.write_text(f"머리\n\n{ht.START}\n## 9. 결과\n{ht.END}\n", encoding="utf-8")
    ht.write_section(p, "## 10. 2차", ht.START2, ht.END2)
    ht.write_section(p, "## 10. 2차 다시", ht.START2, ht.END2)
    text = p.read_text(encoding="utf-8")
    assert "## 9. 결과" in text and text.count("## 10.") == 1 and "2차 다시" in text

"""모델 비교 스크립트(scripts/eval_models.py)의 집계: 실행 한 건 요약, 모델별 한 줄(요금제 한도 사용률), 요금제 보호, 입력.
모델을 부르지 않는다."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("eval_models", ROOT / "scripts" / "eval_models.py")
em = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(em)


def _plan(p, s):
    return {"delta": {"primary": {"used_percent_delta": p}, "secondary": {"used_percent_delta": s}}}


def test_summarize_run_counts_rejections_verdicts_and_tokens():
    result = {"run_id": "r1", "status": "completed", "error": None,
              "brief": {"overall": {"recommendation": "REVIEW", "headline": "h"}},
              "grounding": {"numbers_checked": 30, "numbers_unmatched": 0, "pass": True, "extra": 1},
              "verdicts": {"verdicts": [{"verdict": "UPHOLD"}, {"verdict": "UPHOLD"}, {"verdict": "DOWNGRADE"}]},
              "assumptions": [1, 2], "signals": [1, 2, 3], "assessment": {"judgments": [1, 2, 3]},
              "models": {"investigator": "gpt-x"},
              "usage": {"tokens": {"input_tokens": 10}, "by_agent": {"investigator": {}}, "plan": _plan(4, 1)}}
    events = [{"t": 1, "kind": "tool_call", "tool": "submit_brief"},
              {"t": 2, "kind": "tool_result", "tool": "submit_brief", "ok": False, "error": "x"},
              {"t": 3, "kind": "tool_result", "tool": "form_adv", "ok": False, "error": "offline"},
              {"t": 4, "kind": "tool_result", "tool": "submit_brief", "ok": True},
              {"t": 5, "kind": "nudge", "text": "n"}]
    row = em.summarize_run(result, events)
    assert (row["status"], row["recommendation"], row["submit_rejections"], row["tool_errors"], row["nudges"]) == (
        "completed", "REVIEW", 1, 1, 1)
    assert row["grounding"] == {"numbers_checked": 30, "numbers_unmatched": 0, "pass": True}
    assert row["redteam_verdicts"] == {"UPHOLD": 2, "DOWNGRADE": 1} and row["duration_s"] == 5
    assert row["submit_rejections_by_tool"] == {"submit_brief": 1} and row["tokens"] == {"input_tokens": 10}


def test_model_headline_reports_measured_plan_share_or_says_it_could_not():
    runs = {"manager": {"status": "completed", "plan": _plan(9, 2)}, "fund": {"status": "completed", "plan": _plan(7, 2)}}
    line = em.model_headline(runs)
    assert line.startswith("1회 점검 = 5시간 한도의 8.0%p, 주간 한도의 2.0%p") and "운용사 9%p/2%p" in line
    runs["fund"]["plan"] = _plan(None, 2)
    assert "잴 수 없었다" in em.model_headline(runs)
    assert em.model_headline({"manager": {"status": "failed"}}) == "완료된 점검 없음"


def test_quota_guard():
    snap = {"primary": {"used_percent": 91, "resets_at": "t1"}, "secondary": {"used_percent": 50, "resets_at": "t2"}}
    assert "5시간 창" in em._over_limit(snap, 90, 95)
    snap["primary"]["used_percent"] = 10
    snap["secondary"]["used_percent"] = 96
    assert "주간 창" in em._over_limit(snap, 90, 95)
    assert em._over_limit({"primary": {"used_percent": 10}, "secondary": {"used_percent": 10}}, 90, 95) is None
    assert em._over_limit(None, 90, 95) is None


def test_case_inputs_match_the_demo_runs():
    specs = em.case_inputs()
    assert specs["manager"]["manager"] == "Akre Capital Management"
    assert specs["manager"]["mandate"] == {"max_position_weight": 0.2, "allow_options": False}
    assert specs["fund"]["fund"] == "VOO" and specs["fund"]["thesis_source"]["kind"] == "prospectus"


def test_table_marks_recommendations_against_claude():
    doc = {"reference": {"manager": {"model": "claude-opus-5-5", "status": "completed", "recommendation": "REVIEW",
                                     "grounding": {"numbers_checked": 35, "numbers_unmatched": 0}, "submit_rejections": 1,
                                     "redteam_verdicts": {"UPHOLD": 5}, "duration_s": 217.6, "cost_usd_list_price": 1.3,
                                     "tokens": {"input_tokens": 500000, "output_tokens": 20000}}},
           "models": [{"model": "gpt-x", "runs": {"manager": {"status": "completed", "recommendation": "WATCH",
                                                             "grounding": {"numbers_checked": 20, "numbers_unmatched": 0},
                                                             "submit_rejections": 0, "redteam_verdicts": {"UPHOLD": 3, "DOWNGRADE": 1},
                                                             "duration_s": 300, "tokens": {"input_tokens": 700000, "output_tokens": 12000},
                                                             "plan": _plan(5, 1)}}}]}
    out = em.table(doc)
    assert "| (기준) claude-opus-5-5 | 운용사 Akre | completed | 심층 점검 |" in out and "| $1.30(정가) |" in out
    assert ("| gpt-x | 운용사 Akre | completed | 관찰 (다름) | 20/0 | 0 | 유지 3 하향 1 | 5분 0초 | 70.0만/1.2만 | — | "
            "+5%p / +1%p |") in out
    doc["models"][0]["runs"]["manager"]["api_estimate"] = {"usd": 0.4621, "usd_upper": 0.4621, "turns_over_272k": []}
    assert "| 약 $0.46 | +5%p / +1%p |" in em.table(doc)
    doc["models"][0]["runs"]["manager"]["api_estimate"] = {"usd": None, "unpriced_models": ["gpt-x"]}
    assert "| 공식 가격 없음 |" in em.table(doc)


def test_projection_for_204_managers_and_runs_per_window():
    runs = {"manager": {"status": "completed", "duration_s": 346.0, "plan": _plan(5, 1),
                        "api_estimate": {"usd": 0.4621, "usd_upper": 0.4621}},
            "fund": {"status": "completed", "duration_s": 238.0, "plan": _plan(5, 1), "api_estimate": {"usd": 0.39}}}
    pj = em.model_projection(runs)
    assert pj["per_case"]["manager"]["runs_per_5h_window"] == 20 and pj["per_case"]["manager"]["runs_per_weekly_window"] == 100
    assert pj["managers_204"] == {"basis": pj["managers_204"]["basis"], "api_usd": 94.27, "hours": 19.6, "weekly_windows": 2.0}
    assert em.cost_line("gpt-x", runs).startswith("운용사: API 키로 돌렸다면 약 $0.46 (정가 환산)")
    runs["manager"]["api_estimate"] = {"usd": None, "unpriced_models": ["gpt-5.6-sol"]}
    assert "운용사: 공식 가격 없음" in em.cost_line("gpt-5.6-sol", runs)

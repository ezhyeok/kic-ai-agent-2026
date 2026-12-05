"""근거 계보(web/assets/js/views/lineage.js lineageOf): 근거 서랍의 계보 그림이 쓰는 나무를 node 로 만들어 본다.
위 = 브리프 인용(신호·가정 판정·추가 질의)과 이 자료로 계산한 근거, 아래 = derived_from 을 따라 공시 원문까지.
같은 종류의 원문이 셋 이상이면 한 줄로 묶고, 고리(서로를 가리키는 근거)와 없는 번호에도 멈추지 않는다.
derived_from 이 없는 예전 실행은 위(브리프 인용)만 그린다.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "web" / "assets" / "js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE or not (JS / "views" / "lineage.js").exists(), reason="node 또는 web 화면이 없음")


def _filing(i, period):
    return {"id": f"E{i}", "type": "filing", "data": {"period": period}, "url": f"https://www.sec.gov/x/{i}", "fetched_at": "2026-11-10T22:37:36+00:00"}


def _run(evidence, brief=True):
    model = {
        "evidenceList": evidence,
        "evidence": {e["id"]: e for e in evidence},
        "topSignals": [{"id": "S1", "headline": "버크셔 비중", "evidenceIds": ["E9"]}] if brief else [],
        "assumptions": [{"id": "A1", "label": "단일 비중 15% 이하", "status": "BROKEN", "final": {"evidence_ids": ["E21"]}}] if brief else [],
        "ddq": [{"question": "위탁 계좌 비중은?", "reason": "E21 의 측정값"}] if brief else [],
        "brief": {} if brief else None,
    }
    script = f"""
      globalThis.location = new URL('http://127.0.0.1/');
      const L = await import({json.dumps((JS / 'views' / 'lineage.js').as_uri())});
      const m = {json.dumps(model, ensure_ascii=False)};
      const shape = ns => ns.map(n => n.kind === 'group' ? {{ group: n.evs.map(e => e.id) }}
        : n.kind === 'missing' ? {{ missing: n.id }} : {{ id: n.ev.id, kids: shape(n.kids), cut: Boolean(n.cut) }});
      const out = {{}};
      for (const id of ['E21', 'E9', 'E5', 'E30']) {{
        const l = L.lineageOf(id, m);
        out[id] = {{ up: l.up.map(x => x.kind === 'place' ? x.place.kind : 'user:' + x.ev.id), down: shape(l.down), recorded: l.recorded }};
      }}
      out.has = ['E21', 'E5'].map(id => L.hasSources(id, m));
      console.log(JSON.stringify(out));"""
    out = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def _evidence():
    filings = [_filing(i, p) for i, p in [(4, "2026-03-31"), (5, "2026-06-30"), (6, "2025-06-30"), (7, "2025-09-30"), (8, "2025-12-31")]]
    return [
        *filings,
        {"id": "E9", "type": "compare", "data": {"period_old": "2026-03-31", "period_new": "2026-06-30"}, "derived_from": ["E4", "E5", "E6", "E7", "E8"]},
        {"id": "E10", "type": "adviser", "data": {}, "url": "https://adviserinfo.sec.gov/firm/summary/1", "derived_from": []},
        {"id": "E20", "type": "adv", "data": {}, "url": "https://reports.adviserinfo.sec.gov/x.pdf", "derived_from": ["E5"]},
        {"id": "E21", "type": "checks", "data": {}, "derived_from": ["E9", "E10", "E20", "E21", "E99"]},   # 자기 자신·없는 번호도 섞여 있다
        {"id": "E30", "type": "trend", "data": {}, "derived_from": ["E31"]},
        {"id": "E31", "type": "trend", "data": {}, "derived_from": ["E30"]},                             # 고리
    ]


def test_lineage_tree_from_brief_to_raw_filings():
    got = _run(_evidence())
    e21 = got["E21"]
    assert e21["up"] == ["assumption", "question"]
    # 계산 근거가 먼저(번호순), 그다음 원문, 없는 번호는 맨 뒤. 다섯 건의 13F 원문은 한 줄로 묶이고 최근 분기가 먼저다
    assert e21["down"] == [
        {"id": "E9", "kids": [{"group": ["E5", "E4", "E8", "E7", "E6"]}], "cut": False},
        {"id": "E20", "kids": [{"id": "E5", "kids": [], "cut": False}], "cut": False},
        {"id": "E10", "kids": [], "cut": False},
        {"missing": "E99"},
    ]
    # 원문 하나의 위: 그 원문으로 계산한 근거들(브리프가 직접 인용하지 않았다)
    assert got["E5"] == {"up": ["user:E9", "user:E20"], "down": [], "recorded": True}
    assert got["E9"]["up"] == ["signal", "user:E21"]
    # 서로를 가리키는 근거에서 멈춘다
    assert got["E30"]["down"] == [{"id": "E31", "kids": [], "cut": False}]
    assert got["has"] == [True, False]


def test_old_run_without_derived_from_keeps_brief_citations_only():
    old = [{k: v for k, v in e.items() if k != "derived_from"} for e in _evidence()]
    got = _run(old)
    assert got["E21"] == {"up": ["assumption", "question"], "down": [], "recorded": False}
    assert got["E5"]["up"] == [] and got["has"] == [False, False]
    assert _run(old, brief=False)["E21"]["up"] == []

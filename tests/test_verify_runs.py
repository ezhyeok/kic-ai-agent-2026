"""scripts/verify_runs.py: 커밋된 시연 실행의 해시 체인이 모두 맞고, 이벤트 하나를 바꾸면 불일치가 된다."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("verify_runs", ROOT / "scripts" / "verify_runs.py")
vr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vr)


def test_committed_demo_runs_all_verify(capsys):
    assert vr.main([]) == 0
    out = capsys.readouterr().out
    assert "불일치 0" in out and "해시 기록 없음 0" in out


def test_a_changed_event_breaks_the_chain(tmp_path):
    src = sorted((ROOT / "demo_runs").glob("*.json"))[-1]
    doc = json.loads(src.read_text(encoding="utf-8"))
    doc["events"] = vr._tampered(doc["events"])
    bad = tmp_path / src.name
    bad.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    line, ok = vr.check(str(bad), tamper=False)
    assert ok is False and "불일치" in line

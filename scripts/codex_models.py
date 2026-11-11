"""이 서버의 Codex 로그인(ChatGPT 계정)으로 쓸 수 있는 OpenAI 모델과 추론 노력 단계를 확인한다.

  uv run python scripts/codex_models.py            # 목록만(model/list, 모델 호출 없음)
  uv run python scripts/codex_models.py --try      # 목록 + 모델마다 아주 짧은 시험 호출(-m <모델>, 추론 노력 low)

목록은 Codex app-server 의 model/list(읽기 전용)에서 읽는다. ~/.codex 의 파일은 읽거나 고치지 않는다. 시험 호출은 도구 없이
"OK" 한 단어를 받는 호출이며 요금제 사용량을 조금 쓴다(앞뒤 한도 사용률을 함께 남긴다).
출력: docs/eval/codex_models.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from diligent import codex_appserver  # noqa: E402
from diligent.codex_backend import CodexRun, child_env, codex_argv, run_codex  # noqa: E402

OUT = ROOT / "docs" / "eval" / "codex_models.json"
PROMPT = "Reply with exactly: OK"


async def try_model(cli: str, model: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="diligent-codex-") as tmp:
        argv = codex_argv(cli, Path(tmp), model=model, effort="low", developer="Answer briefly.", mcp_args=[])
        run: CodexRun = await run_codex(argv, PROMPT, cwd=Path(tmp), env=child_env(), timeout=180, on_event=lambda e: None)
    usage = next((e.get("usage") for e in run.events if e.get("type") == "turn.completed"), None)
    failed = next((e for e in run.events if e.get("type") in ("turn.failed", "error")), None)
    answer = next((e["item"].get("text") for e in run.events
                   if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "agent_message"), None)
    err = None
    if failed is not None:
        raw = failed.get("error") if failed.get("type") == "turn.failed" else failed
        err = str((raw or {}).get("message") if isinstance(raw, dict) else raw)[:300]
    elif run.returncode not in (0, None):
        err = run.stderr.strip()[-300:]
    return {"model": model, "ok": err is None and bool(answer), "answer": (answer or "")[:40], "error": err,
            "duration_ms": run.duration_ms, "usage": usage}


async def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description="Codex 로그인으로 쓸 수 있는 모델 확인")
    ap.add_argument("--try", dest="trial", action="store_true", help="모델마다 짧은 시험 호출")
    ap.add_argument("--include-hidden", action="store_true", help="목록에 숨김 모델도 넣는다(시험 호출은 숨김 모델을 빼고 한다)")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    cli = codex_appserver.codex_cli()
    models = await codex_appserver.list_models(include_hidden=a.include_hidden, cli=cli)
    doc = {"checked_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "source": "codex app-server model/list",
           "models": models}
    if a.trial:
        before = await codex_appserver.read_plan_usage(cli=cli)
        trials = []
        for m in models:
            if m["hidden"]:
                continue
            t0 = time.monotonic()
            r = await try_model(cli, m["model"])
            print(f"{m['model']:<16} ok={r['ok']} {r['duration_ms']}ms {r['error'] or r['answer']}", flush=True)
            r["wall_s"] = round(time.monotonic() - t0, 1)
            trials.append(r)
        after = await codex_appserver.read_plan_usage(cli=cli)
        doc["trials"] = {"prompt": PROMPT, "reasoning_effort": "low", "results": trials,
                         "plan": {"before": before, "after": after, "delta": codex_appserver.plan_delta(before, after)}}
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"→ {a.out}")
    return doc


if __name__ == "__main__":
    asyncio.run(main())

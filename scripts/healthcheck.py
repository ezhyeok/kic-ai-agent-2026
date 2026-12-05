"""공개 서비스 상태 점검. systemd 타이머(deploy/diligent-health.timer)가 10분마다 부른다.

점검: ① 로컬 서버(127.0.0.1:DILIGENT_PORT /api/limits) ② Vercel 첫 화면 ③ Vercel → Funnel → 서버 API(접근 코드를 붙인 실행 목록)
④ Vercel 정적 사본(첫 화면이 먼저 읽는 시연용 실행). 결과는 runs/logs/health/YYYY-MM-DD.jsonl 에 한 줄씩 남긴다.

복구: 로컬 서버가 연속 두 번 응답하지 않으면 DiliGent 서비스만 다시 띄운다(systemctl --user restart diligent). 30분 안에 이미 다시
띄웠으면 기다린다. Funnel·Vercel 쪽 실패는 기록만 한다(그쪽 설정과 다른 서비스는 건드리지 않는다).

요청의 User-Agent 에 DiliGentQA 를 넣어 접속 기록(diligent/accesslog.py)에서 시험 접속으로 빠지게 한다.
  .venv/bin/python scripts/healthcheck.py            # 한 번 점검하고 결과를 출력
  .venv/bin/python scripts/healthcheck.py --no-heal  # 다시 띄우지 않고 점검만
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import diligent  # noqa: E402,F401 - .env 를 읽는다(DILIGENT_ACCESS_TOKEN 등)

KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (X11; Linux aarch64) DiliGentQA-health/1.0"
SITE = os.environ.get("DILIGENT_PUBLIC_SITE", "https://diligent-ai.vercel.app").rstrip("/")
LOG_DIR = Path(os.environ.get("DILIGENT_HEALTH_LOG_DIR") or ROOT / "runs" / "logs" / "health")
STATE = LOG_DIR / ".state.json"
FAILS_BEFORE_RESTART = 2
RESTART_COOLDOWN_S = 30 * 60


def fetch(url: str, headers: dict | None = None, timeout: float = 20) -> tuple[int | None, bytes, float, str | None]:
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers={"user-agent": UA, "accept-encoding": "identity", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), time.monotonic() - t0, None
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.monotonic() - t0, None
    except Exception as e:  # noqa: BLE001 - 연결 실패·시간 초과
        return None, b"", time.monotonic() - t0, type(e).__name__


def check(name: str, url: str, ok, headers: dict | None = None) -> dict:
    status, body, dt, err = fetch(url, headers)
    rec = {"ok": False, "status": status, "ms": int(dt * 1000)}
    if err:
        rec["err"] = err
        return rec
    try:
        detail = ok(status, body)
    except Exception as e:  # noqa: BLE001
        detail = f"검사 실패: {type(e).__name__}"
    if detail is True:
        rec["ok"] = True
    elif isinstance(detail, dict):
        rec.update(detail)
        rec["ok"] = True
    else:
        rec["err"] = str(detail or f"상태 {status}")
    return rec


def run_checks() -> dict:
    port = int(os.environ.get("DILIGENT_PORT", "8767"))
    token = os.environ.get("DILIGENT_ACCESS_TOKEN", "").strip()
    out = {"local": check("local", f"http://127.0.0.1:{port}/api/limits",
                          lambda s, b: s == 200 and json.loads(b).get("public") is False or f"상태 {s}")}
    snap_ids: list[str] = []

    def site_ok(s, b):
        if s != 200 or b'id="app"' not in b:
            return f"상태 {s}"
        m = re.search(rb'name="dg-snapshot-ids" content="([^"]*)"', b)
        snap_ids.extend(re.split(r"[\s,]+", m.group(1).decode().strip()) if m else [])  # 빈칸으로 나눈 실행 번호들
        return True

    out["site"] = check("site", f"{SITE}/", site_ok)

    def api_ok(s, b):
        if s != 200:
            return f"상태 {s}"
        rows = json.loads(b)
        return {"rows": len(rows)} if isinstance(rows, list) and rows else "실행 목록이 비었음"

    out["api"] = check("api", f"{SITE}/api/runs?versions=1", api_ok, {"x-dg-access": token} if token else None)
    if snap_ids:
        out["snapshot"] = check("snapshot", f"{SITE}/data/runs/{snap_ids[0]}.json",
                                lambda s, b: s == 200 and bool(json.loads(b).get("result")) or f"상태 {s}")
    out["disk"] = disk_check()
    return out


DISK_MIN_GB = float(os.environ.get("DILIGENT_DISK_MIN_GB", "5"))  # 이보다 적게 남으면 실패로 적는다(서버를 다른 서비스와 함께 쓴다)


def disk_check() -> dict:
    """실행 기록·캐시를 쓰는 디스크의 남은 용량. 기록만 하고 지우지는 않는다(다른 서비스의 파일이 대부분이다)."""
    import shutil
    free = shutil.disk_usage(ROOT).free / 1024 ** 3
    rec = {"ok": free >= DISK_MIN_GB, "free_gb": round(free, 1)}
    if not rec["ok"]:
        rec["error"] = f"남은 디스크 {free:.1f}GB(기준 {DISK_MIN_GB:g}GB)"
    return rec


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="DiliGent 공개 서비스 상태 점검")
    ap.add_argument("--no-heal", action="store_true", help="로컬 서버가 응답하지 않아도 다시 띄우지 않는다")
    a = ap.parse_args(argv)
    now = datetime.now(KST)
    result = run_checks()
    state = load_state()
    state["local_fails"] = 0 if result["local"]["ok"] else int(state.get("local_fails", 0)) + 1
    action = None
    if not a.no_heal and state["local_fails"] >= FAILS_BEFORE_RESTART:
        if time.time() - float(state.get("last_restart", 0)) >= RESTART_COOLDOWN_S:
            done = subprocess.run(["systemctl", "--user", "restart", "diligent"], capture_output=True, text=True, timeout=60)
            action = "restart diligent" + ("" if done.returncode == 0 else f" (실패: {done.stderr.strip()[:120]})")
            state["last_restart"], state["local_fails"] = time.time(), 0
        else:
            action = "restart skipped (30분 안에 이미 다시 띄움)"
    rec = {"ts": now.isoformat(timespec="seconds"), "ok": all(v["ok"] for v in result.values()), **result}
    if action:
        rec["action"] = action
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / f"{now:%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
        STATE.write_text(json.dumps(state))
    except OSError as e:
        print(f"기록을 쓰지 못함: {e}", file=sys.stderr)
    print(json.dumps(rec, ensure_ascii=False))
    return 0 if rec["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

"""공개 주소 접속 기록(diligent/accesslog.py 가 남긴 runs/logs/access/*.jsonl)을 날짜별·방문자별로 요약한다.

  .venv/bin/python scripts/access_report.py                 # 전체 기간, 시험 접속(DiliGentQA·상태 점검) 제외
  .venv/bin/python scripts/access_report.py --since 2026-11-13 --test   # 시험 접속도 포함
  .venv/bin/python scripts/access_report.py --dir deploy/release/runs/logs/access

읽는 법
- 방문자: 가린 방문자 번호(IP 의 HMAC 앞 12자)의 수. 같은 사람이라도 회선이 바뀌면(휴대폰 데이터 ↔ 와이파이) 다른 번호가 된다.
- 화면 로드: 앱을 열 때 한 번 부르는 실행 목록 요청(GET /api/runs, 200)의 수. 새로 고침도 한 번으로 센다.
- 화면 이동: 화면이 보낸 화면 기록(view)의 수(탭·점검을 옮겨 다닌 횟수).
- 코드 없이: 접근 코드 없이 열어 401 을 받은 요청의 수(링크의 ?k= 없이 주소만 친 경우 등).
- 오류: 서버 응답 5xx 와 화면이 보낸 오류(error) 기록.
- 봇(User-Agent 로 가린 배포 미리보기 캡처·크롤러·명령줄 요청)은 기본으로 뺀다(--bots 로 포함).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

RUN_ROUTE = re.compile(r"#/runs/([A-Za-z0-9_-]+)")


def load(directory: Path, since: str | None, until: str | None, include_test: bool, include_bots: bool = False) -> list[dict]:
    rows = []
    for f in sorted(directory.glob("*.jsonl")):
        day = f.stem
        if (since and day < since) or (until and day > until):
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not include_test and r.get("test"):
                continue
            if not include_bots and r.get("dev") == "bot":  # 배포 미리보기 캡처(HeadlessChrome)·크롤러·명령줄 요청
                continue
            r["_day"] = day
            rows.append(r)
    return rows


def is_app_load(r: dict) -> bool:
    return r.get("kind") == "http" and r.get("m") == "GET" and r.get("p") == "/api/runs" and r.get("s") == 200


def is_run_start(r: dict) -> bool:
    return r.get("kind") == "http" and r.get("m") == "POST" and r.get("p") == "/api/runs" and r.get("s") in (200, 201, 202)


def is_error(r: dict) -> bool:
    return r.get("kind") == "error" or (r.get("kind") == "http" and isinstance(r.get("s"), int) and r["s"] >= 500)


def opened_run(r: dict) -> str | None:
    if r.get("kind") == "view":
        m = RUN_ROUTE.match(r.get("route") or "")
        return m.group(1) if m else None
    return r.get("run") if r.get("kind") == "http" and r.get("s") == 200 else None


def summarize(rows: list[dict]) -> str:
    if not rows:
        return "기록이 없습니다."
    out = []
    by_day: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_day[r["_day"]].append(r)
    out.append(f"{'날짜':<10}  {'방문자':>4}  {'화면 로드':>6}  {'화면 이동':>6}  {'점검 시작':>6}  {'코드 없이':>6}  {'오류':>4}")
    for day in sorted(by_day):
        rs = by_day[day]
        visitors = {r.get("v") for r in rs if r.get("v")}
        out.append(f"{day:<10}  {len(visitors):>6}  {sum(map(is_app_load, rs)):>9}  {sum(r.get('kind') == 'view' for r in rs):>9}  "
                   f"{sum(map(is_run_start, rs)):>9}  {sum(r.get('kind') == 'http' and r.get('s') == 401 for r in rs):>9}  "
                   f"{sum(map(is_error, rs)):>6}")

    out.append("")
    out.append("방문자별")
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[r.get("v") or "(번호 없음)"].append(r)
    for v, rs in sorted(groups.items(), key=lambda kv: kv[1][0]["ts"]):
        first, last = rs[0]["ts"], rs[-1]["ts"]
        agent = Counter(f"{r.get('dev')}/{r.get('br')}/{r.get('os')}" for r in rs).most_common(1)[0][0]
        place = Counter(" ".join(x for x in (r.get("cc"), r.get("city")) if x) for r in rs).most_common(1)[0][0] or "위치 모름"
        runs = sorted({x for x in map(opened_run, rs) if x})
        refs = sorted({r["ref"] for r in rs if r.get("ref")})
        line = (f"- {v}  {first[5:16].replace('T', ' ')} ~ {last[5:16].replace('T', ' ')}  {agent}  {place}  "
                f"로드 {sum(map(is_app_load, rs))} · 화면 {sum(r.get('kind') == 'view' for r in rs)} · "
                f"점검 시작 {sum(map(is_run_start, rs))} · 코드 없이 {sum(r.get('kind') == 'http' and r.get('s') == 401 for r in rs)} · "
                f"오류 {sum(map(is_error, rs))}")
        out.append(line)
        if runs:
            out.append(f"    열어 본 점검: {', '.join(runs)}")
        if refs:
            out.append(f"    들어온 곳: {', '.join(refs)}")

    errors = [r for r in rows if is_error(r)]
    if errors:
        out.append("")
        out.append("오류")
        for r in errors[-40:]:
            what = (f"화면 오류 [{r.get('where', '')}] {r.get('message', '')} ({r.get('source', '')}:{r.get('line', '')}) {r.get('route', '')}"
                    if r.get("kind") == "error" else f"서버 {r.get('s')} {r.get('m')} {r.get('p')} {r.get('err', '')}")
            out.append(f"- {r['ts'][5:19].replace('T', ' ')}  {r.get('v')}  {what}")

    slow = sorted((r for r in rows if r.get("kind") == "http" and isinstance(r.get("ms"), int)), key=lambda r: -r["ms"])[:5]
    if slow:
        out.append("")
        out.append("오래 걸린 요청(실행 기록 스트림 포함)")
        for r in slow:
            out.append(f"- {r['ts'][5:19].replace('T', ' ')}  {r['ms']}ms  {r.get('s')} {r.get('m')} {r.get('p')}")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", default="runs/logs/access")
    ap.add_argument("--since", help="YYYY-MM-DD(포함)")
    ap.add_argument("--until", help="YYYY-MM-DD(포함)")
    ap.add_argument("--test", action="store_true", help="시험 접속(DiliGentQA·상태 점검)도 포함")
    ap.add_argument("--bots", action="store_true", help="봇(배포 미리보기 캡처·크롤러·명령줄 요청)도 포함")
    a = ap.parse_args(argv)
    d = Path(a.dir)
    if not d.is_dir():
        print(f"기록 폴더가 없습니다: {d}")
        return 1
    print(f"접속 기록: {d} · {'시험 접속 포함' if a.test else '시험 접속 제외'} · {'봇 포함' if a.bots else '봇 제외'}")
    print(summarize(load(d, a.since, a.until, a.test, a.bots)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

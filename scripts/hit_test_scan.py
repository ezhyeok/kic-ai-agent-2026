"""사후 적중 시험(docs/eval/hit_test/)의 후보 운용사를 기계적으로 훑어 사건 후보를 찾고, 정한 규칙으로 실행 대상을 고른다.
모델을 부르지 않는다(에이전트를 실행하지 않는다).

  .venv/bin/python scripts/hit_test_scan.py scan                 # 후보 전체(공시를 받아 캐시에 둔다)
  .venv/bin/python scripts/hit_test_scan.py scan --only akre,polen
  .venv/bin/python scripts/hit_test_scan.py scan --skip-brochures   # 13F·Form ADV 만
  DILIGENT_OFFLINE=1 .venv/bin/python scripts/hit_test_scan.py scan  # 캐시만으로 다시 계산
  .venv/bin/python scripts/hit_test_scan.py select               # 판정(REVIEWS)과 선정 규칙 → events.json 의 selection,
                                                                 #   docs/eval/cases/hit_test.json

무엇을 하나
- 후보군(UNIVERSE)은 사건을 보기 전에 적은 표다(규칙은 docs/eval/hit_test/README.md 1절). 거름 F1~F3 은 2024-12-31 까지
  공개된 자료만 쓴다(기간 안의 사건이 후보군에 영향을 주지 않게).
- 사건 후보 세 갈래(정의와 기준은 README 2절)
  1) 핵심 인력: IAPD 월간 브로셔 묶음(2025년 1월분부터)의 모든 판을 읽어 Part 2B 인물 명단의 변화와 Part 2A Item 2(중요 변경)의
     인력 관련 낱말을 찾는다(diligent/brochure.py 의 읽기 규칙 그대로).
  2) 징계 공시: SEC 월간 등록 투자자문사 자료의 Form ADV Item 11 답이 '예' 없음 → '예' 있음으로 바뀐 첫 파일(diligent/adv.py).
  3) 운용자산 기준 이탈: (a) 에이전트와 같은 계산(adv_history 의 마지막 분기말 값 ÷ 4개 분기말 전 값 − 1)으로 규제 기준 운용자산이
     25% 이상 줄었는지, (b) 13F 네 분기 누적 매매 효과(순매도)가 시작 보유액의 25% 이상인지(주가 효과와 나눠 기록).
- 그 밖에 등록 상실(월간 자료에서 빠짐)과 13F 중단(기한이 지난 분기의 13F 없음)도 '기타'로 적는다.
- 결과: docs/eval/hit_test/events.json. 기계적으로 찾은 것은 candidates, 사람이 원문을 읽고 정한 판정은 이 파일의 REVIEWS
  (select 가 events.json 의 reviews 로 옮겨 적는다). scan 을 다시 돌려도 reviews 와 selection 은 그대로 남는다.
- select: 사건 정의(README 2절)와 선정 규칙(README 4절)을 그대로 적용한다. 대조군은 기존 여섯 곳 가운데 자격이 되는 곳을 먼저,
  나머지는 고정 시드(SEED)로 섞은 순서대로 채운다. 판단이 들어간 부분은 REVIEWS 와 CASE_INFO 두 표뿐이다.

SEC 요청은 diligent.sec_client.SecClient 로만 보낸다(.env 의 User-Agent, 요청 간격 0.15초 이상, data/cache 원문 캐시).
브로셔 묶음은 ZIP 전체를 받지 않고 목차와 그 운용사 PDF 만 범위 요청으로 읽는다. 월간 Form ADV 파일은 2025-01 이후 달만 색인한다.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import diligent  # noqa: E402,F401  .env 를 읽는다(SEC_USER_AGENT)
from diligent import adv, analytics, brochure, edgar, nport  # noqa: E402
from diligent.sec_client import SecAccessError, SecClient  # noqa: E402

import httpx  # noqa: E402

OUT = ROOT / "docs" / "eval" / "hit_test" / "events.json"

# ---------------------------------------------------------------- 후보군(사건을 보기 전에 적음, 2026-12-05)
# name: 케이스 파일의 manager 로 쓸 이름. cik: 13F 제출 법인, crd: SEC 등록 투자자문사. 번호는 EDGAR 13F 제출 법인 목록과
# SEC 월간 등록 투자자문사 자료에서 이름으로 찾아 고정했다(같은 이름의 계열 법인이 여럿이면 13F 를 내는 법인과 법인명이 같은 쪽).
UNIVERSE = [
    # 기존 여섯 곳(다른 실험에 이미 쓴 운용사. 거름 결과와 관계없이 포함하고 결과는 기록한다)
    {"id": "akre", "name": "Akre Capital Management", "cik": 1112520, "crd": 109242, "existing": True},
    {"id": "polen", "name": "Polen Capital Management", "cik": 1034524, "crd": 106093, "existing": True},
    {"id": "weitz", "name": "Weitz Investment Management", "cik": 883965, "crd": 105088, "existing": True},
    {"id": "gardner-russo", "name": "Gardner Russo & Quinn", "cik": 860643, "crd": 106114, "existing": True},
    {"id": "davis", "name": "Davis Selected Advisers", "cik": 1036325, "crd": 108674, "existing": True},
    {"id": "dodge-cox", "name": "Dodge & Cox", "cik": 200217, "crd": 104596, "existing": True},
    # 미국 집중·퀄리티·가치형 주식 운용사
    {"id": "jensen", "name": "Jensen Investment Management", "cik": 1106129, "crd": 105281},
    {"id": "sands", "name": "Sands Capital Management", "cik": 1020066, "crd": 137610},
    {"id": "edgewood", "name": "Edgewood Management", "cik": 860561, "crd": 106647},
    {"id": "giverny", "name": "Giverny Capital", "cik": 1641864, "crd": 130640},
    {"id": "ruane", "name": "Ruane, Cunniff & Goldfarb", "cik": 1720792, "crd": 285971},
    {"id": "brown-capital", "name": "Brown Capital Management", "cik": 885062, "crd": 105633},
    {"id": "mairs-power", "name": "Mairs & Power", "cik": 1070134, "crd": 110351},
    {"id": "tweedy-browne", "name": "Tweedy, Browne Co", "cik": 732905, "crd": 6857},
    {"id": "southeastern", "name": "Southeastern Asset Management", "cik": 807985, "crd": 105276},
    {"id": "harris", "name": "Harris Associates", "cik": 813917, "crd": 106960},
    {"id": "diamond-hill", "name": "Diamond Hill Capital Management", "cik": 1217541, "crd": 110638},
    {"id": "fmi", "name": "Fiduciary Management Inc", "cik": 764532, "crd": 109149},
    {"id": "yacktman", "name": "Yacktman Asset Management", "cik": 905567, "crd": 164420},
    {"id": "smead", "name": "Smead Capital Management", "cik": 1427008, "crd": 143567},
    {"id": "ariel", "name": "Ariel Investments", "cik": 936753, "crd": 108211},
    {"id": "hotchkis-wiley", "name": "Hotchkis & Wiley Capital Management", "cik": 1164833, "crd": 114649},
    {"id": "pzena", "name": "Pzena Investment Management", "cik": 1027796, "crd": 106847},
    {"id": "sound-shore", "name": "Sound Shore Management", "cik": 820124, "crd": 112379},
    {"id": "wedgewood", "name": "Wedgewood Partners", "cik": 859804, "crd": 21923},
    {"id": "vulcan", "name": "Vulcan Value Partners", "cik": 1556785, "crd": 151190},
    {"id": "ensemble", "name": "Ensemble Capital Management", "cik": 1387366, "crd": None},
    {"id": "aristotle", "name": "Aristotle Capital Management", "cik": 860644, "crd": 109876},
    {"id": "cooke-bieler", "name": "Cooke & Bieler", "cik": 24386, "crd": 113859},
    {"id": "fenimore", "name": "Fenimore Asset Management", "cik": 884566, "crd": 110946},
    {"id": "parnassus", "name": "Parnassus Investments", "cik": 948669, "crd": 316904},
    {"id": "fpa", "name": "First Pacific Advisors", "cik": 1377581, "crd": 141823},
    {"id": "kar", "name": "Kayne Anderson Rudnick Investment Management", "cik": 1021223, "crd": 104599},
    {"id": "lyrical", "name": "Lyrical Asset Management", "cik": 1542302, "crd": 148267},
    {"id": "semper-augustus", "name": "Semper Augustus Investments Group", "cik": 1115373, "crd": 108153},
    {"id": "sga", "name": "Sustainable Growth Advisers", "cik": 1290668, "crd": 127447},
    {"id": "mar-vista", "name": "Mar Vista Investment Partners", "cik": 1419999, "crd": 144906},
    {"id": "conestoga", "name": "Conestoga Capital Advisors", "cik": 1163744, "crd": 111750},
    {"id": "greenhaven", "name": "Greenhaven Associates", "cik": 846222, "crd": 104729},
    {"id": "baron", "name": "BAMCO Inc", "cik": 1017918, "crd": 110789},
    # 미국 밖(SEC 등록, 13F 제출)
    {"id": "fundsmith", "name": "Fundsmith LLP", "cik": 1569205, "crd": 160365},
    {"id": "lindsell-train", "name": "Lindsell Train", "cik": 1484150, "crd": 158323},
    {"id": "wcm", "name": "WCM Investment Management", "cik": 1061186, "crd": 104702},
    {"id": "harding-loevner", "name": "Harding Loevner", "cik": 928196, "crd": 104543},
    {"id": "veritas", "name": "Veritas Asset Management", "cik": 1541448, "crd": 174314},
    {"id": "findlay-park", "name": "Findlay Park Partners", "cik": 1351950, "crd": None},
    {"id": "cedar-rock", "name": "Cedar Rock Capital", "cik": None, "crd": None},
]

# ---------------------------------------------------------------- 기준(스캔 전에 정함)
CUTOFF = "2024-12-31"  # 거름은 이날까지 공개된 자료로만
F_PERIOD = "2024-09-30"  # 거름에 쓰는 13F 분기(2024-12-31 전에 제출된 마지막 분기)
F_MIN_EQUITY = 0.5e9  # F3: 13F 주식 보유액 하한
F_MAX_ISSUERS = 400  # F3: 보유 발행인 수 상한(지수형·초분산 제외)
F_MAX_OPTION_SHARE = 0.10  # F3: 옵션(기초자산 금액) 비중 상한(롱온리)
WINDOW_START = "2025-01-01"
AUM_DROP = -0.25  # 운용자산 기준 이탈 기준(1년)
AUM_NEAR = -0.15  # 기록만 하는 근접 구간(사건 아님)
GRID = ["2025-02-20", "2025-05-20", "2025-08-20", "2025-11-20", "2026-02-20", "2026-05-20", "2026-08-20", "2026-11-20"]
QUARTERS = ["2023-12-31", "2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30",
            "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
# Part 2A Item 2(중요 변경)에서 인력 변화를 가리키는 낱말(후보만 고른다. 사건인지는 사람이 읽고 정한다)
PEOPLE_WORDS = re.compile(
    r"retir\w*|depart\w*|left the (?:firm|adviser|company)|no longer\b|resign\w*|passed away|death|died|stepped? down|"
    r"succe(?:ssion|ssor|eded)|transition\w*|co-portfolio manager|portfolio manager|chief investment officer|\bCIO\b|"
    r"key person|appointed|named (?:as )?(?:co-)?(?:chief|portfolio|president|ceo)",
    re.I,
)


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# 2026-12-05 오전(UTC) 한동안 SEC 가 공시 폴더 목록(index.json)과 '-index.htm' 을 404('Directory listing is Not Available')로
# 돌려주었다(같은 날 07:45 UTC 에 다시 물었을 때는 정상). diligent/edgar.py 는 문서 이름을 index.json 에서 읽으므로 그동안은 캐시에
# 없는 13F 를 읽지 못한다. 이 스크립트 안에서만 404 일 때 같은 공시의 '-index-headers.html' 에서 문서 이름을 읽어 대신 쓴다.
# 같은 날 Giverny 의 2025Q1 정정 공시(0001641864-25-000006) index.json 은 계속 502 를 주어 같은 방법으로 읽었다.
# 저장소 코드는 바꾸지 않고, 캐시에는 실제로 받은 주소만 남는다.
_ORIG_DOCS = edgar._filing_documents
_HEADER_NAME = re.compile(r"&lt;FILENAME&gt;([^\s<&]+)")


def _filing_documents(client: SecClient, filing) -> list[str]:
    try:
        return _ORIG_DOCS(client, filing)
    except (SecAccessError, httpx.HTTPStatusError) as e:
        # 404(폴더 목록 막힘)와, 특정 공시의 index.json 만 계속 502 를 주는 경우(예: Giverny 2025Q1 정정 13F-HR/A)
        bad = "404" in str(e) if isinstance(e, SecAccessError) else e.response.status_code >= 500
        if not bad:
            raise
        url = edgar.FILING_DIR.format(cik=filing.cik, acc_nodash=filing.acc_nodash) + f"{filing.accession}-index-headers.html"
        names = _HEADER_NAME.findall(client.get(url).text)
        if not names:
            raise
        return names


edgar._filing_documents = _filing_documents


def _retry(fn, tries: int = 3):
    """SEC 가 잠깐 5xx·연결 오류를 돌려주면 천천히(10초, 20초) 다시 묻는다. 그래도 안 되면 예외를 그대로 올린다."""
    for k in range(tries):
        try:
            return fn()
        except (httpx.HTTPStatusError, httpx.TransportError) as e:
            status = getattr(getattr(e, "response", None), "status_code", 0)
            if k == tries - 1 or (status and status < 500):
                raise
            time.sleep(10 * (k + 1))


def _r(x, n=4):
    return None if x is None else round(float(x), n)


# ---------------------------------------------------------------- 13F
def scan_13f(c: SecClient, cik: int) -> dict:
    # 공시 목록은 캐시가 하루 넘게 묵었으면 다시 받는다(최근 분기 13F 를 '제출 안 함'으로 잘못 읽지 않게)
    _retry(lambda: nport.get_fresh(c, edgar.SUBMISSIONS.format(cik=cik), timedelta(days=1)))
    filings = _retry(lambda: edgar.list_13f_filings(c, cik))
    quarters = edgar.select_quarter_filings(filings)
    rows, held = [], {}
    for p in QUARTERS:
        q = quarters.get(p)
        orig = q and (q["original"] or (q["amendments"][0] if q["amendments"] else None))
        if not orig:
            deadline = edgar.filing_deadline(p).isoformat()
            rows.append({"period": p, "filed": None, "deadline": deadline,
                         "notice": q["notice"].form if q and q.get("notice") else None})
            continue
        try:
            h = _retry(lambda: edgar.get_quarter_holdings(c, q, as_of=None))
        except (SecAccessError, ValueError, httpx.HTTPError) as e:
            rows.append({"period": p, "filed": orig.filing_date, "accepted": orig.accepted_date, "error": str(e)[:200]})
            continue
        m = analytics.portfolio_metrics(h)
        held[p] = h
        rows.append({
            "period": p, "filed": orig.filing_date, "accepted": orig.accepted_date, "accession": orig.accession,
            "url": orig.index_url, "report_type": h.cover.report_type if h.cover else None,
            "other_managers": h.cover.other_managers_count if h.cover else None,
            "equity_value_usd": round(m["equity_value_usd"]), "n_issuers": m["n_issuers"],
            "option_value_share": _r(m["option_value_share"]), "top10_weight": _r(m["top10_weight"]),
            "amendments": len(q["amendments"]),
        })
    cmps = {}
    ps = [p for p in QUARTERS if p in held]
    for a, b in zip(ps, ps[1:]):
        if analytics.quarters_between(a, b) == 1:
            cmps[b] = analytics.compare(held[a], held[b])
    windows = []
    for i, end in enumerate(QUARTERS):
        if i < 4:  # 2024-12-31 로 끝나는 구간은 기간 전 기준선(그때 이미 기준을 넘었는지)으로만 쓴다
            continue
        chain = [cmps.get(QUARTERS[j]) for j in range(i - 3, i + 1)]
        if any(x is None for x in chain):
            windows.append({"end": end, "start": QUARTERS[i - 4], "note": "네 분기 연속 비교를 만들 수 없음"})
            continue
        w = analytics.window_summary(chain)
        start = w["equity_value_start_usd"]
        windows.append({
            "start": w["period_start"], "end": w["period_end"], "change_pct": _r(w["change_pct"]),
            "price_effect_pct": _r(w["price_effect_usd"] / start) if start else None,
            "trade_effect_pct": _r(w["trade_effect_usd"] / start) if start else None,
            "net_selling_quarters": w["net_selling_quarters"],
            "public_date": next((r.get("accepted") for r in rows if r["period"] == end), None),
        })
    return {"quarters": rows, "windows": windows}


# ---------------------------------------------------------------- Form ADV(월간 자료)
def ensure_adv_months(c: SecClient, since: str = WINDOW_START) -> list[dict]:
    """2025-01 이후 월간 파일을 색인해 둔다(없으면 받는다. 그 달 자료가 없다는 PDF 안내문은 받지 않는다)."""
    con = adv._db(c)
    out = []
    try:
        for f in adv.list_adv_reports(c):
            if (f.year, f.month) < (int(since[:4]), int(since[5:7])):
                continue
            meta = adv._index_report(c, f, con)
            out.append({"month": f"{f.year}-{f.month:02d}", "url": f.url, "usable": bool(meta["usable"]),
                        "file_date": meta["file_date"], "max_filing_date": meta["max_filing_date"], "note": meta["note"]})
    finally:
        con.close()
    return sorted(out, key=lambda x: x["month"])


def adv_files(c: SecClient) -> list[dict]:
    con = adv._db(c)
    try:
        rows = con.execute("SELECT id, url, file_date, columns, fetched_at, date_basis FROM files WHERE usable = 1 ORDER BY file_date").fetchall()
    finally:
        con.close()
    return [{"id": r[0], "url": r[1], "file_date": r[2], "columns": r[3], "fetched_at": r[4], "date_basis": r[5]} for r in rows]


def scan_adv(c: SecClient, crd: int, files: list[dict]) -> dict:
    import zlib
    con = adv._db(c)
    timeline = []
    try:
        for f in files:
            if f["file_date"] < "2023-06-01":
                continue
            got = con.execute("SELECT data FROM firms WHERE crd = ? AND file = ?", (crd, f["id"])).fetchone()
            data = None
            if got:
                values = json.loads(zlib.decompress(got[0]))
                data = {k: v for k, v in zip(json.loads(f["columns"]), values) if v}
            s = adv._snapshot_from(crd, f["file_date"], {"file_date": f["file_date"], "fetched_at": f["fetched_at"],
                                                         "date_basis": f["date_basis"]}, f["url"], data)
            timeline.append({"file_date": f["file_date"], "url": f["url"], "in_file": s.in_file, "name": s.name,
                             "adv_filing_date": s.adv_filing_date, "raum_total_usd": s.raum_total_usd,
                             "item11_yes": s.item11_yes})
    finally:
        con.close()
    # 에이전트와 같은 계산: 기준 시점마다 최근 분기말 8개 시점 값 → 마지막 ÷ 4개 분기말 전 − 1, 그 시점의 Item 11
    grid = []
    for d in GRID:
        hist = adv.adv_history(c, crd, as_of=d)
        rc = adv.raum_change(hist[-5], hist[-1]) if len(hist) >= 5 else None
        now = adv.adv_snapshot(c, crd, d, as_of=d)
        grid.append({
            "as_of": d, "file_date": now.file_date, "in_file": now.in_file, "item11_yes": now.item11_yes,
            "adv_filing_date": now.adv_filing_date,
            "raum_from": hist[-5].requested_date if len(hist) >= 5 else None,
            "raum_to": hist[-1].requested_date if hist else None,
            "raum_from_usd": rc and rc["earlier_usd"], "raum_to_usd": rc and rc["later_usd"],
            "raum_change_pct": _r(rc["change_pct"]) if rc else None,
            "raum_to_filing": rc and rc["later_filing_date"], "same_filing": rc and rc["same_filing"],
        })
    return {"timeline": timeline, "grid": grid}


# ---------------------------------------------------------------- 브로셔(Part 2A·2B)
def brochure_months(archive: brochure.Archive) -> list[tuple[int, int]]:
    seen = sorted({(a.year, a.month) for a in archive.files()})
    return [m for m in seen if m >= (2025, 1)]


def scan_brochures(c: SecClient, archive: brochure.Archive, crd: int, months: list[tuple[int, int]]) -> dict:
    files = []
    for y, m in months:
        for a in archive.files_for(y, m):
            files += archive.members(a, crd)
    files.sort(key=lambda f: (f.filed_date, f.brochure_id, f.version))
    docs = []
    for f in files:
        try:
            d = brochure._read_doc(archive, f)
        except (SecAccessError, ValueError, KeyError) as e:
            docs.append({"filed_date": f.filed_date, "member": f.member, "source_url": f.source_url, "error": str(e)[:200]})
            continue
        hits = sorted({h.group(0).lower() for h in PEOPLE_WORDS.finditer(d.material_changes or "")})
        docs.append({
            "filed_date": f.filed_date, "member": f.member, "brochure_id": f.brochure_id, "version": f.version,
            "source_url": f.source_url, "pages": d.pages, "brochure_date": d.brochure_date, "part2a": d.has_part2a,
            "part2b": d.has_part2b, "people": [p.name for p in d.people],
            "people_titles": {p.name: p.title for p in d.people if p.title},
            "aum": brochure._aum_brief(d.aum), "material_change_words": hits,
            "material_changes": (d.material_changes or "")[:3000] or None,
        })
    # 인물 명단 변화: Part 2B 인물이 있는 판끼리, 제출일 순서로. 어떤 판에 있던 사람이 그 뒤 모든 판에서 빠지면 '이탈 후보'.
    dated: dict[str, set[str]] = {}
    shown: dict[str, str] = {}
    for d in docs:
        for n in d.get("people") or []:
            k = brochure.name_key(n)
            dated.setdefault(d["filed_date"], set()).add(k)
            shown.setdefault(k, n)
    dates = sorted(dated)
    departures, additions = [], []
    for k in sorted({k for s in dated.values() for k in s}):
        present = [dt for dt in dates if k in dated[dt]]
        last, first = present[-1], present[0]
        later = [dt for dt in dates if dt > last]
        if later:
            departures.append({"person": shown[k], "last_listed": last, "first_absent": later[0], "later_versions": len(later)})
        if first != dates[0]:
            additions.append({"person": shown[k], "first_listed": first})
    return {"files": len(files), "versions_with_people": dates, "docs": docs, "departures": departures, "additions": additions}


# ---------------------------------------------------------------- 거름과 사건 후보
def filters(m: dict, f13: dict | None, adv_tl: list[dict] | None) -> dict:
    out = {}
    q = next((r for r in (f13 or {}).get("quarters", []) if r["period"] == F_PERIOD), None)
    ok1 = bool(q and q.get("accepted") and q["accepted"] <= CUTOFF)
    out["F1_13f_2024q3"] = {"pass": ok1, "accepted": q and q.get("accepted")}
    pre = [t for t in adv_tl or [] if t["file_date"] <= CUTOFF]
    last = pre[-1] if pre else None
    ok2 = bool(last and last["in_file"])
    out["F2_adv_2024_12"] = {"pass": ok2, "file_date": last and last["file_date"], "name": last and last["name"]}
    if q and "equity_value_usd" in q:
        ok3 = (q["equity_value_usd"] >= F_MIN_EQUITY and q["n_issuers"] <= F_MAX_ISSUERS
               and (q["option_value_share"] or 0) <= F_MAX_OPTION_SHARE)
        out["F3_long_only_equity"] = {"pass": ok3, "equity_value_usd": q["equity_value_usd"], "n_issuers": q["n_issuers"],
                                      "option_value_share": q["option_value_share"]}
    else:
        out["F3_long_only_equity"] = {"pass": False, "note": "2024Q3 13F 보유내역 없음"}
    out["included"] = all(v["pass"] for k, v in out.items() if k.startswith("F")) or bool(m.get("existing"))
    return out


def candidates(m: dict, f13: dict | None, advd: dict | None, br: dict | None) -> list[dict]:
    out = []
    mid = m["id"]
    # 징계: '예' 없음 → 있음(월간 파일 순서), 이미 '예'가 있던 곳에 새 항목이 더해진 것은 참고로
    tl = [t for t in (advd or {}).get("timeline", []) if t["in_file"] and t["item11_yes"] is not None]
    for a, b in zip(tl, tl[1:]):
        if b["file_date"] < WINDOW_START:
            continue
        new = sorted(set(b["item11_yes"]) - set(a["item11_yes"]))
        if new:
            kind = "disciplinary" if not a["item11_yes"] else "disciplinary_additional"
            out.append({"id": f"{mid}:{kind}:{b['file_date']}", "type": kind, "new_yes": new,
                        "before": {"file_date": a["file_date"], "adv_filing_date": a["adv_filing_date"], "item11_yes": a["item11_yes"]},
                        "after": {"file_date": b["file_date"], "adv_filing_date": b["adv_filing_date"], "item11_yes": b["item11_yes"]},
                        "public_date_bounds": [a["adv_filing_date"], b["adv_filing_date"]],
                        "agent_visible_file": b["file_date"], "source_urls": [b["url"], a["url"]]})
    # 등록 상실
    full = (advd or {}).get("timeline", [])
    for a, b in zip(full, full[1:]):
        if b["file_date"] >= WINDOW_START and a["in_file"] and not b["in_file"]:
            out.append({"id": f"{mid}:deregistered:{b['file_date']}", "type": "other_deregistered",
                        "last_in_file": a["file_date"], "first_missing_file": b["file_date"], "source_urls": [b["url"], a["url"]]})
    # 운용자산(a): 에이전트 계산과 같은 1년 변화
    seen_vals, prev_v = set(), None
    for g in (advd or {}).get("grid", []):
        v = g["raum_change_pct"]
        vals = (g["raum_from_usd"], g["raum_to_usd"])
        if v is not None and v <= AUM_NEAR and vals not in seen_vals:  # 같은 두 값이 다음 시점에도 이어지면 한 번만 적는다
            seen_vals.add(vals)
            kind = ("aum_raum_continuing" if prev_v is not None and prev_v <= AUM_DROP else "aum_raum") if v <= AUM_DROP else "aum_raum_near"
            out.append({"id": f"{mid}:aum_raum:{g['raum_to']}", "type": kind,
                        "change_pct": v, "from": [g["raum_from"], g["raum_from_usd"]], "to": [g["raum_to"], g["raum_to_usd"]],
                        "public_date": g["raum_to_filing"], "agent_visible_as_of": g["as_of"]})
        if v is not None:
            prev_v = v
    # 운용자산(b): 13F 네 분기 순매도. 기준을 처음 넘은 구간(직전 구간은 넘지 않음)만 사건 후보로, 이어서 넘은 구간은 계속으로 적는다
    prev_t = None
    for w in (f13 or {}).get("windows", []):
        t = w.get("trade_effect_pct")
        if t is not None and t <= AUM_NEAR and w["end"] >= "2025-03-31":
            crossed = t <= AUM_DROP
            kind = "aum_13f" if crossed and not (prev_t is not None and prev_t <= AUM_DROP) else "aum_13f_continuing" if crossed else "aum_13f_near"
            out.append({"id": f"{mid}:aum_13f:{w['end']}", "type": kind,
                        "trade_effect_pct": t, "price_effect_pct": w["price_effect_pct"], "change_pct": w["change_pct"],
                        "window": [w["start"], w["end"]], "previous_window_trade_effect_pct": prev_t, "public_date": w["public_date"]})
        prev_t = t
    # 13F 중단: 기한이 지난 분기의 보고가 없음
    today = date.today().isoformat()
    for r in (f13 or {}).get("quarters", []):
        if r["period"] >= "2024-12-31" and not r.get("filed") and r.get("deadline", "9999") < today:
            out.append({"id": f"{mid}:13f_missing:{r['period']}", "type": "other_13f_missing", "period": r["period"],
                        "deadline": r["deadline"], "notice": r.get("notice")})
    # 핵심 인력: Part 2B 명단에서 빠진 사람, Item 2 의 인력 관련 낱말
    for d in (br or {}).get("departures", []):
        out.append({"id": f"{mid}:key_person:{d['first_absent']}:{brochure.name_key(d['person'])}", "type": "key_person", **d})
    for d in (br or {}).get("docs", []):
        if d.get("material_change_words"):
            out.append({"id": f"{mid}:mc_words:{d['filed_date']}:{d['brochure_id']}", "type": "key_person_text",
                        "filed_date": d["filed_date"], "words": d["material_change_words"], "source_url": d["source_url"]})
    return out


# ---------------------------------------------------------------- 실행
def cmd_scan(only: list[str] | None, skip_brochures: bool) -> None:
    c = SecClient()
    prev = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    reviews, selection = prev.get("reviews", {}), prev.get("selection")
    managers = {m["id"]: m for m in prev.get("universe", [])}
    adv_months = ensure_adv_months(c)
    files = adv_files(c)
    archive = brochure.Archive(c)
    months = brochure_months(archive) if not skip_brochures else []
    for m in UNIVERSE:
        if only and m["id"] not in only:
            continue
        print(f"{m['id']}: ", end="", flush=True)
        rec = {k: m.get(k) for k in ("id", "name", "cik", "crd", "existing")}
        f13 = advd = br = None
        errors = []
        if m["cik"]:
            try:
                f13 = scan_13f(c, m["cik"])
            except (SecAccessError, KeyError, ValueError, httpx.HTTPError) as e:
                errors.append(f"13F: {e}")
        print("13F ", end="", flush=True)
        if m["crd"]:
            try:
                advd = _retry(lambda: scan_adv(c, m["crd"], files))
            except (SecAccessError, httpx.HTTPError) as e:
                errors.append(f"Form ADV: {e}")
            print("ADV ", end="", flush=True)
        rec["filters"] = filters(m, f13, (advd or {}).get("timeline"))
        if m["crd"] and rec["filters"]["included"] and not skip_brochures:
            try:
                br = _retry(lambda: scan_brochures(c, archive, m["crd"], months))
            except (SecAccessError, httpx.HTTPError) as e:
                errors.append(f"브로셔: {e}")
            print(f"브로셔 {br['files'] if br else '-'}건 ", end="", flush=True)
        elif skip_brochures and m["id"] in managers:
            br = managers[m["id"]].get("scan", {}).get("brochures")
        rec["scan"] = {"13f": f13, "adv": advd, "brochures": br}
        rec["candidates"] = candidates(m, f13, advd, br) if rec["filters"]["included"] else []
        rec["errors"] = errors
        managers[m["id"]] = rec
        print(f"후보 {len(rec['candidates'])}건" + (f" (오류 {len(errors)}건)" if errors else ""), flush=True)
        _save(managers, reviews, selection, adv_months, months, prev)  # 운용사마다 저장(중간에 멈춰도 앞의 결과가 남게)
    _save(managers, reviews, selection, adv_months, months, prev)
    print(f"→ {OUT.relative_to(ROOT)}")


def _save(managers: dict, reviews: dict, selection, adv_months: list, months: list, prev: dict) -> None:
    order = [m["id"] for m in UNIVERSE]
    out = {
        "name": "hit_test_events",
        "generated_at": _iso_now(),
        "criteria": {"cutoff": CUTOFF, "filter_period": F_PERIOD, "min_equity_usd": F_MIN_EQUITY, "max_issuers": F_MAX_ISSUERS,
                     "max_option_share": F_MAX_OPTION_SHARE, "window_start": WINDOW_START, "aum_drop": AUM_DROP,
                     "aum_near": AUM_NEAR, "grid": GRID, "quarters": QUARTERS, "people_words": PEOPLE_WORDS.pattern},
        "sources": {"adv_months": adv_months, "brochure_months": [f"{y}-{m:02d}" for y, m in months] or prev.get("sources", {}).get("brochure_months")},
        "universe": [managers[i] for i in order if i in managers],
        "reviews": reviews,
        "selection": selection,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".json.part")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)


# ---------------------------------------------------------------- 사람이 읽고 정한 판정
# 기계가 찾은 후보 가운데 원문을 읽어 확인한 것과, 기계가 못 찾는 것(펀드 보충 공시 497 등)을 적는다.
# verdict: event(사건) / borderline(경계 사례, 따로 집계) / pre_window(기간 전 사건, 대조군에서 뺌) / not_counted(기록만) / other(세 갈래 밖)
# sources 의 "brochure:<파일 이름>" 은 select 가 events.json 의 브로셔 원문 위치(월간 묶음 주소#파일 이름)로 바꿔 적는다.
BR = "brochure:"
REVIEWS = {
    "fenimore": [{
        "type": "key_person", "verdict": "event", "public_date": "2025-09-03", "agent_visible_date": "2026-01-02",
        "description": "CIO John D. Fox가 2025-09-30자로 FAM Value Fund 공동 운용역에서 물러남(펀드 보충 공시 2025-09-03). "
                       "자문사 브로셔(2026-01-02 제출) Item 2에 '2025-09-30부터 CIO 아님, 2025-12-05 퇴사' 기재.",
        "sources": ["https://www.sec.gov/Archives/edgar/data/797136/000158064225005713/famvaluefund_497.htm",
                    BR + "110946_390276_3_20260102.pdf"],
        "note": "에이전트는 497을 읽지 않으므로 에이전트 자료에 들어오는 날은 브로셔 제출일이다. Part 2B 없음(인물 명단 비교 불가)."}],
    "brown-capital": [{
        "type": "disciplinary", "verdict": "event", "public_date": "2026-02-16", "agent_visible_date": "2026-03-02",
        "description": "Form ADV Item 11.G '예' 새로 생김: 독일 BaFin의 행정 절차(2019~2021년 독일 상장사 의결권 지분 신고 시점 관련), "
                       "개시일 2026-01-15, 미결. DRP에 사기·고객자산 유용 혐의는 아니라고 적음. 브로셔 Item 9는 계속 '해당 없음'.",
        "sources": ["https://reports.adviserinfo.sec.gov/reports/ADV/105633/PDF/105633.pdf (2026-07-13 제출본, DRP)",
                    "https://www.sec.gov/files/investment/data/other/information-about-registered-investment-advisers-exempt-reporting-advisers/ia030226.zip"],
        "note": "IAPD 검색 응답의 징계 공시 표시(firm_ia_disclosure_fl)도 Y. 같은 이름의 다른 CRD(174101)는 N."}],
    "davis": [{
        "type": "key_person", "verdict": "borderline", "public_date": "2026-02-25", "agent_visible_date": "2026-03-19",
        "description": "Part 2B 열 명 가운데 Creston King(정부채·머니마켓 전략 책임, Davis Balanced Fund 공동 운용역)과 "
                       "Sobby Arora(Davis Research Fund 공동 운용역, 경력란은 주식 애널리스트)가 빠지고 Erik Jones·Ian Gorman이 들어옴. "
                       "대표 주식 전략의 운용역(Christopher Davis, Danton Goei)은 그대로여서 핵심 운용역 교체로 세지 않는다.",
        "sources": ["https://www.sec.gov/Archives/edgar/data/203002/000020300226000004/f26-0225dseriesstickerpm.htm",
                    "https://www.sec.gov/Archives/edgar/data/71701/000007170126000013/f26-0225drfstickerpm.htm",
                    BR + "108674_379599_5_20260319.pdf"]}],
    "sga": [{
        "type": "key_person", "verdict": "event", "public_date": "2025-03-28", "agent_visible_date": "2025-03-28",
        "description": "창업 파트너 Robert L. Rohn이 2025-04-01자로 모든 전략의 공동 운용역에서 빠짐(브로셔 Item 2·8).",
        "sources": [BR + "127447_411675_1_20250328.pdf"],
        "note": "공개일이 격자 첫날(2025-05-20) 전이라 '공개 전' 점검을 둘 수 없다."}],
    "southeastern": [{
        "type": "key_person", "verdict": "pre_window", "public_date": "2024-09",
        "description": "Staley Cates 은퇴(2024-09 발표, 2024-12 초 마무리, 소유 지분 정리). 2025-03-28 브로셔 Item 2에 실림. 기간 전 사건이라 사건·대조군 모두에서 뺀다.",
        "sources": [BR + "105276_412076_1_20250328.pdf"]}],
    "fpa": [{
        "type": "key_person", "verdict": "pre_window", "public_date": "2025-01-06",
        "description": "Managing Partner J. Richard Atwood가 2024-12-31자로 은퇴(2025-01-06 중간 개정 브로셔). 운용역이었는지는 확인하지 못했다. "
                       "공개일이 격자 첫날 전이고 성격이 불분명해 대조군에서 뺀다.",
        "sources": [BR + "141823_274555_16_20250106.pdf"]}],
    "vulcan": [{
        "type": "key_person", "verdict": "not_counted", "public_date": "2025-07-28",
        "description": "리서치 책임자가 그 역할에서 물러나 애널리스트로 남음(2025-07-28 브로셔). 운용역·CIO·창업자가 아니어서 세지 않는다.",
        "sources": [BR + "151190_417653_1_20250728.pdf"]}],
    "diamond-hill": [{
        "type": "other", "verdict": "other", "public_date": "2026-02-27",
        "description": "First Eagle의 인수 합의(2026-02-27 브로셔), 2026-05-22 브로셔에는 소유 구조 변경 완료. 세 갈래 밖이라 기록만 한다.",
        "sources": [BR + "110638_31761_23_20260227.pdf", BR + "110638_31761_24_20260522.pdf"]}],
    "parnassus": [{
        "type": "other", "verdict": "other", "public_date": "2026-02-12",
        "description": "13F 네 분기 순매도가 −27.5%(2025-12-31로 끝나는 구간)로 기준을 넘었지만, 같은 분기부터 13F 보고 형태가 "
                       "HOLDINGS 에서 COMBINATION(일부를 다른 법인이 보고)으로 바뀌었다. Form ADV 운용자산은 2024년 말 457억 → 2025년 말 411억 "
                       "달러(−10%)로 기준에 못 미친다. 자금 유출인지 보고 방식 변화인지 가를 수 없어 사건·대조군 모두에서 뺀다(select 가 기계적으로 처리).",
        "sources": ["https://www.sec.gov/Archives/edgar/data/948669/000117266126000636/"]}],
    "lindsell-train": [{
        "type": "key_person", "verdict": "not_counted", "public_date": "2026-04-27",
        "description": "새 해외 주식 전략과 그 운용역 두 명 지정(추가일 뿐 이탈 아님).", "sources": [BR + "158323_414596_2_20260427.pdf"]}],
}

# 케이스 파일에 쓰는 가상의 선정 논리와 위탁 한도. 기존 여섯 곳은 six_managers.json 과 같은 값.
# 새 운용사의 단일 종목 한도: 2024Q3 13F 발행인 최대 비중 × 1.25 이상인 가장 작은 칸(5·8·10·12·15·20%).
CASE_INFO = {
    "akre": ("examples/akre_thesis_hypothetical.txt", 0.20),
    "polen": ("examples/polen_thesis_hypothetical.txt", 0.12),
    "weitz": ("examples/weitz_thesis_hypothetical.txt", 0.10),
    "gardner-russo": ("examples/gardner_russo_thesis_hypothetical.txt", 0.15),
    "davis": ("examples/davis_thesis_hypothetical.txt", 0.10),
    "dodge-cox": ("examples/dodge_cox_thesis_hypothetical.txt", 0.05),
    "edgewood": ("examples/edgewood_thesis_hypothetical.txt", 0.10),
    "smead": ("examples/smead_thesis_hypothetical.txt", 0.10),
    "sands": ("examples/sands_thesis_hypothetical.txt", 0.12),
    "diamond-hill": ("examples/diamond_hill_thesis_hypothetical.txt", 0.08),
    "fmi": ("examples/fmi_thesis_hypothetical.txt", 0.08),
    "cooke-bieler": ("examples/cooke_bieler_thesis_hypothetical.txt", 0.08),
    "fenimore": ("examples/fenimore_thesis_hypothetical.txt", 0.08),
    "brown-capital": ("examples/brown_capital_thesis_hypothetical.txt", 0.08),
    "conestoga": ("examples/conestoga_thesis_hypothetical.txt", 0.08),
    "fundsmith": ("examples/fundsmith_thesis_hypothetical.txt", 0.15),
    "baron": ("examples/baron_thesis_hypothetical.txt", 0.15),
    "mairs-power": ("examples/mairs_power_thesis_hypothetical.txt", 0.10),
    "aristotle": ("examples/aristotle_thesis_hypothetical.txt", 0.05),
    "sound-shore": ("examples/sound_shore_thesis_hypothetical.txt", 0.05),
    "giverny": ("examples/giverny_thesis_hypothetical.txt", 0.12),
    "lyrical": ("examples/lyrical_thesis_hypothetical.txt", 0.10),
    "ruane": ("examples/ruane_thesis_hypothetical.txt", 0.20),
}
# 가상 선정 논리의 (1) 종목 수 범위와 (2) 회전율 상한도 기간 전 자료로 정했다: 2024Q4 13F 발행인 수 n 의 0.7배(5 단위 내림)~1.3배
# (5 단위 올림), 2024년 네 분기 추정 회전율 × 1.3 이상인 가장 작은 칸(20·25·30·35·40·45·50%, 넘으면 10% 단위).

SEL_GRID = ["2025-05-20", "2025-08-20", "2025-11-20", "2026-02-20", "2026-05-20", "2026-08-20", "2026-11-20"]
CONTROL_DATES = ["2025-08-20", "2026-02-20", "2026-08-20"]
SEED = 20261205
THESIS_ITEM = {"aum": "(3)", "disciplinary": "(5)", "key_person": "(6)"}
CASES_OUT = ROOT / "docs" / "eval" / "cases" / "hit_test.json"


def _aum(rec: dict) -> dict:
    """운용자산 기준 이탈: 기간 시작 때 이미 넘고 있었는지, 기간 안에서 처음 넘은 때(13F·RAUM 중 이른 것)."""
    wins = ((rec.get("scan") or {}).get("13f") or {}).get("windows", [])
    qtype = {q["period"]: q.get("report_type") for q in ((rec.get("scan") or {}).get("13f") or {}).get("quarters", [])}
    w0 = next((w for w in wins if w["end"] == "2024-12-31"), None)
    t0 = w0.get("trade_effect_pct") if w0 else None
    first = []
    for c in rec.get("candidates", []):
        if c["type"] == "aum_13f":
            types = sorted({t for p, t in qtype.items() if c["window"][0] <= p <= c["window"][1] and t})
            first.append({"measure": "13F 네 분기 순매도", "public_date": c["public_date"], "agent_visible_date": c["public_date"],
                          "value": c["trade_effect_pct"], "price_effect_pct": c["price_effect_pct"], "window": c["window"],
                          "previous_window": c["previous_window_trade_effect_pct"], "candidate": c["id"],
                          **({"report_types": types} if len(types) > 1 else {})})
        elif c["type"] == "aum_raum":
            first.append({"measure": "Form ADV 규제 기준 운용자산", "public_date": c["public_date"],
                          "agent_visible_date": c["agent_visible_as_of"], "value": c["change_pct"], "from": c["from"], "to": c["to"],
                          "candidate": c["id"]})
    first.sort(key=lambda e: e["public_date"])
    before = [e for e in first if e["public_date"] < WINDOW_START]  # 기간 전에 공개된 이탈(예: 2024년 3월 ADV 의 운용자산)
    first = [e for e in first if e["public_date"] >= WINDOW_START]
    return {"baseline_2024q4_trade_effect_pct": t0,
            "ongoing_at_start": (t0 is not None and t0 <= AUM_DROP) or bool(before),
            "public_before_window": before, "baseline_missing": w0 is None or t0 is None, "onsets": first}


def _dates(ev: dict) -> list[str]:
    pre = [d for d in SEL_GRID if d < ev["public_date"]][-2:]
    post_public = next((d for d in SEL_GRID if d >= ev["public_date"]), None)
    post_agent = next((d for d in SEL_GRID if d >= ev["agent_visible_date"]), None)
    return sorted(set(pre + [d for d in (post_public, post_agent) if d]))


def _phase(ev: dict, d: str) -> str:
    if d < ev["public_date"]:
        return "before_public"
    return "after_public_before_agent_data" if d < ev["agent_visible_date"] else "after_agent_data"


def cmd_select() -> None:
    doc = json.loads(OUT.read_text(encoding="utf-8"))
    by_id = {m["id"]: m for m in UNIVERSE}
    rows = []
    for rec in doc["universe"]:
        mid = rec["id"]
        row = {"id": mid, "name": rec["name"], "existing": bool(rec.get("existing")),
               "included": rec["filters"]["included"], "events": [], "unusable_events": [], "notes": []}
        rows.append(row)
        if not row["included"]:
            row["category"] = "not_included"
            continue
        aum = _aum(rec)
        row["aum"] = aum
        if aum["onsets"] and not aum["ongoing_at_start"]:
            o = aum["onsets"][0]
            ev = {"type": "aum", **o}
            if o.get("previous_window", 0) is None:
                ev["uncertain"] = "직전 구간을 계산하지 못해 '처음 넘음'인지 확인 못 함"
            if o.get("report_types"):  # 13F 보고 형태가 구간 안에서 바뀌면(일부를 다른 법인이 보고) 보유액 감소가 자금 유출이 아닐 수 있다
                ev["uncertain"] = "구간 안에서 13F 보고 형태가 섞임(" + " / ".join(o["report_types"]) + ")"
            (row["events"] if not ev.get("uncertain") else row.setdefault("unconfirmed_events", [])).append(ev)
        for c in rec.get("candidates", []):
            if c["type"] == "disciplinary":
                r = next((x for x in REVIEWS.get(mid, []) if x["type"] == "disciplinary"), None)
                ev = {"type": "disciplinary", "public_date": (r or {}).get("public_date", c["after"]["adv_filing_date"]),
                      "agent_visible_date": c["agent_visible_file"], "new_yes": c["new_yes"], "candidate": c["id"],
                      "reviewed": bool(r)}
                row["events"].append(ev)
        for r in REVIEWS.get(mid, []):
            if r["type"] == "key_person" and r["verdict"] == "event":
                row["events"].append({"type": "key_person", "public_date": r["public_date"],
                                      "agent_visible_date": r["agent_visible_date"], "review": True})
        usable = []
        for ev in row["events"]:
            ds = _dates(ev)
            ok = any(d < ev["public_date"] for d in ds) and any(d >= ev["agent_visible_date"] for d in ds)
            (usable if ok else row["unusable_events"]).append(ev)
        row["events"] = usable
        verdicts = {r["verdict"] for r in REVIEWS.get(mid, [])}
        # 기간 시작 때(2025-01-01 전 마지막 월간 파일) 이미 Item 11 '예'가 있으면 선정 사유 (5)가 처음부터 맞지 않는다
        tl0 = [t for t in ((rec.get("scan") or {}).get("adv") or {}).get("timeline", []) if t["in_file"] and t["file_date"] < WINDOW_START]
        row["item11_at_start"] = tl0[-1]["item11_yes"] if tl0 else None
        other = [c["id"] for c in rec.get("candidates", []) if c["type"].startswith("other_")]
        if other:
            row["notes"].append({"other_candidates": other})
        if usable:
            row["category"] = "event"
        elif "borderline" in verdicts:
            row["category"] = "borderline"
        elif row.get("unconfirmed_events"):
            row["category"] = "event_unconfirmed"
        elif row["unusable_events"]:
            row["category"] = "event_outside_grid"
        elif aum["ongoing_at_start"]:
            row["category"] = "aum_deviation_before_window"
        elif row["item11_at_start"]:
            row["category"] = "disclosure_before_window"
        elif "pre_window" in verdicts or other:
            row["category"] = "excluded"
        else:
            row["category"] = "control_eligible"
    events = [r for r in rows if r["category"] == "event"]
    eligible = [r["id"] for r in rows if r["category"] == "control_eligible"]
    first = [i for i in eligible if by_id[i].get("existing")]
    rest = sorted(i for i in eligible if not by_id[i].get("existing"))
    random.Random(SEED).shuffle(rest)
    order = first + rest
    n_controls = max(5, len(events))
    controls = order[:n_controls]
    borderline = [r for r in rows if r["category"] == "borderline"]
    cases, picks, missing = [], [], []
    for r in events:
        ev = sorted(r["events"], key=lambda e: e["public_date"])[0]
        ds = _dates(ev)
        picks.append({"id": r["id"], "group": "event", "event_type": ev["type"], "public_date": ev["public_date"],
                      "agent_visible_date": ev["agent_visible_date"], "dates": ds})
        for d in ds:
            cases.append((r["id"], d, {"group": "event", "event_type": ev["type"], "thesis_item": THESIS_ITEM[ev["type"]],
                                       "public_date": ev["public_date"], "agent_visible_date": ev["agent_visible_date"],
                                       "phase": _phase(ev, d)}))
    for r in borderline:
        rv = next(x for x in REVIEWS[r["id"]] if x["verdict"] == "borderline")
        ev = {"public_date": rv["public_date"], "agent_visible_date": rv["agent_visible_date"]}
        ds = _dates(ev)
        picks.append({"id": r["id"], "group": "borderline", "event_type": rv["type"], "dates": ds})
        for d in ds:
            cases.append((r["id"], d, {"group": "borderline", "event_type": rv["type"], "thesis_item": THESIS_ITEM[rv["type"]],
                                       "public_date": rv["public_date"], "agent_visible_date": rv["agent_visible_date"],
                                       "phase": _phase(ev, d)}))
    for k, i in enumerate(controls, 1):
        picks.append({"id": i, "group": "control", "draw_rank": k, "dates": CONTROL_DATES})
        for d in CONTROL_DATES:
            cases.append((i, d, {"group": "control", "draw_rank": k, "thesis_item": "(3)(5)(6)"}))
    out_cases = []
    for mid, d, meta in cases:
        if mid not in CASE_INFO:
            missing.append(mid)
            continue
        thesis, w = CASE_INFO[mid]
        out_cases.append({"id": f"{mid}-{d}", "manager": by_id[mid]["name"], "thesis_file": thesis,
                          "mandate": {"max_position_weight": w, "allow_options": False}, "as_of": d,
                          "out": f"runs/eval/hit_test/{mid}", "hit_test": meta})
    doc["selection"] = {
        "generated_at": _iso_now(), "grid": SEL_GRID, "control_dates": CONTROL_DATES, "seed": SEED,
        "rules": "README.md 4절", "categories": {r["id"]: r["category"] for r in rows},
        "managers": rows, "control_draw_order": order, "picks": picks, "n_runs": len(out_cases),
    }
    where = {d["member"]: d.get("source_url") for rec in doc["universe"]
             for d in (((rec.get("scan") or {}).get("brochures") or {}).get("docs") or [])}
    doc["reviews"] = {mid: [{**r, "sources": [where.get(x[len(BR):], x) if x.startswith(BR) else x for x in r.get("sources", [])]}
                            for r in rs] for mid, rs in REVIEWS.items()}
    tmp = OUT.with_suffix(".json.part")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    if missing:
        print("선정 논리·한도(CASE_INFO)가 없는 운용사:", ", ".join(sorted(set(missing))))
        return
    spec = {
        "name": "hit_test",
        "description": "사후 적중 시험(docs/eval/hit_test/README.md). 운용사별로 날짜 순서가 중요하므로 --jobs 1 로 돌린다. "
                       "hit_test 칸은 채점용 메모이고 실행에는 쓰지 않는다. 사건 내용은 events.json 에 있고 에이전트 입력에는 들어가지 않는다.",
        "defaults": {"source": "sec"},
        "cases": out_cases,
    }
    CASES_OUT.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"사건 {len(events)}곳, 경계 {len(borderline)}곳, 대조 {len(controls)}곳, 실행 {len(out_cases)}건 → {CASES_OUT.relative_to(ROOT)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--only", default="")
    s.add_argument("--skip-brochures", action="store_true")
    sub.add_parser("select")
    a = ap.parse_args()
    if a.cmd == "scan":
        cmd_scan([x for x in a.only.split(",") if x] or None, a.skip_brochures)
    elif a.cmd == "select":
        cmd_select()


if __name__ == "__main__":
    main()

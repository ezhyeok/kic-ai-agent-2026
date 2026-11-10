"""개발·테스트용 가상 운용사 데이터 생성기 (실존 기업·운용사 아님).

시나리오: '샘플 밸류 파트너스'는 40~60종목 집중·저회전 가치주 운용사로 선정되었다.
- 2025Q3~2026Q1: 약 45종목, 낮은 회전율
- 2026Q1: 보유 1위 종목이 2:1 주식분할 (매수로 오인하기 쉬운 함정)
- 2026Q1: 13F 정정 공시 1건
- 2026Q2: 보유 종목 수 급증(~70), 회전율 급등, 순매도(자금 유출 신호), 풋옵션 등장, 51일 만에 지연 제출
사용: uv run python scripts/make_dev_fixture.py tests/fixtures/dev_manager
"""
# 주의(2026-11-11): 커밋된 tests/fixtures/dev_manager 는 이 스크립트가 만든 뒤 손으로 고쳤다.
#  - 가상 발행사마다 서로 다른 6자리 발행인 코드(CUSIP 앞 6자리)를 준다(발행인 단위 집계 시험).
#  - 46·47번은 한 발행인의 두 주식 종류(CL A / CL B)다.
#  - 최근 4개 분기 회전율을 오프라인으로 잴 수 있게 2025-06-30 분기를 더했다.
# 그대로 다시 돌리면 이 변경이 사라지므로, 다시 만들 때는 위 변경을 함께 옮길 것.

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

CIK, CRD = 9990001, 999001
NAME = "SAMPLE VALUE PARTNERS LLC"
QUARTERS = [
    ("2025-09-30", "2025-11-13", "0009990001-25-000003"),
    ("2025-12-31", "2026-02-12", "0009990001-26-000001"),
    ("2026-03-31", "2026-05-14", "0009990001-26-000002"),
    ("2026-06-30", "2026-08-20", "0009990001-26-000004"),  # 51일: 지연 제출
]
AMENDMENT = ("2026-03-31", "2026-06-02", "0009990001-26-000003")


def issuer(i: int) -> tuple[str, str]:
    return f"FICTIONAL HOLDINGS {i:02d} INC", f"FX{i:05d}A{i % 10}"


def main(out: Path) -> None:
    rnd = random.Random(20261110)
    # 초기 포트폴리오: 45종목, 상위 집중
    book = {}
    for i in range(1, 46):
        price = rnd.uniform(20, 300)
        target_value = 2.4e9 * (0.09 if i == 1 else 0.06 if i <= 3 else 0.035 if i <= 10 else 0.012)
        book[i] = {"shares": round(target_value / price), "price": price}

    quarters_positions = []
    for qi, (period, _, _) in enumerate(QUARTERS):
        # 주가 변동
        for v in book.values():
            v["price"] *= rnd.uniform(0.93, 1.09)
        if qi == 1:  # 소폭 리밸런싱(낮은 회전율)
            for i in (44, 45):
                book.pop(i)
            for i in (46, 47):
                book[i] = {"shares": round(2.6e7 / 50), "price": 50.0}
        if qi == 2:  # 1위 종목 2:1 분할
            book[1]["shares"] *= 2
            book[1]["price"] /= 2
        if qi == 3:  # 전략 이탈 + 순매도 + 옵션
            for i in list(book)[:12]:
                book[i]["shares"] = round(book[i]["shares"] * 0.40)  # 대규모 매도
            for i in range(48, 74):  # 26종목 신규 편입(분산)
                book[i] = {"shares": round(1.1e7 / 40), "price": 40.0 * rnd.uniform(0.8, 1.2)}
            book[48]["shares"] = round(9.0e7 / book[48]["price"])  # 대형 신규 편입
        positions = []
        for i, v in sorted(book.items()):
            name, cusip = issuer(i)
            positions.append({
                "issuer": name, "title_class": "COM", "cusip": cusip,
                "value_usd": round(v["shares"] * v["price"]), "shares": float(v["shares"]),
                "share_type": "SH", "put_call": "", "discretion": "SOLE",
            })
        if qi == 3:
            name, cusip = issuer(90)
            positions.append({
                "issuer": "FICTIONAL MARKET INDEX ETF", "title_class": "PUT", "cusip": "FXETF9P01",
                "value_usd": 9.5e7, "shares": 200000.0, "share_type": "SH", "put_call": "Put", "discretion": "SOLE",
            })
        quarters_positions.append(positions)

    (out / "holdings").mkdir(parents=True, exist_ok=True)
    filings = []
    for (period, fdate, acc), positions in zip(QUARTERS, quarters_positions):
        filings.append({"cik": CIK, "form": "13F-HR", "accession": acc, "filing_date": fdate,
                        "period": period, "accepted": f"{fdate}T21:00:00.000Z"})
        (out / "holdings" / f"{acc}.json").write_text(json.dumps({"positions": positions}, indent=1))
    period, fdate, acc = AMENDMENT
    filings.append({"cik": CIK, "form": "13F-HR/A", "accession": acc, "filing_date": fdate,
                    "period": period, "accepted": f"{fdate}T21:00:00.000Z"})
    (out / "holdings" / f"{acc}.json").write_text(json.dumps({"positions": quarters_positions[2]}, indent=1))

    manifest = {
        "synthetic": True,
        "note": "개발·테스트 전용 가상 데이터. 실존 기업·운용사와 무관.",
        "generated_at": "2026-11-10T00:00:00+00:00",
        "entities": [
            {"cik": CIK, "name": NAME},
            {"cik": 9990002, "name": "SAMPLE VALUE PARTNERS FUNDS TRUST"},
        ],
        "filings": filings,
        "firms": [{"crd": CRD, "name": NAME, "sec_number": "801-99999", "scope": "ACTIVE",
                   "has_disclosures": False}],
        "profiles": {str(CRD): {
            "crd": CRD, "name": NAME, "scope": "ACTIVE", "sec_registered": True,
            "registration": [{"secJurisdiction": "SEC", "status": "Approved", "effectiveDate": "6/1/2009"}],
            "adv_filing_date": "2026-03-28", "latest_brochure_date": "2026-03-28",
            "office": {"city": "SAMPLE CITY", "country": "United States"}, "has_disclosures": False,
            "source_url": "fixture://dev_manager/iapd", "public_url": "fixture://dev_manager/iapd",
            "fetched_at": "2026-11-10T00:00:00+00:00",
        }},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False))
    print(f"wrote {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))

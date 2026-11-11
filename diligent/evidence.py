"""근거 저장소: 도구가 만든 모든 사실·수치를 근거 ID(E#)로 보관한다. 에이전트는 ID로만 인용한다."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

# 근거 종류(type): 화면이 종류별로 다르게 그릴 수 있도록 도구가 붙인다.
TYPES = ("assumptions", "manager_search", "quarter_list", "filing", "compare", "checks", "trend", "position", "adviser",
         "adv")  # adv: Form ADV Part 1 사실과 분기말 시점 규제 기준 운용자산(form_adv 도구)
# performance: 두 분기 보유 종목 기준 분기 수익률(추정)·기여도·업종 비중(performance 도구),
# performance_trend: 여러 분기 누적 추정(performance_trend 도구). 계산은 diligent/performance.py
TYPES += ("performance", "performance_trend")
# brochure: Form ADV Part 2A 브로셔·Part 2B 핵심 인력과 1년 전 판 비교(adv_brochure 도구, diligent/brochure.py),
# fund_search: 등록 펀드 시리즈 후보(fund_flows_search 도구), nport: 등록 펀드 순자산·자금 유출입(fund_flows 도구, diligent/nport.py)
TYPES += ("brochure", "fund_search", "nport")
# 펀드 모드(diligent/fund_review.py)에서만 나오는 근거: fund_profile: 대상 펀드 개요(N-CEN 투자자문사, 최근 N-PORT 자산 구성,
# 약속 문구 출처), fund_returns: 펀드의 N-PORT 월간 총수익률과 벤치마크 지수 ETF 의 같은 달 수익률 비교
FUND_TYPES = ("fund_profile", "fund_returns", "fund_performance")  # fund_performance: 수익률·벤치마크 비교와 성과 요인(fund_performance 도구)
# composition: 두 공시 사이 새로 편입·편출된 종목, 계속 보유한 종목의 비중 변화, 수익률에 더하고 뺀 종목(diligent/composition.py)
FUND_TYPES += ("composition",)
TYPES += FUND_TYPES


@dataclass
class Evidence:
    id: str
    kind: str  # 출처 구분: filing | adviser | search | computed
    title: str  # 담당자가 읽는 제목(내부 식별자 없이 한국어)
    data: dict  # 에이전트가 본 사실·수치. 수치 대조는 여기만 본다.
    url: str | None = None
    fetched_at: str | None = None
    derived_from: list[str] = field(default_factory=list)
    synthetic: bool = False
    type: str = ""  # TYPES 중 하나
    display: dict | None = None  # 화면 전용 부가 자료(보유 종목 표 등). 에이전트에게 돌려주지 않고 수치 대조에도 쓰지 않는다.


class EvidenceStore:
    def __init__(self, synthetic: bool = False):
        self.synthetic = synthetic
        self._items: dict[str, Evidence] = {}
        self._by_key: dict[str, str] = {}

    def add(self, kind: str, title: str, data: dict, *, type: str, display: dict | None = None,
            url=None, fetched_at=None, derived_from=(), key=None) -> str:
        if type not in TYPES:
            raise ValueError(f"알 수 없는 근거 종류 '{type}'. 허용: {TYPES}")
        if key and key in self._by_key:
            return self._by_key[key]
        eid = f"E{len(self._items) + 1}"
        self._items[eid] = Evidence(eid, kind, title, data, url, fetched_at, list(derived_from), self.synthetic,
                                    type, display)
        if key:
            self._by_key[key] = eid
        return eid

    def exists(self, eid: str) -> bool:
        return eid in self._items

    def ids(self) -> list[str]:
        return list(self._items)

    def get(self, eid: str) -> Evidence:
        return self._items[eid]

    def all(self) -> list[dict]:
        return [asdict(e) for e in self._items.values()]

    def strings(self) -> list[str]:
        """숫자가 들어 있는 근거 속 문자열(종목명, 공시 번호 등) — 문장에 그대로 인용되면 수치 대조에서 제외.

        data 와 제목만 본다. display(화면 전용)는 에이전트가 본 적이 없으므로 넣지 않는다."""
        out: set[str] = set()

        def walk(v):
            if isinstance(v, str):
                if len(v) >= 4 and any(ch.isdigit() for ch in v):
                    out.add(v)
            elif isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    walk(x)

        for e in self._items.values():
            walk(e.data)
            walk(e.title)
        return sorted(out, key=len, reverse=True)

    def numbers(self) -> list[float]:
        """수치 대조에 쓰는 근거 수치. data 만 본다(display 는 제외)."""
        out: list[float] = []

        def walk(v):
            if isinstance(v, bool):
                return
            if isinstance(v, (int, float)):
                out.append(float(v))
            elif isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    walk(x)

        for e in self._items.values():
            walk(e.data)
        return out

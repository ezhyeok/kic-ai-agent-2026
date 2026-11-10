"""근거 저장소: 도구가 만든 모든 사실·수치를 근거 ID(E#)로 보관한다. 에이전트는 ID로만 인용한다."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Evidence:
    id: str
    kind: str  # filing | adviser | search | computed
    title: str
    data: dict
    url: str | None = None
    fetched_at: str | None = None
    derived_from: list[str] = field(default_factory=list)
    synthetic: bool = False


class EvidenceStore:
    def __init__(self, synthetic: bool = False):
        self.synthetic = synthetic
        self._items: dict[str, Evidence] = {}
        self._by_key: dict[str, str] = {}

    def add(self, kind: str, title: str, data: dict, *, url=None, fetched_at=None, derived_from=(), key=None) -> str:
        if key and key in self._by_key:
            return self._by_key[key]
        eid = f"E{len(self._items) + 1}"
        self._items[eid] = Evidence(eid, kind, title, data, url, fetched_at, list(derived_from), self.synthetic)
        if key:
            self._by_key[key] = eid
        return eid

    def exists(self, eid: str) -> bool:
        return eid in self._items

    def get(self, eid: str) -> Evidence:
        return self._items[eid]

    def all(self) -> list[dict]:
        return [asdict(e) for e in self._items.values()]

    def strings(self) -> list[str]:
        """숫자가 들어 있는 근거 속 문자열(종목명, 공시 번호 등) — 문장에 그대로 인용되면 수치 대조에서 제외."""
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

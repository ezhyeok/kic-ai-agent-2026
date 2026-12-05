"""운용사명을 가린 실행(블라인드 모드, 평가용).

과거 시점으로 되돌려 점검할 때(백테스트) 판단이 '모델이 유명 운용사를 알아보고 그 뒤에 일어난 일을 떠올린 것'에서 나오지 않았음을
보이려고, 모델이 보는 글에서 운용사의 신원을 가린다. 켜는 법: python -m diligent.run --blind (scripts/run_cases.py 케이스의
"blind": true). 운용사 모드에서만 쓴다.

가리는 것(모델이 보는 글 전부: 요청 글, 시스템 지시문, 도구 설명, 도구 결과, 도구 반려 문구)
- 운용사 이름과 그 변형(입력한 이름, EDGAR·IAPD·Form ADV 법인명, 옛 이름, 이름의 고유한 낱말, 그 낱말로 시작하는 펀드 티커)
  → '운용사 A'. 담당자가 따로 준 말(한글 표기 등, --blind-terms)도 '운용사 A'로 가린다.
- CIK, CRD → 'CIK-A', 'CRD-A'(이번 실행에서 나온 다른 법인은 B, C …). 공시 접수번호 앞자리(제출 법인 CIK)도 함께 가린다.
- SEC 파일 번호(801-…, 028-…) → 'SEC 파일번호 가', 사무소 주소 → '[주소 가림]', 운용사 이름·번호가 든 웹 주소·파일 이름 → '[주소 가림]'
- 브로셔 핵심 인력(Part 2B, 1년 전 판 포함) → '운용역 가, 나 …', Form ADV 지배 주주·임원 → '인물 가 …', 법인 주주 → '관계 법인 가 …'
가리지 않는 것: 보유 종목(종목명·CUSIP·티커)과 모든 숫자. 판단의 대상이라 그대로 둔다(숫자 대조도 그대로 돈다).

어떻게(실행 계층과 도구의 경계에서만 손댄다. 에이전트·도구 코드는 그대로)
- BlindBackend 가 실행 계층을 감싼다. 세션에 보내는 시스템 지시문·요청 글은 가린 뒤 보내고, 도구는 감싸서
  ① 조회 도구에 모델이 넣은 별칭을 실제 값으로 바꿔 부르고(CIK-A → 실제 CIK. 제출 도구의 글은 모델이 쓴 그대로 둔다)
  ② 결과와 반려 문구를 가려 돌려준다. 결과에서 새로 나온 법인명·번호·인물은 그때 별칭표에 더한다.
- prepare() 가 실행 전에 별칭표를 소스에서 미리 채운다: 입력한 이름, 법인 번호, EDGAR 이름·옛 이름, IAPD 등록 정보(이름, SEC 파일
  번호, 사무소 주소), 브로셔 인물, Form ADV 지배 주주. 선정 논리는 가린 글로 바꾼다(편향 표시의 인용이 모델이 본 글과 맞아야 한다).
  원문은 실행 결과 blind.original_thesis 에 둔다. 지난 점검은 보지 않는다(지난 점검 기록에 실제 이름이 있고, 과거 시점 점검에
  뒤 시점의 기록이 섞일 수 있다). 같은 입력의 점검 재사용도 하지 않는다(run.py).
- 모델이 본 시스템 지시문·도구 설명·요청 글은 실행 기록에 model_input 이벤트로 남긴다. 끝난 뒤 scan_leaks 가 다시 읽는다.

누출 점검(scan_leaks): 저장된 실행 하나에서 모델이 본 글에 실제 이름·번호가 남았는지 찾는다. 찾을 말은 실행 결과의 별칭표와, 그와
따로 실행 결과의 근거 자료(운용사 검색, 등록 정보, Form ADV, 브로셔)에서 다시 뽑은 이름·번호다. 모델이 쓴 글(발화, 도구 입력,
제출물)에 실제 이름이 나오면 누출이 아니라 '모델이 알아본 흔적'(model_mentions)으로 따로 센다.
"""

from __future__ import annotations

import json
import re
import threading
from contextlib import asynccontextmanager

from .tools import ToolInputError, ToolSpec

FIRM_ALIAS = "운용사 A"
LOOKALIKE_ALIAS = "비슷한 이름"  # 가린 운용사와 이름 앞부분이 같은 다른 법인·낱말
ADDRESS_ALIAS = "[주소 가림]"
HANGUL = "가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허"
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

# 법인명 끝의 법인 형태·업종 낱말. 이것을 떼고 남은 앞부분(stem)이 운용사의 고유한 이름이다(Akre Capital Management, LLC → Akre).
GENERIC = frozenset("""
llc lc llp lp lllp pllc inc incorporated co company corp corporation ltd limited plc sa ag gmbh nv bv
capital management mgmt partners partnership advisors advisers advisory adviser advisor investment investments investors investor
asset assets group holdings holding trust fund funds global international intl associates securities financial wealth counsel
research equity equities value growth private services strategies strategy portfolio portfolios the and of us usa america americas
""".split())
# 홀로 있을 때는 가리지 않는 흔한 영어 낱말(이름의 한 낱말이거나 성이어도). 이름 전체(stem)로 나올 때는 가린다.
COMMON = frozenset("""
first new north south east west great american united national general royal city state street bay river park select selected
smart prime core focus focused quality alpha beta summit peak pacific atlantic central price young king rose may june long short
white black brown green gray grey hill wood lake stone bond bonds cash gold silver bank banks hope love rich noble sharp small
strong frank grant star sun light true fair good best one two all world market markets income fixed select street square
""".split())
_SUFFIX = frozenset({"jr", "sr", "ii", "iii", "iv", "cfa", "cpa", "phd", "md", "esq", "caia", "frm"})
_HONOR = frozenset({"mr", "mrs", "ms", "dr", "prof"})
# 법인 주주(Form ADV Schedule A·B)인지 가르는 낱말: 이름에 하나라도 있으면 사람이 아니라 법인으로 본다
_ENTITY_WORDS = frozenset("""
llc lc llp lp lllp pllc inc incorporated corp corporation company ltd limited plc sa ag gmbh nv bv trust holdings holding
partners partnership capital management group fund funds advisors advisers associates bank foundation investments
""".split())

ID_KEYS = {"cik": "cik", "crd": "crd", "registrant_cik": "cik", "filer_cik": "cik", "adviser_crd": "crd"}
FILE_KEYS = frozenset({"sec_number", "file_number", "sec_file_no", "form13f_file_number"})
NAME_KEYS = ("name", "firm_name", "legal_name", "registrant_name", "filer_name", "iapd_name", "business_name")
PEOPLE_KEYS = {"key_personnel": "pm", "people": "pm", "added": "pm", "removed": "pm",
               "control_persons": "person", "owners": "person", "indirect_owners": "person"}
# 보유 종목 이름·종목코드: 판단의 대상이라 가리지 않는다(누출 점검에서도 따로 센다)
HOLDINGS_KEYS = frozenset({"issuer", "max_position_issuer", "name_of_issuer", "title_of_class", "cusip", "cusips", "ticker"})
# 모델이 쓴 글을 받는 도구: 입력의 별칭을 실제 값으로 되돌리지 않는다(제출물은 모델이 본 글 그대로 남는다)
MODEL_WRITTEN = frozenset({"propose_signal"})
_FILE_RE = re.compile(r"\d{2,3}-\d{3,7}")
_URLISH = re.compile(r"[A-Za-z0-9._~:/?#@!$&+=%-]{4,}")
_URL_TRIGGER = re.compile(r"://|www\.|@|/|_|\.[A-Za-z]{2,}")
_JSON_KEY_BEFORE = re.compile(r'"([A-Za-z_]+)"\s*:\s*$')


def _norm(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def _int_like(v) -> bool:
    return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and v.strip().isdigit())


def _label(i: int) -> str:
    return HANGUL[i] if i < len(HANGUL) else f"{HANGUL[i % len(HANGUL)]}{HANGUL[i // len(HANGUL)]}"


def firm_parts(name: str) -> tuple[str | None, list[str]]:
    """법인명 → (고유한 앞부분, 홀로도 가릴 고유 낱말들). 'AKRE CAPITAL MANAGEMENT, LLC' → ('AKRE', ['AKRE'])."""
    words = [w for w in re.split(r"[\s,]+", " ".join(str(name or "").split())) if w]
    while words and _norm(words[-1]) in GENERIC | {""}:
        words.pop()
    while words and _norm(words[0]) in ("the", ""):
        words.pop(0)
    if not words:
        return None, []
    stem = " ".join(words)
    tokens = [w.strip(".'&-") for w in words]
    tokens = [t for t in tokens if len(t) >= 3 and not t.isdigit() and _norm(t) not in GENERIC and _norm(t) not in COMMON]
    return stem, tokens


def parse_person(name: str) -> tuple[str, list[str], str] | None:
    """사람 이름 → (이름, 가운데 이름들, 성). 'NEFF, JOHN, P'(Form ADV)와 'Charles T. Akre, Jr'(브로셔)를 함께 읽는다.
    법인처럼 보이거나 낱말이 하나뿐이면 None."""
    s = " ".join(str(name or "").split())
    if not s or any(_norm(w) in _ENTITY_WORDS for w in re.split(r"[\s,]+", s)):
        return None
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(parts) >= 2 and len(parts[0].split()) == 1 and _norm(parts[1].split()[0]) not in _SUFFIX:
            rest = [w for w in " ".join(parts[1:]).split() if _norm(w) not in _SUFFIX | _HONOR]
            return (rest[0], rest[1:], parts[0]) if rest else None
        s = parts[0]
    words = [w for w in s.split() if _norm(w) not in _SUFFIX | _HONOR and _norm(w)]
    if len(words) < 2:
        return None
    return words[0], words[1:-1], words[-1]


def _cased(term: str) -> bool:
    """대소문자가 섞였거나 대문자인 말인가(이런 말은 전부 소문자로 적힌 곳에서는 가리지 않는다: 'Price' ≠ 'price')."""
    return term != term.lower()


class Mask:
    """별칭표와 가리기 규칙. text() 는 글을, obj() 는 도구 결과를 가리고, unmask_args() 는 조회 도구 입력의 별칭을 되돌린다."""

    def __init__(self, manager: str = "", extra_terms=()):
        self.manager = " ".join(str(manager or "").split())
        self.stems: list[str] = []
        self.tokens: list[str] = []
        self.extra: list[str] = []
        self.firm_names: list[str] = []  # 별칭표에 남기는 실제 이름들(사람이 읽는 기록)
        self.ids: dict[tuple[str, int], str] = {}
        self.target: dict[str, int] = {}
        self.people: list[dict] = []
        self.literals: dict[str, dict] = {}  # 소문자 실제 값 → {alias, kind, real}
        self.notes: list[str] = []
        self.original_thesis: str | None = None
        self._rules = None
        self._lock = threading.RLock()
        if self.manager:
            self.add_firm(self.manager)
        for t in extra_terms or ():
            self.add_extra(t)

    # ------------------------------------------------------------ 별칭표
    def add_firm(self, name: str | None) -> None:
        name = " ".join(str(name or "").split())
        if not name:
            return
        with self._lock:
            if name.lower() not in (n.lower() for n in self.firm_names):
                self.firm_names.append(name)
            stem, tokens = firm_parts(name)
            if stem and stem.lower() not in (s.lower() for s in self.stems):
                self.stems.append(stem)
                self._rules = None
            for t in tokens:
                if t.lower() not in (x.lower() for x in self.tokens):
                    self.tokens.append(t)
                    self._rules = None

    def add_extra(self, term: str) -> None:
        term = " ".join(str(term or "").split())
        if len(term) >= 2 and term not in self.extra:
            with self._lock:
                self.extra.append(term)
                self._rules = None

    def add_id(self, kind: str, value: int, target: bool = False) -> str:
        value = int(value)
        with self._lock:
            if (kind, value) in self.ids:
                return self.ids[(kind, value)]
            used = {a for (k, _), a in self.ids.items() if k == kind}
            if target and kind not in self.target:
                self.target[kind] = value
                alias = f"{kind.upper()}-A"
                if alias in used:  # 대상이 늦게 정해졌는데 A 가 이미 쓰였다(드묾)
                    alias = next(f"{kind.upper()}-A{x}" for x in LETTERS if f"{kind.upper()}-A{x}" not in used)
            else:
                alias = next((f"{kind.upper()}-{x}" for x in LETTERS[1:] if f"{kind.upper()}-{x}" not in used),
                             f"{kind.upper()}-Z{len(used)}")
            self.ids[(kind, value)] = alias
            self._rules = None
            return alias

    def add_person(self, name: str | None, role: str = "person") -> str | None:
        p = parse_person(name or "")
        if p is None:
            if name and len(str(name).split()) > 1:
                self.add_related(str(name))
            return None
        first, middles, last = p
        key = (_norm(last), _norm(first))
        with self._lock:
            for x in self.people:
                if x["key"] == key:
                    if name not in x["variants"]:
                        x["variants"].append(" ".join(str(name).split()))
                    return x["alias"]
            n = sum(1 for x in self.people if x["role"] == role)
            alias = f"{'운용역' if role == 'pm' else '인물'} {_label(n)}"
            self.people.append({"key": key, "alias": alias, "role": role, "first": first, "middles": middles, "last": last,
                                "real": " ".join(str(name).split()), "variants": [" ".join(str(name).split())]})
            self._rules = None
            return alias

    def add_related(self, name: str) -> str | None:
        name = " ".join(str(name or "").split())
        if not name or self.names_firm(name):
            return None  # 운용사 이름이 든 법인(지주회사 등)은 운용사 이름 규칙으로 가린다
        return self.add_literal(name, "related")

    def add_literal(self, real: str | None, kind: str) -> str | None:
        real = " ".join(str(real or "").split())
        if len(real) < 3:
            return None
        with self._lock:
            hit = self.literals.get(real.lower())
            if hit:
                return hit["alias"]
            if kind == "address":
                alias = ADDRESS_ALIAS
            else:
                n = sum(1 for x in self.literals.values() if x["kind"] == kind)
                alias = {"ticker": "티커", "file": "SEC 파일번호", "related": "관계 법인"}[kind] + f" {_label(n)}"
            self.literals[real.lower()] = {"alias": alias, "kind": kind, "real": real}
            self._rules = None
            return alias

    def names_firm(self, text: str | None) -> bool:
        """글에 운용사 이름(고유한 앞부분이나 낱말)이 들어 있는가."""
        return bool(text) and any(kind == "firm" for kind, _ in self.find(str(text)))

    def id_alias(self, kind: str, value) -> str | None:
        return self.ids.get((kind, int(value))) if _int_like(value) else None

    # ------------------------------------------------------------ 가리기 규칙
    def _build(self) -> list:
        rules: list = []

        def ids_of(kind):
            return {v: a for (k, v), a in self.ids.items() if k == kind}

        cik, crd = ids_of("cik"), ids_of("crd")
        firm_terms = [t for t in [*self.stems, *self.tokens, *self.extra] if t]
        firm_any = re.compile("|".join(re.escape(t) for t in sorted(firm_terms, key=len, reverse=True)), re.I) if firm_terms else None
        id_digits = [str(v) for v in [*cik, *crd] if len(str(v)) >= 5]
        id_any = re.compile(r"(?<![0-9A-Za-z])0*(?:" + "|".join(id_digits) + r")(?!\d)") if id_digits else None

        # 1) 웹 주소·전자우편·파일 이름 속의 운용사 이름·번호: 통째로
        def url(m):
            s = m.group(0)
            if not _URL_TRIGGER.search(s):
                return s
            if (firm_any and firm_any.search(s)) or (id_any and id_any.search(s)) or \
                    any(f"{v:010d}" in s for v in cik):
                return ADDRESS_ALIAS
            return s
        rules.append(("address", _URLISH, url))

        # 2) JSON 의 "cik": 1112520 / "crd": "109242"
        def json_key(m):
            kind = ID_KEYS[m.group(2)]
            alias = (cik if kind == "cik" else crd).get(int(m.group(3)))
            return f'{m.group(1)}"{alias}"' if alias else m.group(0)
        rules.append(("id", re.compile(r'("(' + "|".join(ID_KEYS) + r')"\s*:\s*)"?0*(\d+)"?'), json_key))

        # 3) 'CIK 1112520', 'CRD #109242'
        def labeled(m):
            table = cik if m.group(1).upper() == "CIK" else crd
            alias = table.get(int(m.group(2)))
            return alias or m.group(0)
        rules.append(("id", re.compile(r"\b(CIK|CRD)(?:\s*(?:No\.?|number|번호|#))?\s*[:#]?\s*0*(\d{3,10})(?!\d)", re.I), labeled))

        # 4) 맨 숫자(5자리 이상만. 짧은 번호는 다른 숫자와 헷갈린다): 접수번호 앞자리(0001112520-25-…, 000111252025…) 포함.
        #    다른 키의 JSON 숫자 값("shares": 109242)은 그 번호가 아니라 우연히 같은 숫자일 수 있어 그대로 둔다.
        if id_digits:
            table = {**{str(v): a for v, a in cik.items()}, **{str(v): a for v, a in crd.items()}}

            def bare(m):
                s = m.string
                key = _JSON_KEY_BEFORE.search(s[max(0, m.start() - 60):m.start()])
                if key and key.group(1) not in ID_KEYS:
                    return m.group(0)
                return table.get(m.group(1), m.group(0))
            padded = "|".join(f"{v:010d}" for v in cik)
            # 앞에 글자가 붙은 번호(시리즈 ID S000999001, 클래스 ID C…)는 법인 번호가 아니다
            pat = r"(?<![0-9A-Za-z])0*(" + "|".join(id_digits) + r")(?!\d)"
            if padded:
                rules.append(("id", re.compile(r"(?<![0-9A-Za-z])(?:" + padded + r")(?=\d{8}(?!\d))"),
                              lambda m: cik.get(int(m.group(0)), m.group(0))))
            rules.append(("id", re.compile(pat), bare))

        # 5) 티커·SEC 파일 번호·주소·관계 법인(실제 값 그대로)
        for lit in sorted(self.literals.values(), key=lambda x: len(x["real"]), reverse=True):
            flags = 0 if lit["kind"] in ("ticker", "file") else re.I
            rules.append((lit["kind"], re.compile(r"(?<![A-Za-z0-9])" + re.escape(lit["real"]) + r"(?![A-Za-z0-9])", flags),
                          lambda m, a=lit["alias"]: a))

        # 6) 사람 이름(이름+성, '성, 이름'): 운용사 이름 규칙보다 먼저(창업자 이름에 운용사 이름이 들어 있다)
        for p in sorted(self.people, key=lambda x: len(x["real"]), reverse=True):
            f, ln = re.escape(p["first"].strip(".")), re.escape(p["last"].strip(".,"))
            mids = [re.escape(x.strip(".")) for x in p["middles"] if x.strip(".")]
            mid_alt = "|".join([*mids, r"[A-Za-z]"])
            sfx = r"(?:,?\s*(?:Jr|Sr|II|III|IV)\b\.?)?"
            p1 = rf"(?<![A-Za-z]){f}\.?(?:[\s.]+(?:{mid_alt})\.?)*[\s.]+{ln}(?![A-Za-z]){sfx}"
            p2 = rf"(?<![A-Za-z]){ln}\s*,\s*{f}(?![A-Za-z])(?:\s*,?\s*(?:{mid_alt})(?![A-Za-z])\.?)*{sfx}"
            rules.append(("person", re.compile(f"{p1}|{p2}", re.I), lambda m, a=p["alias"]: a))

        # 7) 담당자가 준 말(한글 표기 등). 8) 운용사 이름의 고유한 앞부분. 9) 그 낱말로 시작하는 대문자 낱말(펀드 티커 AKREX 등).
        # 10) 고유한 낱말 하나. 모두 '운용사 A'. 전부 소문자로 적힌 곳(보통 낱말)에서는 가리지 않는다(웹 주소 속은 1에서 가렸다).
        for t in sorted(self.extra, key=len, reverse=True):
            rules.append(("firm", re.compile(re.escape(t), re.I), lambda m: FIRM_ALIAS))

        def firm(m, term):
            return m.group(0) if _cased(term) and m.group(0) == m.group(0).lower() else FIRM_ALIAS
        for stem in sorted(self.stems, key=len, reverse=True):
            words = [re.escape(w) for w in re.split(r"[\s,]+", stem) if w]
            pat = r"(?<![A-Za-z])" + r"[\s,]+".join(words) + r"(?![A-Za-z])"
            rules.append(("firm", re.compile(pat, re.I), lambda m, t=stem: firm(m, t)))
        for tok in sorted(self.tokens, key=len, reverse=True):
            up = re.escape(tok.upper())

            def ticker(m):
                return self.add_literal(m.group(0), "ticker") or m.group(0)
            rules.append(("ticker", re.compile(rf"(?<![A-Za-z]){up}[A-Z]{{1,3}}(?![A-Za-z])"), ticker))
            rules.append(("firm", re.compile(rf"(?<![A-Za-z]){re.escape(tok)}(?![A-Za-z])", re.I),
                          lambda m, t=tok: firm(m, t)))

        # 이름이 비슷한 다른 법인(Brown → BROWNING CAPITAL): 그 낱말을 남기면 가린 이름을 짐작할 수 있다. 운용사 이름의 낱말
        # (4글자 이상)로 시작해 더 이어지는 낱말을 대문자로 시작할 때만 통째로 가린다. 보유 종목 이름 칸은 obj() 가 가리지 않는다
        heads = {w for w in [*self.tokens, *(x for x in self.stems if " " not in x.strip())] if len(w) >= 4}
        for w in sorted(heads, key=len, reverse=True):
            rules.append(("firm", re.compile(rf"(?<![A-Za-z]){re.escape(w)}[A-Za-z]+", re.I),
                          lambda m: LOOKALIKE_ALIAS if m.group(0)[:1].isupper() else m.group(0)))

        # 11) 성 하나(대문자로 시작하거나 전부 대문자일 때만. 흔한 영어 낱말인 성은 가리지 않는다)
        for p in self.people:
            last = p["last"].strip(".,")
            if len(last) < 3 or _norm(last) in COMMON or _norm(last) in GENERIC:
                continue
            variants = {last, last[:1].upper() + last[1:].lower(), last.upper()}
            pat = r"(?<![A-Za-z])(?:" + "|".join(re.escape(v) for v in sorted(variants)) + r")(?![A-Za-z])"
            rules.append(("person", re.compile(pat), lambda m, a=p["alias"]: a))
        return rules

    def _apply(self, text: str, found: list | None = None) -> str:
        with self._lock:
            if self._rules is None:
                self._rules = self._build()
            rules = self._rules
            out = text
            for kind, rx, fn in rules:
                def sub(m, kind=kind, fn=fn):
                    r = fn(m)
                    if found is not None and r != m.group(0):
                        found.append((kind, m.group(0)))
                    return r
                out = rx.sub(sub, out)
            return out

    def text(self, s) -> str:
        """글을 가린다."""
        return self._apply(str(s)) if s else s

    def find(self, s) -> list[tuple[str, str]]:
        """글 속의 실제 이름·번호 [(종류, 찾은 말)]. 가리지 않고 찾기만 한다(같은 규칙)."""
        found: list = []
        if s:
            self._apply(str(s), found)
        return found

    def prompt(self, p):
        """에이전트 요청 글(agents.Prompt: 지시문 head·lead 를 따로 든 str)을 같은 모양으로 가린다."""
        if hasattr(p, "head") and hasattr(p, "lead") and str(p).endswith(p.head):
            body = str(p)[: len(p) - len(p.head)]
            head = self.text(p.head)
            return type(p)(self.text(body) + head, head, self.text(p.lead))
        return self.text(p)

    def obj(self, v, key: str | None = None):
        """도구 결과(사전·목록)를 가린다. 법인 번호 키의 숫자는 별칭으로, 글은 text(). 보유 종목 이름·종목코드와 숫자는 그대로."""
        if isinstance(v, dict):
            return {k: self.obj(x, k) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [self.obj(x, key) for x in v]
        if key in ID_KEYS and _int_like(v):
            return self.add_id(ID_KEYS[key], int(v))
        if isinstance(v, str):
            return (self.own_ticker(v) or v) if key in HOLDINGS_KEYS else self.text(v)
        return v

    def own_ticker(self, v: str) -> str | None:
        """운용사 자신의 펀드 클래스 티커면 그 별칭(보유 종목 칸 'ticker' 에 같은 값으로 나올 때. 펀드 성과 자료의 클래스 티커 등)."""
        lit = self.literals.get(v.strip().lower()) if isinstance(v, str) else None
        return lit["alias"] if lit and lit["kind"] == "ticker" and lit["real"] == v.strip() else None

    # ------------------------------------------------------------ 도구 결과에서 배우기
    def learn(self, v, key: str | None = None) -> None:
        """도구 결과(가리기 전)에서 새 법인명·번호·인물·티커·파일 번호를 별칭표에 더한다."""
        if isinstance(v, dict):
            ids = {k: int(x) for k, x in v.items() if k in ID_KEYS and _int_like(x)}
            name = next((v[k] for k in NAME_KEYS if isinstance(v.get(k), str) and v[k].strip()), None)
            if ids:
                same = any(self.target.get(ID_KEYS[k]) == x for k, x in ids.items())
                mine = same or (name is not None and self.names_firm(name))
                for k, x in ids.items():
                    kind = ID_KEYS[k]
                    self.add_id(kind, x, target=mine and kind not in self.target)
                if same and name:
                    self.add_firm(name)  # 같은 법인 번호의 다른 이름(옛 이름, IAPD 표기 등)
            for k, x in v.items():
                if k in FILE_KEYS and isinstance(x, str) and _FILE_RE.fullmatch(x.strip()):
                    self.add_literal(x.strip(), "file")
                elif k in PEOPLE_KEYS and isinstance(x, list):
                    for item in x:
                        nm = item.get("name") if isinstance(item, dict) else item
                        if isinstance(nm, str):
                            self.add_person(nm, PEOPLE_KEYS[k])
                elif k == "tickers":  # 펀드 클래스 티커(보유 종목 티커 'ticker' 는 가리지 않는다)
                    ts = [t.strip() for t in (x if isinstance(x, list) else [x]) if isinstance(t, str) and t.strip()]
                    # 운용사 자신의 펀드(시리즈 이름에 운용사명이 있거나 티커 하나에 운용사명이 든)면 그 펀드의 티커를 모두 가린다.
                    # 예: Akre Focus Fund 의 AKREX·AKRIX·AKRSX(AKRIX 에는 'AKRE' 가 없다)
                    own = any(tok.upper() in t.upper() for t in ts for tok in self.tokens) \
                        or self.names_firm(str(v.get("series_name") or v.get("fund_name") or ""))
                    for t in ts if own else ():
                        self.add_literal(t, "ticker")
                if isinstance(x, (dict, list)):
                    self.learn(x, k)
        elif isinstance(v, list):
            for x in v:
                self.learn(x, key)

    # ------------------------------------------------------------ 별칭 되돌리기(조회 도구 입력)
    def _unmask_id(self, kind: str, v: str):
        s = v.strip()
        if s.isdigit():
            return int(s)
        m = re.fullmatch(r"(?:(CIK|CRD)[-\s]?)?([A-Z]{1,2}\d*)", s, re.I)
        if m and (m.group(1) or "").lower() in ("", kind):
            alias = f"{kind.upper()}-{m.group(2).upper()}"
            for (k, value), a in self.ids.items():
                if k == kind and a == alias:
                    return value
        raise ToolInputError(f"{kind.upper()} '{v}'는 이번 실행의 도구 결과에 나온 값이 아닙니다. 도구 결과에 나온 값(예: "
                             f"{kind.upper()}-A)을 그대로 넣으세요.")

    def unmask_text(self, s: str) -> str:
        with self._lock:
            t = " ".join(s.split())
            if re.fullmatch(r"운용사\s?A", t):  # 운용사 검색: 입력한 이름 그대로
                return self.manager or (self.stems[0] if self.stems else s)
            out = s
            for (k, value), alias in self.ids.items():
                out = re.sub(re.escape(alias).replace(r"\-", r"[-\s]?") + r"(?![A-Za-z0-9])", str(value), out)
            for p in self.people:
                out = re.sub(re.escape(p["alias"]).replace(r"\ ", r"\s?"), p["real"], out)
            for lit in self.literals.values():
                if lit["kind"] != "address":
                    out = re.sub(re.escape(lit["alias"]).replace(r"\ ", r"\s?"), lit["real"], out)
            if self.stems:
                out = re.sub(r"운용사\s?A(?![A-Za-z])", self.stems[0], out)
            return out

    def unmask_args(self, v, key: str | None = None):
        if isinstance(v, dict):
            return {k: self.unmask_args(x, k) for k, x in v.items()}
        if isinstance(v, list):
            return [self.unmask_args(x, key) for x in v]
        if key in ("cik", "crd") and isinstance(v, str):
            return self._unmask_id(key, v)
        return self.unmask_text(v) if isinstance(v, str) else v

    # ------------------------------------------------------------ 도구 감싸기
    def wrap_tool(self, spec: ToolSpec) -> ToolSpec:
        lookup = not spec.name.startswith("submit_") and spec.name not in MODEL_WRITTEN

        def handler(a: dict) -> dict:
            args = self.unmask_args(a) if lookup else a
            try:
                out = spec.handler(args)
            except ToolInputError as e:
                raise ToolInputError(self.text(str(e))) from None
            except Exception as e:  # noqa: BLE001 - 데이터 접근 실패 등: 같은 종류로, 글만 가려 다시 낸다
                raise _masked_error(e, self.text(str(e))) from None
            with self._lock:
                self.learn(out)
                return self.obj(out)

        return ToolSpec(spec.name, self.text(spec.description), blind_schema(spec.schema), handler)

    # ------------------------------------------------------------ 기록
    def record(self) -> list[dict]:
        """사람이 별칭을 실제 이름으로 되돌릴 수 있는 표."""
        variants = list(dict.fromkeys([*self.firm_names, *self.stems, *self.tokens, *self.extra]))
        out = [{"alias": FIRM_ALIAS, "kind": "firm", "real": self.manager or (self.firm_names[0] if self.firm_names else ""),
                "variants": variants}]
        for (kind, value), alias in sorted(self.ids.items(), key=lambda x: (x[0][0], x[1])):
            out.append({"alias": alias, "kind": kind, "real": str(value), "target": self.target.get(kind) == value})
        for p in self.people:
            out.append({"alias": p["alias"], "kind": "pm" if p["role"] == "pm" else "person", "real": p["real"],
                        "variants": p["variants"]})
        for lit in self.literals.values():
            out.append({"alias": lit["alias"], "kind": lit["kind"], "real": lit["real"]})
        return out

    @classmethod
    def from_record(cls, aliases: list[dict], manager: str = "", extra_terms=()) -> "Mask":
        """저장된 별칭표에서 같은 규칙을 다시 만든다(누출 점검용)."""
        m = cls(manager, extra_terms)
        for a in aliases or []:
            kind = a.get("kind")
            if kind == "firm":
                for v in [a.get("real"), *(a.get("variants") or [])]:
                    m.add_firm(v)
            elif kind in ("cik", "crd") and _int_like(a.get("real")):
                m.add_id(kind, int(a["real"]), target=bool(a.get("target")))
            elif kind in ("pm", "person"):
                for v in [a.get("real"), *(a.get("variants") or [])]:
                    m.add_person(v, kind)
            elif kind in ("ticker", "file", "address", "related"):
                m.add_literal(a.get("real"), kind)
        return m


def _masked_error(e: Exception, text: str) -> Exception:
    try:
        return type(e)(text)
    except Exception:  # noqa: BLE001 - 인자가 다른 예외
        return RuntimeError(f"{type(e).__name__}: {text}")


def blind_schema(schema):
    """cik·crd 자리에 별칭(문자열 'CIK-A')도 받게 한 사본."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k == "properties" and isinstance(v, dict):
                out[k] = {p: ({"type": ["string", "integer"],
                               "description": f"도구 결과에 나온 {p.upper()} 값(예: {p.upper()}-A)을 그대로 넣는다"}
                              if p in ("cik", "crd") and isinstance(s, dict) and s.get("type") == "integer"
                              else blind_schema(s)) for p, s in v.items()}
            else:
                out[k] = blind_schema(v)
        return out
    if isinstance(schema, list):
        return [blind_schema(x) for x in schema]
    return schema


# ---------------------------------------------------------------- 실행 계층 감싸기
class BlindSession:
    def __init__(self, inner, mask: Mask, agent: str, emit):
        self.inner, self.mask, self.agent, self.emit = inner, mask, agent, emit

    def __getattr__(self, k):
        return getattr(self.inner, k)

    async def send(self, prompt, *, done=None, nudge: str = "", max_nudges: int = 2):
        masked = self.mask.prompt(prompt)
        self.emit(self.agent, "model_input", part="prompt", text=str(masked))
        return await self.inner.send(masked, done=done, nudge=self.mask.text(nudge), max_nudges=max_nudges)


class BlindBackend:
    """실행 계층을 감싼다: 모델에 가는 글은 가리고, 조회 도구의 별칭 입력은 되돌린다. 나머지는 감싼 실행 계층 그대로."""

    def __init__(self, inner, mask: Mask):
        self.inner, self.mask = inner, mask
        self.name = getattr(inner, "name", "")
        self.model = getattr(inner, "model", None)

    def __getattr__(self, k):  # plan_usage, describe, model_for …
        return getattr(self.inner, k)

    @asynccontextmanager
    async def session(self, *, agent: str, system: str, tools: list, emit, **kw):
        system = self.mask.text(system)
        wrapped = [self.mask.wrap_tool(t) for t in tools]
        listing = json.dumps([{"name": t.name, "description": t.description, "schema": t.schema} for t in wrapped],
                             ensure_ascii=False)
        emit(agent, "model_input", part="session", text=f"{system}\n\n[도구]\n{listing}")
        async with self.inner.session(agent=agent, system=system, tools=wrapped, emit=emit, **kw) as s:
            yield BlindSession(s, self.mask, agent, emit)


# ---------------------------------------------------------------- 실행 준비
def _try(fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - 미리 채우기는 부가 작업이다. 못 읽은 것은 도구 결과에서 배운다
        return None


def prepare(inv, extra_terms=()) -> Mask:
    """실행 전에 별칭표를 채우고, 선정 논리를 가린 글로 바꾸고, 지난 점검을 끈다. 운용사 모드 전용."""
    m = Mask(inv.manager_query, extra_terms)
    hint = dict(getattr(inv, "manager_hint", None) or {})
    src = inv.source
    m.add_firm(hint.get("name"))
    cik, crd = hint.get("cik"), hint.get("crd")
    if not cik:  # 법인을 정하지 않은 실행(가상 데이터 등): 이름이 맞는 첫 법인
        e = next((e for e in _try(lambda: src.search_entities(inv.manager_query)) or [] if m.names_firm(e.name)), None)
        if e is not None:
            cik = e.cik
            m.add_firm(e.name)
    if cik:
        cik = int(cik)
        m.add_id("cik", cik, target=True)
        m.add_firm(_try(lambda: inv.filer_name(cik)))
        client = getattr(src, "client", None)
        if client is not None:
            from . import edgar

            sub = _try(lambda: edgar.get_submissions(client, cik)) or {}
            for n in [sub.get("name"), *[x.get("name") for x in sub.get("formerNames") or [] if isinstance(x, dict)]]:
                m.add_firm(n)
    hits = _try(lambda: src.search_firms(inv.manager_query)) or []
    if not crd:
        f = next((f for f in hits if m.names_firm(f.name)), None)
        crd = f.crd if f is not None else None
    if crd:
        crd = int(crd)
        m.add_id("crd", crd, target=True)
        for h in hits:
            if h.crd == crd:
                m.add_firm(h.name)
                m.add_literal(h.sec_number, "file")
        p = _try(lambda: src.get_firm_profile(crd))
        if p is not None:
            m.add_firm(p.name)
            office = p.office if isinstance(p.office, dict) else {}
            for k in ("street1", "street2", "streetAddress1", "streetAddress2"):
                if isinstance(office.get(k), str) and re.search(r"[A-Za-z]{3}", office[k]):
                    m.add_literal(office[k], "address")
        b = _try(lambda: src.get_brochure(crd, inv.as_of))
        if b is not None:
            m.add_firm(getattr(b, "firm_name", None))
            for person in getattr(b, "key_personnel", None) or []:
                m.add_person(getattr(person, "name", None), "pm")
            prev = getattr(b, "previous", None)
            for person in getattr(prev, "people", None) or []:
                m.add_person(getattr(person, "name", None), "pm")
            for k in ("added", "removed"):
                for nm in (getattr(b, "personnel_changes", None) or {}).get(k) or []:
                    m.add_person(nm, "pm")
        part = _try(lambda: src.get_adv_part1(crd, inv.as_of))
        if part is not None:
            m.add_firm(part.name)
            for o in [*(part.owners or []), *(part.indirect_owners or [])]:
                if getattr(o, "entity_type", "I") in ("I", None, ""):
                    m.add_person(o.name, "person")
                else:
                    m.add_related(o.name)
    original = inv.thesis
    inv.thesis = m.text(inv.thesis)
    inv.runs_dirs = ()  # 지난 점검을 보지 않는다
    m.original_thesis = original
    return m


def section(mask: Mask) -> dict:
    """실행 결과의 blind 구획(누출 점검 결과는 run.py 가 더한다)."""
    return {"enabled": True, "firm_alias": FIRM_ALIAS, "aliases": mask.record(), "extra_terms": list(mask.extra),
            "original_thesis": mask.original_thesis,
            "masked": "운용사 이름·변형, CIK·CRD·SEC 파일 번호, 사무소·웹 주소, 브로셔 핵심 인력·Form ADV 지배 주주 이름",
            "not_masked": "보유 종목(종목명·CUSIP·티커)과 숫자. 선정 논리의 표현(운용사 고유의 문구 등)은 그대로 남는다",
            "previous_review": "보지 않음", "reuse": "하지 않음"}


# ---------------------------------------------------------------- 누출 점검
def _evidence_terms(m: Mask, r: dict) -> None:
    """실행 결과의 근거 자료에서 운용사 신원(이름·번호·인물)을 다시 뽑아 m 에 더한다(별칭표와 따로)."""
    focus = r.get("focus") or {}
    cik, crd = focus.get("cik"), focus.get("crd")
    if _int_like(cik):
        m.add_id("cik", int(cik), target=True)
    if _int_like(crd):
        m.add_id("crd", int(crd), target=True)
    m.add_firm(focus.get("name"))
    m.add_firm((r.get("input") or {}).get("manager"))
    for e in r.get("evidence") or []:
        if not isinstance(e, dict):
            continue
        t, d, disp = e.get("type"), e.get("data") or {}, e.get("display") or {}
        if not isinstance(d, dict):
            continue
        if t == "manager_search":
            for row in [d.get("best_match") or {}, *(d.get("edgar_entities") or []), *(d.get("other_entities") or [])]:
                if isinstance(row, dict) and _int_like(row.get("cik")) and str(row.get("cik")) == str(cik):
                    m.add_firm(row.get("name"))
            for row in [*(d.get("iapd_firms") or []), *(d.get("other_firms") or [])]:
                if isinstance(row, dict) and str(row.get("crd")) == str(crd):
                    m.add_firm(row.get("name"))
                    m.add_literal(row.get("sec_number"), "file")
        elif t in ("adviser", "adv", "brochure"):
            m.add_firm(d.get("name") or d.get("firm_name"))
            m.learn({k: d.get(k) for k in ("key_personnel", "control_persons", "personnel_changes", "previous")})
            m.learn({k: disp.get(k) for k in ("people", "owners", "indirect_owners")} if isinstance(disp, dict) else {})
            prev = disp.get("previous") if isinstance(disp, dict) else None
            if isinstance(prev, dict):
                m.learn({"people": prev.get("people")})
        elif t == "fund_search":  # 운용사 자신의 펀드 티커
            m.learn(d.get("candidates"))


def _walk_visible(m: Mask, v, key, where: str, leaks: list, exempt: list) -> None:
    if isinstance(v, dict):
        for k, x in v.items():
            _walk_visible(m, x, k, where, leaks, exempt)
    elif isinstance(v, list):
        for x in v:
            _walk_visible(m, x, key, where, leaks, exempt)
    elif key in ID_KEYS and _int_like(v) and (ID_KEYS[key], int(v)) in m.ids:
        leaks.append({"where": where, "kind": "id", "text": str(v)})
    elif isinstance(v, str):
        if key in HOLDINGS_KEYS and m.own_ticker(v):  # 운용사 자신의 펀드 티커는 보유 종목 칸에 있어도 누출이다
            leaks.append({"where": where, "kind": "ticker", "text": v})
            return
        for kind, hit in m.find(v):
            (exempt if key in HOLDINGS_KEYS else leaks).append({"where": where, "kind": kind, "text": hit})


def scan_leaks(doc: dict, extra_terms=()) -> dict:
    """저장된 실행(또는 {result, events})에서 모델이 본 글에 운용사의 실제 이름·번호가 남았는지 찾는다.

    모델이 본 글: model_input 이벤트(시스템 지시문·도구 설명·요청 글), 도구 결과와 반려 문구, 재촉 글.
    모델이 쓴 글: 발화, 도구 입력, 제출물 → 실제 이름이 나오면 model_mentions(모델이 알아본 흔적). 누출로 세지 않는다.
    보유 종목 이름·종목코드 칸에서 찾은 것은 holdings_exempt(가리지 않기로 한 자료)로 따로 센다."""
    r = doc.get("result") or {}
    ev = doc.get("events") or []
    b = r.get("blind") or {}
    terms = [*(extra_terms or ()), *(b.get("extra_terms") or [])]
    m = Mask.from_record(b.get("aliases") or [], (r.get("input") or {}).get("manager") or "", terms)
    _evidence_terms(m, r)
    leaks: list[dict] = []
    exempt: list[dict] = []
    mentions: list[dict] = []
    visible = written = 0
    for i, e in enumerate(ev):
        kind, agent = e.get("kind"), e.get("agent")
        where = f"#{i} {agent} {kind}" + (f" {e.get('tool')}" if e.get("tool") else "") + (
            f" {e.get('part')}" if e.get("part") else "")
        if kind in ("model_input", "nudge"):
            visible += 1
            leaks += [{"where": where, "kind": k, "text": h} for k, h in m.find(e.get("text"))]
        elif kind == "tool_result":
            visible += 1
            if e.get("ok"):
                _walk_visible(m, e.get("output"), None, where, leaks, exempt)
            else:
                leaks += [{"where": where, "kind": k, "text": h} for k, h in m.find(e.get("error"))]
        elif kind in ("text", "thinking"):
            written += 1
            mentions += [{"where": where, "kind": k, "text": h} for k, h in m.find(e.get("text"))]
        elif kind == "tool_call":
            written += 1
            inner: list = []
            _walk_visible(m, e.get("input"), None, where, inner, inner)
            mentions += inner
    prompts = sum(1 for e in ev if e.get("kind") == "model_input")
    return {"pass": not leaks and prompts > 0, "visible_texts": visible, "model_inputs": prompts, "model_texts": written,
            "terms": {"firm": len(m.stems) + len(m.tokens) + len(m.extra), "ids": len(m.ids), "people": len(m.people),
                      "other": len(m.literals)},
            "leak_count": len(leaks), "leaks": leaks[:30],
            "holdings_exempt_count": len(exempt), "holdings_exempt": exempt[:10],
            "model_mention_count": len(mentions), "model_mentions": mentions[:30],
            "note": None if prompts else "모델 입력 기록(model_input)이 없어 요청 글을 점검하지 못했습니다(블라인드 실행이 아님)."}


def leak_summary(scan: dict) -> str:
    """한 줄 요약."""
    if not scan.get("model_inputs"):
        return "누출 점검 불가(모델 입력 기록 없음)"
    head = "누출 없음" if scan["pass"] else f"누출 {scan['leak_count']}건"
    tail = [f"모델이 쓴 글의 실제 이름 {scan['model_mention_count']}건" if scan.get("model_mention_count") else "",
            f"보유 종목 칸 {scan['holdings_exempt_count']}건(가리지 않는 자료)" if scan.get("holdings_exempt_count") else ""]
    return " · ".join([f"{head}(모델이 본 글 {scan['visible_texts']}개)", *[t for t in tail if t]])

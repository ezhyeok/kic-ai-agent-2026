"""위탁 계좌 보유내역 파일: 파일 형식과 검증, 그 파일을 13F 자리에 끼우는 데이터 소스, 실행에 붙여 두는 사본.

13F 는 운용사 전체의 미국 상장 주식만 보여 준다. 위탁 계좌 한 개의 보유내역(수탁은행 자료를 옮겨 적은 CSV)을 올리면, 13F 를 읽던
도구가 같은 계산으로 그 계좌의 종목 수·단일 발행인 비중·상위 10종목 비중·회전율·옵션 보유·분기 비교를 낸다(diligent/custody_review.py).

파일 형식(CSV, 기준일마다 포지션 한 줄. 열 순서는 자유, 열 이름은 FIELDS 의 이름 가운데 하나. 대소문자·빈칸·밑줄·괄호는 보지 않는다)
- 기준일: 분기말(3·6·9·12월 말일)만. 두 개 이상 16개 이하
- 종목명, 수량, 평가액(달러)
- 종목코드: CUSIP, ISIN, 티커 가운데 하나 이상. 주식 행 모두에 CUSIP(또는 미국·캐나다 ISIN)이 있으면 CUSIP 으로, 아니면 티커로 종목을 가린다
- 상품 유형(선택): 주식 / 옵션 / 그 밖(현금·채권·펀드·선물·스왑 등). 없으면 모두 주식. 옵션 구분(선택): Call / Put
- 통화(선택): USD 만. 계좌(선택): 한 파일에 계좌 하나

열 이름은 너그럽게 받고 내용은 엄격하게 본다: 읽을 수 없는 값은 몇 행 어느 열인지 적어 반려한다(HoldingsFileError).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from .edgar import Filing13F, Holdings, Position
from .sources import DataSource

SOURCE_KIND = "account_file"
SOURCE_NAME = "위탁 계좌 자료(올린 파일)"
# 에이전트 요청의 [데이터 출처] 줄에 붙는 글(diligent/agents.py 가 소스의 scope_note 를 그대로 붙인다)
SCOPE_NOTE = ("보유내역은 담당자가 올린 위탁 계좌 파일에서 읽는다. 이 계좌 한 개의 수치이고 13F(운용사 전체) 수치와 다르다. 13F 공시는 "
              "이 점검에서 읽지 않는다. 가이드라인 한도는 이 계좌 보유내역에 바로 견준 값이다. 파일이 수탁은행 원장과 같은지는 확인하지 않았다. "
              "지표 목록의 보유내역 지표(종목 수, 비중, 회전율, 보유 기간, 옵션)는 이 파일의 보유내역으로 잰다. 13F 제출 기한, 13F 포착 비율, "
              "보유 종목 기준 수익률·업종 지표는 이 점검에서 잴 수 없다. 문장에는 '13F' 대신 '계좌 보유내역'이라고 쓴다")
SCOPE_NOTE_NO_FIRM = ("담당자가 등록 운용사를 고르지 않아 운용사 단위 자료(Form ADV·브로셔·IAPD)가 없다. 그 자료로 재는 지표는 이 점검에서 "
                      "잴 수 없다")
MAX_BYTES = 2_000_000  # 올린 파일 크기 상한
MAX_ROWS = 5_000  # 자료 행 수 상한(머리글 제외)
MAX_DATES = 16  # 기준일 수 상한(추이 도구가 보는 분기 수와 같다)
MIN_DATES = 2
MAX_ERRORS = 8  # 한 번에 알려 주는 고칠 곳 수
HEADER_SEARCH_ROWS = 10  # 머리글을 찾는 범위(파일 첫머리의 제목·설명 줄을 건너뛴다)
STORED_FORMAT = 1
SAMPLE_PATH = Path(__file__).resolve().parent.parent / "examples" / "sample_account_holdings.csv"

# 열: (화면에 쓰는 이름, 받는 열 이름들). 열 이름은 _norm 으로 다듬어 견준다.
FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "date": ("기준일", ("As Of Date", "As Of", "Date", "Position Date", "Valuation Date", "Report Date", "Holding Date",
                      "Effective Date", "기준일", "기준일자", "평가일", "평가기준일", "보유일", "일자")),
    "name": ("종목명", ("Security Name", "Security", "Security Description", "Description", "Name", "Issuer", "Issuer Name",
                      "Asset Name", "종목명", "종목", "증권명", "발행인")),
    "cusip": ("CUSIP", ("CUSIP", "CUSIP Number", "CUSIP No")),
    "isin": ("ISIN", ("ISIN", "ISIN Code")),
    "ticker": ("티커", ("Ticker", "Symbol", "Ticker Symbol", "티커", "심볼")),
    "quantity": ("수량", ("Quantity", "Qty", "Shares", "Units", "Shares/Par", "Shares Par Value", "Position", "Holding",
                        "수량", "보유수량", "주식수", "보유주식수")),
    "value": ("평가액(달러)", ("Market Value USD", "Market Value (USD)", "Market Value", "Base Market Value", "Market Value Base",
                           "MV", "MV USD", "Value", "Value USD", "USD Value", "평가액", "평가금액", "시가평가액", "시장가치",
                           "평가액(USD)", "평가액(달러)")),
    "type": ("상품 유형", ("Instrument Type", "Asset Type", "Security Type", "Asset Class", "Type", "Instrument",
                        "상품유형", "자산유형", "증권유형", "자산구분", "종류")),
    "put_call": ("옵션 구분", ("Put/Call", "Put Call", "Call/Put", "Option Type", "옵션구분", "콜풋")),
    "currency": ("통화", ("Currency", "CCY", "Base Currency", "통화")),
    "account": ("계좌", ("Account", "Account Name", "Portfolio", "Portfolio Name", "계좌", "계좌명", "계좌이름")),
}
REQUIRED = ("date", "name", "quantity", "value")
ID_FIELDS = ("cusip", "isin", "ticker")
ID_LABELS = {"cusip": "CUSIP", "ticker": "티커"}

# 상품 유형 값 → (구분, 화면에 쓰는 이름). 구분: equity(주식) / option(옵션) / other(그 밖: 주식 지표에서 뺀다)
_TYPES: dict[str, tuple[str, str]] = {}
for _kind, _label, _words in (
    ("equity", "주식", ("equity", "equities", "stock", "stocks", "common stock", "common", "share", "shares", "ordinary shares",
                      "adr", "ads", "etf", "reit", "preferred", "preferred stock", "주식", "보통주", "우선주", "상장주식",
                      "상장지수펀드")),
    ("option", "옵션", ("option", "options", "equity option", "listed option", "call option", "put option", "call", "put",
                      "옵션", "콜옵션", "풋옵션", "콜", "풋")),
    ("other", "선물", ("future", "futures", "선물")),
    ("other", "스왑", ("swap", "swaps", "total return swap", "스왑")),
    ("other", "선도 계약", ("forward", "forwards", "fx forward", "선도", "선도계약")),
    ("other", "신주인수권", ("warrant", "warrants", "right", "rights", "신주인수권", "워런트")),
    ("other", "현금", ("cash", "cash equivalent", "cash equivalents", "currency", "money market", "현금", "예금", "현금성자산")),
    ("other", "채권", ("bond", "bonds", "fixed income", "treasury", "note", "채권", "국채", "회사채")),
    ("other", "펀드", ("fund", "mutual fund", "펀드")),
    ("other", "기타", ("other", "others", "기타")),
):
    for _w in _words:
        _TYPES[re.sub(r"[^0-9a-z가-힣]", "", _w.lower())] = (_kind, _label)
DERIVATIVE_LABELS = ("선물", "스왑", "선도 계약", "신주인수권")  # 옵션이 아닌 파생상품(주식 지표에서는 빠지지만 따로 센다)
TYPE_HELP = "주식(Equity), 옵션(Option), 현금(Cash), 채권(Bond), 펀드(Fund), 선물(Future), 스왑(Swap), 기타(Other)"
_QUARTER_ENDS = {(3, 31), (6, 30), (9, 30), (12, 31)}
_CUSIP = re.compile(r"[0-9A-Z*@#]{8,9}")
_ISIN = re.compile(r"[A-Z]{2}[0-9A-Z]{9}[0-9]")
_TICKER = re.compile(r"[0-9A-Z][0-9A-Z.\-/ ]{0,11}")
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class HoldingsFileError(ValueError):
    """올린 파일을 쓸 수 없는 까닭. messages 는 담당자가 읽는 문장들(행과 열을 적는다), total 은 찾은 문제 수."""

    def __init__(self, messages: list[str] | str, total: int | None = None):
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        self.total = total if total is not None else len(self.messages)
        more = self.total - len(self.messages)
        super().__init__(" ".join(self.messages) + (f" 이 밖에 고칠 곳이 {more}군데 더 있습니다." if more > 0 else ""))


def _norm(text) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", str(text or "").lower())


_ALIASES = {_norm(a): key for key, (_, names) in FIELDS.items() for a in names}


def _clean(text, limit: int) -> str:
    return " ".join(_CONTROL.sub(" ", str(text or "")).split())[:limit]


def format_guide() -> dict:
    """화면과 문서에 보이는 파일 형식 안내(열마다 받는 이름, 필수 여부, 상한)."""
    return {
        "columns": [{"field": k, "label": label, "aliases": list(names),
                     "required": k in REQUIRED, "one_of_ids": k in ID_FIELDS} for k, (label, names) in FIELDS.items()],
        "max_bytes": MAX_BYTES, "max_rows": MAX_ROWS, "max_dates": MAX_DATES, "min_dates": MIN_DATES,
        "rules": [
            "기준일마다 포지션 한 줄씩 적은 CSV 파일(UTF-8 또는 CP949)",
            "기준일은 분기말(3·6·9·12월 말일)이고 두 개 이상 있어야 합니다",
            "종목코드는 CUSIP, ISIN, 티커 가운데 하나 이상이 있어야 합니다",
            "평가액은 달러 기준입니다",
            f"상품 유형은 {TYPE_HELP} 가운데 하나이고, 열이 없으면 모두 주식으로 봅니다",
            "옵션 행에는 옵션 구분(Call 또는 Put)이 있어야 합니다",
        ],
    }


# ---------------------------------------------------------------- 값 읽기
def cusip_check_digit(base: str) -> str:
    """CUSIP 앞 8자리의 검증 숫자."""
    total = 0
    for i, ch in enumerate(base[:8]):
        v = int(ch) if ch.isdigit() else {"*": 36, "@": 37, "#": 38}.get(ch, ord(ch) - 55)
        if i % 2:
            v *= 2
        total += v // 10 + v % 10
    return str((10 - total % 10) % 10)


def _isin_ok(isin: str) -> bool:
    digits = "".join(str(int(ch, 36)) for ch in isin)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        v = int(ch) * 2 if i % 2 else int(ch)
        total += v // 10 + v % 10
    return total % 10 == 0


def _read_cusip(raw: str) -> str:
    c = re.sub(r"[\s\-]", "", raw).upper()
    if not _CUSIP.fullmatch(c):
        raise ValueError(f"CUSIP은 영문·숫자 9자리(검증 숫자를 뺀 8자리도 받습니다)입니다(‘{raw}’).")
    if len(c) == 8:
        return c + cusip_check_digit(c)
    if cusip_check_digit(c) != c[8]:
        raise ValueError(f"CUSIP의 검증 숫자가 맞지 않습니다(‘{raw}’). 옮겨 적다 틀린 글자가 있는지 확인해 주십시오.")
    return c


def _read_isin(raw: str) -> str:
    c = re.sub(r"[\s\-]", "", raw).upper()
    if not _ISIN.fullmatch(c) or not _isin_ok(c):
        raise ValueError(f"ISIN은 나라 코드 두 글자로 시작하는 12자리이고 검증 숫자가 맞아야 합니다(‘{raw}’).")
    return c


def _read_number(raw: str) -> float:
    t = raw.strip().replace(" ", "").replace(",", "")
    negative = t.startswith("(") and t.endswith(")")
    t = t.strip("()").replace("$", "")
    if t.upper().startswith("USD"):
        t = t[3:]
    if not _NUMBER.fullmatch(t):
        raise ValueError(f"숫자로 읽을 수 없습니다(‘{raw.strip()}’).")
    v = float(t)
    return -v if negative else v


def _read_date(raw: str) -> date:
    t = raw.strip()
    t = re.split(r"[T\s]", t, maxsplit=1)[0] if re.match(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}[T\s]", t) else t
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t) or re.fullmatch(r"(\d{4})(\d{2})(\d{2})", t)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", t)
        if not m:
            raise ValueError(f"날짜로 읽을 수 없습니다(‘{raw.strip()}’). 2026-06-30처럼 연-월-일로 적어 주십시오.")
        a, b, y = (int(x) for x in m.groups())
        mo, d = (b, a) if a > 12 else (a, b)  # 일이 앞에 온 표기(30/06/2026)도 받는다. 분기말은 일이 30·31이라 헷갈리지 않는다
    try:
        out = date(y, mo, d)
    except ValueError:
        raise ValueError(f"달력에 없는 날짜입니다(‘{raw.strip()}’).") from None
    if (out.month, out.day) not in _QUARTER_ENDS:
        raise ValueError(f"{out.isoformat()}은 분기말이 아닙니다. 기준일은 3·6·9·12월 말일만 받습니다.")
    if out > date.today():
        raise ValueError(f"{out.isoformat()}은 오늘보다 뒤의 날짜입니다.")
    return out


def _read_type(raw: str, put_call_raw: str) -> tuple[str, str, str]:
    """(구분, 화면 이름, 옵션 구분 'Call'/'Put'/'')."""
    kind, label = _TYPES.get(_norm(raw), (None, None)) if raw.strip() else ("equity", "주식")
    if kind is None:
        raise ValueError(f"알 수 없는 상품 유형입니다(‘{raw.strip()}’). {TYPE_HELP} 가운데 하나로 적어 주십시오.")
    pc_norm = _norm(put_call_raw)
    pc = {"call": "Call", "c": "Call", "콜": "Call", "콜옵션": "Call", "put": "Put", "p": "Put", "풋": "Put", "풋옵션": "Put"}.get(pc_norm)
    if pc_norm and pc is None:
        raise KeyError(f"옵션 구분은 Call 또는 Put입니다(‘{put_call_raw.strip()}’).")
    if kind == "option" and pc is None:
        word = _norm(raw)
        pc = "Call" if ("call" in word or "콜" in word) else "Put" if ("put" in word or "풋" in word) else None
    if pc and kind == "equity" and not raw.strip():
        kind, label = "option", "옵션"  # 상품 유형 열이 없어도 옵션 구분이 적힌 행은 옵션이다
    if pc and kind != "option":
        raise KeyError(f"옵션 구분({pc})이 적혀 있는데 상품 유형이 옵션이 아닙니다(‘{raw.strip()}’).")
    if kind == "option" and pc is None:
        raise KeyError("옵션 행인데 Call인지 Put인지 알 수 없습니다. 옵션 구분 열에 Call 또는 Put을 적어 주십시오.")
    return kind, label, pc or ""


# ---------------------------------------------------------------- 파일 → 행
@dataclass(frozen=True)
class FileRow:
    row: int  # 파일의 행 번호(머리글·제목 줄을 포함해 1부터. 엑셀로 열었을 때의 행 번호와 같다)
    period: str  # 기준일 YYYY-MM-DD
    name: str
    key: str  # 종목을 가리는 값(CUSIP 또는 티커). 옵션·그 밖의 행은 비어 있을 수 있다
    ident: str  # 화면에 보이는 종목코드(티커가 있으면 티커)
    quantity: float | None
    value_usd: float
    kind: str  # equity / option / other
    put_call: str  # "" / "Call" / "Put"
    type_label: str  # 주식 / 옵션 / 현금 / 채권 / 펀드 / 선물 / …

    def as_list(self) -> list:
        return [self.row, self.period, self.name, self.key, self.ident, self.quantity, self.value_usd, self.kind,
                self.put_call, self.type_label]


TABLE_COLUMNS = ("row", "period", "name", "key", "ident", "quantity", "value_usd", "kind", "put_call", "type_label")


def table_hash(rows: list[list]) -> str:
    """읽은 행 전체의 지문. 실행 기록(해시 체인)에 남겨, 실행에 붙여 둔 사본이 바뀌지 않았는지 확인한다."""
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass
class AccountFile:
    """검증을 마친 계좌 보유내역 파일."""

    file_name: str
    sha256: str  # 올린 파일 바이트의 지문
    size: int
    account: str  # 파일의 계좌 열 값(없으면 "")
    id_kind: str  # cusip / ticker: 종목을 가리는 기준
    columns: dict[str, str]  # 읽은 열: 항목 → 파일의 열 이름
    ignored_columns: list[str]
    rows: list[FileRow]
    notes: list[str] = field(default_factory=list)
    loaded_at: str = ""

    def __post_init__(self):
        self.loaded_at = self.loaded_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        self._by_period: dict[str, list[FileRow]] = {}
        for r in self.rows:
            self._by_period.setdefault(r.period, []).append(r)

    @property
    def periods(self) -> list[str]:
        return sorted(self._by_period)

    @property
    def label(self) -> str:
        """화면에 쓰는 계좌 이름: 파일의 계좌 열 값, 없으면 파일 이름(확장자 제외)."""
        return self.account or re.sub(r"\.(csv|txt)$", "", self.file_name, flags=re.I) or "위탁 계좌"

    @property
    def key(self) -> int:
        """보유내역 도구의 CIK 자리에 넣는 계좌 번호(파일 지문에서 만든 10자리, 9로 시작. SEC 의 CIK 와 겹치지 않는다)."""
        return 9_000_000_000 + int(self.sha256[:12], 16) % 1_000_000_000

    @property
    def is_sample(self) -> bool:
        return self.sha256 == sample_sha256()

    def rows_for(self, period: str) -> list[FileRow]:
        return self._by_period.get(period, [])

    def period_facts(self, period: str) -> dict:
        """그 기준일 행의 출처(파일의 행 범위)와 구성."""
        rows = self.rows_for(period)
        nums = [r.row for r in rows]
        first, last = min(nums), max(nums)
        other = [r for r in rows if r.kind == "other"]
        by_type: dict[str, int] = {}
        for r in other:
            by_type[r.type_label] = by_type.get(r.type_label, 0) + 1
        return {
            "period": period, "rows": len(rows), "first_row": first, "last_row": last,
            "contiguous": last - first + 1 == len(rows),
            "equity_rows": sum(1 for r in rows if r.kind == "equity"),
            "option_rows": sum(1 for r in rows if r.kind == "option"),
            "other_rows": len(other), "other_rows_by_type": by_type,
            "other_value_usd": round(sum(r.value_usd for r in other)),
            "derivative_rows": sum(1 for r in other if r.type_label in DERIVATIVE_LABELS),
            "equity_value_usd": round(sum(r.value_usd for r in rows if r.kind == "equity")),
        }

    def row_text(self, period: str) -> str:
        """화면에 쓰는 행 범위: '2~36행' 또는 '2~80행 사이 35개 행'."""
        f = self.period_facts(period)
        span = f"{f['first_row']}~{f['last_row']}행" if f["first_row"] != f["last_row"] else f"{f['first_row']}행"
        return span if f["contiguous"] else f"{span} 사이 {f['rows']}개 행"

    def other_note(self, period: str | None = None) -> str | None:
        """주식·옵션이 아닌 행(현금·채권·선물 등)을 주식 지표에서 뺐다는 문장. 그런 행이 없으면 None. period 를 주면 그 기준일만."""
        rows = [r for r in (self.rows_for(period) if period else self.rows) if r.kind == "other"]
        if not rows:
            return None
        by_type: dict[str, int] = {}
        for r in rows:
            by_type[r.type_label] = by_type.get(r.type_label, 0) + 1
        kinds = ", ".join(f"{k} {n}행" for k, n in by_type.items())
        value = f", 평가액 합계 {round(sum(r.value_usd for r in rows)):,}달러" if period else ""
        return f"주식·옵션이 아닌 행 {len(rows)}개({kinds}{value})는 주식 지표 계산에서 뺐습니다."

    def summary(self) -> dict:
        """화면·실행 기록용 요약(행 자체는 들어 있지 않다)."""
        return {
            "kind": SOURCE_KIND, "name": self.file_name, "sha256": self.sha256, "bytes": self.size,
            "account": self.account, "label": self.label, "identifier": self.id_kind,
            "identifier_label": ID_LABELS[self.id_kind], "sample": self.is_sample,
            "columns": [{"field": k, "label": FIELDS[k][0], "header": v} for k, v in self.columns.items()],
            "ignored_columns": list(self.ignored_columns),
            "rows": len(self.rows), "periods": [{**self.period_facts(p), "row_text": self.row_text(p)} for p in self.periods],
            # notes: 화면에 보이는 알림(파일 전체). file_notes 는 그 가운데 파일을 읽을 때 정한 것(사본에서 되살릴 때 쓴다)
            "notes": [*self.notes, *([self.other_note()] if self.other_note() else [])], "file_notes": list(self.notes),
            "loaded_at": self.loaded_at,
        }

    def to_stored(self) -> dict:
        """실행에 붙여 두는 사본: 요약 + 읽은 행 전체 + 그 지문. from_stored 로 같은 AccountFile 이 된다."""
        table = [r.as_list() for r in self.rows]
        return {**self.summary(), "format": STORED_FORMAT, "account_key": self.key,
                "table": {"columns": list(TABLE_COLUMNS), "rows": table}, "table_sha256": table_hash(table)}

    @classmethod
    def from_stored(cls, d: dict) -> "AccountFile":
        """실행에 붙여 둔 사본 → AccountFile. 사본이 손상됐으면(지문이 다르면) ValueError."""
        if not isinstance(d, dict) or d.get("kind") != SOURCE_KIND or not isinstance(d.get("table"), dict):
            raise ValueError("계좌 보유내역 사본이 아닙니다.")
        table = d["table"].get("rows") or []
        if list(d["table"].get("columns") or []) != list(TABLE_COLUMNS):
            raise ValueError("계좌 보유내역 사본의 열 구성을 읽을 수 없습니다.")
        if table_hash(table) != d.get("table_sha256"):
            raise ValueError("계좌 보유내역 사본의 지문이 맞지 않습니다(저장한 뒤 내용이 바뀌었습니다).")
        rows = [FileRow(*r) for r in table]
        return cls(file_name=str(d.get("name") or ""), sha256=str(d.get("sha256") or ""), size=int(d.get("bytes") or 0),
                   account=str(d.get("account") or ""), id_kind=str(d.get("identifier") or "ticker"),
                   columns={c["field"]: c["header"] for c in d.get("columns") or []},
                   ignored_columns=list(d.get("ignored_columns") or []), rows=rows, notes=list(d.get("file_notes") or []),
                   loaded_at=str(d.get("loaded_at") or ""))


_sample_sha: str | None = None


def sample_sha256() -> str:
    """저장소의 시연용 예시 파일(examples/sample_account_holdings.csv)의 지문. 파일이 없으면 ""."""
    global _sample_sha
    if _sample_sha is None:
        try:
            _sample_sha = hashlib.sha256(SAMPLE_PATH.read_bytes()).hexdigest()
        except OSError:
            _sample_sha = ""
    return _sample_sha


def _decode(data: bytes) -> str:
    if data[:2] == b"PK" or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise HoldingsFileError("엑셀 파일(.xlsx, .xls)은 받지 않습니다. 엑셀에서 CSV로 저장한 뒤 올려 주십시오.")
    if b"\x00" in data[:4096]:
        raise HoldingsFileError("글자로 읽을 수 없는 파일입니다. CSV 파일(UTF-8 또는 CP949)을 올려 주십시오.")
    for enc in ("utf-8-sig", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise HoldingsFileError("글자 인코딩을 읽을 수 없습니다. UTF-8 또는 CP949로 저장한 CSV 파일을 올려 주십시오.")


def _records(text: str) -> list[list[str]]:
    head = "\n".join(text.splitlines()[:HEADER_SEARCH_ROWS])
    delimiter = max((",", ";", "\t", "|"), key=head.count)
    try:
        return [[c.strip() for c in rec] for rec in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]
    except csv.Error as e:
        raise HoldingsFileError(f"CSV 형식으로 읽을 수 없습니다({e}). 따옴표가 닫히지 않은 칸이 있는지 확인해 주십시오.") from None


def _find_header(records: list[list[str]]) -> tuple[int, dict[str, int], list[str]]:
    """머리글 행 → (그 행의 순번, 항목 → 열 순번, 쓰지 않는 열 이름)."""
    for i, rec in enumerate(records[:HEADER_SEARCH_ROWS]):
        cols: dict[str, int] = {}
        twice: list[tuple[str, str, str]] = []
        ignored: list[str] = []
        for j, cell in enumerate(rec):
            key = _ALIASES.get(_norm(cell))
            if key is None:
                if cell:
                    ignored.append(_clean(cell, 40))
            elif key in cols:
                twice.append((key, rec[cols[key]], cell))
            else:
                cols[key] = j
        if "date" in cols and "value" in cols and (set(cols) & {"name", *ID_FIELDS}):
            if twice:
                key, a, b = twice[0]
                raise HoldingsFileError(f"‘{a}’ 열과 ‘{b}’ 열이 모두 {FIELDS[key][0]}(으)로 읽힙니다. 하나만 남겨 주십시오.")
            missing = [k for k in REQUIRED if k not in cols]
            if missing:
                names = ", ".join(f"{FIELDS[k][0]}(예: {FIELDS[k][1][0]})" for k in missing)
                raise HoldingsFileError(f"필요한 열이 없습니다: {names}.")
            if not set(cols) & set(ID_FIELDS):
                raise HoldingsFileError("종목코드 열이 없습니다. CUSIP, ISIN, 티커(Ticker) 가운데 하나 이상이 있어야 합니다.")
            return i, cols, ignored
    raise HoldingsFileError(f"머리글 행을 찾지 못했습니다. 첫 {HEADER_SEARCH_ROWS}행 안에 기준일(As Of Date), 종목명(Security Name), "
                            "수량(Quantity), 평가액(Market Value USD) 열과 종목코드(CUSIP, ISIN, Ticker 가운데 하나) 열의 이름이 "
                            "있어야 합니다.")


def too_big_message(size: int | None = None) -> str:
    """파일 크기 상한을 넘었을 때의 안내(서버는 본문을 끝까지 읽지 않으므로 크기를 모를 수 있다)."""
    head = f"파일이 {size / 1_000_000:.1f}MB로" if size else "파일이"
    return f"{head} {MAX_BYTES // 1_000_000}MB를 넘습니다. 기간을 줄이거나 계좌를 나눠 올려 주십시오."


def parse(data: bytes | str, file_name: str = "") -> AccountFile:
    """올린 파일 → AccountFile. 쓸 수 없으면 HoldingsFileError(고칠 곳을 행과 열로 적는다)."""
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    if len(raw) > MAX_BYTES:
        raise HoldingsFileError(too_big_message(len(raw)))
    if not raw.strip():
        raise HoldingsFileError("빈 파일입니다.")
    records = _records(_decode(raw))
    head_at, cols, ignored = _find_header(records)
    header = records[head_at]
    body = [(n, rec) for n, rec in enumerate(records[head_at + 1:], start=head_at + 2) if any(rec)]
    if not body:
        raise HoldingsFileError("머리글 아래에 자료 행이 없습니다.")
    if len(body) > MAX_ROWS:
        raise HoldingsFileError(f"자료 행이 {len(body):,}개로 {MAX_ROWS:,}행을 넘습니다. 기간을 줄이거나 계좌를 나눠 올려 주십시오.")

    errors: list[str] = []
    total_errors = 0

    def bad(n: int, key: str, why: str) -> None:
        nonlocal total_errors
        total_errors += 1
        if len(errors) < MAX_ERRORS:
            errors.append(f"{n}행 ‘{header[cols[key]]}’ 열: {why}")

    def cell(rec: list[str], key: str) -> str:
        j = cols.get(key)
        return rec[j] if j is not None and j < len(rec) else ""

    parsed: list[dict] = []
    for n, rec in body:
        before = total_errors
        row: dict = {"row": n}
        for key in ("date", "name", "value"):
            if not cell(rec, key):
                bad(n, key, "값이 비어 있습니다.")
        try:
            row["period"] = _read_date(cell(rec, "date")).isoformat() if cell(rec, "date") else None
        except ValueError as e:
            bad(n, "date", str(e))
        row["name"] = _clean(cell(rec, "name"), 80)
        try:
            row["kind"], row["type_label"], row["put_call"] = _read_type(cell(rec, "type"), cell(rec, "put_call"))
        except ValueError as e:
            bad(n, "type", str(e))
        except KeyError as e:
            bad(n, "put_call" if "put_call" in cols else "type", str(e.args[0]))
        kind = row.get("kind", "equity")
        for key in ("quantity", "value"):
            text = cell(rec, key)
            try:
                row[key] = _read_number(text) if text else None
            except ValueError as e:
                bad(n, key, str(e))
        q, v = row.get("quantity"), row.get("value")
        if kind == "equity":
            if not cell(rec, "quantity"):
                bad(n, "quantity", "값이 비어 있습니다.")
            elif q is not None and q <= 0:
                bad(n, "quantity", f"주식 수량은 0보다 커야 합니다(‘{cell(rec, 'quantity')}’). 공매도(음수 수량)는 받지 않습니다.")
            if v is not None and v <= 0:
                bad(n, "value", f"주식 평가액은 0보다 커야 합니다(‘{cell(rec, 'value')}’).")
        elif kind == "option":
            if not cell(rec, "quantity"):
                bad(n, "quantity", "값이 비어 있습니다.")
            elif q == 0:
                bad(n, "quantity", "옵션 수량이 0입니다.")
        currency = cell(rec, "currency").upper()
        if currency and currency not in ("USD", "US$", "$"):
            bad(n, "currency", f"달러(USD)만 받습니다(‘{cell(rec, 'currency')}’). 평가액을 달러로 환산해 적어 주십시오.")
        ids: dict[str, str] = {}
        for key, reader in (("cusip", _read_cusip), ("isin", _read_isin)):
            if cell(rec, key):
                try:
                    ids[key] = reader(cell(rec, key))
                except ValueError as e:
                    if kind == "equity":
                        bad(n, key, str(e))
        ticker = cell(rec, "ticker").upper()
        if ticker:
            if _TICKER.fullmatch(ticker) or kind != "equity":
                ids["ticker"] = _clean(ticker, 32)
            else:
                bad(n, "ticker", f"티커는 영문·숫자로 시작하는 12자 이내입니다(‘{cell(rec, 'ticker')}’).")
        if "cusip" not in ids and ids.get("isin", "")[:2] in ("US", "CA"):
            ids["cusip"] = ids["isin"][2:11]  # 미국·캐나다 ISIN 은 가운데 9자리가 CUSIP 이다
        row["ids"] = ids
        row["account"] = _clean(cell(rec, "account"), 80)
        if total_errors == before:
            parsed.append(row)
    if errors:
        raise HoldingsFileError(errors, total_errors)

    periods = sorted({r["period"] for r in parsed})
    equity = [r for r in parsed if r["kind"] == "equity"]
    if len(periods) < MIN_DATES:
        raise HoldingsFileError(
            f"기준일이 하나뿐입니다({periods[0]}). 회전율, 분기 비교, 신규 편입·전량 매도 같은 변화 지표는 기준일이 두 개 이상 있어야 잴 수 "
            "있습니다. 직전 분기말 보유내역을 같은 파일에 함께 넣어 올려 주십시오.")
    if len(periods) > MAX_DATES:
        raise HoldingsFileError(f"기준일이 {len(periods)}개로 {MAX_DATES}개를 넘습니다. 최근 {MAX_DATES}개 분기말만 남겨 올려 주십시오.")
    empty = [p for p in periods if not any(r["period"] == p for r in equity)]
    if empty:
        raise HoldingsFileError(f"{', '.join(empty)} 기준일에 주식 행이 없습니다. 기준일마다 주식 포지션이 한 줄 이상 있어야 합니다.")
    accounts = sorted({r["account"] for r in parsed if r["account"]})
    if len(accounts) > 1:
        shown = ", ".join(accounts[:3])
        raise HoldingsFileError(f"‘{header[cols['account']]}’ 열에 계좌가 {len(accounts)}개 있습니다({shown}). 한 파일에는 계좌 하나만 넣어 주십시오.")
    # 종목을 가리는 기준: 주식 행 모두에 CUSIP 이 있으면 CUSIP, 아니면 모두에 티커가 있을 때 티커
    if all("cusip" in r["ids"] for r in equity):
        id_kind = "cusip"
    elif all("ticker" in r["ids"] for r in equity):
        id_kind = "ticker"
    else:  # 티커가 한 줄이라도 있으면 티커가 빠진 첫 행을, 아니면 CUSIP 이 빠진 첫 행을 알려 준다
        lacking = "ticker" if any("ticker" in x["ids"] for x in equity) else "cusip"
        r = next(x for x in equity if lacking not in x["ids"])
        foreign = "isin" in r["ids"] and "cusip" not in r["ids"]
        raise HoldingsFileError(
            f"{r['row']}행: 종목을 가릴 종목코드가 없습니다. 주식 행 모두에 CUSIP(또는 미국·캐나다 ISIN)이 있거나, 모두에 티커가 있어야 "
            "합니다." + (" 미국·캐나다 밖의 ISIN은 종목코드로 쓰지 않으니 티커 열을 함께 넣어 주십시오." if foreign else ""))

    rows: list[FileRow] = []
    for r in parsed:
        ids = r["ids"]
        key = ids.get(id_kind) or ids.get("cusip") or ids.get("ticker") or ids.get("isin") or ""
        q, v = r["quantity"], r["value"]
        if r["kind"] == "option":
            q, v = abs(q), abs(v)
        rows.append(FileRow(row=r["row"], period=r["period"], name=r["name"], key=key,
                            ident=ids.get("ticker") or ids.get("cusip") or ids.get("isin") or "",
                            quantity=q, value_usd=float(v), kind=r["kind"], put_call=r["put_call"], type_label=r["type_label"]))

    notes: list[str] = []
    written = sum(1 for r in parsed if r["kind"] == "option" and (r["quantity"] < 0 or r["value"] < 0))
    if written:
        notes.append(f"수량이나 평가액이 음수인 옵션 {written}행은 매도 포지션으로 보고 절댓값으로 읽었습니다.")
    if id_kind == "ticker":
        notes.append("종목을 티커로 가렸습니다. 같은 회사의 다른 주식 종류(티커가 다른 종목)는 한 발행인으로 합치지 않습니다.")
        heads: dict[str, set[str]] = {}
        for r in rows:
            if r.kind == "equity":
                heads.setdefault(r.key[:6], set()).add(r.key)
        merged = sorted(k for ks in heads.values() if len(ks) > 1 for k in ks)
        if merged:
            notes.append(f"티커 앞 여섯 글자가 같은 종목({', '.join(merged[:6])})은 한 발행인으로 묶어 계산합니다.")
    gaps = [f"{a} → {b}" for a, b in zip(periods, periods[1:]) if _quarters_between(a, b) != 1]
    if gaps:
        notes.append(f"기준일 사이가 한 분기를 넘는 구간이 있습니다({', '.join(gaps)}). 그 구간의 회전율은 구간 전체의 값입니다.")
    if ignored:
        notes.append(f"쓰지 않은 열: {', '.join(ignored[:8])}{' 등' if len(ignored) > 8 else ''}.")
    name = _clean(Path(str(file_name or "").replace("\\", "/")).name, 120)
    return AccountFile(file_name=name or "계좌 보유내역.csv", sha256=hashlib.sha256(raw).hexdigest(), size=len(raw),
                       account=accounts[0] if accounts else "", id_kind=id_kind,
                       columns={k: _clean(header[j], 40) for k, j in cols.items()}, ignored_columns=ignored, rows=rows, notes=notes)


LOADED_EVENT = "holdings_file_loaded"  # 실행 기록 맨 앞에 남기는 이벤트(파일 지문, 읽은 행의 지문)


def verify_stored(result: dict, events: list[dict]) -> bool | None:
    """실행에 붙여 둔 계좌 보유내역 사본이 실행 기록과 맞는지. 계좌 파일 점검이 아니면 None.

    실행 기록은 해시 체인(run.verify_integrity)으로 묶여 있고 그 맨 앞에 파일 지문과 읽은 행의 지문이 적혀 있다. 사본의 행으로 다시
    계산한 지문이 그 기록과 같아야 한다(사본만 고치면 여기서 드러나고, 기록까지 고치면 해시 체인에서 드러난다)."""
    stored = ((result or {}).get("input") or {}).get("holdings_file")
    if not isinstance(stored, dict):
        return None
    loaded = next((e for e in events or [] if isinstance(e, dict) and e.get("kind") == LOADED_EVENT), None)
    if loaded is None:
        return False
    try:
        book = AccountFile.from_stored(stored)
    except (ValueError, TypeError):
        return False
    return (loaded.get("table_sha256") == stored.get("table_sha256") == table_hash([r.as_list() for r in book.rows])
            and loaded.get("file_sha256") == stored.get("sha256"))


def _quarters_between(a: str, b: str) -> int:
    da, db = date.fromisoformat(a), date.fromisoformat(b)
    return round(((db.year - da.year) * 12 + db.month - da.month) / 3)


# ---------------------------------------------------------------- 데이터 소스
class CustodySource(DataSource):
    """올린 계좌 보유내역 파일을 13F 자리에 끼우는 데이터 소스. 기준일 하나가 13F 한 분기 공시의 자리를 채운다.

    운용사 단위 자료(Form ADV·브로셔·IAPD·등록 펀드)는 firm 소스가 있을 때만 거기서 읽는다(담당자가 등록 운용사를 함께 골랐을 때).
    없으면 DataSource 의 기본값(자료 없음)을 돌려준다.
    """

    kind = SOURCE_KIND
    name = SOURCE_NAME
    synthetic = False

    def __init__(self, book: AccountFile, firm: DataSource | None = None):
        self.book = book
        self.firm = firm

    @property
    def scope_note(self) -> str:
        """이 자료의 범위(에이전트 요청의 [데이터 출처] 줄에 붙는다)."""
        return SCOPE_NOTE if self.firm is not None else f"{SCOPE_NOTE}. {SCOPE_NOTE_NO_FIRM}"

    # ---- 보유내역(올린 파일)
    def filing_for(self, period: str) -> Filing13F:
        return Filing13F(cik=self.book.key, form="13F-HR", accession=f"account-{self.book.sha256[:12]}-{period}",
                         filing_date=period, period=period, accepted=period)

    def search_entities(self, name):
        return []

    def list_13f_filings(self, cik):
        if int(cik) != self.book.key:
            return []
        return [self.filing_for(p) for p in reversed(self.book.periods)]

    def get_holdings(self, filing) -> Holdings:
        rows = self.book.rows_for(filing.period)
        if int(filing.cik) != self.book.key or not rows:
            raise ValueError("올린 파일에 그 기준일의 보유내역이 없습니다")
        positions = [Position(issuer=r.name, title_class="", cusip=r.key, value_usd=r.value_usd, shares=float(r.quantity),
                              share_type="SH", put_call=r.put_call, discretion="")
                     for r in rows if r.kind in ("equity", "option")]
        return Holdings(filing=filing, positions=positions, source_url="", fetched_at=self.book.loaded_at, as_of=filing.period)

    def get_quarter_holdings(self, quarter_info, as_of=None) -> Holdings:
        return self.get_holdings(quarter_info["original"])

    # ---- 운용사 단위 자료: 담당자가 고른 등록 운용사가 있을 때만
    def search_firms(self, name):
        return self.firm.search_firms(name) if self.firm else []

    def get_firm_profile(self, crd, has_disclosures=None):
        if self.firm is None:
            raise ValueError("이 점검에는 운용사 단위 자료가 없습니다(등록 운용사를 고르지 않았습니다)")
        return self.firm.get_firm_profile(crd, has_disclosures)

    def get_adv_part1(self, crd, as_of=None):
        return self.firm.get_adv_part1(crd, as_of) if self.firm else None

    def adv_history(self, crd, dates=None, as_of=None):
        return self.firm.adv_history(crd, dates, as_of=as_of) if self.firm else []

    def get_brochure(self, crd, as_of=None):
        return self.firm.get_brochure(crd, as_of) if self.firm else None

    def search_fund_series(self, query):
        return self.firm.search_fund_series(query) if self.firm else []

    def resolve_fund_series(self, key):
        return self.firm.resolve_fund_series(key) if self.firm else super().resolve_fund_series(key)

    def list_nport_filings(self, series_id, as_of=None):
        return self.firm.list_nport_filings(series_id, as_of) if self.firm else []

    def get_nport_report(self, filing):
        return self.firm.get_nport_report(filing) if self.firm else super().get_nport_report(filing)

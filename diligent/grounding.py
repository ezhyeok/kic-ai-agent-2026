"""Grounding Checker: 리포트 문장 속 숫자가 근거 데이터에서 나온 것인지 코드로 대조한다."""

from __future__ import annotations

import copy
import re

# 숫자 + (선택) 단위. E3, S2, A1, Q2 같은 ID 내부 숫자는 앞 글자 조건으로 제외한다.
_NUM = re.compile(
    r"(?<![A-Za-z0-9_.])(-?\d{1,3}(?:,\d{3})+|-?\d+(?:\.\d+)?)\s*"
    r"(%p|%|pp|bp|조|억|만|십억|백만|bn|B|M|K|배)?(?![A-Za-z0-9])"
)
# 이름 속에 숫자가 든 지수(S&P 500, 나스닥100, Russell 2000 …): 그 숫자는 수치가 아니라 이름이다(대조하지 않는다)
_INDEX_NAMES = (r"S&P\s*500|에스앤피\s*500|S&P\s*(?i:Mid\s*Cap|Small\s*Cap)\s*(?:400|600)|(?i:nasdaq)[\s-]*100|나스닥\s*100"
                r"|(?i:russell)\s*(?:1000|2000|3000)|러셀\s*(?:1000|2000|3000)|Dow\s+Jones\s+U\.?\s?S\.?\s+Dividend\s+100")
_DATE = re.compile(
    r"\d{4}[-./]\d{1,2}([-./]\d{1,2})?|\d{4}년|\d{1,2}월|\d{1,2}일|Q[1-4]|\d+\s*개?\s*분기"
    r"|상위\s*\d+|[Tt]op\s*\d+|×\s*\d+|최근\s*\d+"  # 구조적 표현(상위 10종목, ×4 등)
    r"|13\(?f\)?|13F(-HR)?(/A)?|Form\s*ADV|Part\s*\d"  # 공시 서식명
    r"|" + _INDEX_NAMES
)

_SCALE = {"조": 1e12, "억": 1e8, "만": 1e4, "십억": 1e9, "백만": 1e6, "bn": 1e9, "B": 1e9, "M": 1e6, "K": 1e3}
_KO_ORDER = {"조": 3, "억": 2, "만": 1}  # '3억 3,848만'처럼 이어 쓴 금액을 하나로 합칠 때의 단위 순서
# 문장 끝: 한글·닫는 괄호·따옴표·% 뒤의 마침표류. '16.5%'의 소수점, 'Inc.' 같은 영문 약어, '2026. 6.' 같은 날짜는 세지 않는다.
_SENT_END = re.compile(r"(?<=[가-힣)\]%'\"”’])[.!?]+(?=\s|$)")


def count_sentences(text: str) -> int:
    """문장 수(브리프 요약·한 줄 결론 길이 검증용). 애매하면 적게 세는 쪽으로 관대하게 센다."""
    text = (text or "").strip()
    if not text:
        return 0
    parts = _SENT_END.split(text)
    return len(_SENT_END.findall(text)) + (1 if parts[-1].strip() else 0)


def _candidates(value: float) -> set[float]:
    """근거 수치 하나가 문장에 나타날 수 있는 표현들 (비율→%, 금액→억·백만·십억 등)."""
    c = {value, abs(value)}
    if abs(value) <= 10:  # 비율(0.514 → 51.4%) 또는 연환산 배수
        c |= {value * 100, abs(value) * 100}
    return c


def _matches(x: float, pool: list[float]) -> bool:
    for c in pool:
        if abs(x - c) <= max(0.051, 0.015 * abs(c)):
            return True
    return False


def extract_numbers(text: str, quoted: list[str] | None = None) -> list[tuple[str, float, str]]:
    """문장에서 (원문 조각, 값, 단위) 추출. 날짜·연도·ID 숫자, 근거 속 문자열(종목명 등)을 그대로 인용한 부분은 제외."""
    masked = text
    for q in quoted or []:
        masked = re.sub(re.escape(q), lambda m: " " * len(m.group()), masked, flags=re.IGNORECASE)
    masked = _DATE.sub(lambda m: " " * len(m.group()), masked)
    out = []
    prev = None  # 직전 조각: (끝 위치, 단위)
    for m in _NUM.finditer(masked):
        raw, unit = m.group(1), (m.group(2) or "")
        value = float(raw.replace(",", ""))
        if not unit and 1900 <= value <= 2100 and raw.isdigit():
            prev = None
            continue  # 연도
        # '3억 3,848만', '1조 1,561억'처럼 큰 단위 뒤에 작은 단위가 이어지면 한 금액으로 합친다(단위 없는 원 단위 값).
        if (prev and out and unit in _KO_ORDER and _KO_ORDER[unit] < _KO_ORDER[prev[1]] and value >= 0
                and not masked[prev[0]:m.start()].strip()):
            head_raw, head_value, head_unit = out[-1]
            base = head_value * _SCALE[head_unit] if head_unit else head_value
            sign = -1.0 if base < 0 else 1.0
            out[-1] = (f"{head_raw} {m.group(0).strip()}", base + sign * value * _SCALE[unit], "")
        else:
            out.append((m.group(0).strip(), value, unit))
        prev = (m.end(), unit) if unit in _KO_ORDER else None
    return out


def _round_step(raw: str) -> float:
    """적힌 숫자의 마지막 자리 반 단위(예: '51.1' → 0.05, '94' → 0.5). 반올림 표기 허용 폭 계산용."""
    num = re.match(r"-?[\d,]+(?:\.(\d+))?", raw)
    decimals = len(num.group(1)) if num and num.group(1) else 0
    return 0.5 * 10 ** (-decimals)


def check_texts(fields: dict[str, str], evidence_numbers: list[float], quoted: list[str] | None = None) -> dict:
    pool: list[float] = []
    for v in evidence_numbers:
        pool.extend(_candidates(v))
    checked, unmatched = 0, []
    for field, text in fields.items():
        for raw, value, unit in extract_numbers(text or "", quoted):
            scaled = value * _SCALE.get(unit, 1.0)
            # 금액은 읽기 쉬운 단위로 반올림한 표현(예: 51.1억 달러, 1.5억 달러, $2.46B)을 허용한다.
            # 허용 폭: 근거 수치의 2%, 또는 적힌 자릿수의 반올림 폭(근거 수치의 5%를 넘지 않는 범위).
            step = _round_step(raw) * _SCALE.get(unit, 1.0)
            ok = _matches(value, pool) or _matches(scaled, pool) or (
                unit in _SCALE and any(abs(scaled - c) <= max(0.02 * abs(c), min(step, 0.05 * abs(c)))
                                       for c in pool if abs(c) > 1e3)
            )
            checked += 1
            if not ok:
                unmatched.append({"field": field, "text": raw, "value": value, "unit": unit})
    return {"numbers_checked": checked, "numbers_unmatched": len(unmatched), "unmatched": unmatched,
            "pass": not unmatched}


# ====================================================================== 인용 근거 범위 대조
# check_texts 는 "브리프의 숫자가 근거 저장소 어딘가에 있는가"만 본다. check_brief_scoped 는 브리프 항목마다
# "그 항목이 인용한 근거 안에, 문장이 말하는 지표·종목의 값으로 있는가"를 본다.
#
#   범위     항목의 evidence_ids + 그 문장에 (E7)처럼 적은 근거. 한 줄 결론·종합 요약은 요약에 적은 근거와 핵심 신호·
#            가정 상태가 인용한 근거 전체. 추가 질의는 질의·사유에 적은 근거와 같은 가정의 상태 설명이 인용한 근거.
#   종류     %는 비율, 달러는 금액, 주는 주식 수, 일은 일수, 개·건은 개수하고만 맞춘다.
#   지표     숫자 앞뒤·같은 문장의 '회전율', '최대 비중', '순매매', '매매 효과', '종목 수' 같은 말(없으면 그 항목이
#            가리키는 가정의 지표)에 맞는 값하고만 맞춘다.
#   종목     숫자 앞(같은 문장)에 종목명이 있으면 종목별 값은 그 종목의 값이어야 한다. 그 사이에 운용사·펀드 전체의
#            지표(운용자산·보유 종목 수…)나 다른 대상(업종·지수·벤치마크…)이 끼면 종목에 묶지 않는다.
#   허용폭   적힌 자릿수의 반올림 폭(20.0% ↔ 19.95~20.05%, 51.1억 ↔ 51.05억~51.15억). '+'·'-'를 적었으면 부호도 맞아야 한다.
#   기준값   '기준 20%', '20% 이하', '한도 10%를', '범위 40~60개'처럼 기준 자리에 놓인 숫자는 기준값(가정 기준값·
#            가이드라인 값·근거의 threshold·법정 기한 45일)하고만, 그 밖의 숫자는 측정값하고만 맞춘다.
#   근거 없이 허용  가정 기준값·가이드라인 값(기준 자리, 같은 지표), 가정 중요도, 법정 기한, 브리프 구조의 개수, 식별자, 날짜.
#   숫자가 아닌 것  서식 항목 번호(Item 5.K.(2), Part 2A), 이름 속 숫자(가정의 짧은 이름, 지표 이름 '2년 이상 보유 비중',
#            종목명·공시 번호), '연 1회 갱신' 같은 갱신 주기.
#   근거 값  data 의 숫자 전부(종류는 키 이름·지표 단위로 정하고 모르면 너그럽게 대조)와 문자열 속 단위가 붙은 수치
#            (예: 지분 구간 '50% 이상 75% 미만'). 근거 종류(type)와 무관하게 동작한다.
#   계산값   차이·변화율·비율·배수·합계·평균·조건을 만족하는 분기 수·연속 분기 수·분기 사이 개월 수는 문장이
#            그 계산을 말하고(예: 'N개 늘었다', 'N% 감소', '합은', 'N개 분기 중') 인용 근거로 다시 계산될 때만 받는다.

_EID = re.compile(r"(?<![A-Za-z0-9])E\d+(?![A-Za-z0-9])")
_AID = re.compile(r"(?<![A-Za-z0-9])A\d+(?![A-Za-z0-9])")
# 인용 근거 범위 대조의 숫자: _NUM 과 같되 쉼표로 묶은 수의 소수부('4,665.6억')도 읽는다(check_texts 는 그대로 _NUM)
_NUM_SCOPED = re.compile(
    r"(?<![A-Za-z0-9_.])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)\s*"
    r"(%p|%|pp|bp|조|억|만|십억|백만|bn|B|M|K|배)?(?![A-Za-z0-9])"
)
_GENERIC_KEYS = frozenset({"old", "new", "value", "threshold", "threshold_high", "limit", "actual", "before", "after"})
_BOUND_KEYS = frozenset({"threshold", "threshold_high", "limit"})

# 날짜·구조 표현(대조하지 않음). _DATE 와 같되 'N일'은 날짜(6월 4일)일 때만 가리고(제출 51일은 대조), 기간 표현을 더했다.
_SKIP = re.compile(
    r"\d{4}[-./]\d{1,2}(?:[-./]\d{1,2})?"
    r"|\d{4}\.\s*\d{1,2}\.(?:\s*\d{1,2}\.?)?"
    r"|\d{4}\s*년(?:\s*\d{1,2}\s*월)?(?:\s*\d{1,2}\s*일)?"
    r"|\d{1,2}\s*월(?:\s*\d{1,2}\s*일|\s*말)?"
    r"|Q[1-4]|(?<![\d.])\d\s*[~∼〜–-]\s*\d\s*분기"  # '2~4분기'
    r"|(?<![\d.])\d+\s*개?\s*분기|(?<![\d.])\d+\s*개\s*(?:공시|보고|회계|달력)\s*분기"
    r"|공정가치\s*\d\s*단계|(?<![\d.])\d\s*단계\s*(?:자산|평가|분류)|[Ll]evel\s*\d"  # 공정가치 3단계(Level 3)는 용어
    r"|상위\s*\d+|[Tt]op\s*\d+|×\s*\d+"
    r"|(?:최근|지난|향후|앞으로|과거)\s*\d+(?:\s*개)?(?:\s*(?:년간|년|연도|개월|분기|주간|일))?"
    r"|13\(?f\)?|13F(?:-HR)?(?:/A)?|Form\s*ADV"
    # 서식 항목 번호(식별자): Item 5.K.(2), Item 11, Part 2A, Section 7.B.(1), 5.F
    r"|(?:Items?|Part|Schedule|Section|Exhibit|Question)\s*\d+[A-Za-z]?(?:\s*\.\s*[A-Za-z0-9]{1,3})*"
    r"(?:\s*\.?\s*\(\s*[0-9A-Za-z]{1,3}\s*\))*"
    r"|(?<![\w.])\d+\.[A-Z](?:\s*\.\s*\(\s*\d+\s*\))?(?![\w])"
    # 지표 이름 속 숫자: '2년 이상 (빠짐없이 보유한 종목의) 비중', '1년 변화율'
    r"|\d+\s*년\s*이상(?:[^.,%\d]{0,20}?비중|\s*(?:빠짐없이\s*|연속\s*)?보유)|\d+\s*년\s*(?:변화율|증감률|변동률|수익률|성장률)"
    r"|연\s*\d+\s*회"  # '연 1회 갱신'(지표 설명의 갱신 주기)
    r"|10-[KQ]|8-K|N-PORT|N-CSR|" + _INDEX_NAMES +
    r"|\d+\s*회성"
    # 비교 시점 '1년 전 판'(브로셔는 1년 전 판과 견준다): 날짜처럼 대조하지 않는다. 'N개월 사이' 같은 기간 주장은 그대로 대조한다.
    r"|(?<![\d.])1\s*년\s*전(?![가-힣]*\s*(?:%|퍼센트))"
    r"|(?<![\d.])1\s*명도"  # '1명도 빠지지 않았다'(하나도 없다는 관용 표현)
)
# '11개 분기 중 10개': 앞 숫자는 인용한 목록의 분기 수, 뒤 숫자는 문장이 말한 조건을 만족하는 분기 수로 다시 센다.
_OF_ROWS = re.compile(r"(\d+)\s*개?\s*분기\s*(?:중|가운데)\s*(\d+)\s*(?:개\s*분기|개|분기|번|차례|회)?")
# '3개 분기 연속': 문장이 말한 조건을 연속으로 만족한 분기 수로 다시 센다.
_RUN = re.compile(r"(\d+)\s*개?\s*분기\s*(?:연속|내리|잇따라|잇달아)|연속\s*(\d+)\s*개?\s*분기")

_SUFFIX = (  # 숫자 뒤에 붙은 말 → 숫자의 종류
    ("usd", re.compile(r"\s?(?:달러|USD|usd)")),
    ("shares", re.compile(r"\s?주(?!식|가|요|주|체|문|간|로서|의\s?가격)")),
    ("months", re.compile(r"\s?개월")),
    ("quarters", re.compile(r"\s?(?:개\s?)?분기")),
    ("years", re.compile(r"\s?(?:년|개\s?연도|개년)")),
    ("days", re.compile(r"\s?일(?!부|반|회|시적|정|치|괄|관|차|자리|단|률|체|종|상)")),
    ("count", re.compile(r"\s?(?:개|건|종목|행(?!동|위|사|정)|곳|명(?!확|백|시|칭|의)|회(?!전|성|사|계|수|복)"
                         r"|번(?!호|역|복)|차례|문항|가지)")),
)
_RANGE_GAP = re.compile(r"\s?[~∼〜–-]\s?")

# 지표 낱말 → 근거 값의 지표군. 숫자 종류마다 따로 본다. 같은 위치에서 끝나면 앞에 놓인(더 구체적인) 것이 이긴다.
_GENERIC_WEIGHT = frozenset({"weight", "maxweight"})  # 수식어 없는 '비중'
_TURNOVER = frozenset({"turnover_q", "turnover_a", "turnover_y"})
_LABELS = {
    "pct": (
        (re.compile(r"회전율\s*\(\s*연환산\s*\)|연환산(?:한|된)?\s*(?:분기\s*)?회전율|연환산"), frozenset({"turnover_a"})),
        (re.compile(r"최근\s*4\s*개\s*분기[^.]{0,4}?회전율|연간\s*회전율|1년\s*회전율"), frozenset({"turnover_y"})),
        (re.compile(r"회전율"), _TURNOVER),
        (re.compile(r"순매매|순매도|순매수|순유출|순유입"), frozenset({"flow"})),
        (re.compile(r"운용자산[^.%]{0,16}?(?:변화율|증감률|변동률|감소율|증가율)"), frozenset({"raum_change"})),  # '운용자산 1년 변화율'
        (re.compile(r"변화율|증감률|변동률"), frozenset({"change", "raum_change"})),
        # 포착 비율·커버리지: 13F 보유액 ÷ 운용자산(coverage_13f), 성과 계산에 들어간 보유 비중(covered_weight)
        (re.compile(r"포착\s*(?:비율|비중)|커버리지|계산에\s*(?:들어간|포함된|넣은)[^.%\d]{0,12}?비중"), frozenset({"coverage"})),
        (re.compile(r"지분|소유\s*비율"), frozenset({"ownership"})),
        (re.compile(r"(?:1\s*년|4\s*개?\s*분기)\s*(?:이상|전부터)(?:[^.,%\d]{0,20}?비중|[^.,%\d]{0,12}?보유)"),
         frozenset({"held4"})),
        (re.compile(r"(?:2\s*년|8\s*개?\s*분기)\s*(?:이상|전부터)(?:[^.,%\d]{0,20}?비중|[^.,%\d]{0,12}?보유)"),
         frozenset({"held8"})),
        (re.compile(r"상위\s*(?:10|열|십)[^.]{0,12}?비중|집중도"), frozenset({"top10"})),
        (re.compile(r"신규\s*편입[^.]{0,10}?비중|편입\s*비중"), frozenset({"newweight", "weight"})),
        (re.compile(r"비중\s*(?:변화|증감|증가폭|감소폭)"), frozenset({"wchange"})),
        (re.compile(r"최대\s*(?:종목\s*)?비중|단일\s*종목[^.]{0,6}?비중|최대\s*종목"), frozenset({"maxweight"})),
        (re.compile(r"옵션[^.]{0,12}?비중|기초자산[^.]{0,8}?비중|기초자산"), frozenset({"optshare"})),
        (re.compile(r"비중"), _GENERIC_WEIGHT),
    ),
    "usd": (
        (re.compile(r"판매\s*[−\-–]\s*환매|판매|환매|재투자|분배금|순자산|자금\s*유출입|자금\s*흐름"), frozenset({"fund"})),  # N-PORT
        (re.compile(r"순유출|순유입"), frozenset({"trade", "fund"})),
        (re.compile(r"매매\s*효과|거래\s*효과|순매매|순매도|순매수"), frozenset({"trade"})),
        (re.compile(r"주가\s*효과|가격\s*효과"), frozenset({"price"})),
        (re.compile(r"기초자산|옵션|풋|콜|[Pp]ut|[Cc]all"), frozenset({"underlying"})),
        (re.compile(r"평가액|보유\s*금액"), frozenset({"holding", "posvalue"})),
        (re.compile(r"보유액|보유\s*규모|13F(?:는|가|은|이)(?![가-힣])"), frozenset({"holding"})),  # '13F는 46.2% 줄었고'
        (re.compile(r"운용자산|RAUM|AUM"), frozenset({"raum"})),
        (re.compile(r"신규\s*편입|편입"), frozenset({"posvalue"})),
    ),
    "shares": (
        (re.compile(r"기초자산|옵션|풋|콜|[Pp]ut|[Cc]all"), frozenset({"underlying"})),
        (re.compile(r"보유\s*주식|주식\s*수|주식을|주식이"), frozenset({"held"})),
    ),
    "count": (
        (re.compile(r"종목\s*수|보유\s*종목"), frozenset({"npos"})),
        (re.compile(r"신규(?:\s*(?:편입|종목|매수|포지션))?|새로\s*(?:편입|산|샀|사들|매수)|편입"), frozenset({"newpos"})),
        (re.compile(r"전량\s*매도|완전\s*매도|매도\s*완료|청산|편출"), frozenset({"exited"})),
        (re.compile(r"옵션|풋|콜|[Pp]ut|[Cc]all"), frozenset({"option"})),
        (re.compile(r"징계|분쟁|IAPD[^.]{0,6}공시"), frozenset({"adv"})),
        (re.compile(r"계좌"), frozenset({"accounts"})),
        (re.compile(r"직원|임직원|인력|운용역"), frozenset({"employees"})),
        (re.compile(r"고객\s*수|고객"), frozenset({"clients"})),
        (re.compile(r"다른\s*운용사|투자\s*재량을\s*공유"), frozenset({"othermgr"})),
    ),
}
_WEIGHT_TYPES = frozenset({"weight", "maxweight", "newweight", "optshare", "top10", "wchange"})
_SHARE_TYPES = _WEIGHT_TYPES | {"held4", "held8", "coverage", "ownership"}  # '비중'이라고 부르는 지표
# 근거 값의 종류별 지표군: (키·지표 이름에 들어 있는 조각, 지표군). 어느 것도 아니면 지표군 없음(지표 낱말로 걸러내지 않는다).
_FAMILIES = {
    "ratio": (("quarterly_turnover", "turnover_q"), ("turnover_ttm", "turnover_y"), ("turnover", "turnover_a"),
              ("net_flow", "flow"), ("raum_change", "raum_change"), ("change_pct", "change"), ("top10", "top10"),
              ("option_value_share", "optshare"), ("held_4q", "held4"), ("held_8q", "held8"), ("coverage", "coverage"),
              ("covered_weight", "coverage"),
              ("ownership", "ownership"), ("effect_share", "effshare"), ("whole_window", "heldall"),
              ("new_this_quarter", "newweight"),
              ("new_positions_total_weight", "newweight"), ("weight_change_pp", "wchange"), ("max_position", "maxweight"),
              ("weight", "weight")),
    "usd": (("trade_effect", "trade"), ("price_effect", "price"), ("underlying", "underlying"), ("change_usd", "changeusd"),
            ("sells", "flowusd"), ("buys", "flowusd"), ("matched", "flowusd"), ("residual", "residual"),
            ("table_", "parse"), ("parsed", "parse"),
            # N-PORT 펀드 자금 흐름·순자산(판매·환매·재투자·순유출입·순자산): 13F 매매 효과·운용자산과 다른 값
            ("sales_usd", "fund"), ("redemption", "fund"), ("reinvestment", "fund"), ("net_flow", "fund"),
            ("net_assets", "fund"), ("ratio_base", "fund"),
            ("equity_value", "holding"), ("reported_value", "holding"), ("raum", "raum"), ("value_old", "posvalue"),
            ("value_new", "posvalue"), ("value_usd", "posvalue")),
    "shares": (("underlying", "underlying"), ("shares", "held")),
    "count": (("n_equity_positions", "npos"), ("new_positions", "newpos"), ("exited", "exited"), ("option", "option"),
              ("accounts", "accounts"), ("employees", "employees"), ("clients", "clients"), ("positions", "npos"),
              ("other_managers", "othermgr"), ("rows", "rowcount")),
    "flag": (("adv_disclosures", "adv"), ("sec_registered", "registered")),
}
_TOKEN_LEAF_KIND = {"pct": "ratio", "usd": "usd", "amount": "usd", "count": "count", "days": "days", "shares": "shares",
                    "quarters": "quarters"}

# 기준 자리: 숫자 바로 앞의 '기준·한도·범위…'(뒤에 조사만 허용) 또는 숫자 바로 뒤의 '이하·기준·를 넘…'
_THRESHOLD_WORD = re.compile(r"(?:기준|한도|상한|하한|범위|임계|기한)(?:치|값|선|수치)?\s?(?:인|은|는|이|가|의|:)?\s*\(?\s*$")
_BASIS_WORD = re.compile(r"(?:13F|전체|자산|공시|계좌|IAPD|현재|조회일|분기말|금액|평가액|수량)\s*기준\S{0,3}\s*\(?\s*$")
_THRESHOLD_AFTER = re.compile(
    r"\s?(?:개|건|종목|일|곳|명)?\s?(?:(?:기준|한도|상한|하한|범위|기한|이하|이상|이내|미만|초과|↑|↓|\(A\d+\))"
    r"|(?:을|를|에|와|과|보다)\s?(?:크게\s?|소폭\s?|약간\s?|조금\s?|다시\s?)?(?:넘|밑돌|밑돈|웃돌|하회|상회|미달|못 미|근접|닿|도달|초과))")
# 계산값을 말하는 자리
_CHANGE_AFTER = re.compile(
    r"\s?(?:개|건|종목|주|달러|일|곳|억|만)?\s?(?:달러|주)?\s?(?:이|가|을|를|만큼|나|씩|이나|가량|정도|어치)?\s?"
    r"(?:늘|줄|증가|감소|하락|상승|축소|확대|빠|불어|낮아|높아|올랐|오른|올라|내려|내린|떨어|급감|급증|팔|샀|사들|"
    r"매도|매수|순매도|순매수|차이)")
_DIFF_BEFORE = re.compile(r"(?:차이|격차|증감|증가폭|감소폭|변화폭|하락폭|상승폭|폭)\s?(?:는|은|가|이|:)?\s*$")
_SHARE_BEFORE = re.compile(r"(?:중|가운데|의|에서)\s*$")
_MULT_AFTER = re.compile(r"\s?(?:를|을)\s?곱|\s?(?:으로|로)\s?나")
_IMPORTANCE_GAP = re.compile(r"중요도\D{0,4}$")
# 원인·배경을 말하는 지표 낱말('순매도로', '순매도(자금 유출 가능성) 속에'): 뒤 숫자의 지표가 아니다
_CAUSE = re.compile(r"\s*(?:\([^()]{0,24}\))?\s*(?:으로|로|속에서|속에|가운데|중에|와\s?함께|과\s?함께|에\s?따라|때문에|여파로|탓에"
                    r"|국면(?:에서|에)?|상황에서|흐름(?:에서|\s?속에))(?![가-힣])")
# 비교 대상이 기준값이 아니라 다른 측정값인 자리: '벤치마크 3.1%를 밑돌았다'
_COMPARATOR = re.compile(r"(?:벤치마크|지수|시장|평균|동종|업계|BM|S&P\s*500)\S{0,3}\s*(?:수익률\S{0,2}\s*)?$")
# 종목 이름과 숫자 사이에 끼면 그 숫자는 그 종목의 값이 아니다: 운용사·펀드 전체의 지표, 업종·지수 같은 다른 대상.
# '펀드 수익률을 1.8%p 끌어내렸다'·'펀드 성과에 기여'처럼 펀드가 기여의 대상이면 숫자는 그대로 그 종목의 기여도다.
_NOT_ISSUER = re.compile(
    r"운용자산|RAUM|AUM|순자산|종목\s*수|회전율|계좌|임?직원|인력|고객\s*수|다른\s*운용사|징계|분쟁|상위\s*(?:10|열|십)|집중도"
    r"|포착\s*(?:비율|비중)|커버리지|[12]\s*년\s*이상|[48]\s*개?\s*분기\s*이상"
    r"|업종|섹터|산업|벤치마크|지수|ETF|시장|(?:펀드|포트폴리오)(?!\s*(?:전체\s*)?(?:수익률|성과)\s*(?:을|를|에))"
    r"|운용사|현금|채권|주식\s*(?:투자\s*)?(?:비중|비율)|나머지|그\s*밖|기타\s*종목|합계|합산")
_SUM_WORD = re.compile(r"합계|합산|누적|총합|합은|합이|합으로|합\)|더하면|모두 합")
_MEAN_WORD = re.compile(r"평균")
# 조건을 만족하는 분기 수를 셀 때: 지표 낱말 → 목록 행의 키
_ROW_METRIC_WORDS = (
    ("net_flow_ratio", re.compile(r"순매매|순매도|순매수|순유출|순유입|유출|유입")),
    ("annualized_turnover", re.compile(r"회전율")),
    ("n_equity_positions", re.compile(r"종목\s*수|보유\s*종목")),
    ("top10_weight", re.compile(r"상위\s*(?:10|열|십)|집중도")),
    ("option_rows", re.compile(r"옵션|풋|콜")),
    ("filing_lag_days", re.compile(r"제출|지연|기한")),
)
_VIOLATE_WORD = re.compile(r"초과|넘|웃돌|상회|미달|밑돌|밑돈|하회|이탈|벗어|위반|못 미|어긋")
_SATISFY_WORD = re.compile(r"충족|이내|통과|지켰|지킨|준수|범위 안")
_STATUS_WORDS = (("HOLDS", re.compile(r"유지")), ("WEAKENED", re.compile(r"약화|약해")),
                 ("BROKEN", re.compile(r"훼손|깨")), ("UNVERIFIABLE", re.compile(r"확인 불가|확인할 수 없|미확인")))
FILING_DEADLINE_DAYS = 45  # 13F 법정 제출 기한(분기말 후 45일). 근거가 아니라 규정에서 오는 값이다.


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


_UNIT_KIND = {"%": "ratio", "개": "count", "건": "count", "일": "days", "분기": "quarters", "여부": "flag",
              "달러": "usd", "주": "shares", "년": "years", "개월": "months"}
_METRIC_CACHE: dict = {}


def _metric_specs() -> dict:
    """지표 목록(analytics.METRIC_SPECS)의 단위와 이름. 불러올 수 없으면 빈 목록(이 모듈은 단독으로도 동작한다)."""
    if "specs" not in _METRIC_CACHE:
        try:
            from .analytics import METRIC_SPECS
            _METRIC_CACHE["specs"] = {k: dict(v) for k, v in METRIC_SPECS.items()}
        except Exception:  # noqa: BLE001 — 지표 목록이 없어도 대조는 이름 규칙으로 계속한다
            _METRIC_CACHE["specs"] = {}
    return _METRIC_CACHE["specs"]


def _name_kind(name: str, unit: str | None = None) -> str:
    """키(또는 지표) 이름으로 본 값의 종류. 지표 단위(metric_unit, 지표 목록의 unit)가 있으면 그것을 따른다.
    모르는 이름은 'unknown'(개수·금액 자리의 숫자와는 그대로, % 자리와는 비율로 대조한다)."""
    n = (name or "").lower()
    k = _UNIT_KIND.get(unit or "") or _UNIT_KIND.get(str(_metric_specs().get(n, {}).get("unit") or ""))
    if k:
        return k
    if n in ("cik", "crd", "id", "sec_number") or n.endswith("_id"):
        return "ident"
    if n in ("importance", "magnitude", "confidence"):
        return "meta"  # 판단 점수: 근거 수치가 아니므로 직접 대조하지 않는다
    if "split" in n:
        return "multiple"
    if n.startswith("shares") or n.endswith("shares"):
        return "shares"
    if "usd" in n or n in ("aum", "raum", "nav", "net_assets", "total_assets") or "amount" in n:
        return "usd"
    if "days" in n:
        return "days"
    if n in ("adv_disclosures", "sec_registered") or n.startswith(("has_", "is_")):
        return "flag"
    if "holders" in n or "classes" in n or n.startswith("share_class"):
        return "count"
    if (any(w in n for w in ("weight", "ratio", "pct", "percent", "turnover", "share", "_pp", "return", "yield",
                             "volatility", "drawdown", "alpha", "excess", "tracking"))
            or n.endswith("_rate") or n == "rate"):
        return "ratio"  # 'new_this_quarter_share', 'quarterly_turnover' 처럼 기간 낱말이 섞여도 비율이다
    if "quarter" in n:
        return "quarters"
    if "months" in n:
        return "months"
    if "years" in n:
        return "years"
    if any(w in n for w in ("accounts", "clients", "employees", "persons", "funds", "offices")):
        return "count"
    if (n.startswith(("n_", "num_", "number_", "rows")) or n.endswith(("_count", "_rows", "positions", "suspects"))
            or n.startswith("filings") or "entry" in n or "entries" in n):
        return "count"
    return "unknown"


def _percent_named(tag: str) -> bool:
    """% 값 그대로(12.5 = 12.5%) 저장했을 수 있는 이름."""
    return any(w in tag for w in ("pct", "percent", "return", "yield", "volatility", "drawdown"))


def _family(kind: str, tag: str):
    return next((fam for part, fam in _FAMILIES.get(kind, ()) if part in tag), None)


def _widen(fams):
    """앞 숫자에서 물려받거나 가정에서 채운 지표군은 넓게: 회전율은 분기·연환산을 함께 본다."""
    return fams | _TURNOVER if fams and fams & _TURNOVER else fams


def _compatible(bound_family: str, label) -> bool:
    """기준값의 지표군이 숫자의 지표 낱말과 맞는가. 단일 종목 한도는 어느 종목의 비중에도, 회전율 기준은 분기·연환산 모두에 쓴다."""
    if bound_family == "maxweight":
        return bool(label & {"weight", "maxweight", "newweight"})
    if bound_family in _TURNOVER:
        return bool(label & _TURNOVER)
    return bound_family in label


def _side_ok(key: str, op, side) -> bool:
    """기준값의 어느 쪽인지: 범위의 아래·위 끝(lo/hi), '상한'(upper), '하한'(lower)."""
    if side is None:
        return True
    if side == "lo":
        return key == "threshold"
    if side == "hi":
        return key == "threshold_high" if op in (None, "between") else key == "threshold"
    if side == "upper":
        return (op == "between" and key == "threshold_high") or (op in ("<=", "<") and key == "threshold")
    return (op == "between" and key == "threshold") or (op in (">=", ">") and key == "threshold")


class _Leaf:
    """근거 data 안의 숫자 하나(또는 가정 기준값·가이드라인 값)."""
    __slots__ = ("eid", "path", "value", "kind", "family", "tag", "key", "group", "lst", "idx", "sub", "issuer",
                 "bound", "periodic", "period", "series")

    def __init__(self, eid, path, value, keys, metric=None, lst="", idx=-1, sub="", issuer=None, periodic=False,
                 unit=None):
        self.eid, self.path, self.value = eid, path, float(value)
        self.key = keys[-1] if keys else ""
        self.tag = ".".join(keys).lower() + (f"|{metric.lower()}" if metric and self.key in _GENERIC_KEYS else "")
        if any("split" in k.lower() for k in keys):
            self.kind = "multiple"
        elif metric and self.key in _GENERIC_KEYS:  # 가정 점검 행: 값의 종류는 지표(와 그 단위)가 정한다
            self.kind = _name_kind(metric, unit)
        else:
            self.kind = _name_kind(next((k for k in reversed(keys) if k not in _GENERIC_KEYS), ""))
            if self.kind == "unknown":  # 이름으로 모르면 바로 위 키의 종류를 따른다
                self.kind = next((x for x in (_name_kind(k) for k in reversed(keys[:-1])) if x not in ("unknown", "ident")),
                                 "unknown")
        self.family = _family(self.kind, self.tag)
        self.group = path.rsplit(".", 1)[0] if "." in path else ""
        self.lst, self.idx, self.sub, self.issuer = lst, idx, sub, issuer
        self.bound = self.key in _BOUND_KEYS  # 기준값(측정값이 아님)
        self.periodic = periodic  # 분기별 행(period 가 있는 행)의 값
        self.period = None    # 이 값이 속한 분기말('YYYY-MM-DD'). 모르면 None(분기 대조를 하지 않는다)
        self.series = None    # 분기만 다른 같은 항목을 묶는 열쇠(근거 종류, 경로 모양, 종목)


_PERIOD_KEY = re.compile(r"period|^date$|^as_of$|^(?:from|to|start|end)_date$")
# 숫자를 읽지 않는 문자열(이름·번호·설명). 그 밖의 문자열 속 '50% 이상 75% 미만', '19개' 같은 수치는 근거 값으로 읽는다.
_NO_PARSE = ("issuer", "name", "cusip", "accession", "title", "definition", "description", "source", "url", "form",
             "filing_type", "label", "composition", "amendments")
_STRING_KIND = {"pct": "ratio", "usd": "usd", "amount": "usd", "count": "count", "days": "days", "shares": "shares",
                "quarters": "quarters", "months": "months"}  # months: N-PORT 메모 '분기 시작보다 2개월 앞섬'


def _string_leaves(eid, path, text, keys, metric, lst, idx, sub, issuer, periodic) -> list[_Leaf]:
    """문자열 속 단위가 붙은 수치 → 근거 값. '이상·미만·↑' 같은 말이 붙었거나 기준·구간을 담는 키면 기준값으로 둔다.
    가정 점검 행의 읽기용 문자열(value_text 등)은 그 행의 지표를 따른다."""
    out = []
    key = (keys[-1] if keys else "").lower()
    for tok in scan_numbers(text):
        kind = _STRING_KIND.get(tok.kind)
        if kind is None:
            continue
        lf = _Leaf(eid, f"{path}«{tok.raw}»", tok.scaled / 100.0 if tok.kind == "pct" else tok.scaled, keys,
                   None, lst, idx, sub, issuer, periodic)
        if metric:
            lf.tag += f"|{metric.lower()}"
        lf.kind, lf.family = kind, _family(kind, lf.tag)
        lf.bound = (any(w in key for w in ("criterion", "threshold", "band", "limit", "range"))
                    or bool(re.match(r"\s?(?:이상|이하|미만|초과|이내|↑|↓)", text[tok.end:tok.end + 6])))
        out.append(lf)
    return out


_FULL_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _period_of_dict(v: dict, per):
    """dict 가 정하는 분기: period_old·period_new 가 있으면 (이전, 최신), 한 분기 행(period·period_end·quarter_end)이면 그 날짜.
    여러 분기에 걸친 묶음(period_start 가 있는 구간 합계)은 분기를 정하지 않는다."""
    po, pn = v.get("period_old"), v.get("period_new")
    if isinstance(po, str) and isinstance(pn, str) and _FULL_DATE.fullmatch(po) and _FULL_DATE.fullmatch(pn):
        return (po, pn)
    if "period_start" in v or "start_month" in v:
        return None
    d = next((v[k] for k in ("period", "period_end", "quarter_end")
              if isinstance(v.get(k), str) and _FULL_DATE.fullmatch(v[k])), None)
    return d or per


def _period_key(k: str, per):
    """하위 키의 분기와 경로 모양: 'old'·'…_old'·'prior_…'·'from_…'은 이전 분기, 'new'·'…_new'·'to_…'은 최신 분기."""
    old = k == "old" or k.endswith("_old") or k.startswith(("prior_", "from_"))
    new = k == "new" or k.endswith("_new") or k.startswith("to_")
    if not (old or new):
        return per, k
    shape = "*" if k in ("old", "new") else re.sub(r"_(?:old|new)$|^(?:prior|from|to)_", "*", k)
    if isinstance(per, tuple):
        return per[0] if old else per[1], shape
    return None, shape  # 한 분기 행 안의 '이전' 값: 날짜를 모르므로 분기 대조를 하지 않는다


def _collect(eid: str, data, etype: str = ""):
    """근거 data → (숫자들, 분기 날짜 (경로, 'YYYY-MM-DD')들, 숫자가 든 문자열들, 종목명들, 이름표 문자열들).
    숫자마다 속한 분기(period)와 분기만 다른 같은 항목을 묶는 열쇠(series)를 붙인다(분기 대조용)."""
    leaves: list[_Leaf] = []
    periods: list[tuple[str, str]] = []
    strings: list[str] = []
    issuers: set[str] = set()
    labels: set[str] = set()

    def tag(made, per, shape, issuer, periodic, split):
        for lf in made:
            lf.period = per[1] if isinstance(per, tuple) else per
            # 분기별 행·old/new 로 나뉜 값(최대 비중 종목처럼 분기마다 종목이 바뀔 수 있다)은 종목으로 나누지 않는다
            lf.series = (etype or "", shape, None if (periodic or split) else issuer)
        leaves.extend(made)

    def walk(v, path, keys, metric, unit, lst, idx, sub, issuer, periodic, per, shape, split):
        if _num(v):
            tag([_Leaf(eid, path, v, keys, metric, lst, idx, sub, issuer, periodic, unit)], per, shape, issuer,
                periodic, split)
        elif isinstance(v, str):
            key = (keys[-1] if keys else "").lower()
            if len(v) >= 4 and any(ch.isdigit() for ch in v):
                strings.append(v)
            if key == "label" or key.endswith("_label"):
                labels.add(v)
            if re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?", v):
                if len(v) == 10 and _PERIOD_KEY.search(key):
                    periods.append((path, v))
            elif any(ch.isdigit() for ch in v) and not any(w in key for w in _NO_PARSE):
                tag(_string_leaves(eid, path, v, keys, metric, lst, idx, sub, issuer, periodic), per, shape, issuer,
                    periodic, split)
        elif isinstance(v, dict):
            m = v["metric"] if isinstance(v.get("metric"), str) else metric
            u = v["metric_unit"] if isinstance(v.get("metric_unit"), str) else unit
            if isinstance(v.get("issuer"), str):
                issuer = v["issuer"]
                issuers.add(issuer)
            # 'max_position_issuer' 는 같은 앞부분의 값('max_position_weight')의 종목이다
            prefixed = {str(k)[:-6]: x for k, x in v.items() if str(k).endswith("_issuer") and isinstance(x, str)}
            issuers.update(prefixed.values())
            if idx >= 0 and not sub and any(isinstance(v.get(k), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v[k])
                                            for k in ("period", "date", "period_end", "quarter_end")):
                periodic = True
            per = _period_of_dict(v, per)
            for k, x in v.items():
                k = str(k)
                iss = next((val for pre, val in prefixed.items() if k.startswith(pre) and k != pre + "issuer"), issuer)
                kper, kshape = _period_key(k, per)
                walk(x, f"{path}.{k}" if path else k, keys + (k,), m, u, lst, idx, f"{sub}.{k}" if sub else k, iss,
                     periodic, kper, f"{shape}.{kshape}" if shape else kshape, split or k in ("old", "new"))
        elif isinstance(v, (list, tuple)):
            for i, x in enumerate(v):
                walk(x, f"{path}[{i}]", keys, metric, unit, path, i, "", issuer, False, per, f"{shape}[]", split)

    walk(data, "", (), None, None, "", -1, "", None, False, None, "", False)
    return leaves, periods, strings, issuers, labels


def _quotable(s: str) -> bool:
    """문장에 그대로 옮겨 적으면 숫자로 세지 않는 근거 문자열: 종목명·공시 번호 같은 이름·코드.

    '3.8%', '19개', '20.0% 이하' 같은 읽기용 수치 문자열은 가리지 않는다(가리면 그 숫자를 대조하지 않게 된다)."""
    return bool(re.search(r"[A-Za-z]", s)) or bool(re.fullmatch(r"[\d\s\-/.]{8,}", s.strip()))


def _name_strings(strings, labels, assumptions) -> list[str]:
    """문장에서 가리는 문자열(긴 것부터): 종목명·공시 번호 같은 이름·코드, 그리고 숫자가 이름의 일부인 이름표
    (가정의 짧은 이름, 근거의 지표 이름, 지표 목록의 이름. 예: '2년 이상 보유 비중', '회전율 20% 이하')."""
    names = {s for s in strings if _quotable(s)}
    tags = set(labels) | {str(a.get("label") or "") for a in assumptions or []}
    tags |= {str(spec.get("label") or "") for spec in _metric_specs().values()}
    names |= {x for x in tags if len(x) >= 3 and any(ch.isdigit() for ch in x)}
    return sorted(names, key=len, reverse=True)


def quoted_strings(evidence_items: list[dict], assumptions: list[dict] | None = None) -> list[str]:
    """check_brief_scoped 가 문장에서 가리는 문자열(긴 것부터)."""
    strings, labels = [], set()
    for e in evidence_items or []:
        _, _, strs, _, labs = _collect(e.get("id") or "", e.get("data"))
        strings += strs
        labels |= labs
    return _name_strings(strings, labels, assumptions)


def _issuer_patterns(issuers) -> dict[str, re.Pattern]:
    """종목명 → 문장 속 언급을 찾는 패턴. 다른 종목과 구별되는 가장 짧은 앞부분(단어 단위)으로 찾는다.

    'MASTERCARD INCORPORATED' → 'Mastercard', 'FICTIONAL HOLDINGS 01 INC' → 'FICTIONAL HOLDINGS 01', "MOODYS" ↔ "Moody's".
    대소문자·문장부호만 다른 이름('TESLA INC'·'Tesla Inc')은 한 종목으로 보고 같은 패턴을 쓴다. 다른 종목 이름의 앞부분과
    같은 이름('BRERA HOLDINGS PLC' ↔ '…PLC CL B')은 이름 전체로 찾는다. 짧거나 '&'가 든 한 단어('S&P' ← 'S&P GLOBAL INC')
    뒤에 숫자가 이어지면 지수 이름('S&P 500')이므로 종목 언급으로 보지 않는다."""
    groups: dict[tuple, list[str]] = {}
    for i in issuers:
        groups.setdefault(tuple(re.sub(r"[^A-Z0-9& ]", "", i.upper()).split()), []).append(i)
    out = {}
    for w, names in groups.items():
        if not w:
            continue
        head = w
        for n in range(1, len(w) + 1):
            if len("".join(w[:n])) >= 3 and not any(o != w and o[:n] == w[:n] for o in groups):
                head = w[:n]
                break
        body = r"\s*".join("".join(re.escape(ch) + "['’.]?" for ch in word) for word in head)
        short = len(head) == 1 and ("&" in head[0] or len(head[0]) < 4)
        index = r"(?!\s*\d+(?![\d.,]*\s*(?:%|억|만|조|달러|주|개|건|배|bp|pp|년|분기|월|일)))"  # 'S&P 500', 'KLA 3.1%'는 언급
        pat = re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])" + (index if short else ""), re.IGNORECASE)
        for i in names:
            out[i] = pat
    return out


class _Tok:
    """문장 속 숫자 하나."""
    __slots__ = ("raw", "value", "unit", "start", "end", "nstart", "nend", "scaled", "step", "kind", "neg", "pos",
                 "of", "partner", "label", "explicit", "subject", "issuer", "hit", "thr")

    def __init__(self, raw, value, unit, start, end, scaled, step, kind="plain"):
        self.raw, self.value, self.unit, self.start, self.end = raw, value, unit, start, end
        self.nstart, self.nend = start, end  # 숫자 부분의 위치(단위 제외)
        self.scaled, self.step, self.kind = scaled, step, kind
        self.neg, self.pos = scaled < 0, False
        self.of = None        # '11개 분기 중 10개'의 뒤 숫자일 때: 앞 숫자 토큰
        self.partner = None   # '40~60개'처럼 범위로 이어 쓴 다른 쪽 숫자
        self.label = None     # 이 숫자가 가리키는 지표군
        self.explicit = False  # 지표군을 문장의 낱말에서 찾았는가(가정 지표로 채운 것이 아닌가)
        self.subject = None   # 비율(%) 숫자 앞의 금액·개수 지표 낱말(변화율 계산 대상)
        self.issuer = None    # 숫자 앞(같은 문장)에서 가장 가까운 종목 언급: 그 이름 표기들의 frozenset
        self.hit = None       # 직접 대조로 찾은 근거 값(같은 문장의 계산값 확인에 쓴다)
        self.thr = False      # 기준 자리에 놓인 숫자인가


def _blank(m) -> str:
    return " " * len(m.group())


def scan_numbers(text: str, quoted: list[str] | None = None) -> list[_Tok]:
    """문장에서 대조할 숫자를 뽑는다(위치·단위·반올림 폭·종류). 날짜·구조 표현·근거 문자열(이름·코드) 인용은 뺀다."""
    norm = (text or "").replace("−", "-")
    masked = norm
    for q in quoted or []:
        masked = re.sub(r"(?<![A-Za-z0-9.,])" + re.escape(q) + r"(?![A-Za-z0-9])", _blank, masked, flags=re.IGNORECASE)
    toks: list[_Tok] = []

    def special(kinds):
        def sub(m):
            made = [_Tok(m.group(g), float(m.group(g)), "", m.start(g), m.end(g), float(m.group(g)), 0.5, kind)
                    for g, kind in zip([g for g in range(1, (m.re.groups or 0) + 1) if m.group(g)], kinds)]
            if len(made) == 2:
                made[1].of = made[0]
            toks.extend(made)
            return _blank(m)
        return sub

    masked = _OF_ROWS.sub(special(("rows_total", "rows_part")), masked)
    masked = _RUN.sub(special(("rows_run",)), masked)
    masked = _SKIP.sub(_blank, masked)
    prev = None  # 직전 조각이 조·억·만이면 (끝 위치, 단위)
    plain: list[_Tok] = []
    for m in _NUM_SCOPED.finditer(masked):
        raw, unit = m.group(1), (m.group(2) or "")
        value = float(raw.replace(",", ""))
        if not unit and 1900 <= value <= 2100 and raw.isdigit():
            prev = None
            continue  # 연도
        step = _round_step(raw)
        if (prev and plain and unit in _KO_ORDER and _KO_ORDER[unit] < _KO_ORDER[prev[1]] and value >= 0
                and not masked[prev[0]:m.start()].strip()):
            head = plain[-1]  # '3억 3,848만' → 한 금액(단위 없는 값)
            sign = -1.0 if head.scaled < 0 else 1.0
            head.scaled += sign * value * _SCALE[unit]
            head.raw, head.value, head.unit = f"{head.raw} {m.group(0).strip()}", head.scaled, ""
            head.end, head.nend, head.step = m.end(), m.end(1), step * _SCALE[unit]
        else:
            scale = 0.01 if unit == "bp" else _SCALE.get(unit, 1.0)
            t = _Tok(norm[m.start():m.end()].strip(), value, unit, m.start(), m.end(), value * scale, step * scale)
            t.nstart, t.nend = m.start(1), m.end(1)
            t.end = m.start() + len(norm[m.start():m.end()].rstrip())
            t.pos = norm[max(0, m.start() - 1):m.start()] == "+"
            plain.append(t)
        prev = (m.end(), unit) if unit in _KO_ORDER else None
    for t in plain:
        t.kind = _tok_kind(t, norm)
    for a, b in zip(plain, plain[1:]):  # '40~60개', '5~10%': 앞 숫자는 뒤 숫자의 단위·종류를 따른다
        if _RANGE_GAP.fullmatch(norm[a.end:b.start]) and not a.unit and a.kind in ("plain", b.kind):
            a.kind, a.partner, b.partner = b.kind, b, a
            if b.unit in ("%", "%p", "pp", "bp") or b.unit in _SCALE:
                scale = 0.01 if b.unit == "bp" else _SCALE.get(b.unit, 1.0)
                a.scaled, a.step = a.scaled * scale, a.step * scale
                a.neg = a.scaled < 0
    toks.extend(plain)
    toks.sort(key=lambda t: t.start)
    return toks


def _tok_kind(t: _Tok, text: str) -> str:
    if t.unit in ("%", "%p", "pp", "bp"):
        return "pct"
    if t.unit == "배":
        return "multiple"
    if text[max(0, t.start - 1):t.start] == "$" or t.unit in ("bn", "B", "M", "K"):
        return "usd"
    after = text[t.end:t.end + 8]
    for kind, pat in _SUFFIX:
        if pat.match(after):
            if kind in ("months", "years", "days") and (t.unit or "." in t.raw):
                continue
            return kind
    return "amount" if t.unit in _SCALE or " " in t.raw else "plain"


_LEAF_KINDS = {"usd": ("usd",), "amount": ("usd", "shares", "count"), "shares": ("shares",), "days": ("days",),
               "count": ("count", "flag"), "multiple": ("multiple",), "quarters": ("quarters",), "years": ("years",),
               "months": ("months",)}


def _views(t: _Tok, leaf: _Leaf) -> tuple:
    """근거 값이 이 숫자의 종류로 적힐 때의 값들(% 는 ×100). 종류가 맞지 않으면 빈 튜플."""
    lk, v = leaf.kind, leaf.value
    if lk == "unknown":  # 이름으로 종류를 알 수 없는 값(새 근거 종류): % 자리에는 비율로, 그 밖에는 그대로 대조한다
        if t.kind == "pct":
            return (v * 100.0,) if abs(v) <= 1.5 else (v,)
        return (v,) if t.kind in ("count", "plain", "amount", "usd", "shares", "days", "quarters", "years", "months") else ()
    if t.kind == "pct":
        if lk != "ratio" or (leaf.family == "wchange" and t.unit not in ("%p", "pp", "bp")):
            return ()
        # 비율은 0~1 로 저장한다. % 값 그대로 저장했을 수 있는 이름(pct_of_net_assets, derivatives_pct 등)은 그대로도 본다.
        # 이 저장소가 계산한 변화율(…change_pct)은 비율이다.
        raw = _percent_named(leaf.tag) and ("change" not in leaf.tag or abs(v) >= 1.0)
        return (v * 100.0, v) if raw else (v * 100.0,)
    if t.kind == "plain":  # 단위 없는 숫자: 큰 수는 금액·주식 수, 작은 정수는 개수·일수, 소수는 배수로만 본다
        if not float(t.scaled).is_integer():
            allowed = ("multiple",)
        elif abs(t.scaled) >= 1000:
            allowed = ("usd", "shares", "count", "days")
        else:
            allowed = ("count", "flag", "days", "multiple")
    else:
        allowed = _LEAF_KINDS.get(t.kind, ())
    return (v,) if lk in allowed else ()


def _fit(t: _Tok, c: float) -> float | None:
    """적힌 숫자가 값 c 를 그 자릿수로 반올림한 것이면 오차를, 아니면 None. 부호를 적었으면 부호도 맞아야 한다."""
    if t.neg:
        if c > 0:
            return None
        d = abs(t.scaled - c)
    elif t.pos:
        if c < 0:
            return None
        d = abs(t.scaled - c)
    else:
        d = abs(t.scaled - abs(c))
    return d if d <= t.step * (1 + 1e-6) + 1e-12 * max(1.0, abs(c)) else None


def _fit_abs(t: _Tok, c: float) -> bool:
    return abs(abs(t.scaled) - abs(c)) <= t.step * (1 + 1e-6) + 1e-12 * max(1.0, abs(c))


def _allowed(lf: _Leaf, t: _Tok, fams="label") -> bool:
    """이 숫자가 말하는 지표(fams, 기본은 t.label; None 이면 지표로 거르지 않음)·종목(t.issuer)에 맞는 근거 값인지.

    지표군이 없는 값은 지표로 막지 않는다. 종목명 뒤의 숫자가 지표 낱말 없이 적혔으면 그 종목의 값이어야 한다."""
    fams = t.label if fams == "label" else fams
    if fams is not None and lf.family is not None and lf.family not in fams:
        return False
    if lf.family in ("underlying",) or lf.kind == "flag":
        if fams is None or lf.family not in fams:
            return False  # 옵션 기초자산 값·0/1 여부 값은 문장이 그것을 말할 때만(예: '기초자산 10만 주', '징계·분쟁 공시 0건')
    if lf.kind == "unknown" and t.explicit:
        return False  # 지표 이름을 적은 숫자는 이름으로 종류를 알 수 없는 값으로 확인하지 않는다
    if t.issuer is not None:
        if lf.issuer is None and (lf.family is None or lf.family in ("weight", "newweight", "heldall")):
            return False  # 종목 이름 뒤의 숫자에 운용사 전체·여러 종목 합계 값을 쓰지 않는다
        return lf.issuer in t.issuer or (lf.issuer is None and t.explicit)
    return True


def _direct(t: _Tok, leaves: list[_Leaf], rank: dict, bound: bool, check=True) -> _Leaf | None:
    """bound=True 면 근거 속 기준값(threshold 등)만, False 면 측정값만 본다."""
    best = None
    for lf in leaves:
        if lf.bound != bound or (check and not _allowed(lf, t)):
            continue
        for c in _views(t, lf):
            d = _fit(t, c)
            if d is not None:
                k = (rank.get(lf.eid, 10_000), d, "«" in lf.path)  # 같은 값이면 숫자 필드를 문자열 속 수치보다 먼저
                if best is None or k < best[0]:
                    best = (k, lf)
    return best[1] if best else None


# 숫자 뒤 지표 낱말과 숫자 사이에 올 수 있는 말: 단위·명사·조사만('26개 종목을 새로 편입', '4.9%는 기초자산', '95.2%가 1년 이상')
_POST_LEAD = re.compile(r"\s?(?:개|건|종목|주|명|곳|%p|%|달러|억|만)?\s?(?:종목|주식|자산|펀드)?\s?(?:가|이|는|은|를|을|의|도)?\s*")


def _labels_in(kind: str, seg: str, start_within: int | None = None, lead: re.Pattern | None = None
               ) -> list[tuple[int, frozenset]]:
    """seg 안의 지표 낱말 (끝 위치, 지표군). 같은 위치에서 끝나는 것은 먼저 놓인 패턴만.
    start_within: 숫자 바로 뒤의 낱말만 볼 때, 낱말이 seg 의 이 위치 안에서 시작해야 한다('26개가 새로 편입').
    lead: 낱말 앞의 말(seg 처음부터 낱말까지)이 이 패턴과 통째로 맞아야 한다."""
    found: dict[int, frozenset] = {}
    for pat, fams in _LABELS.get("usd" if kind == "amount" else kind, ()):
        for m in pat.finditer(seg):
            if ((start_within is None or m.start() <= start_within)
                    and (lead is None or lead.fullmatch(seg[:m.start()]))):
                found.setdefault(m.end(), fams)
    return sorted(found.items())


def _subject(head: str):
    """% 숫자 앞(같은 문장)의 금액·개수 지표 낱말: 변화율·비율 계산의 대상. 원인을 말하는 낱말('순매도로')은 뺀다."""
    def named(kind):
        return [(e, f) for e, f in _labels_in(kind, head) if not _CAUSE.match(head[e:])][-1:]
    return (named("usd") or named("count") or [(0, None)])[0][1]


def _ref(a: _Leaf, home: str) -> str:
    return a.path if a.eid == home else f"{a.eid}:{a.path}"


def _pairs(leaves: list[_Leaf]) -> list[tuple[_Leaf, _Leaf, str]]:
    """차이·변화율·배수를 낼 수 있는 값의 짝 (나중 값, 이전 값, 짝의 종류).

    sibling  한 근거 안의 이전/최신 값(old·new, …_old·…_new), 연환산 회전율과 분기 회전율
    row      분기별 목록에서 같은 열의 이웃한 분기, 또는 각 분기와 마지막 분기
    """
    out = []
    groups: dict = {}
    series: dict = {}
    for lf in leaves:
        if lf.bound:
            continue
        groups.setdefault((lf.eid, lf.group), {})[lf.key] = lf
        if lf.periodic:
            series.setdefault((lf.eid, lf.lst, lf.sub), []).append(lf)
    for g in groups.values():
        if "old" in g and "new" in g:
            out.append((g["new"], g["old"], "sibling"))
        for k, lf in g.items():
            if k != "new" and "new" in k and k.replace("new", "old") in g:
                out.append((lf, g[k.replace("new", "old")], "sibling"))
            if k.startswith("to_") and "from_" + k[3:] in g:  # raum_change.from_usd → to_usd
                out.append((lf, g["from_" + k[3:]], "sibling"))
            if "prior_" + k in g:  # N-PORT prior_net_assets_usd → net_assets_usd
                out.append((lf, g["prior_" + k], "sibling"))
        if "annualized_turnover" in g and "quarterly_turnover" in g:
            out.append((g["annualized_turnover"], g["quarterly_turnover"], "sibling"))
    for s in series.values():
        if 2 <= len(s) <= 60:
            s.sort(key=lambda lf: lf.idx)
            idx = {(i, i + 1) for i in range(len(s) - 1)} | {(i, len(s) - 1) for i in range(len(s) - 1)}
            out.extend((s[j], s[i], "row") for i, j in sorted(idx))
    return out


def _derive(t: _Tok, leaves: list[_Leaf], sent_hits: list[_Leaf], gap: str, after: str, sentence: str) -> tuple | None:
    """인용 근거의 두 값(또는 여러 분기)으로 다시 계산되는 숫자인지. 문장이 그 계산을 말할 때만 본다.
    맞으면 (근거 ID, 계산식, 규칙)."""
    change = bool(_CHANGE_AFTER.match(after)) or bool(_DIFF_BEFORE.search(gap))
    share = bool(_SHARE_BEFORE.search(gap)) or bool(re.match(r"\s?(?:를|을)?\s?차지", after))
    mult = t.kind == "multiple" or bool(_MULT_AFTER.match(after))

    def same_field(a, b):
        grp = {"turnover_q": "turnover", "turnover_a": "turnover"}
        return (a.kind == b.kind and grp.get(a.family, a.family) == grp.get(b.family, b.family)
                and a.kind not in ("ident", "flag", "meta", "unknown"))

    pairs = [(a, b, "sentence") for i, a in enumerate(sent_hits) for b in sent_hits[i + 1:] if same_field(a, b)]
    for a, b, how in _pairs(leaves):
        # 분기별 행끼리의 계산은 숫자에 지표 낱말이 붙어 있을 때만 본다(어느 열인지 문장이 말해야 한다)
        if same_field(a, b) and (how == "sibling" or t.explicit or t.subject is not None):
            pairs.append((a, b, how))
    amount_kinds = {"usd": ("usd",), "amount": ("usd", "shares", "count"), "shares": ("shares",),
                    "count": ("count",), "days": ("days",), "plain": ("usd", "shares", "count", "days")}
    if change or share or mult:
        for a, b, how in pairs:
            va, vb = a.value, b.value
            if va == vb:
                continue
            diff = f"{_ref(a, a.eid)} − {_ref(b, a.eid)}"
            if t.kind == "pct":
                if a.kind == "ratio":
                    if (change or t.unit in ("%p", "pp", "bp")) and _allowed(a, t) and _allowed(b, t) \
                            and _fit_abs(t, (va - vb) * 100.0):
                        return a.eid, diff, "difference"
                elif a.kind in ("usd", "shares", "count") and _allowed(a, t, t.subject) and _allowed(b, t, t.subject):
                    if change and vb and _fit_abs(t, (va / vb - 1.0) * 100.0):
                        return a.eid, f"{_ref(a, a.eid)} ÷ {_ref(b, a.eid)} − 1", "change_rate"
                    if share and how == "sentence":
                        for x, y in ((a, b), (b, a)):
                            if y.value and abs(x.value) < abs(y.value) and _fit_abs(t, x.value / y.value * 100.0):
                                return a.eid, f"{_ref(x, a.eid)} ÷ {_ref(y, a.eid)}", "share_of"
            elif t.kind in amount_kinds and change:
                # 주가·매매 효과처럼 그 자체가 변화량인 값끼리의 차이는 문장이 말하는 '증가·감소'가 아니다
                if (a.kind in amount_kinds[t.kind] and _allowed(a, t) and _allowed(b, t) and _fit_abs(t, va - vb)
                        and a.family not in ("price", "trade", "flowusd", "changeusd", "residual")):
                    return a.eid, diff, "difference"
            if mult and t.kind in ("multiple", "plain"):
                for x, y in ((a, b), (b, a)):
                    if y.value and abs(x.value) > abs(y.value) and _fit_abs(t, x.value / y.value):
                        return a.eid, f"{_ref(x, a.eid)} ÷ {_ref(y, a.eid)}", "multiple"
    # 합계·평균: 숫자 앞뒤에 '합·누적·평균'이 있을 때만. 같은 문장의 값들, 인용한 여러 근거의 같은 항목, 이어진 분기들.
    near = gap[-12:] + " " + after[:14]
    want_sum, want_mean = bool(_SUM_WORD.search(near)), bool(_MEAN_WORD.search(near))
    if not (want_sum or want_mean) or t.kind not in ("pct", "usd", "amount", "shares", "count"):
        return None
    mult100 = 100.0 if t.kind == "pct" else 1.0
    kinds = ("ratio",) if t.kind == "pct" else amount_kinds[t.kind]
    sets: list[tuple[list[_Leaf], str, float]] = []  # (값들, 경로, 나누는 수)
    same = [lf for lf in sent_hits if lf.kind in kinds]
    if len(same) >= 2:
        sets.append((same, " + ".join(_ref(lf, same[0].eid) for lf in same), 1.0))
    by_path: dict = {}
    series: dict = {}
    for lf in leaves:  # 합계는 회전율 안에서 분기·연환산·최근 4개 분기를 함께 본다(분기 회전율의 합 ≈ 최근 4개 분기 회전율)
        if lf.kind in kinds and not lf.bound and _allowed(lf, t, _widen(t.label)):
            if lf.periodic:
                series.setdefault((lf.eid, lf.lst, lf.sub), []).append(lf)
            elif lf.idx < 0:
                by_path.setdefault(lf.path, []).append(lf)
    for path, ls in by_path.items():
        if len(ls) >= 2:
            sets.append((ls, f"{'+'.join(lf.eid for lf in ls)}:{path}", 1.0))
    for (_eid, lst, sub), ls in series.items():
        if 2 <= len(ls) <= 60:
            ls.sort(key=lambda lf: lf.idx)
            for i in range(len(ls)):
                for j in range(i + 1, len(ls)):
                    sets.append((ls[i:j + 1], f"{lst}[{ls[i].idx}..{ls[j].idx}].{sub}", 1.0))
                    if sub == "annualized_turnover":  # 분기 회전율의 합 = 연환산 회전율(분기×4)의 합 ÷ 4
                        sets.append((ls[i:j + 1], f"{lst}[{ls[i].idx}..{ls[j].idx}].{sub} ÷ 4", 4.0))
    for ls, where, div in sets:
        total = sum(lf.value for lf in ls) * mult100 / div
        if want_sum and _fit_abs(t, total):
            return ls[0].eid, where, "sum"
        if want_mean and div == 1.0 and _fit_abs(t, total / len(ls)):
            return ls[0].eid, where, "mean"
    return None


def _row_lists(data, path=""):
    """근거 data 안의 '행 목록'(dict 들의 목록) → (경로, 행들)."""
    if isinstance(data, dict):
        for k, v in data.items():
            yield from _row_lists(v, f"{path}.{k}" if path else str(k))
    elif isinstance(data, list) and len(data) >= 2 and all(isinstance(x, dict) for x in data):
        yield path, data


def _violates(value, op, lo, hi) -> bool | None:
    if not _num(value) or not _num(lo):
        return None
    if op == "<=":
        return value > lo
    if op == "<":
        return value >= lo
    if op == ">=":
        return value < lo
    if op == ">":
        return value <= lo
    if op == "==":
        return abs(value - lo) > 1e-9
    if op == "between":
        return None if not _num(hi) else not (lo <= value <= hi)
    return None


def _conditions(sentence: str, asms: list[dict], fallback: bool = False) -> list[tuple]:
    """문장이 말하는 행 조건들: (행의 키, 설명, 판정 함수).

    fallback: 문장에 지표 낱말이 하나도 없으면 그 항목이 가리키는 가정의 지표로 본다(가정 상태·신호·질의 항목)."""
    named = any(pat.search(sentence) for _, pat in _ROW_METRIC_WORDS)
    use_item = fallback and not named
    conds = []
    if re.search(r"순매도|순유출|유출|매도 우위", sentence):
        conds.append(("net_flow_ratio", "net_flow_ratio<0", lambda v: v < 0))
    if re.search(r"순매수|순유입|유입|매수 우위", sentence):
        conds.append(("net_flow_ratio", "net_flow_ratio>0", lambda v: v > 0))
    if re.search(r"옵션|풋|콜", sentence):
        if re.search(r"없|미보유|미사용", sentence):
            conds.append(("option_rows", "option_rows==0", lambda v: v == 0))
        else:
            conds.append(("option_rows", "option_rows>0", lambda v: v > 0))
    if re.search(r"지연|기한|늦", sentence):
        if _SATISFY_WORD.search(sentence):
            conds.append(("filing_lag_days", f"filing_lag_days<={FILING_DEADLINE_DAYS}", lambda v: v <= FILING_DEADLINE_DAYS))
        else:
            conds.append(("filing_lag_days", f"filing_lag_days>{FILING_DEADLINE_DAYS}", lambda v: v > FILING_DEADLINE_DAYS))
    if re.search(r"벤치마크|지수|BM", sentence):  # 성과 추이: 벤치마크를 웃돈(밑돈) 분기
        if re.search(r"웃돌|상회|앞섰|앞선|넘", sentence):
            conds.append(("excess_return_pct", "excess_return_pct>0", lambda v: v > 0))
        if re.search(r"밑돌|밑돈|하회|뒤졌|뒤처|못 미", sentence):
            conds.append(("excess_return_pct", "excess_return_pct<0", lambda v: v < 0))
    want_v, want_s = bool(_VIOLATE_WORD.search(sentence)), bool(_SATISFY_WORD.search(sentence))
    for a in asms:  # 가정 기준을 벗어난(또는 지킨) 분기
        metric, op, lo, hi = a.get("metric"), a.get("operator"), a.get("threshold"), a.get("threshold_high")
        word = next((p for k, p in _ROW_METRIC_WORDS if k == metric), None)
        if not _num(lo) or word is None or not (use_item or word.search(sentence)):
            continue
        if want_v or not want_s:
            conds.append((metric, f"{metric} 기준({a.get('id')}) 이탈",
                          lambda v, op=op, lo=lo, hi=hi: _violates(v, op, lo, hi) is True))
        if want_s or not want_v:
            conds.append((metric, f"{metric} 기준({a.get('id')}) 충족",
                          lambda v, op=op, lo=lo, hi=hi: _violates(v, op, lo, hi) is False))
    # 문장에 직접 적은 비교: '회전율이 20%를 넘은 분기'
    for cm in re.finditer(r"(-?\d+(?:\.\d+)?)\s*%\s*(?:를|을|보다)?\s*(초과|넘|웃돌|상회|이상|미만|이하|밑돌|밑돈|하회|미달)",
                          sentence.replace("−", "-")):
        x, word = float(cm.group(1)) / 100.0, cm.group(2)
        item_keys = {a.get("metric") for a in asms} if use_item else set()
        for key, pat in _ROW_METRIC_WORDS:
            if (pat.search(sentence) or key in item_keys) and _name_kind(key) == "ratio":
                if word in ("초과", "넘", "웃돌", "상회"):
                    conds.append((key, f"{key}>{x:g}", lambda v, x=x: v > x))
                elif word == "이상":
                    conds.append((key, f"{key}>={x:g}", lambda v, x=x: v >= x))
                elif word == "이하":
                    conds.append((key, f"{key}<={x:g}", lambda v, x=x: v <= x))
                else:
                    conds.append((key, f"{key}<{x:g}", lambda v, x=x: v < x))
    return conds


def _column(rows: list, key: str) -> list[float] | None:
    """행 목록의 한 열. 값이 없는 행(예: 비율을 계산하지 않은 첫 분기)은 어떤 조건도 만족하지 않는 NaN 으로 둔다.
    숫자가 하나도 없으면 None."""
    vals = [r.get(key) for r in rows]
    if not any(_num(v) for v in vals):
        return None
    return [float(v) if _num(v) else float("nan") for v in vals]


def _count_rows(t: _Tok, total: _Tok, scope: list[str], data_of: dict, sentence: str, asms: list[dict],
                fallback: bool = False) -> tuple | None:
    """'N개 분기 중 M개': 인용한 행 목록(마지막 N행, 처음 N행, 또는 전체)에서 조건을 만족하는 행이 M개인지 다시 센다."""
    n, m = int(total.value), int(t.value)
    conds = _conditions(sentence, asms, fallback)
    for eid in scope:
        for path, rows in _row_lists(data_of.get(eid)):
            if not 2 <= n <= len(rows) + 1:
                continue
            windows = [("*", rows)] if n >= len(rows) else [(f"-{n}:", rows[-n:]), (f":{n}", rows[:n])]
            for key, desc, fn in conds:
                for w, part in windows:
                    vals = _column(part, key)
                    if vals is not None and sum(1 for v in vals if fn(v)) == m:
                        return eid, f"{path}[{w}].{key}", f"count_rows({desc})"
    return None


def _run_rows(t: _Tok, scope: list[str], data_of: dict, sentence: str, asms: list[dict],
              fallback: bool = False) -> tuple | None:
    """'N개 분기 연속': 인용한 행 목록에 조건을 연속으로 만족한 구간이 정확히 N행인 곳이 있는지 다시 센다."""
    n = int(t.value)
    conds = _conditions(sentence, asms, fallback)
    for eid in scope:
        for path, rows in _row_lists(data_of.get(eid)):
            for key, desc, fn in conds:
                vals = _column(rows, key)
                if vals is None:
                    continue
                run, runs = 0, []
                for v in vals + [None]:
                    if v is not None and fn(v):
                        run += 1
                    else:
                        if run:
                            runs.append(run)
                        run = 0
                if n in runs:
                    return eid, f"{path}[*].{key}", f"consecutive_rows({desc})"
    return None


# 목록의 원소 수로 세는 개수('펀드 후보 2개', '전환 전후 시리즈 2개'): 목록 키에 든 말 → 문장에서 그 목록을 가리키는 말
_LIST_NOUNS = (
    ("candidates", r"후보"), ("series", r"시리즈"), ("ticker", r"티커"), ("classes", r"클래스|종류"),
    ("personnel", r"인력|운용역|인물"), ("control_persons", r"지배|주주|소유자|인물"), ("documents", r"문서|브로셔"),
    ("funds", r"펀드"), ("managers", r"운용사|매니저"), ("entities", r"법인|후보"), ("firms", r"법인|후보"),
    ("item11_yes", r"항목"),
)


def _list_lengths(data) -> list[tuple[str, str, int]]:
    """근거 data 안의 목록 → (경로, 목록의 키, 원소 수)."""
    out: list[tuple[str, str, int]] = []

    def walk(v, path, key):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, f"{path}.{k}" if path else str(k), str(k))
        elif isinstance(v, list):
            out.append((path, key, len(v)))
            for i, x in enumerate(v):
                walk(x, f"{path}[{i}]", key)

    walk(data, "", "")
    return out


def _list_count(t: _Tok, scope: list[str], lists_of: dict, near: str) -> tuple | None:
    """개수가 인용 근거의 목록 원소 수와 같고, 숫자 곁에 그 목록을 가리키는 말이 있으면 받는다."""
    if t.neg or not float(t.scaled).is_integer():
        return None
    n = int(t.scaled)
    for eid in scope:
        for path, key, size in lists_of.get(eid, ()):
            if size == n and any(part in key.lower() and re.search(words, near) for part, words in _LIST_NOUNS):
                return eid, f"{path}[*]", "list_length"
    return None


def _months_between(a: str, b: str) -> int:
    return abs((int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7]))


def _uniq(ids) -> list[str]:
    return list(dict.fromkeys(ids))


def _brief_items(brief: dict, known: set, asm_ids: set) -> list[tuple[str, str, list[str], list[str]]]:
    """브리프 → [(필드 이름, 문장, 인용 근거 범위, 가리키는 가정)]. 필드 이름은 submit_brief 의 반려 사유와 같다."""
    overall = brief.get("overall") or {}

    def cites(*texts) -> list[str]:
        return [i for t in texts for i in _EID.findall(t or "") if i in known]

    def ids(xs) -> list[str]:
        return [i for i in xs or [] if i in known]

    def arefs(*texts) -> list[str]:
        return [i for t in texts for i in _AID.findall(t or "") if i in asm_ids]

    items, status_scope = [], {}
    union = cites(overall.get("summary"))
    for s in brief.get("assumption_status") or []:
        aid, text = s.get("assumption_id"), s.get("summary") or ""
        sc = _uniq(cites(text) + ids(s.get("evidence_ids")))
        status_scope[aid] = sc
        union += sc
        items.append((f"가정 {aid} 상태 설명", text, sc, _uniq([aid] + arefs(text))))
    for t in brief.get("top_signals") or []:
        sid, aids, base = t.get("signal_id"), list(t.get("assumption_ids") or []), ids(t.get("evidence_ids"))
        for name, key in (("제목", "headline"), ("중요한 이유", "why_it_matters"), ("반대 측 검증 메모", "redteam_note")):
            text = t.get(key) or ""
            sc = _uniq(cites(text) + base)
            union += sc
            items.append((f"신호 {sid} {name}", text, sc, _uniq(aids + arefs(text))))
    for d in brief.get("discarded") or []:
        text = d.get("reason") or ""
        items.append((f"버린 신호 {d.get('signal_id')} 사유", text, _uniq(cites(text) + ids(d.get("evidence_ids"))),
                      _uniq(arefs(text))))
    for i, q in enumerate(brief.get("ddq_questions") or [], 1):
        aid = q.get("assumption_id")
        sc = _uniq(cites(q.get("question"), q.get("reason")) + status_scope.get(aid, []))
        for name, key in (("질문", "question"), ("사유", "reason")):
            text = q.get(key) or ""
            items.append((f"추가 질의 {i} {name}", text, sc, _uniq([aid] + arefs(text))))
    union = _uniq(union)
    head = [("한 줄 결론", overall.get("headline") or "", union, sorted(asm_ids)),
            ("종합 요약", overall.get("summary") or "", union, sorted(asm_ids))]
    return head + items


def cited_scope(brief: dict, evidence_items: list[dict], assumptions: list[dict] | None = None) -> dict[str, list[str]]:
    """필드 이름 → 그 필드의 숫자를 대조할 근거 ID 목록(check_brief_scoped 와 같은 규칙)."""
    known = {e.get("id") for e in evidence_items or [] if e.get("id")}
    asm_ids = {a.get("id") for a in assumptions or [] if a.get("id")}
    return {field: scope for field, _, scope, _ in _brief_items(brief, known, asm_ids)}


def _field_slots(brief: dict) -> dict[str, tuple[dict, str]]:
    """필드 이름 → (그 문장이 든 dict, 키). 이름은 _brief_items 와 같다(같은지는 tests/test_grounding_try.py 가 지킨다)."""
    slots: dict[str, tuple[dict, str]] = {}
    overall = brief.get("overall")
    if isinstance(overall, dict):
        slots["한 줄 결론"], slots["종합 요약"] = (overall, "headline"), (overall, "summary")
    for s in brief.get("assumption_status") or []:
        slots.setdefault(f"가정 {s.get('assumption_id')} 상태 설명", (s, "summary"))
    for t in brief.get("top_signals") or []:
        for name, key in (("제목", "headline"), ("중요한 이유", "why_it_matters"), ("반대 측 검증 메모", "redteam_note")):
            slots.setdefault(f"신호 {t.get('signal_id')} {name}", (t, key))
    for d in brief.get("discarded") or []:
        slots.setdefault(f"버린 신호 {d.get('signal_id')} 사유", (d, "reason"))
    for i, q in enumerate(brief.get("ddq_questions") or [], 1):
        for name, key in (("질문", "question"), ("사유", "reason")):
            slots.setdefault(f"추가 질의 {i} {name}", (q, key))
    return slots


def field_text(brief: dict, field: str) -> str | None:
    """브리프의 한 필드에 적힌 문장. 그 이름의 필드가 브리프에 없으면 None."""
    slot = _field_slots(brief).get(field)
    return None if slot is None else str(slot[0].get(slot[1]) or "")


def with_field_text(brief: dict, field: str, text: str) -> dict | None:
    """브리프의 한 필드 문장만 text 로 바꾼 사본(원본은 그대로 둔다). 그 이름의 필드가 브리프에 없으면 None.
    저장된 브리프의 문장 하나를 고쳐 check_brief_scoped 로 다시 대조해 볼 때 쓴다(server.grounding_try)."""
    out = copy.deepcopy(brief)
    slot = _field_slots(out).get(field)
    if slot is None:
        return None
    slot[0][slot[1]] = text
    return out


# ====================================================================== 분기 대조
# 같은 항목의 값이 분기마다 근거에 따로 있을 때(old/new, 분기별 행), 숫자가 문장이 말하는 분기의 값인지 본다.
#   문장이 말하는 분기  숫자 바로 앞의 분기 표현('2026년 1분기 말', '2025년 3월 분기', '2026-06-30 분기', '2026Q1', 연도를
#                       앞에서 이은 '2분기 말') → 그 분기. '직전·이전·지난 분기' → 최신보다 앞 분기. '이번·최신 분기', '현재' → 최신.
#                       'X에서 Y로 늘었다' → X는 앞 분기, Y는 최신. 분기를 말하지 않으면 최신 분기로 본다. 다만 문장 앞부분이
#                       여러 분기를 말하거나('동안', '추이', '연속', '이후', '가장', '평균' …) 숫자를 나열했거나('5.0%, 7.3%, 19.5%')
#                       범위('18~19개')이면 분기를 정하지 않는다.
#   최신 분기           그 항목이 인용한 근거 안에서 같은 항목의 가장 늦은 분기(근거마다 기준 분기가 다를 수 있다).
#   반려                숫자가 문장이 말하는 분기가 아닌 다른 분기의 값과만 맞고, 문장이 말하는 분기의 값이 인용 근거에 따로
#                       있을 때만 반려한다(reason wrong_period). 분기를 모르는 값과 맞거나 그 분기 값이 근거에 없으면 받는다.
_QEND = ("03-31", "06-30", "09-30", "12-31")
_P_EXPR = re.compile(
    r"(?<!\d)(?P<iso>\d{4}-\d{2}-\d{2})(?!\d)"
    r"|(?P<y>\d{4})\s*년\s*(?:(?P<q>[1-4])\s*분기|(?P<m>1[0-2]|0?[1-9])\s*월\s*(?=말|분기)|(?=말))"
    r"|(?<![A-Za-z0-9])(?P<y2>\d{4})\s*Q(?P<q2>[1-4])(?![0-9])"
    r"|(?<![A-Za-z0-9])Q(?P<q4>[1-4])(?![0-9])"
    r"|(?<![\d.~∼〜–\-])(?P<q3>[1-4])\s*분기(?=\s*말|\s*[은는에의(]|\s+[-+]?\d)"
)
_P_CUR = re.compile(r"이번\s*분기|최신\s*분기|최근\s*분기(?!\s*들)|당\s*분기|이번\s*(?:공시|점검)|최신\s*(?:공시|자료)|현재|지금")
# '지난 4개 분기 회전율'(최근 4개 분기 지표)은 이전 분기가 아니다. '직전 공시 분기'는 펀드의 가장 최근 공시라 넣지 않는다.
_P_PREV = re.compile(r"(?:직전|지난|앞선?)\s*분기(?:들|말)?|이전\s*(?:\d+\s*개\s*)?분기(?:들|말)?|전\s*분기|과거\s*분기"
                     r"|이전에는|과거에는|직전(?:에는|엔|에)|종전|직전\s*(?:값|수치|공시(?!\s*분기))|직전(?=\s*[-+]?\d)")
# 분기를 말하지만 어느 분기인지 이 문장만으로 알 수 없는 말('그 분기', 연도 없는 '12월말'·'1분기')
_P_VAGUE = re.compile(r"같은\s*분기|그\s*분기|해당\s*분기|한\s*분기|당시|그때|그\s*뒤|그\s*전|과거|한때|직전\s*공시\s*분기|(?<![\d.])\d{1,2}\s*월\s*말"
                      r"|(?<![\d.~∼〜–\-])[1-4]\s*분기|(?<![A-Za-z0-9])Q[1-4](?![0-9])")
# 분기 표현 바로 뒤가 이 말이면 그 분기는 숫자의 분기가 아니라 구간·비교의 한쪽 끝이다('2025년 2분기부터', '직전 분기 대비')
_P_ANCHOR = re.compile(r"\s*(?:\([^()]{0,30}\))?\s*(?:말일?)?\s*(?:부터|에서|~|∼|〜|→|–|까지|사이|동안|이후|이래|대비|보다"
                       r"|에\s*비해|와|과|및|,|·)")
# 분기 표현과 숫자 사이에 있으면 그 분기는 숫자의 분기가 아니다: 절이 끝나는 말, '없던'처럼 다른 것을 꾸미는 말,
# '직전 분기말 순자산의 2.5%'처럼 분모를 꾸미는 말
_P_CLAUSE = re.compile(r"[,;]|(?:고|며|면서|지만|는데|다가|뒤|후|으나|어서|아서|해서|여서|던)(?:\s|$)|없|(?:의|대비|중|가운데)\s*$")
# 문장(또는 앞 문장)에 있으면 여러 분기를 말하는 문장이다: 분기를 말하지 않은 숫자도 최신 분기로 보지 않는다
_P_MULTI = re.compile(r"동안|사이|추이|내내|분기마다|매\s*분기|분기별|연속|이후|이래|부터|까지|한때|적이|당시|그동안|최고|최저"
                      r"|고점|저점|정점|가장|평균|누적|합계|합산|처음|모두|각각|여러\s*분기|두\s*분기|세\s*분기|전년|이어|다시"
                      r"|회복|되돌|오르내|들쭉|뒤|다가|거쳐")
# 절의 경계: 여러 분기를 말하는 낱말(_P_MULTI)은 숫자가 든 절에서만 본다('20.5%로 기준을 넘었고, 콜옵션이 두 분기 연속 …')
_P_CLAUSE_END = re.compile(r"[,;]\s*|(?:었고|았고|였고|했고|됐고|이고|하고|있고|없고|으며|이며|였으며|였으나|이나|지만|는데|으나)\s+")
_UNIT_WORD = r"\s?(?:개|건|종목|주|달러|일|곳|명)?\s?"
# 숫자 바로 뒤에 있으면 그 숫자는 최신 값이 아닐 수 있다('19.5%였다가', '18.6% 대비', '16.9%에서', '15.7%~18.1%')
_P_AFTER = re.compile(_UNIT_WORD + r"(?:였던|이었던|이던|였다가|이었다가|다가|에서|까지|부터|이후|이래|대비|보다|에\s*비해"
                      r"|[~∼〜–]|사이|(?:를|을)\s*거쳐)")
_P_FROM = re.compile(_UNIT_WORD + r"에서\s*")
_P_TO = re.compile(_UNIT_WORD + r"(?:으로|로)(?![가-힣])")
_P_FROM_MOVE = re.compile(_UNIT_WORD + r"에서\s?[^\d,.;]{0,12}?(?:올|늘|줄|내려|내린|증가|감소|상승|하락|높아|낮아|불어|확대"
                          r"|축소|떨어|바뀌|변했|변해)")
_P_LIST = re.compile(_UNIT_WORD + r"(?:[,·~∼〜–]|와|과|및)\s?")


def _expr_date(m: re.Match, year: str | None) -> str | None:
    if m.group("iso"):
        return m.group("iso")
    y = m.group("y") or m.group("y2") or year
    q = m.group("q") or m.group("q2") or m.group("q3") or m.group("q4")
    if y is None:
        return None
    if q:
        return f"{y}-{_QEND[int(q) - 1]}"
    if m.group("m"):
        import calendar
        mo = int(m.group("m"))
        return f"{y}-{mo:02d}-{calendar.monthrange(int(y), mo)[1]:02d}"
    return f"{y}-12-31"


def _period_wants(text: str, toks: list, ends: list[int]) -> dict[int, tuple]:
    """숫자(id) → 문장이 말하는 분기: ('at', 'YYYY-MM-DD') · ('cur',) 최신 · ('before',) 최신보다 앞. 정하지 못하면 없음."""
    wants: dict[int, tuple] = {}
    cands = [t for t in toks if t.partner is None and t.kind not in ("rows_total", "rows_part", "rows_run", "months", "years",
                                                                      "quarters")]
    if not cands:
        return wants

    def sent(pos):
        return max(b for b in ends if b <= pos), min((b for b in ends if b > pos), default=len(text))

    exprs = []  # (시작, 끝, 분기 표현의 뜻)
    year_at: dict[int, str] = {}
    for m in _P_EXPR.finditer(text):
        s0, _ = sent(m.start())
        year = next((y for p, y in sorted(year_at.items(), reverse=True) if s0 <= p < m.start()), None)
        if (m.group("q3") or m.group("q4")) and year is None:
            continue  # 연도 없는 'N분기'는 같은 문장 앞에 연도가 있을 때만
        d = _expr_date(m, year)
        if d is None:
            continue
        year_at[m.start()] = d[:4]
        exprs.append((m.start(), m.end(), ("at", d)))
    exprs += [(m.start(), m.end(), ("cur",)) for m in _P_CUR.finditer(text)]
    exprs += [(m.start(), m.end(), ("before",)) for m in _P_PREV.finditer(text)]
    exprs.sort()

    def bare_list(a, b) -> bool:
        return a.kind == b.kind and bool(_P_LIST.fullmatch(text[a.end:b.start]))

    # 'X에서 Y로 늘었다'의 짝(X → Y)과 'X에서' 바로 뒤의 숫자
    pairs, after_from = {}, set()
    for a, b in zip(cands, cands[1:]):
        if a.kind == b.kind and sent(a.start) == sent(b.start) and _P_FROM.fullmatch(text[a.end:b.start]):
            after_from.add(id(b))
            if _P_TO.match(text, b.end):
                pairs[id(a)] = b

    def clause(t) -> str:
        """숫자가 든 절(같은 문장 안, 쉼표·'…었고'·'…지만' 같은 이음말 사이)."""
        s0, s1 = sent(t.start)
        cuts = [m for m in _P_CLAUSE_END.finditer(text, s0, s1)]
        c0 = max([m.end() for m in cuts if m.end() <= t.start], default=s0)
        c1 = min([m.start() for m in cuts if m.start() >= t.end], default=s1)
        return text[c0:c1]

    def unclear(t) -> bool:
        """분기를 말하지 않은 숫자를 최신 분기로 볼 수 없는 문장인가. 분기 표현은 문장과 앞 문장에서, 여러 분기를 말하는
        낱말은 숫자가 든 절에서 본다."""
        s0, s1 = sent(t.start)
        p0 = max((b for b in ends if b < s0), default=s0)
        i = cands.index(t)
        prv = cands[i - 1] if i > 0 and cands[i - 1].end > s0 else None
        nxt = cands[i + 1] if i + 1 < len(cands) and cands[i + 1].start < s1 else None
        return bool(_P_MULTI.search(clause(t)) or _P_PREV.search(text[p0:s1]) or _P_VAGUE.search(text[p0:s1])
                    or any(p0 <= e0 < s1 and w[0] == "at" for e0, _, w in exprs)
                    or _P_AFTER.match(text, t.end) or id(t) in after_from
                    or (prv is not None and bare_list(prv, t)) or (nxt is not None and bare_list(t, nxt)))

    for k, (e0, e1, want) in enumerate(exprs):
        if _P_ANCHOR.match(text, e1):
            continue
        t = next((x for x in cands if x.start >= e1), None)
        if t is None or sent(e0) != sent(t.start) or any(e0 < o[0] < t.start for o in exprs[k + 1:]):
            continue
        if any(e1 <= x.start < t.start for x in toks if x is not t):
            continue
        gap = re.sub(r"\([^()]{0,30}\)", "", text[e1:t.start])
        if len(gap) > 25 or _P_CLAUSE.search(gap):
            continue
        if id(t) in pairs:
            # '최신 분기에는 X에서 Y로', '2026-06-30 분기에 45개에서 71개로': 그 분기는 Y의 분기다. 분기 표현이 X 바로 앞이면
            # ('2024년 말 115.6억 달러에서 51.1억 달러로', '2025년 2분기말 117개에서 240개로') 그 분기가 X의 분기인지 변화가
            # 일어난 분기인지 말만으로 가를 수 없으므로 X는 앞 분기로만 보고 Y는 정하지 않는다.
            wants[id(t)] = ("before",)
            if want[0] == "cur" or (want[0] == "at" and not re.fullmatch(r"\s*(?:말일?|말에|의)?\s*", gap)):
                wants[id(pairs[id(t)])] = want
            elif want[0] == "at":
                wants[id(pairs[id(t)])] = ("none",)
            continue
        wants[id(t)] = want
        if want[0] == "before":  # '이전 3개 분기는 43일, 44일, 44일로': 나열한 숫자 모두
            i = cands.index(t)
            for a, b in zip(cands[i:], cands[i + 1:]):
                if not bare_list(a, b):
                    break
                wants[id(b)] = want
    # '117개(2025년 2분기말)': 숫자 바로 뒤 괄호 속 분기
    for e0, e1, want in exprs:
        if want[0] != "at":
            continue
        t = next((x for x in reversed(cands) if x.end <= e0), None)
        if t is not None and id(t) not in wants and re.fullmatch(_UNIT_WORD + r"\(\s*", text[t.end:e0]):
            wants[id(t)] = want
    for t in cands:
        if id(t) in wants:
            continue
        if id(t) in pairs:  # 'X에서 Y로': X는 앞 분기, Y는 (문장이 여러 분기를 말하지 않으면) 최신
            wants[id(t)] = ("before",)
            y = pairs[id(t)]
            if id(y) not in wants and not (_P_MULTI.search(clause(y)) or _P_VAGUE.search(text[slice(*sent(y.start))])
                                           or any(w[0] == "at" and sent(e0) == sent(y.start) for e0, _, w in exprs)):
                wants[id(y)] = ("cur",)
            continue
        if _P_FROM_MOVE.match(text, t.end):  # '16.9%에서 분기마다 올라'
            wants[id(t)] = ("before",)
            continue
        if not unclear(t):
            wants[id(t)] = ("cur",)
    return {k: w for k, w in wants.items() if w[0] != "none"}


def _period_note(t, lf: _Leaf, sib: _Leaf, want: tuple) -> str:
    """분기가 맞지 않은 숫자의 반려 사유(조사 에이전트가 읽고 고칠 수 있게)."""
    view = _views(t, sib)
    scale = (t.scaled / t.value) if t.value else 1.0
    num = re.search(r"\d[\d,]*(?:\.(\d+))?", t.raw)
    dec = len(num.group(1)) if num and num.group(1) else 0
    val = f"{view[0] / scale:,.{dec}f}{t.unit}" if view and scale else ""
    val += {"count": "개", "days": "일", "shares": " 주", "usd": " 달러"}.get(t.kind, "") if val else ""
    where = f"{sib.eid} {sib.period} 값 {val}".strip()
    if want[0] == "cur":
        return (f"{lf.period} 분기 값({lf.eid})인데 문장에 분기가 없어 최신 값으로 읽힘. 인용 근거의 최신 분기 값은 {where}. "
                f"지난 분기 값이면 분기를 밝혀 쓰기")
    if want[0] == "before":
        return f"최신 분기({lf.period}) 값({lf.eid})인데 문장은 이전 분기 값을 말함. 직전 분기 값은 {where}"
    return f"{lf.period} 분기 값({lf.eid})인데 문장은 {want[1]} 분기를 말함. 그 분기 값은 {where}"


def check_brief_scoped(brief: dict, evidence_items: list[dict], assumptions: list[dict], mandate: dict | None) -> dict:
    """브리프의 숫자를 '그 항목이 인용한 근거' 안에서만 대조한다(추가 질의 포함). 입출력이 없는 순수 함수.

    evidence_items 는 실행 결과에 저장된 근거 목록(dict)이며 data 만 본다(display 는 쓰지 않는다).
    반환: numbers_checked, numbers_unmatched, unmatched, pass (check_texts 와 같은 키)
          + matches: 숫자마다 {field, text, value, unit, evidence_id, path, rule}
          + scope: "cited-evidence"
    matches·unmatched 항목에는 span(그 필드 문장 안에서 숫자의 [시작, 끝] 위치)도 붙는다(반려 사유·화면 강조용).
    unmatched 항목에는 reason 이 붙는다: no_citation(항목이 근거를 인용하지 않음) · wrong_field(인용 근거에 있으나
          문장이 말한 지표·종목·자리(기준값/측정값)의 값이 아님) · uncited(인용하지 않은 근거에만 있음) · absent(근거에 없음)
          · wrong_period(인용 근거의 같은 항목이지만 문장이 말하는 분기가 아닌 다른 분기의 값. period: 맞은 값의 분기,
          expected: 문장이 말하는 분기의 값 위치, note: 조사 에이전트에게 보이는 사유).
    rule: direct · threshold · mandate · importance · constant · brief_count · identifier
          · difference · change_rate · share_of · multiple · sum · mean
          · rows_total · count_rows(조건) · consecutive_rows(조건) · period_span
    """
    leaves_of: dict[str, list[_Leaf]] = {}
    periods_of: dict[str, list[tuple[str, str]]] = {}
    data_of: dict[str, object] = {}
    string_home: dict[str, str] = {}
    issuers: set[str] = set()
    labels: set[str] = set()
    lists_of: dict[str, list[tuple[str, str, int]]] = {}
    for e in evidence_items or []:
        eid = e.get("id")
        if not eid:
            continue
        data_of[eid] = e.get("data")
        leaves_of[eid], periods_of[eid], strs, iss, labs = _collect(eid, e.get("data"), e.get("type") or "")
        lists_of[eid] = _list_lengths(e.get("data"))
        issuers |= iss
        labels |= labs
        for s in strs:
            string_home.setdefault(s, eid)
    quoted = _name_strings(list(string_home), labels, assumptions)
    asm_of = {a.get("id"): a for a in assumptions or [] if a.get("id")}
    issuer_pats = _issuer_patterns(issuers)
    all_leaves = [lf for ls in leaves_of.values() for lf in ls]
    idents = [lf for lf in all_leaves if lf.kind == "ident"]
    mandate_leaves = [_Leaf("", f"mandate.{k}", v, (k,)) for k, v in (mandate or {}).items() if _num(v)]

    def bounds_of(aids) -> list[_Leaf]:
        """가정 기준값을 근거 값처럼 다룬다(지표의 종류·지표군 포함)."""
        out = []
        for aid in aids:
            a = asm_of.get(aid) or {}
            for key in ("threshold", "threshold_high"):
                if _num(a.get(key)):
                    out.append(_Leaf("", f"assumptions[{aid}].{key}", a[key], (key,), a.get("metric")))
        return out

    def statement_values(aids) -> list[_Leaf]:
        """가정 문장에 적힌 수치('주제 관련 주식이 순자산의 65% 이상'): 그 가정을 옮겨 적는 숫자는 근거 없이 받는다."""
        out = []
        for aid in aids:
            text = str((asm_of.get(aid) or {}).get("statement") or "")
            if any(ch.isdigit() for ch in text):
                out += _string_leaves("", f"assumptions[{aid}].statement", text, ("statement",), None, "", -1, "", None,
                                      False)
        return out

    items = _brief_items(brief, set(leaves_of), set(asm_of))
    statuses = brief.get("assumption_status") or []
    n_tops, n_disc = len(brief.get("top_signals") or []), len(brief.get("discarded") or [])
    n_questions = len(brief.get("ddq_questions") or [])
    status_counts: dict[str, int] = {}
    for s in statuses:
        status_counts[s.get("status")] = status_counts.get(s.get("status"), 0) + 1

    matches: list[dict] = []
    unmatched: list[dict] = []

    def side_of(t: _Tok, gap: str):
        if t.partner is not None:
            return "lo" if t.start < t.partner.start else "hi"
        if re.search(r"상한\S{0,2}\s*\(?\s*$", gap):
            return "upper"
        if re.search(r"하한\S{0,2}\s*\(?\s*$", gap):
            return "lower"
        return None

    def threshold_value(t: _Tok, aids: list[str], sentence: str, gap: str):
        """기준 자리의 숫자: 가정 기준값(같은 지표, 같은 쪽 끝)·가이드라인 값(같은 지표)·법정 기한."""
        side = side_of(t, gap)
        cands = [(b, "threshold") for b in bounds_of(aids)
                 if _side_ok(b.key, (asm_of.get(b.path[12:b.path.index("]")]) or {}).get("operator"), side)]
        cands += [(m, "mandate") for m in mandate_leaves] if side not in ("lo", "hi") else []
        # 가정 문장의 수치는 기준 수치(threshold)가 없는 가정만(있으면 지표가 맞는 기준 수치로 이미 대조한다)
        cands += [(s, "threshold") for s in statement_values([a for a in aids if not _num((asm_of.get(a) or {}).get("threshold"))])]
        for lf, rule in cands:
            if t.label is not None and lf.family is not None and not _compatible(lf.family, t.label):
                continue
            if any(_fit(t, c) is not None for c in _views(t, lf)):
                return None, lf.path, rule
        if t.kind == "days" and t.scaled == FILING_DEADLINE_DAYS and re.search(r"법정|기한|규정", sentence):
            return None, "13F 법정 제출 기한(분기말 후 45일)", "constant"
        return None

    def exact_range(t: _Tok, aids: list[str]):
        """'40~60개'처럼 양 끝이 한 가정의 기준 범위와 그대로 같으면 기준값을 옮겨 적은 것이다."""
        p = t.partner
        if p is None:
            return None
        lo_t, hi_t = (p, t) if p.start < t.start else (t, p)
        for aid in aids:
            a = asm_of.get(aid) or {}
            if not (_num(a.get("threshold")) and _num(a.get("threshold_high"))):
                continue
            lo, hi = bounds_of([aid])[:2]
            if any(_fit(lo_t, c) is not None for c in _views(lo_t, lo)) and any(_fit(hi_t, c) is not None for c in _views(hi_t, hi)):
                return None, (lo.path if t is lo_t else hi.path), "threshold"
        return None

    def structural(t: _Tok, gap: str, after: str, aids: list[str], prefix: str):
        """근거 없이 허용되는 그 밖의 값: 가정 문장의 수치, 가정 중요도, 브리프 구조에서 세어지는 개수.
        가정 문장의 수치는 기준 수치(threshold)가 없는 가정(예: 정성 가정의 '순자산의 65% 이상')만 자리와 관계없이 받는다."""
        for lf in statement_values([a for a in aids if not _num((asm_of.get(a) or {}).get("threshold"))]):
            if any(_fit(t, c) is not None for c in _views(t, lf)):
                return None, lf.path, "assumption_text"
        if t.kind == "plain" and re.search(r"중요도\D{0,4}$", gap):
            for aid in aids:
                imp = (asm_of.get(aid) or {}).get("importance")
                if _num(imp) and _fit(t, float(imp)) is not None:
                    return None, f"assumptions[{aid}].importance", "importance"
        if t.kind in ("count", "plain") and float(t.scaled).is_integer() and not t.neg:
            near, n = prefix[-16:] + " " + after[:8], int(t.scaled)
            if re.search(r"신호", near) and n in (n_tops, n_disc, n_tops + n_disc):
                return None, "brief.top_signals / discarded", "brief_count"
            if re.search(r"질의|질문|문항", near) and n == n_questions:
                return None, "brief.ddq_questions", "brief_count"
            if re.search(r"가정", near):
                if n == len(statuses):
                    return None, "brief.assumption_status", "brief_count"
                for st, pat in _STATUS_WORDS:
                    if pat.search(gap + after) and n == status_counts.get(st, 0):
                        return None, f"brief.assumption_status[status={st}]", "brief_count"
        return None

    def identifier(t: _Tok, text: str):
        """CIK·CRD 번호, 종목명 속 숫자('FICTIONAL HOLDINGS 01')는 식별자다. 근거 전체에서 글자 그대로 찾는다."""
        if t.unit or not t.raw.lstrip("-").replace(",", "").isdigit():
            return None
        if re.match(r"\s?번\s?종목", text[t.end:t.end + 6]):  # '01번 종목': 종목명 속 번호여야 한다
            for s, home in string_home.items():
                if _quotable(s) and re.search(r"(?<![0-9])" + re.escape(t.raw) + r"(?![0-9])", s):
                    return home or None, f'"{s}"', "identifier"
            return "fail"
        if t.kind != "plain":
            return None
        before = text[max(0, t.start - 14):t.start]
        tagged = re.search(r"(?:CIK|CRD|SEC\s*번호)\D{0,8}$", before)
        if tagged or abs(t.scaled) >= 1000:
            for lf in idents:
                if lf.value == t.scaled:
                    return lf.eid, lf.path, "identifier"
            if tagged:
                return "fail"
        word = re.search(r"([A-Za-z][A-Za-z&.']*)\s*$", before)
        for s, home in string_home.items():
            parts = s.split()
            for i, p in enumerate(parts):
                if p == t.raw and (t.raw.startswith("0") and len(t.raw) > 1
                                   or (word and i > 0 and parts[i - 1].lower() == word.group(1).lower())):
                    return home or None, f'"{s}"', "identifier"
        return None

    def why(t: _Tok, scope_leaves: list[_Leaf], scope: list[str]) -> tuple[str, str | None]:
        """확인하지 못한 까닭: 맞는 지표 값이 인용하지 않은 근거에 있으면 uncited, 인용 근거의 다른 지표·종목 값과만 같으면
        wrong_field, 다른 근거의 다른 값과만 같으면 uncited, 어디에도 없으면 absent."""
        if not scope:
            return "no_citation", None
        others = [lf for lf in all_leaves if lf.eid not in scope]
        for leaves, check, reason in ((others, True, "uncited"), (scope_leaves, False, "wrong_field"),
                                      (others, False, "uncited")):
            for bound in (t.thr, not t.thr):
                lf = _direct(t, leaves, {}, bound, check=check)
                if lf is not None:
                    return reason, f"{lf.eid}:{lf.path}"
        return "absent", None

    for field, text, scope, aids in items:
        toks = scan_numbers(text, quoted)
        if not toks:
            continue
        ends = [0] + [m.end() for m in _SENT_END.finditer(text)] + [len(text)]
        scope_leaves = [lf for eid in scope for lf in leaves_of[eid]]
        base_rank = {eid: i for i, eid in enumerate(scope)}
        spans = sorted((m.start(), m.end(), iss) for iss, pat in issuer_pats.items() for m in pat.finditer(text))
        is_overall = field in ("한 줄 결론", "종합 요약")
        # 항목이 가리키는 가정의 지표(지표 낱말이 없는 숫자의 기본 지표). 종합 요약·한 줄 결론은 두지 않는다.
        defaults: dict[str, set] = {}
        if not is_overall:
            for b in bounds_of(aids):
                if b.family is not None:
                    for tk, lk in _TOKEN_LEAF_KIND.items():
                        if lk == b.kind:
                            defaults.setdefault(tk, set()).add(b.family)
            if "option" in defaults.get("count", set()):  # 옵션 가정 항목의 '비중'은 옵션 비중(기초자산 기준)이다
                defaults.setdefault("pct", set()).add("optshare")
        results: dict[int, tuple] = {}
        ctx: dict[int, tuple] = {}
        sent_of = {}
        # 분기 대조: 인용 근거 안에서 같은 항목(series)의 값들과 그 가장 늦은 분기
        by_series: dict = {}
        latest: dict = {}
        for lf in scope_leaves:
            if lf.period and not lf.bound:
                by_series.setdefault(lf.series, []).append(lf)
                latest[lf.series] = max(latest.get(lf.series, ""), lf.period)
        wants = _period_wants(text, toks, ends) if by_series else {}
        off_period: dict[int, tuple] = {}

        def in_period(lf: _Leaf, want) -> bool:
            if want is None or lf.period is None or lf.series not in latest:
                return True
            if want[0] == "cur":
                return lf.period == latest[lf.series]
            if want[0] == "before":
                return lf.period < latest[lf.series]
            return lf.period == want[1]

        def period_value(t: _Tok, want) -> tuple | None:
            """숫자가 문장이 말하는 분기가 아닌 값과만 맞고, 같은 항목의 그 분기 값이 인용 근거에 따로 있으면 (맞은 값, 그 분기 값)."""
            for lf in scope_leaves:
                if lf.bound or lf.period is None or not _allowed(lf, t) or not any(_fit(t, c) is not None for c in _views(t, lf)):
                    continue
                sibs = [s for s in by_series.get(lf.series, ()) if s.period != lf.period and in_period(s, want)
                        and not any(_fit(t, c) is not None for c in _views(t, s))]
                if sibs:
                    return lf, max(sibs, key=lambda s: s.period)
            return None
        for t in toks:
            s0 = max(b for b in ends if b <= t.start)
            s1 = min((b for b in ends if b >= t.end), default=len(text))
            sent_of[id(t)] = (s0, s1)
        prev: _Tok | None = None
        for i, t in enumerate(toks):
            s0, s1 = sent_of[id(t)]
            sentence = text[s0:s1]
            same_prev = prev is not None and prev.end >= s0
            g0 = prev.end if same_prev else s0
            gap = text[g0:t.start]
            nxt = toks[i + 1] if i + 1 < len(toks) and toks[i + 1].start < s1 else None
            after = text[t.end:(nxt.start if nxt else s1)]
            # 종목: 같은 문장에서 숫자 바로 앞의 종목 언급(같은 이름의 표기들). 그 사이에 운용사 전체 지표·다른 대상(업종·지수…)이
            # 끼면 종목에 묶지 않는다('Intuit가 부진했으며, 업종은 …가 14.2%p')
            near = [(a, b, iss) for a, b, iss in spans if s0 <= a < t.start]
            group = [(b, iss) for a, b, iss in near if a == near[-1][0]] if near else []
            t.issuer = (frozenset(iss for _, iss in group)
                        if group and not _NOT_ISSUER.search(text[max(b for b, _ in group):t.start]) else None)
            # 지표: 숫자 앞 → 바로 앞 숫자(지표 낱말 없는 짧은 간격) → 숫자 뒤 → 같은 문장 앞쪽의 쓰이지 않은 낱말 → 가정의 지표
            head = text[s0:t.start]
            # 원인 낱말('순매도로') 빼기는 % 숫자에만: '매매 효과로 41.8억 달러 줄었다'의 금액은 바로 그 매매 효과다
            gap_labels = [(e, f) for e, f in _labels_in(t.kind, gap) if t.kind != "pct" or not _CAUSE.match(gap[e:])]
            # 숫자 뒤 낱말은 같은 종류의 다음 숫자 앞까지만 본다('95.2%가 1년 이상 보유'의 '1'에서 끊지 않는다)
            nxt_same = next((o for o in toks[i + 1:] if o.kind == t.kind and o.start < s1), None)
            post_labels = _labels_in(t.kind, text[t.end:(nxt_same.start if nxt_same else s1)][:24], start_within=8,
                                     lead=_POST_LEAD)
            free_labels = [(e, f) for e, f in _labels_in(t.kind, head) if (t.kind != "pct" or not _CAUSE.match(head[e:]))
                           and not any(o is not t and o.kind == t.kind and s0 + e <= o.start < t.start for o in toks)]
            bare_gap = _SKIP.sub("", gap).strip(" ,와과및")
            if gap_labels:
                lab = gap_labels[-1][1]
                money = _labels_in("usd", gap)[-1:] if t.kind == "pct" else []
                if (money and money[0][0] > gap_labels[-1][0]  # '보유액 대비', '보유액의'처럼 분모를 말하면 대상이 아니다
                        and re.fullmatch(r"\s*(?:이|가|은|는|도)?\s*(?:[^.,%]{0,16}?(?:동안|사이|새|만에))?\s*", gap[money[0][0]:])):
                    # '순매도로 13F 주식 보유액이 15.6% 줄었다': % 바로 앞의 금액 지표(보유액·운용자산)가 그 %의 대상이다
                    mapped = frozenset(f for k, f in (("holding", "change"), ("raum", "raum_change")) if k in money[0][1])
                    lab = mapped if (mapped and not _SHARE_BEFORE.search(gap)) else None
                elif lab == _GENERIC_WEIGHT:  # 수식어 없는 '비중'은 뒤나 같은 문장 앞쪽의 다른 비중 낱말로 좁힌다
                    spec = ([f for _, f in post_labels if f != _GENERIC_WEIGHT and f <= _WEIGHT_TYPES]
                            or [f for _, f in free_labels if f != _GENERIC_WEIGHT and f <= _WEIGHT_TYPES][-1:])
                    lab = spec[0] if spec else lab
                t.label, t.explicit = lab, lab is not None
            elif (same_prev and prev.kind == t.kind and prev.explicit and len(bare_gap) <= 16
                  and not any(_labels_in(k, gap) for k in ("pct", "usd", "count", "shares"))):
                t.label, t.explicit = _widen(prev.label), True
            elif post_labels:
                t.label, t.explicit = post_labels[0][1], True
            elif free_labels:
                t.label, t.explicit = free_labels[-1][1], True
            elif defaults.get(t.kind) and not (t.kind == "pct" and (_subject(head) or _SHARE_BEFORE.search(gap))):
                t.label = _widen(frozenset(defaults[t.kind]))  # '감소분의 64.0%'(비율)에는 가정 지표를 채우지 않는다
            if t.kind == "pct" and not t.explicit and _subject(head):
                # 금액 지표(보유액·운용자산)를 말하는 문장의 %: 그 금액의 변화율이다. '…의 X%'(비율)로 적었으면 지표로 거르지 않는다.
                subj = _subject(head)
                fams = frozenset(f for k, f in (("holding", "change"), ("raum", "raum_change")) if k in subj)
                t.label = fams if (fams and not _SHARE_BEFORE.search(gap)) else None
            if t.kind in ("usd", "amount") and t.label and _CHANGE_AFTER.match(after):
                t.label = t.label | {"changeusd"}  # '25.6억 달러 줄었다': 변화 금액
            if t.label == _GENERIC_WEIGHT and t.issuer is None and defaults.get("pct"):
                # '비중'만 적었으면 그 항목 가정의 비중 지표(예: 최대 비중, 2년 이상 보유 비중)로 본다
                t.label = (t.label & defaults["pct"]) or frozenset(defaults["pct"] & _SHARE_TYPES) or t.label
            if t.issuer is not None and t.label and "holding" in t.label:
                t.label = t.label | {"posvalue"}  # 종목명 뒤의 '보유액'은 그 종목의 보유 금액
            if t.kind == "pct":
                t.subject = _subject(head)
            t.thr = bool(((_THRESHOLD_WORD.search(gap) and not _BASIS_WORD.search(gap)) or _THRESHOLD_AFTER.match(after))
                         and not _COMPARATOR.search(gap)
                         # '일임 계좌 268개 기준이어서': 셈의 바탕(기준)이지 기준값이 아니다
                         and not re.match(r"\s?(?:개|건|종목|곳|명)\s?기준(?:이어서|이라|이며|으로|이다|인|의)", after))
            rank = dict(base_rank)
            for k, eid in enumerate(_EID.findall(sentence)):
                rank[eid] = k - 1000  # 같은 문장에 적은 근거를 먼저 본다
            ctx[id(t)] = (sentence, gap, after, s0, s1)
            prev = t
        for t in toks:  # 범위('40~60개'): 한쪽이 기준 자리이거나, 한쪽 끝이 가정 기준 범위의 같은 쪽 끝이면 둘 다 기준 자리
            p = t.partner
            if p is None or t.start > p.start:
                continue
            if t.thr or p.thr:
                t.thr = p.thr = True
                continue
            for b in bounds_of(aids):
                hit = t if b.key == "threshold" else p
                if any(_fit(hit, c) is not None for c in _views(hit, b)):
                    measured = all(_direct(x, scope_leaves, {}, bound=False, check=False) for x in (t, p))
                    if not measured:
                        t.thr = p.thr = True
                        break
        for t in toks:
            sentence, gap, after, s0, s1 = ctx[id(t)]
            if t.kind in ("rows_total", "rows_part", "rows_run"):
                continue
            r = identifier(t, text)
            if r == "fail":
                continue
            if r is None:
                r = exact_range(t, aids)
            special = ((t.kind == "plain" and _IMPORTANCE_GAP.search(gap))  # '중요도 5': 가정 중요도만
                       or (t.kind in ("plain", "multiple") and (_MULT_AFTER.match(after) or t.kind == "multiple")))
            if r is None and t.thr:  # 기준 자리: 기준값만
                r = threshold_value(t, aids, sentence, gap)
                if r is None and side_of(t, gap) not in ("upper", "lower"):
                    side = side_of(t, gap)
                    keys = {"lo": ("threshold",), "hi": ("threshold_high",)}.get(side)
                    lf = _direct(t, [x for x in scope_leaves if keys is None or x.key in keys], {}, bound=True)
                    if lf is not None:
                        r = (lf.eid, lf.path, "direct")
                if r is None and t.partner is not None:
                    # '8개 분기 동안 18~19개 범위를 지켰다': 기준값이 아니고 두 끝이 모두 인용 근거의 측정값이면 측정 범위다
                    lf = _direct(t, scope_leaves, rank, bound=False)
                    if lf is not None and _direct(t.partner, scope_leaves, rank, bound=False) is not None:
                        r = (lf.eid, lf.path, "direct")
            if r is None and not t.thr and not special:  # 그 밖의 자리: 측정값만
                want = wants.get(id(t))
                lf = _direct(t, [x for x in scope_leaves if in_period(x, want)] if want else scope_leaves, rank, bound=False)
                if lf is None and want:  # 다른 분기의 값과만 맞는다: 그 분기 값이 근거에 따로 없으면 그대로 받는다
                    off = period_value(t, want)
                    if off is None:
                        lf = _direct(t, scope_leaves, rank, bound=False)
                    else:
                        off_period[id(t)] = (*off, want)
                if lf is not None:
                    t.hit = lf
                    r = (lf.eid, lf.path, "direct")
            if r is None:
                r = structural(t, gap, after, aids, text[s0:t.start])
            if r is not None:
                results[id(t)] = r
        for t in toks:  # 직접 찾지 못한 숫자: 인용 근거로 다시 계산되는지
            if id(t) in results:
                continue
            sentence, gap, after, s0, s1 = ctx[id(t)]
            asms = [asm_of[a] for a in aids if a in asm_of]
            r = None
            if t.kind == "rows_total":
                n = int(t.value)
                for eid in scope:
                    hit = next((p for p, rows in _row_lists(data_of.get(eid)) if 2 <= n <= len(rows) + 1), None)
                    if hit is not None:
                        r = (eid, f"{hit}[*]", "rows_total")
                        break
            elif t.kind == "rows_part":
                if t.of is not None and id(t.of) in results:
                    r = _count_rows(t, t.of, scope, data_of, sentence, asms, fallback=not is_overall)
                if r is None:  # 'N개 분기 중 M개'를 그대로 담은 값(예: n_quarters_above_benchmark)
                    lf = next((x for x in scope_leaves if x.kind in ("quarters", "count") and "quarter" in x.tag
                               and not x.bound and x.value == t.value), None)
                    r = (lf.eid, lf.path, "direct") if lf is not None else None
            elif t.kind == "rows_run":
                r = _run_rows(t, scope, data_of, sentence, asms, fallback=not is_overall)
            elif t.kind in ("months", "years"):
                want = int(t.scaled) * (12 if t.kind == "years" else 1)
                ps = [(eid, p, d) for eid in scope for p, d in periods_of[eid]]
                if float(t.scaled).is_integer() and t.scaled > 0:
                    for k, (e1, p1, d1) in enumerate(ps):
                        hit = next(((e2, p2) for e2, p2, d2 in ps[k + 1:] if _months_between(d1, d2) == want), None)
                        if hit is not None:
                            r = (e1, f"{p1} → {hit[1] if hit[0] == e1 else hit[0] + ':' + hit[1]}", "period_span")
                            break
            elif not t.thr:
                hits = [o.hit for o in toks if o is not t and o.hit is not None and s0 <= o.start < s1]
                r = _derive(t, scope_leaves, hits, gap, after, sentence)
                if r is None and t.kind in ("count", "plain"):
                    r = _list_count(t, scope, lists_of, gap[-12:] + " " + after[:12])
            if r is not None:
                results[id(t)] = r
        for t in toks:
            base = {"field": field, "text": t.raw, "value": t.value, "unit": t.unit, "span": [t.start, t.end]}
            r = results.get(id(t))
            if r is not None:
                matches.append({**base, "evidence_id": r[0], "path": r[1], "rule": r[2]})
            elif id(t) in off_period:
                lf, sib, want = off_period[id(t)]
                unmatched.append({**base, "reason": "wrong_period", "hint": f"{lf.eid}:{lf.path}",
                                  "period": lf.period, "expected": f"{sib.eid}:{sib.path}",
                                  "note": _period_note(t, lf, sib, want)})
            else:
                reason, hint = why(t, scope_leaves, scope)
                unmatched.append({**base, "reason": reason, "hint": hint})

    checked = len(matches) + len(unmatched)
    return {"numbers_checked": checked, "numbers_unmatched": len(unmatched), "unmatched": unmatched,
            "pass": not unmatched, "matches": matches, "scope": "cited-evidence"}

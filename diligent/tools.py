"""에이전트 도구 계층. LLM 제공자와 무관한 순수 파이썬.

모든 도구는 dict 입력 → dict 출력이며, 만들어낸 사실·수치를 근거 저장소에 등록하고 근거 ID를 돌려준다.
제출(submit_*) 도구는 구조 검증(존재하지 않는 신호·근거 ID 인용 차단)과 수치 대조를 통과해야 접수된다.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from . import edgar
from . import brochure as _brochure, nport as _nport  # 브로셔·핵심 인력(adv_brochure), 등록 펀드 자금 유출입(fund_flows)
from . import performance as _performance
from . import sectors as _sectors
from . import grounding as _grounding
from . import guardrails as _guard  # 경계값·권고 기준표(판정 안정 장치)
from . import review_basis as _review_basis  # 지난 점검과 견줄 수 있는지(같은 선정 논리·확정 가정), 점검일(한국 시각)
from . import skills as _skills
from .analytics import (HOLDING_AGE_WINDOW, METRIC_NAMES, METRIC_SPECS, THRESHOLDS, adv_facts, adv_metric, age_view,
                        check_wording, compare, coverage_view, days_late_text, equity_book, filing_brief, filing_facts,
                        filing_lag_days, fmt_pct, holding_age, metric_spec, position_detail, quarters_between, screen_flags,
                        trailing_turnover, trend_row, ttm_view, window_summary, window_view)
from .evidence import EvidenceStore
from .grounding import check_texts, count_sentences
from .sec_client import SecAccessError
from .sources import DataSource


class ToolInputError(ValueError):
    """에이전트에게 그대로 돌려줄 입력 오류."""


# 가정(assumption)이 참조할 수 있는 측정 지표 — 공개 데이터로 코드가 계산 가능한 것만.
# 이름·단위·정의는 analytics.METRIC_SPECS 한 곳에서 관리한다(화면과 에이전트가 같은 정의를 본다).
_UNIT_HINT = {"%": "비율(0~1 소수)", "개": "개수", "건": "건수", "일": "일수", "분기": "분기 수", "여부": "여부(1 또는 0)",
              "": "공개 자료로 측정 불가"}
METRICS = {key: f"{spec['label']} — {_UNIT_HINT[spec['unit']]}. {spec['definition']}"
           for key, spec in METRIC_SPECS.items()
           if spec.get("selectable", True) and "manager" in spec.get("modes", ("manager",))}  # 펀드 모드 지표는 fund_review 가 고른다
# 비교 방식. '<'(미만)·'>'(초과)는 선정 논리가 그렇게 적었을 때만 쓴다('40% 미만'을 '40% 이하'로 바꾸면 40.0%가 충족이 된다)
OPS = ("<=", "<", ">=", ">", "between", "==", "none")
MAX_TREND_QUARTERS = 16


def judge(op: str, value, lo, hi=None) -> str:
    """측정값과 기준 → PASS / FAIL / NOT_MEASURABLE(기준·값이 없거나 비교 방식 none)."""
    if op == "none" or value is None or lo is None:
        return "NOT_MEASURABLE"
    if op == "<=":
        ok = value <= lo
    elif op == "<":
        ok = value < lo
    elif op == ">=":
        ok = value >= lo
    elif op == ">":
        ok = value > lo
    elif op == "==":
        ok = abs(value - lo) < 1e-9
    else:  # between
        ok = hi is not None and lo <= value <= hi
    return "PASS" if ok else "FAIL"


# 한 전략·위탁 계약의 운용 방식을 말하는 지표(종목 수, 집중도, 회전율, 보유 기간). 13F 는 운용사의 모든 전략·계좌를 합친 값이라
# 여러 전략을 운용하는 운용사에서는 이 값으로 한 전략의 약속을 판정할 수 없다(스킬의 '전략 단위 약속' 규칙).
STRATEGY_METRICS = ("n_equity_positions", "top10_weight", "max_position_weight", "turnover_ttm", "annualized_turnover",
                    "quarterly_turnover", "holding_age_quarters", "held_4q_share", "held_8q_share")
FAR_OUTSIDE = 2.0  # 운용사 전체 값이 기준의 이 배수 밖이면(상한의 2배 이상, 하한의 절반 이하) '크게 벗어남'으로 알린다


def far_outside(op: str, value, lo, hi=None) -> bool:
    """운용사 전체 13F 값이 기준에서 크게 벗어났는가(상한의 FAR_OUTSIDE 배 이상, 또는 하한의 1/FAR_OUTSIDE 이하)."""
    if value is None or lo is None:
        return False
    upper = hi if op == "between" else lo if op in ("<=", "<") else None
    lower = lo if op in (">=", ">", "between") else None
    if upper is not None and upper > 0 and value >= upper * FAR_OUTSIDE:
        return True
    return lower is not None and lower > 0 and value <= lower / FAR_OUTSIDE


SCOPE_NOTE = ("운용사 전체 13F 값이 기준에서 크게 벗어났다(상한의 두 배 이상이거나 하한의 절반 이하). 13F 는 운용사의 모든 전략·계좌를 "
              "합친 값이고, 이만큼 벗어난 값은 여러 전략이 합쳐졌다는 표시일 가능성이 크다. 이 가정이 한 전략이나 위탁 계약의 약속(종목 수, "
              "집중도, 회전율, 보유 기간)이면 이 값만으로는 그 약속을 판정할 수 없다. 가정을 '약화' 또는 '공개 자료로 확인 불가'로 두고 영향 "
              "크기를 낮추며, 이유를 밝히고 수탁은행 보유내역과 운용사 추가 질의로 넘긴다. 이 값 하나로 심층 점검을 권고하지 않는다. 브로셔에 "
              "전략이 하나뿐이라는 근거가 있으면 그대로 판정한다.")

# 가정 label(화면의 짧은 이름): 공백 포함 최대 LABEL_MAX 자. 14자 상한은 GPT 가 '1년 이상 보유 80% 이상'(15자) 같은 이름을 자주 넘겨
# 피할 수 있는 반려를 낳았다(2026-11-12). 화면의 이름표는 20자까지 한 줄에 들어가고(좁은 칸은 말줄임), 권하는 길이는 LABEL_TARGET 자 안팎이다.
LABEL_MAX = 20
LABEL_TARGET = 14
HEADLINE_MAX = 60  # 브리프 한 줄 결론 최대 글자 수
SUMMARY_MAX_SENTENCES = 4
_EVIDENCE_ID = re.compile(r"(?<![A-Za-z0-9])E\d+(?![A-Za-z0-9])")

# ---------------------------------------------------------------- 에이전트 설계: 제출 검증에 쓰는 값
# 가정 객체의 항목(submit_assumptions 의 양식과 같다). label·falsifier 는 따로 친절한 오류를 낸다.
ASSUMPTION_KEYS = ("id", "label", "statement", "metric", "operator", "threshold", "threshold_high", "importance",
                   "evidence_needed", "falsifier", "falsifiable_by")
FALSIFIABLE_BY = ("public_data", "manager_answer")  # 반증 관찰의 출처: 공개 공시 / 운용사 답변
# 선정 논리 편향 점검의 편향(값: 한국어 이름). CFA Institute bias-detection 의 분류를 선정 논리 글에 맞게 줄였다
# (출처·라이선스: diligent/skills/decomposing-selection-thesis/NOTICE.md).
BIAS_LABELS = {
    "confirmation": "확증 편향", "overconfidence": "과신", "representativeness": "대표성 편향",
    "anchoring": "기준점 편향", "availability": "가용성 편향", "status_quo": "현상 유지 편향",
    "illusion_of_control": "통제 착각", "framing": "틀 효과", "hindsight": "사후 확신 편향", "endowment": "보유 효과",
}
BIAS_FLAGS_MAX = 3
QUOTE_MIN = 4  # 편향 표시의 인용은 4자 이상
VERDICTS = ("UPHOLD", "DOWNGRADE", "DISMISS", "NEEDS_MORE", "REINSTATE")  # REINSTATE: 버린 신호를 되살림(새 값)
# 반대 측이 찾는 조사 에이전트의 추론 오류(출처: diligent/skills/red-teaming-13f-signals/NOTICE.md)
REASONING_FLAGS = {"NARRATIVE": "이야기 맞추기", "OVERCONFIDENCE": "과한 확신", "ANCHORING": "기준점 고정",
                   "PRO_FORMA": "형식적 처리"}
CHECK_REASONING, CHECK_DISCARDED = "⑧", "⑨"  # 반대 측 점검 항목: 추론 오류 점검, 버린 신호 재검토
STATUSES = ("HOLDS", "WEAKENED", "BROKEN", "UNVERIFIABLE")
STATUS_WORDS = {"HOLDS": "유지", "WEAKENED": "약화", "BROKEN": "훼손", "UNVERIFIABLE": "공개 자료로 확인 불가"}
FOLLOWUP_MAX = 12
FOLLOWUP_PRIORITIES = ("must", "should")
PROPOSED_MAX = 5  # 조사 에이전트가 직접 등록할 수 있는 신호 수
PROPOSED_TITLE_MAX = 80
# 반대 측에는 상태를 바꾸는 조회 도구(가정 점검 결과·후보 신호·조사 대상을 다시 쓰는 도구)를 주지 않는다
REDTEAM_EXCLUDED = ("search_manager", "evaluate_assumptions", "screen_signals")
# 반대 측 추가 조사 요청(NEEDS_MORE) → 브리프 전 추가 조사 단계(한 번). 조사 에이전트는 요청마다 다시 조회하거나(RECHECKED)
# 공개 자료로 답할 수 없는 이유를 남긴다(PUBLIC_DATA_UNAVAILABLE). 이 단계에서도 판정의 바탕(가정 점검 결과·후보 신호·조사 대상)을
# 다시 쓰는 도구는 쓰지 않는다(반대 측과 같은 읽기 전용 조회만).
FOLLOWUP_LOOKUPS_MAX = 4  # 추가 조사 단계에서 부를 수 있는 조회 수(실패한 조회 포함)
FOLLOWUP_OUTCOMES = ("RECHECKED", "PUBLIC_DATA_UNAVAILABLE")
FOLLOWUP_LABELS = ("SUPPORTS", "CONTRADICTS", "UNCERTAIN", "IRRELEVANT")
FOLLOWUP_BLOCKED = REDTEAM_EXCLUDED
NOT_LOOKUPS = ("consult_playbook", "previous_review", "propose_signal")  # 공시 자료를 조회하지 않는 도구(제출 도구도 조회가 아니다)
LABEL_WORDS = {"SUPPORTS": "뒷받침", "CONTRADICTS": "흔듦", "UNCERTAIN": "판단 보류", "IRRELEVANT": "무관"}
_ID_IN_TEXT = re.compile(r"(?<![A-Za-z0-9])[ASE]\d+(?![A-Za-z0-9])")  # A#·S#·E# 번호
_OPEN_Q = re.compile(r"무엇|무슨|어떻게|어떤|어느|왜|얼마|언제|누구|누가|몇|어디|아니면")  # 예·아니오로 끝나지 않는 질문의 표지
_UNMATCHED_REASON = {"no_citation": "이 항목에 인용한 근거가 없음", "label": "인용한 근거에 같은 값이 있지만 다른 항목의 값",
                     "absent": "근거 데이터에 없는 값"}

# 일반 신호 코드 → 같은 사실을 재는 가정 지표 (가정 이탈 신호 중복 방지용)
SIGNAL_METRICS = {
    "POSITION_COUNT_SHIFT": ("n_equity_positions",),
    "CONCENTRATION_UP": ("top10_weight",),
    "SINGLE_NAME_HEAVY": ("max_position_weight",),
    "TURNOVER_HIGH": ("quarterly_turnover", "annualized_turnover"),  # 한 분기 수치. 최근 4개 분기 회전율과는 다른 사실
    "AUM_DROP": ("equity_value_change_pct", "net_flow_ratio"),
    "AUM_SURGE": ("equity_value_change_pct", "net_flow_ratio"),
    "OPTIONS_USAGE": ("option_rows", "option_value_share"),
    "LATE_FILING": ("filing_days_late", "filing_lag_days"),
    "ADV_DISCLOSURES": ("adv_disclosures",),
    "NOT_SEC_REGISTERED": ("sec_registered",),
}
MANDATE_RULE_METRICS = {
    "allow_options": ("option_rows", "option_value_share"),
    "max_position_weight": ("max_position_weight",),
    "max_top10_weight": ("top10_weight",),
    "min_positions": ("n_equity_positions",),
    "max_positions": ("n_equity_positions",),
    "max_quarterly_turnover": ("quarterly_turnover", "annualized_turnover"),
}
# 공시 자체의 주의 사항(표지·정정·제출 기한)에서 나온 신호 → 근거에 분기 보유내역(공시)도 붙인다
FILING_SIGNALS = ("LATE_FILING", "AMENDED_FILING", "AMENDMENT_APPLIED", "CONFIDENTIAL_OMITTED", "TOTALS_MISMATCH",
                  "COMBINATION_REPORT", "OTHER_MANAGERS_INCLUDED")
FORM_ADV_DESCRIPTION = (
    "Form ADV Part 1의 공개 사실을 돌려준다: 최신 제출일과 제출 유형, 규제 기준 운용자산(일임·비일임)과 계좌 수, 직원 수와 투자 인력 수, "
    "별도 운용 계좌(펀드가 아닌 일임 계좌)의 차입·파생상품 거래 여부(Item 5.K), 징계 이력 질문(Item 11) 답변, 지배 주주·임원(Schedule A), "
    "분기말별 규제 기준 운용자산 추이와 1년 변화율. cik 를 주면 13F 포착 비율(그 분기 13F 주식 보유액 ÷ 그 분기말에 공개돼 있던 규제 기준 "
    "운용자산)도 계산한다(period 를 비우면 가장 최근 분기). 운용 규모가 안정적인가, 레버리지·파생상품을 쓰지 않는가, 징계 이력이 없는가, "
    "핵심 인력·지배 구조가 유지되는가를 확인할 때, 그리고 13F가 운용사 자산의 얼마를 보여 주는지 밝힐 때 부른다. 분석 기준 시점(as_of)이 "
    "있으면 그 뒤에 제출된 Part 1 문서는 쓰지 않는다. 과거 시점 값은 SEC가 매달 공개하는 등록 투자자문사 자료에서 고르며, 각 파일의 "
    "기준일(그 날짜까지 제출된 Form ADV가 반영된 날)이 as_of 이전인 파일만 쓴다.")
ADV_BROCHURE_DESCRIPTION = (
    "운용사가 고객에게 주는 설명서(Form ADV Part 2A 브로셔)와 핵심 인력 설명서(Part 2B)를 읽어 돌려준다: 브로셔 날짜·제출일, Item 2 중요 "
    "변경 사항(material changes) 발췌, Item 4 에 적힌 운용 규모(기준일·금액), Part 2B 에 실린 핵심 인력(이름·직함·출생 연도·입사 연도), "
    "1년 전에 공개돼 있던 판과 견준 인력 추가·제외(personnel_changes, key_person_departures)와 투자 전략(Item 8) 문구 유사도"
    "(strategy_similarity, 0~1, 1이면 같음), 1년 전 판의 운용 규모. 창업자·핵심 운용역이 그대로인가, 전략 설명이 바뀌었는가, 운용사가 스스로 "
    "밝힌 중요 변경이 있는가를 확인할 때 부른다. IAPD 가 매달 공개하는 브로셔 원문 묶음에서 읽으며(2025년 1월분부터), 분석 기준 시점(as_of)이 "
    "있으면 그날까지 제출된 판을 쓴다(point_in_time). Part 2B 는 SEC 제출 의무가 없어 싣지 않는 운용사가 많다(part2b_included=false): 그때 "
    "핵심 인력은 공개 자료로 확인할 수 없으니 운용사에 묻는다. Part 2B 에서 빠진 사람이 곧 퇴사한 사람은 아니다(역할 변경일 수 있다).")
FUND_SEARCH_DESCRIPTION = (
    "운용사 이름(브랜드)이나 펀드 이름·티커로 SEC 에 등록된 펀드 시리즈 후보를 찾는다: 시리즈 ID, 펀드 이름, 등록 법인, 클래스 티커. "
    "SEC 투자회사 시리즈·클래스 목록에서 이름으로 찾은 후보일 뿐 그 운용사가 운용한다는 보증은 없다: 이름이 비슷한 남의 펀드가 섞일 수 있고, "
    "다른 회사 이름을 단 위탁 운용 펀드는 나오지 않는다. 브로셔에 적힌 운용 펀드 이름과 대조해 고른다. 등록 펀드 자금 유출입을 보기 전에 "
    "부른다(자금 유출입 도구는 이 검색이 돌려준 시리즈만 받는다).")
FUND_FLOWS_DESCRIPTION = (
    "고른 등록 펀드(뮤추얼 펀드·ETF)의 Form N-PORT 공개분으로 분기별 순자산과 자금 유출입을 돌려준다: 판매(sales), 분배금 재투자"
    "(reinvestment), 환매(redemption), 순유출입(판매 + 재투자 − 환매), 순유출입 비율(순유출입 ÷ 직전 분기말 순자산), 재투자를 뺀 순유출입. "
    "quarters 는 펀드의 공시(회계) 분기, calendar_quarters 는 13F 와 같은 달력 분기로 다시 묶은 값이다(회계연도가 12월이 아니면 그 비율의 분모는 "
    "분기 시작 몇 달 전 순자산이며 ratio_base_date 에 적힌다). 13F 의 순매도가 고객 자금 유출 때문인지 가릴 때 부른다. 등록 펀드 한 개의 "
    "값이라 운용사의 별도 운용 계좌·사모펀드 자금 흐름은 보이지 않고 13F(운용사 전체)와 규모가 다르다. series 에는 펀드 후보 검색이 돌려준 "
    "시리즈 ID 를 넣고, 펀드가 전환·합병으로 시리즈가 바뀌었으면(예: 뮤추얼 펀드 → ETF) 쉼표로 이어 넣는다(최대 3개). 한 달 판매나 환매가 "
    "순자산의 25% 이상이면 합병·전환·대형 고객 이동일 수 있다는 메모가 붙는다. 분석 기준 시점(as_of)이 있으면 그날까지 SEC 가 접수한 공시만 "
    "쓴다(분기말 약 60일 뒤 공개). 가정 점검의 등록 펀드 순유출입 비율은 마지막으로 조회한 펀드로 잰다.")
# 가정의 기준 수치가 어디서 왔는지(코드가 붙이는 표시, _accept_assumptions): threshold_origin 은 thesis(선정 논리의 숫자) | mandate
# (위탁 가이드라인) | implied(여부·0 기준처럼 말로 정해진 조건) | proposed(선정 논리·가이드라인에 없어 가정 분해 단계가 제안한 값) |
# confirmed(담당자가 가정 점검 화면에서 확인·확정한 값), threshold_proposed 는 proposed 인지. 저장된 가정을 확정 가정으로 다시 불러올
# 때는 떼고 다시 계산한다. confirmed 는 담당자가 확정한 기록이라 다시 불러와도(일괄 다시 점검 등) 그대로 둔다.
ASSUMPTION_NOTES = ("threshold_origin", "threshold_proposed")
PROPOSED_TAG = "에이전트 제안 기준"
_LIST_MARK = re.compile(r"\(\s*\d{1,2}\s*\)|(?:^|(?<=\s))\d{1,2}[.)](?=\s)")  # '(1)', '1.' 같은 항목 번호
_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*[~∼〜\-–]\s*(\d+(?:\.\d+)?)\s*(%|퍼센트|프로|개|종목|건|일|분기|년)?")
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)\s*(%|퍼센트|프로|개|종목|건|일|분기|년)?")
# 운용사 검색(search_manager): 실데이터는 새 점검 화면의 자동완성과 같은 순서(diligent/search.py)로 찾는다
MANAGER_LOOKUPS = 8  # 13F 제출 건수를 다시 세는 후보 수(이름 검색 순서의 앞쪽부터)
NAME_MATCH = {0: "같은 이름", 1: "이름 앞부분 일치", 2: "글자 앞부분 일치", 3: "낱말마다 앞부분 일치", 4: "이름 안에 포함",
              5: "다른 이름으로 찾음"}
MANAGER_SEARCH_HINT = (
    "후보는 최근 13F 보유내역을 낸 법인(recent_13f_filer=true, 분석 기준 시점이 있으면 그 시점 기준) → 이름이 잘 맞는 순서다. 최근 13F를 "
    "낸 법인 가운데 담당자가 적은 이름에 맞는 법인을 고른다. 이름만 비슷한 개인·상장사·펀드나 최근 13F가 없는 법인(other_entities, "
    "latest_13f_period가 오래됨)은 고르지 않는다. best_match가 있으면 이름이 맞는 최근 13F 제출 법인이 하나뿐이라는 뜻이다. iapd_firms는 "
    "그 13F 제출 법인과 이어진 SEC 등록 투자자문사(cik가 같은 회사)이고, other_firms는 이름만 비슷한 다른 자문사다(같은 회사라는 근거가 "
    "없으면 쓰지 않는다). iapd_firms가 비어 있으면 그 13F 제출 법인과 이어진 등록 투자자문사를 찾지 못한 것이다. filings_13f는 원본 "
    "13F 보유내역 보고(13F-HR) 건수다(정정·통지는 세지 않는다).")
# 담당자가 법인을 정하지 않았는데(목록에서 고르지 않았고 이름으로도 하나로 정해지지 않음) 이름이 맞는 최근 13F 제출 법인이 여럿일 때
ENTITY_CHOICE_HINT = (
    "이름이 맞는 최근 13F 제출 법인이 여럿이고 담당자는 그 가운데 어느 법인인지 정하지 않았다. 하나를 골라 점검하지 않는다. 검색어를 바꿔 "
    "하나로 좁히는 것도 고르는 것이다. 후보 법인의 이름과 CIK를 한 문장으로 밝히고 조사를 멈춘다(판정을 내지 않는다). 담당자가 목록에서 "
    "법인을 골라 다시 시작해야 한다. 가정 수치 점검과 후보 신호 선별은 이 상태에서 받지 않는다.")
ENTITY_CHOICE_REFUSAL = (
    "담당자가 점검할 법인을 정하지 않았고, 이름이 맞는 최근 13F 제출 법인이 여럿입니다({names}). 하나를 골라 점검할 수 없습니다. 후보를 "
    "밝히고 조사를 멈추십시오(판정을 내지 않습니다). 담당자가 새 점검에서 목록에서 법인을 골라 다시 시작합니다.")


def _signal_metrics(sig: dict) -> tuple:
    if sig["code"] == "MANDATE_BREACH":
        return MANDATE_RULE_METRICS.get(sig["facts"].get("rule"), ())
    return SIGNAL_METRICS.get(sig["code"], ())


def _r(x, n=4):
    return None if x is None else round(float(x), n)


def _whole(x):
    """금액·주식 수: 소수점 아래가 없으면 정수로(예: 4163168.0 → 4163168)."""
    return int(x) if float(x).is_integer() else round(float(x), 4)


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict
    handler: Callable[[dict], dict]


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


S_INT = {"type": "integer"}
S_STR = {"type": "string"}
S_NUM = {"type": "number"}
S_IDS = {"type": "array", "items": {"type": "string"}}


# ---------------------------------------------------------------- 에이전트 설계: 제출 검증·에이전트 도구 보조 함수
def _signal_order(sid: str):
    return (len(sid), sid)


def _unmatched_text(u: dict) -> str:
    """수치 대조에서 맞지 않은 숫자 하나를 반려 사유 문장으로(인용 범위 대조 결과면 이유도 붙인다)."""
    text = f"{u.get('field')}의 '{u.get('text')}'"
    reason = u.get("reason")
    if reason == "uncited" and u.get("hint"):
        return text + f"(인용하지 않은 근거 {str(u['hint']).split(':')[0]}에 있는 값. 그 근거 ID도 인용)"
    if reason == "wrong_period" and u.get("note"):  # 같은 항목의 다른 분기 값: 어느 분기 값인지와 그 분기 값(grounding)
        return text + f"({u['note']})"
    return text + (f"({_UNMATCHED_REASON[reason]})" if reason in _UNMATCHED_REASON else "")


def _walk_values(v, nums: list, strs: list) -> None:
    """근거 data 속 수치와 '숫자가 든 문자열'(종목명 등)을 모은다."""
    if isinstance(v, bool) or v is None:
        return
    if isinstance(v, (int, float)):
        nums.append(float(v))
    elif isinstance(v, str):
        if len(v) >= 4 and any(ch.isdigit() for ch in v):
            strs.append(v)
    elif isinstance(v, dict):
        for x in v.values():
            _walk_values(x, nums, strs)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _walk_values(x, nums, strs)


def _num_in(v: float, pool: list[float]) -> bool:
    """신호 등록의 사실 값이 근거 수치와 같은가(반올림 차이, 비율을 %로 쓴 값까지)."""
    for p in pool:
        if abs(v - p) <= max(1e-9, 5e-4 * abs(p)):
            return True
        if abs(p) <= 10 and abs(v - p * 100) <= max(0.051, 5e-3 * abs(p * 100)):
            return True
    return False


def _text_numbers(text) -> list[tuple[float, str]]:
    """선정 논리 글의 숫자와 단위: [(값, 단위)]. 항목 번호('(1)', '1.')는 빼고, 범위('15~25개', '10~20%')는 두 끝에 같은 단위를
    붙인다. '절반'·'과반'은 50%로 본다."""
    s = _LIST_MARK.sub(" ", str(text or ""))
    out: list[tuple[float, str]] = []
    for m in _RANGE.finditer(s):
        out += [(float(m.group(1)), m.group(3) or ""), (float(m.group(2)), m.group(3) or "")]
    for m in _NUMBER.finditer(_RANGE.sub(" ", s)):
        out.append((float(m.group(1)), m.group(2) or ""))
    if re.search(r"절반|과반", s):
        out.append((50.0, "%"))
    return out


def _number_in_text(v: float, unit: str, nums: list[tuple[float, str]]) -> bool:
    """기준값 v(지표 단위 unit)가 글의 숫자 가운데 있는가. 비율(%) 지표는 '20%'처럼 퍼센트로 적힌 숫자만, 개수·일수는 단위가 맞거나
    없는 숫자, 분기는 '8분기'나 '2년'(×4)."""
    for n, u in nums:
        if unit == "%" and u in ("%", "퍼센트", "프로") and abs(abs(v) * 100 - n) < 0.051:
            return True
        if unit in ("개", "건") and u in ("개", "종목", "건", "") and abs(v - n) < 1e-9:
            return True
        if unit == "일" and u in ("일", "") and abs(v - n) < 1e-9:
            return True
        if unit == "분기" and ((u == "분기" and abs(v - n) < 1e-9) or (u == "년" and abs(v - n * 4) < 1e-9)):
            return True
    return False


# 선정 논리에서 기준 숫자 바로 뒤의 비교 낱말 → 비교 방식. '넘지 않는다'·'이내'·'까지'는 이하, '아래'는 미만으로 읽는다.
_OP_WORDS = (("<", r"미만|아래"), (">", r"초과"), ("<=", r"이하|이내|까지|넘지\s*않|넘기지\s*않"), (">=", r"이상"))
_OP_NAMES = {"<": "미만", ">": "초과", "<=": "이하", ">=": "이상"}
_STATED = re.compile(r"(\d+(?:\.\d+)?)\s*(%|퍼센트|프로|개|종목|건|일|분기|년)?\s*(?:를|을|이|가|은|는|로|으로|에|의)?\s*"
                     r"(" + "|".join(w for _, w in _OP_WORDS) + r")")


def stated_operator(text, v: float, unit: str) -> str | None:
    """선정 논리 글이 기준값 v(지표 단위 unit) 바로 뒤에 붙인 비교 낱말의 비교 방식('<', '<=', '>', '>='). 그 숫자에 비교 낱말이
    없거나 서로 다른 낱말이 붙어 있으면 None."""
    found = set()
    for m in _STATED.finditer(str(text or "")):
        n, u, word = float(m.group(1)), m.group(2) or "", m.group(3)
        if not _number_in_text(v, unit, [(n, u)]) and not (unit in ("개", "건", "일") and u == "" and abs(v - n) < 1e-9):
            continue
        found.add(next(op for op, pat in _OP_WORDS if re.fullmatch(pat, word)))
    return found.pop() if len(found) == 1 else None


def _same_criterion(asm: dict, previous: list[dict]) -> dict | None:
    """지난 점검의 가정 가운데 이번 가정과 같은 기준(같은 지표·비교 방식·기준값, 측정 불가면 같은 이름)인 것."""
    for p in previous:
        if asm["metric"] != "qualitative":
            if (p.get("metric"), p.get("operator"), p.get("threshold"), p.get("threshold_high")) == (
                    asm["metric"], asm["operator"], asm.get("threshold"), asm.get("threshold_high")):
                return p
        elif p.get("metric") == "qualitative" and p.get("label") == asm.get("label"):
            return p
    return None


def _review_date(r: dict) -> date | None:
    """저장된 실행의 기준일: 과거 시점 분석이면 그 시점, 아니면 실행일(한국 시각)."""
    s = _review_basis.review_day((r.get("input") or {}).get("as_of"), r.get("created_at"))
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def _not_comparable_payload(r: dict, reason: str) -> dict:
    """지난 점검이 있지만 선정 논리(또는 확정한 가정)가 달라 견주지 않을 때의 요약: 그 점검이 언제였는지만 싣는다(권고·가정 상태는
    다른 선정 논리로 낸 것이라 싣지 않는다)."""
    focus = r.get("focus") or {}
    return {"run_id": r.get("run_id"), "reviewed_on": _review_basis.kst_day(r.get("created_at")),
            "as_of": (r.get("input") or {}).get("as_of"), "period_old": focus.get("period_old"),
            "period_new": focus.get("period_new"), "recommendation": None, "comparable": False, "reason": reason,
            "message": _review_basis.NOT_COMPARABLE[reason], "assumptions": [], "open_questions": []}


def _previous_payload(r: dict) -> dict:
    """저장된 실행 결과 → 지난 점검 요약(점검일, 비교 분기, 가정별 상태, 답을 받지 못한 추가 질의)."""
    brief, focus = r.get("brief") or {}, r.get("focus") or {}
    status = {s.get("assumption_id"): s for s in brief.get("assumption_status") or []}
    assumptions = [{"id": x.get("id"), "label": x.get("label"), "metric": x.get("metric"), "operator": x.get("operator"),
                    "threshold": x.get("threshold"), "threshold_high": x.get("threshold_high"),
                    "status": (status.get(x.get("id")) or {}).get("status"),
                    "summary": (status.get(x.get("id")) or {}).get("summary")} for x in r.get("assumptions") or []]
    questions = [{"question": q.get("question"), "assumption_id": q.get("assumption_id") or None,
                  "signal_id": q.get("signal_id") or None, "priority": q.get("priority")}
                 for q in brief.get("ddq_questions") or [] if not q.get("catch_all")]
    overall = brief.get("overall") or {}
    return {"run_id": r.get("run_id"), "reviewed_on": _review_basis.kst_day(r.get("created_at")),
            "as_of": (r.get("input") or {}).get("as_of"), "period_old": focus.get("period_old"),
            "period_new": focus.get("period_new"), "recommendation": overall.get("recommendation"),
            "headline": overall.get("headline"), "comparable": True, "assumptions": assumptions, "open_questions": questions}


@dataclass
class Investigation:
    LAG_COMPANION_ON = True  # 운용 규모 가정에 13F 누적 순매매를 보조 지표로 붙인다(운용사 점검만. 펀드·계좌 점검은 끈다)

    source: DataSource
    manager_query: str
    thesis: str
    as_of: date | None = None
    mandate: dict = field(default_factory=dict)
    store: EvidenceStore = None  # type: ignore[assignment]
    assumptions: list[dict] = field(default_factory=list)
    signals: dict[str, dict] = field(default_factory=dict)
    checks: list[dict] = field(default_factory=list)
    assessment: dict | None = None
    verdicts: dict | None = None
    brief: dict | None = None
    grounding: dict | None = None
    brief_attempts: int = 0
    focus: dict = field(default_factory=dict)  # 조사 에이전트가 판정에 쓴 운용사·분기
    _filings: dict = field(default_factory=dict)
    _holdings: dict = field(default_factory=dict)
    _cmp: dict = field(default_factory=dict)
    _profiles: dict = field(default_factory=dict)
    _raw: dict = field(default_factory=dict)  # 근거로 따로 등록하지 않는 분기 비교(여러 분기 계산용)
    _covers: dict = field(default_factory=dict)
    _ages: dict = field(default_factory=dict)
    _advs: dict = field(default_factory=dict)
    _adv_src: dict = field(default_factory=dict)
    _brochures: dict = field(default_factory=dict)  # CRD → (브로셔 근거 data, 근거 ID)
    _funds: dict = field(default_factory=dict)  # (시리즈 키, 분기 수) → (등록 펀드 자금 유출입 근거 data, 근거 ID)
    _fund_known: set = field(default_factory=set)  # 펀드 후보 검색이 돌려준 시리즈 ID·클래스 ID·티커(대문자)
    _fund_focus: tuple = ()  # 마지막으로 조회한 펀드(시리즈 키, 분기 수): 가정 점검의 등록 펀드 순유출입 비율에 쓴다
    _perf: dict = field(default_factory=dict)  # 보유 종목 기준 성과: 분기 계산, 종목 업종, 벤치마크(performance 도구)
    # ---- 에이전트 설계(하네스·제출 도구·에이전트 도구가 쓴다)
    runs_dirs: tuple = ()  # 지난 점검을 찾을 실행 기록 폴더들. 비어 있으면 지난 점검을 찾지 않는다
    manager_hint: dict = field(default_factory=dict)  # 담당자가 자동완성 후보에서 고른 법인 번호 {"cik": int, "crd": int}
    assumptions_source: dict = field(default_factory=lambda: {"kind": "decomposed"})
    thesis_bias_flags: list[dict] = field(default_factory=list)  # 선정 논리 편향 표시
    plans: list[dict] = field(default_factory=list)  # 에이전트가 말한 조사·검증 계획과 계획 변경(하네스가 기록)
    playbook_log: list[dict] = field(default_factory=list)  # 참고 자료를 읽은 기록
    previous: dict | None = None  # 조사 에이전트가 확인한 지난 점검 요약
    # 반대 측 추가 조사 요청과 그 처리(요청, 이 단계의 조회, 신호별로 다시 정한 판정). 요청이 없던 실행은 None
    followup: dict | None = None
    _followup_open: bool = False  # 추가 조사 단계가 열려 있는 동안 True(하네스가 열고 닫는다)
    _followup_known: set = field(default_factory=set)  # 추가 조사 단계를 시작할 때 이미 있던 근거 ID
    _known_ids: dict = field(default_factory=lambda: {"cik": set(), "crd": set()})  # 이번 실행에서 도구가 돌려준 법인 번호
    _previous_cache: dict = field(default_factory=dict)
    # 담당자가 법인을 정하지 않았는데 운용사 검색에서 이름이 맞는 최근 13F 제출 법인이 여럿 나왔으면 그 후보 [{cik, name}]
    entity_choice: list = field(default_factory=list)

    def __post_init__(self):
        if self.store is None:
            self.store = EvidenceStore(synthetic=self.source.synthetic)

    # ------------------------------------------------------------------ data
    def _quarters(self, cik: int) -> dict:
        if cik not in self._filings:
            fs = edgar.filter_as_of(self.source.list_13f_filings(cik), self.as_of)
            self._filings[cik] = edgar.select_quarter_filings(fs)
        return self._filings[cik]

    def _filing(self, cik: int, period: str):
        q = self._quarters(cik)
        if period not in q or q[period]["original"] is None:
            raise ToolInputError(f"{period} 분기 13F 보유내역 공시가 없습니다(분석 기준 시점 이전 접수분 기준). "
                                 "13F 제출 이력에서 분기를 확인하세요.")
        return q[period]["original"]

    def _periods(self, cik: int) -> list[str]:
        """원본 13F-HR이 있는 분기(오래된 순, as_of 이전 접수분)."""
        return sorted(p for p, i in self._quarters(cik).items() if i["original"])

    def _holdings_ev(self, cik: int, period: str):
        """정정 공시를 반영한 분기 보유내역(as_of 시점에 공개돼 있던 공시만)과 그 근거 ID."""
        k = (cik, period)
        if k not in self._holdings:
            original = self._filing(cik, period)
            try:
                h = self.source.get_quarter_holdings(self._quarters(cik)[period], self.as_of)
            except ValueError as e:  # 기준 공시가 없거나 보유내역 표가 없는 공시
                raise ToolInputError(f"{period} 분기 13F 보유내역을 읽을 수 없습니다: {e}") from e
            data, extra = filing_facts(h, period, original)
            eid = self.store.add(
                "filing", f"{period} 분기 13F 보유내역", data, type="filing",
                display={"top_holdings": _top_holdings(h), "options": _options(h, limit=50), **extra},
                url=h.filing.index_url if not self.source.synthetic else h.source_url,
                fetched_at=h.fetched_at, key=f"13f:{cik}:{period}",
            )
            self._holdings[k] = (h, eid)
        return self._holdings[k]

    def _raw_compare(self, cik: int, old: str, new: str) -> dict:
        """두 분기 비교(근거로 따로 등록하지 않음). 여러 분기 계산에 쓴다."""
        k = (cik, old, new)
        if k not in self._raw:
            self._raw[k] = compare(self._holdings_ev(cik, old)[0], self._holdings_ev(cik, new)[0])
        return self._raw[k]

    def _ttm(self, cik: int, period: str) -> tuple[dict | None, list[str]]:
        """period 로 끝나는 최근 4개 분기 회전율과 계산에 쓴 공시 근거 ID. 이어지는 다섯 분기말이 없으면 None."""
        ps = self._periods(cik)
        i = ps.index(period) if period in ps else -1
        window = ps[i - 4:i + 1] if i >= 4 else []
        if not window or any(quarters_between(a, b) != 1 for a, b in zip(window, window[1:])):
            return None, []
        try:
            cmps = [self._raw_compare(cik, a, b) for a, b in zip(window, window[1:])]
        except ToolInputError:
            return None, []
        return trailing_turnover(cmps), [self._holdings_ev(cik, p)[1] for p in window]

    def _net_trade_4q(self, cik: int, period: str) -> tuple[dict | None, list[str]]:
        """period 로 끝나는 최근 4개 분기 누적 순매매 비율(Σ매매 효과 ÷ 4개 분기 전 분기말 주식 보유액)과 계산에 쓴 공시 근거 ID.
        이어지는 다섯 분기말이 없으면 None. 운용 규모 안정 가정의 보조 지표로 쓴다(diligent/guardrails.py 3번)."""
        ps = self._periods(cik)
        i = ps.index(period) if period in ps else -1
        window = ps[i - 4:i + 1] if i >= 4 else []
        if not window or any(quarters_between(a, b) != 1 for a, b in zip(window, window[1:])):
            return None, []
        try:
            w = window_summary([self._raw_compare(cik, a, b) for a, b in zip(window, window[1:])])
        except ToolInputError:
            return None, []
        if not w or not w["equity_value_start_usd"]:
            return None, []
        ratio = round(w["trade_effect_usd"] / w["equity_value_start_usd"], 4)
        level = _guard.lag_level(ratio)
        return ({"metric": _guard.LAG_COMPANION, "metric_label": _guard.LAG_COMPANION_LABEL, "value": ratio,
                 "value_text": fmt_pct(ratio), "level": level, "watch_threshold": _guard.LAG_WATCH,
                 "criterion_text": f"{fmt_pct(_guard.LAG_WATCH)} 이하이면 유지로 쓰지 않음",
                 "period_start": w["period_start"], "period_end": w["period_end"],
                 "trade_effect_usd": round(w["trade_effect_usd"]),
                 "equity_value_start_usd": round(w["equity_value_start_usd"]),
                 "net_selling_quarters": w["net_selling_quarters"]},
                [self._holdings_ev(cik, p)[1] for p in window])

    def _holding_age(self, cik: int, period: str) -> tuple[dict | None, list[str]]:
        """period 로 끝나는 최근 13개 분기말(빠짐없이 이어지는 만큼) 보유 기간과 계산에 쓴 공시 근거 ID."""
        k = (cik, period)
        if k not in self._ages:
            ps = [p for p in self._periods(cik) if p <= period]
            chain = ps[-1:] if ps and ps[-1] == period else []
            for p in reversed(ps[:-1]):
                if len(chain) >= HOLDING_AGE_WINDOW or quarters_between(p, chain[0]) != 1:
                    break
                chain.insert(0, p)
            loaded = [self._holdings_ev(cik, p) for p in chain]
            self._ages[k] = (holding_age([h for h, _ in loaded]), [e for _, e in loaded])
        return self._ages[k]

    def _age_ev(self, cik: int, period: str):
        """보유 기간(가정 점검용) 근거."""
        age, eids = self._holding_age(cik, period)
        data, rows = age_view(age)
        if data is None:
            return None, None
        eid = self.store.add("computed", f"최근 {data['quarter_ends']}개 분기말 보유 기간", data, type="trend",
                             display={"holding_age_positions": rows}, derived_from=eids, key=f"age:{cik}:{period}")
        return data, eid

    def _compare(self, cik: int, old: str, new: str):
        if old >= new:
            raise ToolInputError("비교의 이전 분기는 최신 분기보다 앞서야 합니다.")
        k = (cik, old, new)
        if k not in self._cmp:
            (ho, eo), (hn, en) = self._holdings_ev(cik, old), self._holdings_ev(cik, new)
            c = self._raw_compare(cik, old, new)
            view = _cmp_view(c)
            view["option_positions_old"] = _options(ho)
            view["option_positions_new"] = _options(hn)
            ttm, ttm_eids = self._ttm(cik, new)
            view["turnover_ttm"] = ttm_view(ttm)
            view["turnover_note"] = (
                "quarterly_turnover 는 이 한 분기의 회전율, annualized_turnover 는 그 4배인 참고 수치(연간 회전율이 아님)다. "
                "연간 회전율은 turnover_ttm(최근 4개 분기 매수·매도 합계 중 작은 쪽 ÷ 다섯 분기말 평균 보유액)으로 본다."
                + ("" if ttm else " 이어지는 다섯 분기말 보유내역이 없어 turnover_ttm 은 잴 수 없다."))
            view["filings"] = {"old": filing_brief(self.store.get(eo).data), "new": filing_brief(self.store.get(en).data)}
            derived = [eo, en] + [e for e in ttm_eids if e not in (eo, en)]
            eid = self.store.add("computed", f"{old} → {new} 분기 비교", view, type="compare",
                                 display=_cmp_display(c), derived_from=derived, key=f"cmp:{cik}:{old}:{new}")
            self._cmp[k] = (c, view, eid)
        return self._cmp[k]

    def _adv(self, crd: int, cik: int | None = None, period: str | None = None):
        """Form ADV Part 1 사실과 분기말 시점 규제 기준 운용자산(+ CIK가 있으면 13F 포착 비율) 근거."""
        if cik is not None and period is None:
            ps = self._periods(cik)
            period = ps[-1] if ps else None
        k = (crd, cik, period)
        if k not in self._advs:
            if crd not in self._adv_src:
                load_notes: list[str] = []
                try:
                    part = self.source.get_adv_part1(crd, self.as_of)
                except SecAccessError as e:  # 오프라인 캐시에 없거나 받지 못함 → 월간 자료만으로 진행
                    part = None
                    load_notes.append(f"Form ADV Part 1 문서를 받지 못함: {e}")
                try:
                    history = self.source.adv_history(crd, as_of=self.as_of)
                except SecAccessError as e:
                    history = []
                    load_notes.append(f"SEC 월간 투자자문사 자료를 받지 못함: {e}")
                self._adv_src[crd] = (part, history, load_notes)
            part, history, load_notes = self._adv_src[crd]
            coverage, derived = None, []
            if cik is not None and period is not None:
                h, feid = self._holdings_ev(cik, period)
                snap = next((s for s in history if s.requested_date == period), None)
                if snap is None:
                    try:
                        snap = next(iter(self.source.adv_history(crd, [period], as_of=self.as_of)), None)
                    except SecAccessError:
                        snap = None
                coverage = coverage_view(period, sum(a.value_usd for a in equity_book(h.positions).values()), snap)
                derived.append(feid)
            data, display = adv_facts(part, history, crd=crd, as_of=str(self.as_of) if self.as_of else None,
                                      coverage=coverage)
            data["notes"] = load_notes + data["notes"]
            data["point_in_time"] = True
            latest = next((s for s in reversed(history) if s.in_file), None)
            use_part = part is not None and part.filing_date is not None
            eid = self.store.add(
                "adviser", f"Form ADV 등록 사항: {data['name']}" if data["name"] else "Form ADV 등록 사항", data,
                type="adv", display=display,
                url=part.source_url if use_part else (latest.source_url if latest else None),
                fetched_at=part.fetched_at if use_part else (latest.fetched_at if latest else None),
                derived_from=derived, key=f"adv:{crd}:{cik}:{period}")
            self._advs[k] = (data, eid)
        return self._advs[k]

    def _profile(self, crd: int):
        if crd not in self._profiles:
            p = self.source.get_firm_profile(crd)
            url, fetched = p.public_url, p.fetched_at
            if self.as_of:
                p, url, fetched = self._profile_as_of(p, crd)
            data = {"crd": crd, "name": p.name, "sec_registered": None if p.sec_registered is None else int(p.sec_registered),
                    "adv_filing_date": p.adv_filing_date, "latest_brochure_date": p.latest_brochure_date,
                    "adv_disclosures": None if p.has_disclosures is None else int(p.has_disclosures),
                    "point_in_time": bool(self.as_of)}
            eid = self.store.add("adviser", f"투자자문사 등록 정보: {p.name}", data, type="adviser",
                                 url=url, fetched_at=fetched, key=f"iapd:{crd}")
            self._profiles[crd] = (p, data, eid)
        return self._profiles[crd]

    def _profile_as_of(self, p, crd: int):
        """과거 시점 분석: IAPD 는 조회일 현재 값만 주므로 등록 여부·징계 공시 여부·최근 Form ADV 제출일을 as_of 시점의 SEC 월간
        투자자문사 자료(그 날짜까지 제출된 Form ADV 가 반영된 파일)로 바꾼다. 징계 공시 여부는 그 파일의 Item 11(징계 이력 질문)에
        '예'가 있는지다. 그 시점 자료를 받지 못하면 값을 비운다(조회일 현재 값을 쓰면 기준 시점 뒤의 사건이 섞인다).
        브로셔 제출일은 as_of 뒤면 비운다(그 시점 브로셔는 adv_brochure 가 따로 찾는다)."""
        from dataclasses import replace
        day = self.as_of.isoformat() if hasattr(self.as_of, "isoformat") else str(self.as_of)
        try:
            snap = next(iter(self.source.adv_history(crd, [day], as_of=self.as_of)), None)
        except SecAccessError:
            snap = None
        if snap is not None and not snap.in_file and not snap.file_date:
            snap = None  # 그 시점 파일을 찾지 못함(등록 여부를 '아님'으로 읽지 않는다)
        brochure_day = p.latest_brochure_date if p.latest_brochure_date and p.latest_brochure_date <= day else None
        if snap is None:
            q = replace(p, sec_registered=None, has_disclosures=None, adv_filing_date=None, latest_brochure_date=brochure_day)
            return q, p.public_url, p.fetched_at
        disclosures = None if not snap.in_file or snap.item11_yes is None else bool(snap.item11_yes)
        q = replace(p, sec_registered=bool(snap.in_file), has_disclosures=disclosures,
                    adv_filing_date=snap.adv_filing_date if snap.in_file else None, latest_brochure_date=brochure_day)
        return q, snap.source_url or p.public_url, snap.fetched_at or p.fetched_at

    # ------------------------------------------------------------------ 보유 종목 기준 성과(diligent/performance.py)
    def _perf_sectors(self, cusips: list[str]):
        """종목코드 → 업종(SectorMap). 이번 실행에서 이미 조회한 종목은 다시 묻지 않는다."""
        st = self._perf.setdefault("sec", {"infos": {}, "sources": {}, "notes": [], "stats": {}})
        want = sorted({c for c in cusips if c not in st["infos"]})
        if want:
            try:
                got = self.source.security_info(want)
            except Exception as e:  # noqa: BLE001 - 업종을 못 찾아도 수익률 계산은 한다(모두 '분류 불가'로)
                got = _sectors.unclassified_map(want, f"업종 자료를 조회하지 못함({type(e).__name__})")
            st["infos"].update(got.securities)
            st["sources"].update({s["name"]: s for s in got.sources})
            st["notes"] += [n for n in got.notes if n not in st["notes"]]
            st["stats"] = dict(got.stats)
        infos = {c: st["infos"][c] for c in cusips if c in st["infos"]}
        reasons = {i.reason for i in infos.values() if i.reason}
        notes = [n for n in st["notes"] if any(r and r in n for r in reasons)]
        return _sectors.SectorMap(infos, sources=list(st["sources"].values()), notes=notes, stats=dict(st["stats"]))

    def _perf_bench(self) -> dict:
        """벤치마크 지수 ETF 의 N-PORT 분기 총수익률(이번 실행에서 한 번 읽는다). 없으면 available=False."""
        if "bench" not in self._perf:
            self._perf["bench"] = _performance.load_benchmark(self.source, self.as_of)
        return self._perf["bench"]

    def _perf_quarter(self, cik: int, old: str, new: str) -> tuple[dict, object]:
        """두 분기의 보유 종목 기준 수익률 계산(근거로 따로 등록하지 않음). 여러 분기 계산에도 쓴다."""
        k = ("q", cik, old, new)
        if k not in self._perf:
            ho, hn = self._holdings_ev(cik, old)[0], self._holdings_ev(cik, new)[0]
            smap = self._perf_sectors(sorted(set(equity_book(ho.positions)) | set(equity_book(hn.positions))))
            raw = _performance.quarter_performance(ho, hn, cmp=self._raw_compare(cik, old, new), sectors=smap)
            raw["benchmark"] = _performance.benchmark_quarter(self._perf_bench(), old, new)
            self._perf[k] = (raw, smap)
        return self._perf[k]

    def _performance_ev(self, cik: int, old: str, new: str) -> tuple[dict, str]:
        """보유 종목 기준 분기 수익률(추정) 근거 → (data, 근거 ID)."""
        k = ("ev", cik, old, new)
        if k not in self._perf:
            raw, smap = self._perf_quarter(cik, old, new)
            data, display = _performance.performance_view(raw, sector_map=smap, benchmark=raw["benchmark"],
                                                          bench_meta=self._perf_bench(),
                                                          as_of=str(self.as_of) if self.as_of else None)
            eid = self.store.add("computed", f"{old} → {new} 보유 종목 기준 수익률(추정)", data, type="performance",
                                 display=display, derived_from=[self._holdings_ev(cik, p)[1] for p in (old, new)],
                                 key=f"perf:{cik}:{old}:{new}")
            self._perf[k] = (data, eid)
        return self._perf[k]

    def _prev_quarter(self, cik: int, period: str) -> str | None:
        """period 바로 앞 분기(13F 원본이 있고 한 분기 차이일 때만)."""
        ps = self._periods(cik)
        i = ps.index(period) if period in ps else -1
        return ps[i - 1] if i > 0 and quarters_between(ps[i - 1], period) == 1 else None

    # ------------------------------------------------------------------ tools
    def search_manager(self, a: dict) -> dict:
        name = " ".join(str(a.get("name") or "").split())
        if not name:
            raise ToolInputError("찾을 운용사 이름이 비어 있습니다. 영문 운용사 이름을 넣으세요.")
        ranked = self._ranked_search(name)
        if ranked is None:  # 가상 데이터·시험용 소스: 소스의 이름 검색 첫 쪽(예전 방식)
            ents = []
            for e in self.source.search_entities(name)[:6]:
                fs = edgar.filter_as_of(self.source.list_13f_filings(e.cik), self.as_of)
                ents.append({"cik": e.cik, "name": e.name, "filings_13f": sum(1 for f in fs if f.form == "13F-HR")})
            firms = [{"crd": f.crd, "name": f.name, "sec_number": f.sec_number, "scope": f.scope}
                     for f in self.source.search_firms(name)[:5]]
            data = {"edgar_entities": ents, "iapd_firms": firms}
            hint = "13F를 실제로 제출하는 법인(filings_13f>0)과 IAPD 등록 법인을 이름으로 매칭하세요."
        else:
            data, hint = self._ranked_view(name, ranked), MANAGER_SEARCH_HINT
        eid = self.store.add("search", f"운용사 검색: {name}", data, type="manager_search", key=f"search:{name.lower()}")
        out = {"evidence_id": eid, **data, "hint": hint}
        if ranked is not None and not (self.manager_hint or {}).get("cik") and self._ambiguous(ranked, data):
            # 담당자가 법인을 정하지 않았고 이름이 맞는 최근 13F 제출 법인이 여럿: 에이전트가 하나를 고르지 않는다(근거에는 남기지 않는다)
            recent = [{"cik": r["cik"], "name": r["name"]} for r in data["edgar_entities"] if r.get("recent_13f_filer")]
            for r in recent:
                if all(x["cik"] != r["cik"] for x in self.entity_choice):
                    self.entity_choice.append(r)
            out["entity_choice_required"] = True
            out["hint"] = ENTITY_CHOICE_HINT + " " + hint
        return out

    @staticmethod
    def _ambiguous(ranked: dict, data: dict) -> bool:
        """이름이 맞는 최근 13F 제출 법인이 둘 이상이고 하나로 정해지지 않았는가(diligent/resolve.py 의 ambiguous 와 같은 규칙)."""
        from . import resolve as _resolve

        recent = [r for r in data.get("edgar_entities") or [] if r.get("recent_13f_filer")]
        return len(recent) >= 2 and "best_match" not in data and _resolve.from_search(ranked)["status"] == "ambiguous"

    def _require_entity(self, cik: int) -> None:
        """담당자가 법인을 정하지 않았는데 이름이 맞는 최근 13F 제출 법인이 여럿이면 판정에 쓰는 도구를 받지 않는다."""
        if self.entity_choice and not (self.manager_hint or {}).get("cik"):
            names = " · ".join(f"{x['name']}(CIK {x['cik']})" for x in self.entity_choice[:5])
            raise ToolInputError(ENTITY_CHOICE_REFUSAL.format(names=names))

    def filer_name(self, cik: int) -> str | None:
        """13F 제출 법인의 이름(EDGAR): 이번 실행의 운용사 검색 결과 → 이름으로 정한 법인 → 소스의 공시 목록. 모르면 None."""
        for e in list(self.store._items.values()):  # store.all() 은 근거 전체를 복사한다(보유내역이 크다)
            if e.type != "manager_search" or not isinstance(e.data, dict):
                continue
            d = e.data
            for r in [d.get("best_match") or {}, *(d.get("edgar_entities") or []), *(d.get("other_entities") or [])]:
                if isinstance(r, dict) and str(r.get("cik")) == str(cik) and r.get("name"):
                    return " ".join(str(r["name"]).split())
        hint = self.manager_hint or {}
        if str(hint.get("cik")) == str(cik) and hint.get("name"):
            return str(hint["name"])
        client = getattr(self.source, "client", None)
        if client is not None and hasattr(client, "get"):
            try:
                name = edgar.get_submissions(client, int(cik)).get("name")
                return " ".join(str(name).split()) if name else None
            except Exception:  # noqa: BLE001 - 이름은 화면용 부가 정보다
                return None
        return None

    def _ranked_search(self, name: str) -> dict | None:
        """새 점검 화면의 자동완성과 같은 순서로 찾은 후보(diligent/search.py: 최근 13F 제출 법인 → SEC 등록 투자자문사 → 그 밖, 묶음
        안에서는 이름이 잘 맞는 순). 실데이터(SecSource)가 아니거나 검색이 실패하면 None(소스의 이름 검색으로 찾는다)."""
        from .sources import SecSource

        if not isinstance(self.source, SecSource):
            return None
        from . import search as _search

        try:
            out = _search.search(name, _search.LIMIT_MAX)
            if out.get("pending"):  # 후보의 13F 요약·EDGAR 이름 검색을 뒤에서 받는 중: 잠깐 뒤 한 번 더(색인과 순서는 그대로)
                time.sleep(1.5)
                out = _search.search(name, _search.LIMIT_MAX)
        except Exception:  # noqa: BLE001 - 검색 서비스를 쓰지 못하면 예전 방식으로 찾는다
            return None
        return out if out.get("candidates") else None  # 후보가 하나도 없으면 소스의 이름 검색으로 한 번 더 찾는다

    def _ranked_view(self, name: str, out: dict) -> dict:
        """검색 후보 → 도구 결과. 13F 건수·최근 분기는 이번 실행의 소스로 다시 센다(분석 기준 시점 as_of 이전 접수분). 최근 13F 를 낸
        법인(as_of 가 있으면 그 시점 기준)이 있으면 edgar_entities 는 그 법인들만, 이름만 비슷한 법인은 other_entities 로 나눈다.
        iapd_firms 는 그 13F 제출 법인과 이어진 SEC 등록 투자자문사만, 이름만 비슷한 자문사는 other_firms 로 둔다."""
        from . import resolve as _resolve
        from .search import STALE_QUARTERS, Name, expected_period, match_level, registration

        cands = [c for c in out.get("candidates") or [] if isinstance(c, dict)]
        due = expected_period(self.as_of or date.today())
        rows: list[dict] = []
        for c in [c for c in cands if c.get("cik")][:MANAGER_LOOKUPS]:
            cik = int(c["cik"])
            try:  # 13F 를 한 번도 내지 않았다고 확인된 법인(개인·일반 회사 등)은 공시 목록을 다시 받지 않는다
                fs = [] if c.get("status") == "no_13f" else edgar.filter_as_of(self.source.list_13f_filings(cik), self.as_of)
            except SecAccessError:
                fs = None  # 공시 목록을 받지 못함: 건수 미확인
            periods = sorted(f.period for f in fs or [] if f.form == "13F-HR" and f.period)
            latest = periods[-1] if periods else None
            # 원본 보유내역 보고(13F-HR)만 센다: 새 점검 화면의 '13F N건'(search.summarize_13f)과 같은 기준. 정정(13F-HR/A)·통지·
            # 기밀 처리 보고를 함께 세면 같은 운용사가 화면에서 83건, 조사 과정에서 100건으로 보였다(2026-11-12)
            row = {"cik": cik, "name": c.get("name"),
                   "filings_13f": sum(1 for f in fs if f.form == "13F-HR") if fs is not None else None,
                   "latest_13f_period": latest,
                   "recent_13f_filer": bool(latest) and quarters_between(latest, due) < STALE_QUARTERS,
                   "crd": c.get("crd"), "name_match": NAME_MATCH.get(c.get("match"), NAME_MATCH[5])}
            if c.get("alias"):
                row["matched_name"] = c["alias"]
            rows.append(row)
        recent = [r for r in rows if r["recent_13f_filer"]]
        ents = recent or rows
        others = [r for r in rows if r not in ents][:6]
        linked = {r["crd"]: r["cik"] for r in ents if r.get("crd")}
        firms, other_firms = [], []
        for c in cands:  # 이 서버의 Form ADV 월간 자료에 있는 SEC 등록 투자자문사(13F 제출 법인과 이름으로 이어진 것 포함)
            if not c.get("crd") or any(f["crd"] == c["crd"] for f in firms + other_firms):
                continue
            f = {"crd": int(c["crd"]), "name": c.get("iapd_name") or c.get("name"), "sec_number": c.get("sec_number"),
                 "scope": "ACTIVE" if c.get("registration") in ("sec", "era", "state") else (
                     "INACTIVE" if c.get("registration") == "inactive" else None),
                 "registration": c.get("registration")}
            if c["crd"] in linked:
                firms.append({**f, "cik": linked[c["crd"]]})
            else:
                other_firms.append(f)
        try:  # IAPD 이름 검색: 월간 자료에 없는 자문사(보고 면제·주 등록 등)까지. 이름이 검색어와 맞는 것만 남긴다
            q = Name(name)
            for h in self.source.search_firms(name)[:10]:
                if (any(x["crd"] == h.crd for x in firms + other_firms) or match_level([Name(h.name)], q) > 3
                        or registration(h.scope, h.sec_number) is None):  # 투자자문사 등록이 없는 법인(증권사 등)은 뺀다
                    continue
                other_firms.append({"crd": h.crd, "name": h.name, "sec_number": h.sec_number, "scope": h.scope,
                                    "registration": registration(h.scope, h.sec_number)})
        except Exception:  # noqa: BLE001 - IAPD 검색 실패는 결과를 막지 않는다(월간 자료로 이은 자문사는 이미 있다)
            pass
        if self.as_of:  # 등록 상태(활동·비활동)는 조회일 현재 값이라 과거 시점 분석에서는 싣지 않는다(폐업·등록 취소가 미리 보인다)
            firms = [{k: v for k, v in f.items() if k not in ("scope", "registration")} for f in firms]
            other_firms = [{k: v for k, v in f.items() if k not in ("scope", "registration")} for f in other_firms]
        data = {"query": name, "ranking": "최근 13F 제출 법인 → SEC 등록 투자자문사 → 그 밖, 같은 묶음 안에서는 이름이 잘 맞는 순",
                "as_of": str(self.as_of) if self.as_of else None, "edgar_entities": ents, "iapd_firms": firms}
        if others:
            data["other_entities"] = others
        if other_firms:
            data["other_firms"] = other_firms[:5]
        res = _resolve.from_search(out)
        best = res.get("candidate") if res["status"] == "resolved" else None
        if best and any(r["cik"] == best["cik"] and r["recent_13f_filer"] for r in ents):
            data["best_match"] = {"cik": int(best["cik"]), "name": best.get("name"), "crd": best.get("crd")}
        return data

    def _amendment_type(self, f) -> dict:
        """정정 공시의 유형(표지에서 읽음): 전체 재작성 / 추가 보유 / 유형 미확인."""
        if f.accession not in self._covers:
            self._covers[f.accession] = self.source.get_cover_page(f)
        kind = (self._covers[f.accession].amendment_type if self._covers[f.accession] else "") or None
        return {"accession": f.accession, "accepted_date": f.accepted_date, "amendment_type": kind,
                "type_label": {"RESTATEMENT": "전체 재작성", "NEW HOLDINGS": "추가 보유"}.get(kind or "", "유형 미확인")}

    def list_quarters(self, a: dict) -> dict:
        cik = int(a["cik"])
        q = self._quarters(cik)
        rows = []
        for period, info in list(q.items())[:MAX_TREND_QUARTERS]:  # 최신 분기부터
            o = info["original"]
            late = edgar.days_past_deadline(period, o.filing_date) if o else None
            rows.append({
                "period": period,
                "accession": o.accession if o else None,
                "filing_date": o.filing_date if o else None,
                "deadline": edgar.filing_deadline(period).isoformat(),
                "days_past_deadline": late,
                "deadline_status": days_late_text(late) if o else None,
                "amendments": [f.accession for f in info["amendments"]],
                "amendment_types": [self._amendment_type(f) for f in info["amendments"]],
                "notice_filing": bool(info["notice"]),
            })
        data = {"cik": cik, "as_of": str(self.as_of) if self.as_of else None, "quarters": rows,
                "quarters_total": len(q), "earliest_period": min(q) if q else None}
        eid = self.store.add("computed", "13F 제출 이력", data, type="quarter_list", key=f"quarters:{cik}")
        return {"evidence_id": eid, **{k: v for k, v in data.items() if k != "cik"}}

    def compare_quarters(self, a: dict) -> dict:
        c, view, eid = self._compare(int(a["cik"]), a["period_old"], a["period_new"])
        return {"evidence_id": eid, **view}

    def position_detail(self, a: dict) -> dict:
        c, _, ceid = self._compare(int(a["cik"]), a["period_old"], a["period_new"])
        r = position_detail(c, a["query"])
        if r is None:
            if getattr(self, "mode", "manager") == "fund":  # 펀드 모드: N-PORT 공시 두 개를 비교한다(채권·파생상품은 자산 구성에)
                raise ToolInputError(f"'{a['query']}'에 해당하는 주식 종목이 비교한 두 N-PORT 공시 모두에 없습니다. 채권·현금성 자산·"
                                     "파생상품은 종목 조회에 나오지 않고 각 공시의 자산 구성(asset_mix)에 있습니다.")
            raise ToolInputError(f"'{a['query']}'에 해당하는 주식 종목이 두 분기 모두에 없습니다. "
                                 "옵션 포지션은 분기 비교 결과의 옵션 포지션 목록에 있습니다.")
        data = {"period_old": a["period_old"], "period_new": a["period_new"]}
        for k, v in r.items():
            if isinstance(v, float):
                v = round(v) if k.endswith("_usd") else _whole(v) if k.startswith("shares_") else _r(v)
            data[k] = v
        eid = self.store.add("computed", f"종목 상세: {r['issuer']}", data, type="position",
                             derived_from=[ceid], key=f"pos:{a['cik']}:{a['period_old']}:{a['period_new']}:{r['cusip']}")
        return {"evidence_id": eid, **data,
                "note": "price_effect+trade_effect=가치 변화. split_adjusted=True면 분할 기준으로 주식 수를 보정해 계산함."}

    def trend(self, a: dict) -> dict:
        cik, n = int(a["cik"]), max(2, min(int(a.get("n_quarters", 4)), MAX_TREND_QUARTERS))
        periods = self._periods(cik)[-n:]
        if len(periods) < 2:
            raise ToolInputError("추이를 볼 13F 분기가 두 개 이상 없습니다(분석 기준 시점 이전 접수분 기준).")
        rows, cmps, ttm_rows, eids = [], [], [], [self._holdings_ev(cik, p)[1] for p in periods]
        ttm = None
        for old, new in zip(periods, periods[1:]):
            c = self._raw_compare(cik, old, new)
            ttm, ttm_eids = self._ttm(cik, new)
            eids += [e for e in ttm_eids if e not in eids]
            cmps.append(c)
            rows.append(trend_row(c, ttm, self.store.get(self._holdings_ev(cik, new)[1]).data))
            if ttm:
                ttm_rows.append({"period": new, **ttm_view(ttm),
                                 "sum_of_quarterly_turnover": round(ttm["sum_of_quarterly_turnover"], 4)})
        age, age_eids = self._holding_age(cik, periods[-1])
        eids += [e for e in age_eids if e not in eids]
        age_data, age_rows = age_view(age)
        data = {"rows": rows, "window": window_view(window_summary(cmps)), "turnover_ttm_latest": ttm_view(ttm),
                "holding_age": age_data}
        eid = self.store.add("computed", f"최근 {len(periods)}개 분기 추이", data, type="trend",
                             display={"holding_age_positions": age_rows, "turnover_ttm": ttm_rows},
                             derived_from=eids, key=f"trend:{cik}:{','.join(periods)}")
        return {"evidence_id": eid, **data,
                "note": "분기마다 주식 보유액 변화 = 주가 효과 + 매매 효과이고, window 는 그 구간 합계다(trade_effect_share 는 "
                        "보유액 변화 가운데 순매수·순매도가 차지한 비중, 두 효과의 방향이 엇갈리면 null). max_position_weight 는 "
                        "단일 발행인(주식 종류 합산) 비중, turnover_ttm 은 그 분기로 끝나는 최근 4개 분기 회전율이다. holding_age 는 "
                        "마지막 분기에 보유한 발행인이 연속 보유된 분기 수를 최근 13개 분기말 안에서 센 값이다."}

    # ---- 브로셔(Form ADV Part 2A·2B)와 등록 펀드(Form N-PORT): diligent/brochure.py, diligent/nport.py
    def _brochure_ev(self, crd: int):
        if crd not in self._brochures:
            try:
                b = self.source.get_brochure(crd, self.as_of)
                load_note = None
            except SecAccessError as e:
                b, load_note = None, f"브로셔 자료를 받지 못함: {e}"
            data, display = _brochure.facts(b, crd, str(self.as_of) if self.as_of else None)
            if load_note:
                data["notes"].insert(0, load_note)
            title = f"운용사 브로셔·핵심 인력: {data['firm_name']}" if data["firm_name"] else "운용사 브로셔·핵심 인력"
            eid = self.store.add("adviser", title, data, type="brochure", display=display, url=_brochure.evidence_url(b, crd),
                                 fetched_at=(b.fetched_at or None) if b else None, key=f"brochure:{crd}")
            self._brochures[crd] = (data, eid)
        return self._brochures[crd]

    def adv_brochure(self, a: dict) -> dict:
        data, eid = self._brochure_ev(int(a["crd"]))
        note = ("material_changes 는 운용사가 브로셔 Item 2 에 스스로 적은 중요 변경 사항이다. key_person_departures 는 1년 전 판의 Part 2B 에 "
                "있었지만 지금 판에는 없는 인물 수로, 두 판 모두 Part 2B 가 있을 때만 값이 있다(퇴사가 아니라 역할 변경일 수 있음). "
                "strategy_similarity 는 Item 8(투자 방법·전략·위험) 문구가 1년 전 판과 얼마나 같은지(0~1)이며 전략이 바뀌었다는 판단은 본문을 "
                "읽고 한다. aum 은 브로셔에 적힌 운용 규모(대개 직전 연말 기준, 반올림된 값)다.")
        if not data["documents"]:
            note = "이 운용사의 브로셔를 찾지 못했다(사유는 notes). " + note
        return {"evidence_id": eid, **data, "note": note}

    def fund_flows_search(self, a: dict) -> dict:
        name = str(a.get("name") or "").strip()
        if not name:
            raise ToolInputError("찾을 이름이 비어 있습니다. 운용사 이름이나 펀드 이름·티커를 넣으세요.")
        try:
            hits = self.source.search_fund_series(name)
        except SecAccessError as e:
            raise ToolInputError(f"SEC 펀드 목록을 받지 못했습니다(일시적 접근 실패일 수 있음): {e}") from e
        data = _nport.search_facts(name, hits)
        for s in hits:
            self._fund_known |= {s.series_id.upper(), *(c.class_id.upper() for c in s.classes),
                                 *(c.ticker.upper() for c in s.classes if c.ticker)}
        eid = self.store.add("search", f"등록 펀드 검색: {name}", data, type="fund_search", key=f"fundsearch:{name.lower()}")
        hint = ("후보는 이름으로 찾은 것이다. 브로셔에 적힌 운용 펀드 이름과 맞는지 확인하고, 운용사와 관계가 분명하지 않은 펀드는 고르지 "
                "않는다. 맞는 펀드가 없으면 '등록 펀드 없음'으로 두고 순매도의 원인은 운용사에 묻는다.")
        return {"evidence_id": eid, **data, "hint": hint if hits else "후보가 없다. 다른 이름(브랜드)으로 한 번 더 찾거나 등록 펀드가 없는 것으로 둔다."}

    def _fund_flows_ev(self, keys: tuple[str, ...], quarters: int):
        k = (keys, quarters)
        if k not in self._funds:
            try:
                chain = list(dict.fromkeys(self.source.resolve_fund_series(x)[0] for x in keys))
                filings = [f for s in chain for f in self.source.list_nport_filings(s.series_id, self.as_of)]
                ff = _nport.compose_flows(chain, filings, self.source.get_nport_report, as_of=self.as_of, quarters=quarters)
            except _nport.NportInputError as e:
                raise ToolInputError(str(e)) from e
            except SecAccessError as e:
                raise ToolInputError(f"SEC N-PORT 자료를 받지 못했습니다(일시적 접근 실패일 수 있음): {e}") from e
            data, display = _nport.flows_facts(ff)
            last = ff.filings[-1] if ff.filings else None
            eid = self.store.add("filing", f"등록 펀드 자금 유출입: {ff.series.name}", data, type="nport", display=display,
                                 url=last["url"] if last else None, fetched_at=ff.fetched_at, key=f"nport:{','.join(keys)}:{quarters}")
            self._funds[k] = (data, eid)
        return self._funds[k]

    def fund_flows(self, a: dict) -> dict:
        try:
            keys = tuple(x.upper() for x in _nport.split_keys(a.get("series") or ""))
        except _nport.NportInputError as e:
            raise ToolInputError(str(e)) from e
        unknown = [x for x in keys if x not in self._fund_known]
        if unknown:
            raise ToolInputError(f"{', '.join(unknown)}: 이번 실행에서 펀드 후보 검색이 돌려준 시리즈가 아닙니다. 기억하거나 짐작한 시리즈는 쓸 수 "
                                 "없습니다. 먼저 펀드 후보 검색으로 확인하세요.")
        quarters = max(1, min(int(a.get("quarters") or 4), 12))
        data, eid = self._fund_flows_ev(keys, quarters)
        self._fund_focus = (keys, quarters)
        note = (f"{_nport.SCOPE}. 13F 순매매 비율과 견줄 때는 calendar_quarters(13F 와 같은 달력 분기)를 쓴다. 순유출입에는 분배금 재투자가 "
                "들어 있어 분배가 있는 분기(대개 연말)에는 유입이 커 보인다(net_flow_ex_reinvestment_usd 는 판매 − 환매). ETF 의 판매·환매는 "
                "설정·환매(지정 참가회사) 금액이다.")
        return {"evidence_id": eid, **data, "note": note}

    def adviser_profile(self, a: dict) -> dict:
        p, data, eid = self._profile(int(a["crd"]))
        note = "징계·분쟁 공시(adv_disclosures)는 건수가 아니라 해당 여부입니다(1=해당 있음, 0=해당 없음). IAPD 기준, 조회일 현재 정보입니다."
        if self.as_of:
            note = ("분석 기준 시점(as_of)의 SEC 월간 투자자문사 자료(그 날짜까지 제출된 Form ADV)로 읽은 값입니다. sec_registered 는 그 "
                    "파일에 있었는지, adv_disclosures 는 Form ADV Item 11(징계 이력 질문)에 '예'가 있는지(1=해당 있음, 0=해당 없음)입니다. "
                    "값이 null 이면 그 시점 자료를 찾지 못한 것이고, 조회일 현재 값은 기준 시점 뒤의 사건이 섞이므로 쓰지 않습니다.")
        return {"evidence_id": eid, **data, "note": note}

    def form_adv(self, a: dict) -> dict:
        crd = int(a["crd"])
        cik = int(a["cik"]) if a.get("cik") is not None else None
        data, eid = self._adv(crd, cik, a.get("period") or None)
        note = ("규제 기준 운용자산(Item 5.F)은 운용사 전체 기준이고 보통 연 1회(연차 갱신 때) 바뀐다. raum_change 는 마지막 분기말 시점 "
                "값과 그 4개 분기말 전 시점 값의 비교이며, same_filing=true 면 같은 제출분의 값이라 '변화 없음'이 안정의 근거가 아니다. "
                "sma_borrowings·sma_derivatives 는 별도 운용 계좌(펀드가 아닌 일임 계좌)에 대한 Item 5.K 답변이고 펀드 안의 차입·파생상품은 "
                "포함하지 않는다. item11_any_yes=false 는 징계 이력 질문(Item 11)에 '예'가 하나도 없다는 뜻이다. coverage_13f.ratio 는 "
                "13F 주식 보유액 ÷ 규제 기준 운용자산으로, 13F가 운용사 자산의 얼마를 보여 주는지 나타낸다.")
        if data["source"] is None:
            note = "이 운용사의 Form ADV 자료를 찾지 못했다. " + note
        return {"evidence_id": eid, **data, "note": note}

    def performance(self, a: dict) -> dict:
        cik, old, new = int(a["cik"]), a["period_old"], a["period_new"]
        if old >= new:
            raise ToolInputError("비교의 이전 분기는 최신 분기보다 앞서야 합니다.")
        if quarters_between(old, new) != 1:
            raise ToolInputError("보유 종목 기준 분기 수익률은 바로 이어지는 두 분기로 계산합니다(예: 2026-03-31 → 2026-06-30). "
                                 "여러 분기는 보유 종목 기준 수익률 추이로 보세요.")
        data, eid = self._performance_ev(cik, old, new)
        return {"evidence_id": eid, **data, "note": _performance.TOOL_NOTE}

    def performance_trend(self, a: dict) -> dict:
        cik = int(a["cik"])
        n = max(1, min(int(a.get("n_quarters") or 4), _performance.WINDOW_MAX_QUARTERS))
        ps = self._periods(cik)
        chain = ps[-1:]
        for p in reversed(ps[:-1]):  # 가장 최근 분기에서 거슬러 올라가며 분기가 이어지는 데까지
            if len(chain) > n or quarters_between(p, chain[0]) != 1:
                break
            chain.insert(0, p)
        if len(chain) < 2:
            raise ToolInputError("가장 최근 분기와 바로 이어지는 이전 분기의 13F가 없어 수익률을 계산할 수 없습니다"
                                 "(분석 기준 시점 이전 접수분 기준).")
        cusips: set[str] = set()
        for p in chain:  # 구간의 종목을 한 번에 조회한다(OpenFIGI 요청 수를 줄인다)
            cusips |= set(equity_book(self._holdings_ev(cik, p)[0].positions))
        smap = self._perf_sectors(sorted(cusips))
        w = _performance.window_performance([self._perf_quarter(cik, o, nw)[0] for o, nw in zip(chain, chain[1:])])
        gap = None
        if len(chain) - 1 < n:
            gap = (f"요청한 분기 수보다 적은 {len(chain) - 1}개 분기만 이어 붙였다(그 앞 분기의 13F가 없거나 분기가 이어지지 않음, "
                   "분석 기준 시점 이전 접수분 기준).")
        data, display = _performance.trend_view(w, bench_meta=self._perf_bench(),
                                                sector_notes=_performance.sector_notes(smap), gap_note=gap)
        eid = self.store.add("computed", f"최근 {w['quarters']}개 분기 보유 종목 기준 수익률(추정)", data,
                             type="performance_trend", display=display,
                             derived_from=[self._holdings_ev(cik, p)[1] for p in chain],
                             key=f"perftrend:{cik}:{chain[0]}:{chain[-1]}")
        return {"evidence_id": eid, **data, "note": _performance.TREND_TOOL_NOTE}

    def _measure(self, metric: str, view: dict, crd: int | None, new_period: str, cik: int, used: list | None = None):
        """가정 지표 하나를 잰다. 분기 비교 밖의 근거(보유 기간, Form ADV, IAPD)를 쓰면 그 근거 ID를 used 에 더한다."""
        used = [] if used is None else used
        if metric == "n_equity_positions":
            return view["n_equity_positions"]["new"]
        if metric == "top10_weight":
            return view["top10_weight"]["new"]
        if metric == "max_position_weight":  # 단일 발행인(주식 종류 합산)
            mp = view["max_position"]["new"]
            return mp["weight"] if mp else None
        if metric in ("quarterly_turnover", "annualized_turnover", "net_flow_ratio", "equity_value_change_pct",
                      "option_rows", "option_value_share"):
            return view[metric]
        if metric == "turnover_ttm":
            return view["turnover_ttm"]["value"] if view.get("turnover_ttm") else None
        if metric in ("holding_age_quarters", "held_4q_share", "held_8q_share"):
            data, eid = self._age_ev(cik, new_period)
            if data is None:
                return None
            used.append(eid)
            return data[metric]
        if metric in ("filing_days_late", "filing_lag_days"):
            f = self._filing(cik, new_period)
            if metric == "filing_days_late":
                return edgar.days_past_deadline(f.period, f.filing_date)
            return filing_lag_days(f.period, f.filing_date)
        if metric in ("raum_change_pct", "coverage_13f_ratio", "adv_sma_borrowings", "adv_sma_derivatives"):
            if crd is None:
                return None
            data, eid = self._adv(crd, cik, new_period)
            used.append(eid)
            return adv_metric(data, metric)
        if metric in ("adv_disclosures", "sec_registered"):
            if crd is None:
                return None
            used.append(self._profile(crd)[2])
            return self._profile(crd)[1][metric]
        if metric == "fund_net_flow_ratio":  # 마지막으로 조회한 펀드의 new_period 달력 분기
            if not self._fund_focus:
                return None
            keys, n = self._fund_focus
            data, eid = self._fund_flows_ev(keys, n)
            if _nport.flow_ratio_for(data, new_period) is None and n < 8:
                data, eid = self._fund_flows_ev(keys, 8)
            used.append(eid)
            return _nport.flow_ratio_for(data, new_period)
        if metric == "key_person_departures":
            if crd is None:
                return None
            data, eid = self._brochure_ev(crd)
            used.append(eid)
            return data["key_person_departures"]
        if metric in ("holdings_return_q", "sector_drift_q", "excess_return_q"):  # new_period 로 끝나는 한 분기
            prev = self._prev_quarter(cik, new_period)
            if prev is None:
                return None
            data, eid = self._performance_ev(cik, prev, new_period)
            used.append(eid)
            return _performance.performance_metric(data, metric)
        return None

    def evaluate_assumptions(self, a: dict) -> dict:
        if not self.assumptions:
            raise ToolInputError("먼저 확정된 가정이 있어야 합니다.")
        cik, old, new = int(a["cik"]), a["period_old"], a["period_new"]
        crd = a.get("crd")
        self._require_entity(cik)
        _, view, ceid = self._compare(cik, old, new)
        derived = [ceid] + ([self._profile(int(crd))[2]] if crd else [])
        self.checks = []
        for asm in self.assumptions:
            metric, op = asm["metric"], asm["operator"]
            used: list[str] = []
            value = None if metric == "qualitative" else self._measure(metric, view, int(crd) if crd else None, new, cik,
                                                                     used)
            derived += [e for e in used if e not in derived]
            lo, hi = asm.get("threshold"), asm.get("threshold_high")
            status = "NOT_MEASURABLE" if metric == "qualitative" else judge(op, value, lo, hi)
            value_text, criterion = check_wording(metric, op, value, lo, hi)
            self.checks.append({"assumption_id": asm["id"], "label": asm.get("label"), "metric": metric,
                                "operator": op, "threshold": lo, "threshold_high": hi, "value": _r(value),
                                "status": status,
                                # 화면용 표현(지표의 한국어 이름, 읽기 쉬운 측정값·기준)
                                "metric_label": METRIC_NAMES.get(metric, "측정 지표"),
                                "metric_unit": metric_spec(metric)["unit"],
                                "metric_definition": metric_spec(metric)["definition"],
                                "value_text": value_text, "criterion_text": criterion or None,
                                "near_threshold": _guard.near_threshold(op, value, lo, hi, metric_spec(metric)["unit"]),
                                "evidence_ids": [ceid] + [e for e in dict.fromkeys(used) if e != ceid]})
            if metric in _guard.LAG_METRICS and self.LAG_COMPANION_ON:
                # 연 1회 갱신되는 지표: 13F 최근 4개 분기 누적 순매매 비율을 보조 지표로 함께 잰다
                comp, comp_eids = self._net_trade_4q(cik, new)
                if comp:
                    self.checks[-1]["companion"] = comp
                    self.checks[-1]["evidence_ids"] += [e for e in comp_eids if e not in self.checks[-1]["evidence_ids"]]
                    derived += [e for e in comp_eids if e not in derived]
        eid = self.store.add("computed", "가정 수치 점검", {"period_old": old, "period_new": new, "checks": self.checks},
                             type="checks", derived_from=derived, key=f"checks:{cik}:{old}:{new}:{crd}")
        out = {"evidence_id": eid, "checks": self.checks}
        if any(c.get("near_threshold") for c in self.checks):  # 근거에는 값만, 다루는 규칙은 이번 응답에만 붙인다
            out["boundary"] = {"assumption_ids": [c["assumption_id"] for c in self.checks if c.get("near_threshold")],
                               "note": _guard.BOUNDARY_NOTE}
        lag = [c["assumption_id"] for c in self.checks if (c.get("companion") or {}).get("level")]
        if lag:  # 보조 지표 값은 근거에, 다루는 규칙은 이번 응답에만 붙인다
            out["lagging_metric"] = {"assumption_ids": lag, "note": _guard.LAG_NOTE}
        wide = self._scope_gaps()
        if wide:  # 근거에는 남기지 않고 이번 응답에만 붙인다(판단은 에이전트가 한다)
            out["firm_wide_scope"] = {"assumption_ids": wide, "note": SCOPE_NOTE}
        return out

    def _scope_gaps(self) -> list[str]:
        """운용사 전체 13F 값이 전략 단위 지표의 기준에서 크게 벗어난 가정 id(운용사 모드만. 펀드 모드의 N-PORT 는 펀드 한 개의 값이다)."""
        if getattr(self, "mode", "manager") == "fund":
            return []
        return [c["assumption_id"] for c in self.checks
                if c["metric"] in STRATEGY_METRICS and c["status"] == "FAIL"
                and far_outside(c["operator"], c["value"], c["threshold"], c["threshold_high"])]

    def screen_signals(self, a: dict) -> dict:
        cik, old, new = int(a["cik"]), a["period_old"], a["period_new"]
        crd = a.get("crd")
        self._require_entity(cik)
        c, view, ceid = self._compare(cik, old, new)
        # name: 판정에 쓴 13F 제출 법인의 EDGAR 이름(화면이 '입력한 이름 → 법인명'으로 보인다)
        self.focus = {"cik": cik, "period_old": old, "period_new": new, "crd": crd, "name": self.filer_name(cik)}
        q = self._quarters(cik)
        prof = self._profile(int(crd)) if crd else None
        (ho, eo), (hn, en) = self._holdings_ev(cik, old), self._holdings_ev(cik, new)
        raw = screen_flags(c, mandate=self.mandate or None, profile=prof[0] if prof else None,
                           quarter_info={p: q[p] for p in (old, new)}, holdings={old: ho, new: hn}, as_of=self.as_of)
        eids = [ceid] + ([prof[2]] if prof else [])
        for f in raw:
            ev = [ceid, eo, en] if f["code"] in FILING_SIGNALS else eids
            self._add_signal(f["code"], f["title"], f["severity_hint"], f["facts"], ev, origin="screen", key=f["key"])
        for chk in self.checks:
            if chk["status"] == "FAIL":
                asm = next(x for x in self.assumptions if x["id"] == chk["assumption_id"])
                same = [s for s in self.signals.values() if chk["metric"] in _signal_metrics(s)]
                if same:  # 같은 사실을 가리키는 신호가 이미 있으면 새로 만들지 않고 가정을 연결
                    for s in same:
                        rel = s["facts"].setdefault("breached_assumptions", [])
                        if asm["id"] not in rel:
                            rel.append(asm["id"])
                        if asm.get("importance", 3) >= 4:
                            s["severity_hint"] = "high"
                    continue
                measured = f"{chk['metric_label']} {chk['value_text']}"
                if chk["metric"] == "annualized_turnover":
                    # 한 분기 수치×4 는 연간 회전율이 아니므로 연간 기준을 넘었다고 단정하지 않는다
                    title = f"가정 기준 이탈 가능성(한 분기 수치): {measured} (연간 기준 {chk['criterion_text']})"
                elif chk["metric"] in ("adv_disclosures", "sec_registered", "adv_sma_borrowings", "adv_sma_derivatives",
                                       "filing_days_late"):
                    title = f"가정 기준 이탈: {measured} (기준은 '{chk['criterion_text']}')"
                else:
                    title = f"가정 기준 이탈: {measured} (기준 {chk['criterion_text']})"
                self._add_signal("ASSUMPTION_CHECK_FAIL", title,
                                 "high" if asm.get("importance", 3) >= 4 else "medium",
                                 {"metric": chk["metric"], "value": chk["value"], "operator": chk["operator"],
                                  "threshold": chk["threshold"], "threshold_high": chk["threshold_high"],
                                  "assumption_id": asm["id"], "assumption_label": asm.get("label")},
                                 list(dict.fromkeys(chk.get("evidence_ids", []) + eids)), origin="assumption",
                                 key=f"ASSUMPTION_CHECK_FAIL|{asm['id']}")
        out = {"signals": [{k: v for k, v in s.items() if k != "_key"} for s in self.signals.values()],
               "thresholds": THRESHOLDS,
               "note": "후보 신호입니다. 각 신호가 어떤 가정을 지지/반박/무관한지 판정하고 필요하면 추가 조사하세요. "
                       "13F 수치는 운용사 전체 기준입니다(재량권을 가진 모든 계좌 합산). 위탁 계좌의 가이드라인 준수 여부는 "
                       "수탁은행 보유내역과 운용사 확인으로 확정합니다."}
        wide = set(self._scope_gaps())
        sids = [sid for sid, s in self.signals.items()
                if s["facts"].get("assumption_id") in wide or wide & set(s["facts"].get("breached_assumptions") or [])]
        if sids:  # 근거·신호에는 남기지 않고 이번 응답에만 붙인다(판단은 에이전트가 한다)
            out["firm_wide_scope"] = {"signal_ids": sids, "assumption_ids": sorted(wide), "note": SCOPE_NOTE}
        return out

    def _add_signal(self, code, title, hint, facts, eids, origin, key):
        for s in self.signals.values():
            if s["_key"] == key:
                return s["id"]
        sid = f"S{len(self.signals) + 1}"
        clean = {k: (_r(v) if isinstance(v, float) else v) for k, v in facts.items()}
        self.signals[sid] = {"id": sid, "code": code, "title": title, "severity_hint": hint, "facts": clean,
                             "evidence_ids": eids, "origin": origin, "_key": key}
        return sid

    # ------------------------------------------------------------------ submit
    def _check_ids(self, ids: list[str], what: str):
        bad = [i for i in ids if not self.store.exists(i)]
        if bad:
            raise ToolInputError(f"{what}: 존재하지 않는 근거 ID {bad}. 도구 결과에 나온 근거 ID만 인용하세요.")

    def submit_assumptions(self, a: dict) -> dict:
        items, flags = self.validate_assumptions(a.get("assumptions"), a.get("thesis_bias_flags"))
        self._check_operators(items)
        return self._accept_assumptions(items, flags, "선정 논리에서 분해한 가정")

    def _check_operators(self, items: list[dict]) -> None:
        """선정 논리가 '40% 미만'이라고 적었는데 '<='(이하)로 낸 가정처럼, 기준의 경계를 바꾼 비교 방식을 반려한다(경계값이 충족·이탈로
        뒤바뀐다). 담당자가 확정한 가정(load_confirmed_assumptions)에는 쓰지 않는다."""
        for x in items:
            op, lo = x.get("operator"), x.get("threshold")
            if x.get("metric") == "qualitative" or op not in _OP_NAMES or not isinstance(lo, (int, float)) or isinstance(lo, bool):
                continue
            unit = metric_spec(x["metric"])["unit"]
            stated = stated_operator(self.thesis, float(lo), unit)
            if stated and stated != op and stated[0] == op[0]:  # 같은 쪽(상한·하한)인데 경계 포함 여부만 다르다
                raise ToolInputError(f"{x['id']}: 선정 논리는 이 기준을 '{_OP_NAMES[stated]}'(으)로 적었습니다. 비교 방식(operator)을 "
                                     f"'{stated}'({_OP_NAMES[stated]})로 두고 label과 statement에도 '{_OP_NAMES[stated]}'을(를) "
                                     f"그대로 쓰세요. '{_OP_NAMES[op]}'(으)로 바꾸면 기준값과 같은 값의 판정이 달라집니다.")

    def load_confirmed_assumptions(self, items, flags=None, from_run: str | None = None, staff: dict | None = None) -> dict:
        """담당자가 확정한 가정(앞선 점검의 가정 등)을 분해 단계 없이 쓴다. submit_assumptions 와 같은 검증을 거친다.

        가정의 id·label 은 불러온 그대로 둔다(같은 가정으로 여러 시점을 점검할 수 있게). staff(담당자가 가정 점검 화면에서 기준을
        확인·확정한 기록, run.staff_confirmation)를 주면 수치 기준을 모두 '담당자 확정'(threshold_origin confirmed)으로 남기고 그 기록을
        가정의 출처에 싣는다. 앞서 담당자가 확정한 기준(threshold_origin confirmed)은 다시 불러와도 그대로 둔다."""
        kept = {str(x.get("id")) for x in items if isinstance(x, dict) and x.get("threshold_origin") == "confirmed"} \
            if isinstance(items, list) else set()
        try:
            items, flags = self.validate_assumptions(items, flags)
        except ToolInputError as e:
            raise ToolInputError(f"확정된 가정을 쓸 수 없습니다: {e}") from None
        confirmed = {x["id"] for x in items} if staff is not None else kept
        out = self._accept_assumptions(items, flags, "담당자가 확정한 가정", confirmed=confirmed)
        self.assumptions_source = {"kind": "confirmed", "from_run": from_run, **({"staff": staff} if staff is not None else {})}
        return out

    def _threshold_origin(self, x: dict) -> str | None:
        """가정의 기준 수치가 어디서 왔는지(ASSUMPTION_NOTES). 수치 기준이 없는 가정(측정 불가, 비교 방식 none)은 None.
        가정 분해 단계가 statement 에 '(기준 수치는 담당자 확인 필요)'를 붙였거나, 기준값이 선정 논리 글·위탁 가이드라인 어디에도
        없으면 proposed 다."""
        if x.get("metric") == "qualitative" or x.get("operator") == "none" or x.get("threshold") is None:
            return None
        unit = metric_spec(x["metric"])["unit"]
        vals = [float(v) for v in (x.get("threshold"), x.get("threshold_high"))
                if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if unit == "여부" or (unit in ("개", "건", "일") and all(v == 0 for v in vals)):
            return "implied"  # '옵션 미사용', '징계 이력 없음', '기한 안에 제출'처럼 말로 정해진 조건
        if "담당자 확인" in str(x.get("statement") or ""):
            return "proposed"
        for rule, metrics in MANDATE_RULE_METRICS.items():
            limit = (self.mandate or {}).get(rule)
            if x["metric"] in metrics and isinstance(limit, (int, float)) and not isinstance(limit, bool) \
                    and all(abs(v - float(limit)) < 1e-9 for v in vals):
                return "mandate"
        nums = _text_numbers(self.thesis)
        return "thesis" if vals and all(_number_in_text(v, unit, nums) for v in vals) else "proposed"

    def _accept_assumptions(self, items: list[dict], flags: list[dict], title: str, confirmed: set | None = None) -> dict:
        for x in items:  # 기준 수치의 출처(에이전트가 제안한 기준값이 담당자가 준 기준처럼 보이지 않게 화면·브리프가 쓴다)
            origin = self._threshold_origin(x)
            if origin is not None and x["id"] in (confirmed or ()):
                origin = "confirmed"  # 담당자가 확인·확정한 기준
            if origin is not None:
                x.update(threshold_origin=origin, threshold_proposed=origin == "proposed")
        self.assumptions = items
        self.thesis_bias_flags = flags
        data = {"assumptions": items}
        if self.mandate:  # 가이드라인 한도(예: 20%)도 브리프 문장의 수치 대조 대상에 넣는다
            data["mandate"] = self.mandate
        eid = self.store.add("computed", title, data, type="assumptions", key="assumptions")
        return {"accepted": True, "evidence_id": eid, "count": len(items), "thesis_bias_flags": len(flags)}

    def validate_assumptions(self, items, flags=None) -> tuple[list[dict], list[dict]]:
        """가정 목록과 선정 논리 편향 표시를 검증해 정리한 사본을 돌려준다(반려하면 ToolInputError). 저장은 하지 않는다."""
        if not isinstance(items, list) or not items:
            raise ToolInputError("가정이 하나 이상 필요합니다.")
        out: list[dict] = []
        labels: dict[str, str] = {}
        for i, raw in enumerate(items, 1):
            if not isinstance(raw, dict):
                raise ToolInputError(f"{i}번째 가정이 객체가 아닙니다.")
            x = {k: v for k, v in raw.items() if k not in ASSUMPTION_NOTES}  # 코드가 붙인 표시는 떼고 다시 계산한다
            aid = str(x.get("id") or f"{i}번째 가정")
            missing = [k for k in ASSUMPTION_KEYS if k not in x and k not in ("label", "falsifier", "falsifiable_by")]
            if missing:
                raise ToolInputError(f"{aid}: 빠진 항목이 있습니다 {missing}.")
            extra = sorted(k for k in x if k not in ASSUMPTION_KEYS)
            if extra:
                raise ToolInputError(f"{aid}: 양식에 없는 항목이 있습니다 {extra}.")
            if not re.fullmatch(r"A\d+", str(x["id"])):
                raise ToolInputError(f"가정 id는 A1, A2 … 형식이어야 합니다('{x['id']}').")
            if any(y["id"] == x["id"] for y in out):
                raise ToolInputError(f"{aid}: 같은 id를 두 번 썼습니다.")
            allowed = getattr(self, "metric_catalog", None) or METRICS  # 펀드 모드(fund_review)는 펀드 지표 목록을 쓴다
            if x["metric"] not in allowed:
                raise ToolInputError(f"{aid}: 알 수 없는 측정 지표(metric) '{x['metric']}'. 허용: {list(allowed)}")
            if x["operator"] not in OPS:
                raise ToolInputError(f"{aid}: 비교 방식(operator)은 {OPS} 중 하나")
            if x["metric"] != "qualitative" and x["operator"] != "none" and x.get("threshold") is None:
                raise ToolInputError(f"{aid}: 측정 지표에는 기준 수치(threshold)가 필요합니다. 기준이 없으면 "
                                     "비교 방식(operator)을 'none'으로 두세요.")
            imp = x["importance"]
            if isinstance(imp, bool) or not isinstance(imp, int) or not 1 <= imp <= 5:
                raise ToolInputError(f"{aid}: 중요도(importance)는 1~5의 정수입니다.")
            label = " ".join(str(x.get("label") or "").split())
            if not label:
                raise ToolInputError(f"{aid}: 짧은 이름(label)이 필요합니다. 화면에 쓰는 이름을 {LABEL_TARGET}자 안팎(최대 {LABEL_MAX}자) "
                                     "명사구로 적으세요(예: '종목 수 15~25개', '옵션 미사용').")
            if len(label) > LABEL_MAX:
                raise ToolInputError(f"{aid}: 짧은 이름(label)이 {len(label)}자로 {LABEL_MAX}자를 넘습니다('{label}'). "
                                     f"{LABEL_MAX}자 이내 명사구로 줄이세요(예: '회전율 20% 이하').")
            if label in labels:
                raise ToolInputError(f"{aid}: {labels[label]}에 이미 쓴 짧은 이름(label)입니다('{label}'). "
                                     "가정마다 다른 이름을 쓰세요.")
            labels[label] = x["id"]
            x["label"] = label
            falsifier = " ".join(str(x.get("falsifier") or "").split())
            if not falsifier:
                raise ToolInputError(f"{aid}: 반증 조건(falsifier)이 필요합니다. 무엇이 관찰되면 이 가정이 깨지는지 한 문장으로 "
                                     "적으세요(예: '13F에 옵션 포지션이 한 건이라도 공시된다.').")
            if count_sentences(falsifier) > 1:
                raise ToolInputError(f"{aid}: 반증 조건(falsifier)은 한 문장으로 적으세요.")
            if x.get("falsifiable_by") not in FALSIFIABLE_BY:
                raise ToolInputError(f"{aid}: 반증 관찰의 출처(falsifiable_by)는 'public_data'(공개 공시) 또는 "
                                     "'manager_answer'(운용사 답변)입니다.")
            if x["falsifiable_by"] == "manager_answer" and x["metric"] != "qualitative":
                raise ToolInputError(f"{aid}: 공개 자료로 깨뜨릴 관찰이 없는 가정(falsifiable_by='manager_answer')은 측정 불가 "
                                     "가정입니다. metric을 'qualitative', operator를 'none', threshold를 null로 두세요.")
            x["falsifier"] = falsifier
            out.append(x)
        return out, self._validate_bias_flags([] if flags is None else flags)

    def _validate_bias_flags(self, flags) -> list[dict]:
        if not isinstance(flags, list):
            raise ToolInputError("선정 논리 편향 표시(thesis_bias_flags)는 목록이어야 합니다. 없으면 빈 목록으로 내세요.")
        if len(flags) > BIAS_FLAGS_MAX:
            raise ToolInputError(f"선정 논리 편향 표시가 {len(flags)}건으로 {BIAS_FLAGS_MAX}건을 넘습니다. 영향이 큰 것만 "
                                 f"{BIAS_FLAGS_MAX}건 이내로 남기세요.")
        out: list[dict] = []
        for i, f in enumerate(flags, 1):
            if not isinstance(f, dict):
                raise ToolInputError(f"편향 표시 {i}: 객체가 아닙니다.")
            if f.get("bias") not in BIAS_LABELS:
                raise ToolInputError(f"편향 표시 {i}: 편향(bias)은 {list(BIAS_LABELS)} 중 하나입니다.")
            quote = self._thesis_span(str(f.get("quote") or ""))
            if quote is None:
                raise ToolInputError(f"편향 표시 {i}: 인용(quote) '{f.get('quote')}'이(가) 선정 논리 원문에 없습니다. "
                                     "원문 구절을 한 글자도 바꾸거나 줄이지 말고 그대로 옮기세요.")
            if len(quote) < QUOTE_MIN:
                raise ToolInputError(f"편향 표시 {i}: 인용(quote)이 너무 짧습니다. 편향이 드러나는 구절을 {QUOTE_MIN}자 이상 옮기세요.")
            why = " ".join(str(f.get("why") or "").split())
            question = " ".join(str(f.get("question") or "").split())
            if not why or not question:
                raise ToolInputError(f"편향 표시 {i}: 왜 문제가 될 수 있는지(why)와 담당자가 답해 볼 질문(question)이 모두 필요합니다.")
            if not _OPEN_Q.search(question):
                raise ToolInputError(f"편향 표시 {i}: 질문(question)은 예·아니오로 답할 수 없게 '무엇', '어느', '얼마', "
                                     "'어떻게' 같은 말로 묻습니다.")
            if any(o["bias"] == f["bias"] and o["quote"] == quote for o in out):
                raise ToolInputError(f"편향 표시 {i}: 같은 편향과 인용을 두 번 적었습니다.")
            out.append({"bias": f["bias"], "bias_label": BIAS_LABELS[f["bias"]], "quote": quote, "why": why,
                        "question": question})
        return out

    def _thesis_span(self, quote: str) -> str | None:
        """인용이 선정 논리 원문에 있으면 원문 속 그 구절(줄바꿈·공백 차이만 허용), 없으면 None."""
        q = quote.strip()
        for cand in (q, q.strip("\"'“”‘’「」『』")):
            if not cand:
                continue
            if cand in self.thesis:
                return cand
            m = re.search(r"\s+".join(map(re.escape, cand.split())), self.thesis)
            if m:
                return m.group(0)
        return None

    def submit_assessment(self, a: dict) -> dict:
        if not self.checks:
            raise ToolInputError("가정 수치 점검을 아직 하지 않았습니다. 판정 전에 확정된 가정을 비교할 분기의 수치로 점검하세요.")
        if not self.focus:
            raise ToolInputError("후보 신호 선별을 아직 하지 않았습니다. 판정 전에 비교할 분기로 후보 신호를 선별하세요.")
        js = a["judgments"]
        seen = set()
        asm_ids = {x["id"] for x in self.assumptions}
        for j in js:
            j.setdefault("evidence_ids", [])
            sid = j["signal_id"]
            if sid not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {sid}")
            if sid in seen:
                raise ToolInputError(f"{sid}: 같은 신호를 두 번 판정했습니다. 신호마다 판정 하나에 관련 가정을 모두 적으세요.")
            bad = [x for x in j["assumption_ids"] if x not in asm_ids]
            if bad:
                raise ToolInputError(f"{sid}: 존재하지 않는 가정 {bad}")
            self._check_ids(j["evidence_ids"], sid)
            if j["label"] != "IRRELEVANT":
                if not j["evidence_ids"]:
                    raise ToolInputError(f"{sid}: 근거 ID가 필요합니다.")
                if not j["assumption_ids"]:
                    raise ToolInputError(f"{sid}: 판정에 관련 가정이 없습니다. 어느 가정에 관한 판정인지 assumption_ids에 적으세요"
                                         "(어느 가정과도 무관하면 IRRELEVANT).")
            for k in ("magnitude", "confidence"):
                v = j.get(k)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
                    raise ToolInputError(f"{sid}: {k}는 0~1 사이 수치입니다.")
            seen.add(sid)
        missing = [s for s in self.signals if s not in seen]
        if missing:
            raise ToolInputError(f"판정하지 않은 신호가 있습니다: {missing}. 모든 후보 신호를 판정하세요"
                                 "(선정 논리와 무관하면 IRRELEVANT).")
        self.assessment = a
        return {"accepted": True, "judged": len(js), "discarded": sum(1 for j in js if j["label"] == "IRRELEVANT")}

    def submit_verdicts(self, a: dict) -> dict:
        judged = {j["signal_id"]: j for j in (self.assessment or {}).get("judgments", [])}
        asm_ids = {x["id"] for x in self.assumptions}
        got: set[str] = set()
        for v in a["verdicts"]:
            v.setdefault("reasoning_flags", [])
            v.setdefault("assumption_ids", [])
            request = " ".join(str(v.get("request") or "").split())
            if "request" in v:  # 선택 항목: 없는 판정에 키를 덧붙이지 않는다
                v["request"] = request
            sid, verdict = v["signal_id"], v["verdict"]
            if sid not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {sid}")
            if sid not in judged:
                raise ToolInputError(f"{sid}: 조사 에이전트가 판정하지 않은 신호는 검증 대상이 아닙니다.")
            if sid in got:
                raise ToolInputError(f"{sid}: 같은 신호를 두 번 검증했습니다.")
            if verdict not in VERDICTS:
                raise ToolInputError(f"{sid}: 검증 결과(verdict)는 {list(VERDICTS)} 중 하나입니다.")
            self._check_ids(v["evidence_ids"], sid)
            checks = v.get("checks_performed") or []
            bad = [f for f in v.get("reasoning_flags") or [] if f not in REASONING_FLAGS]
            if bad:
                raise ToolInputError(f"{sid}: 추론 오류 표시(reasoning_flags)는 {list(REASONING_FLAGS)} 중에서 고릅니다({bad}).")
            aids = v.get("assumption_ids") or []
            bad = [x for x in aids if x not in asm_ids]
            if bad:
                raise ToolInputError(f"{sid}: 존재하지 않는 가정 {bad}")
            if judged[sid]["label"] == "IRRELEVANT":
                if verdict not in ("UPHOLD", "REINSTATE"):
                    raise ToolInputError(f"{sid}: 조사 에이전트가 무관하다고 버린 신호에는 UPHOLD(버린 판단 유지)나 "
                                         "REINSTATE(되살림)만 씁니다.")
                if CHECK_DISCARDED not in checks:
                    raise ToolInputError(f"{sid}: 점검 항목(checks_performed)에 버린 신호 재검토('{CHECK_DISCARDED}')가 빠졌습니다. "
                                         f"버린 신호가 정말 어느 가정도 건드리지 않는지 점검하고 '{CHECK_DISCARDED}'를 적으세요.")
            else:
                if verdict == "REINSTATE":
                    raise ToolInputError(f"{sid}: 되살림(REINSTATE)은 조사 에이전트가 무관하다고 버린 신호에만 씁니다.")
                if CHECK_REASONING not in checks:
                    raise ToolInputError(f"{sid}: 점검 항목(checks_performed)에 추론 오류 점검('{CHECK_REASONING}')이 빠졌습니다. 조사 "
                                         "판단의 추론 오류(이야기 맞추기, 과한 확신, 기준점 고정, 형식적 처리)를 점검하고 "
                                         f"'{CHECK_REASONING}'를 적으세요. 찾은 것이 없으면 reasoning_flags는 빈 목록입니다.")
            if verdict == "REINSTATE":
                if not aids:
                    raise ToolInputError(f"{sid}: 되살린 신호에 관련 가정이 없습니다. 이 신호가 건드리는 가정을 assumption_ids에 적으세요.")
                if not v["evidence_ids"]:
                    raise ToolInputError(f"{sid}: 되살린 근거 ID가 필요합니다.")
            if verdict == "NEEDS_MORE" and not request:
                raise ToolInputError(f"{sid}: 추가 조사 요청(NEEDS_MORE)에 무엇을 확인할지(request)가 비어 있습니다. 무엇을 확인하면 "
                                     "판정이 정해지는지 request에 한 문장으로 적으세요. 조사 에이전트가 최종 브리프 전에 이 요청으로 "
                                     "한 번 더 조회합니다.")
            got.add(sid)
        missing = sorted(set(judged) - got, key=_signal_order)
        if missing:
            raise ToolInputError(f"검증하지 않은 신호: {missing}. 무관하다고 버린 신호도 포함해 모든 판정을 검토하세요.")
        self.verdicts = a
        return {"accepted": True, "reviewed": len(got),
                "reinstated": sum(1 for v in a["verdicts"] if v["verdict"] == "REINSTATE")}

    def submit_brief(self, a: dict) -> dict:
        # 받은 제출을 고치지 않고 사본에 정리한다(실행 기록의 도구 호출 입력은 받은 그대로 남아야 해시 체인이 맞는다. 브리프에는
        # 코드가 붙이는 구획(since_last)과 표시('에이전트 제안 기준')가 더해진다)
        a = json.loads(json.dumps(a, ensure_ascii=False, default=str))
        asm_ids = {x["id"] for x in self.assumptions}
        status_of: dict[str, str] = {}
        for s in a["assumption_status"]:
            if s["assumption_id"] not in asm_ids:
                raise ToolInputError(f"존재하지 않는 가정 {s['assumption_id']}")
            self._check_ids(s["evidence_ids"], s["assumption_id"])
            status_of[s["assumption_id"]] = s["status"]
        if set(status_of) != asm_ids or len(a["assumption_status"]) != len(asm_ids):
            missing = sorted(asm_ids - set(status_of), key=lambda x: int(x[1:]))
            ids = [s["assumption_id"] for s in a["assumption_status"]]
            twice = sorted({x for x in ids if ids.count(x) > 1}, key=lambda x: int(x[1:]))
            what = (f"상태를 보고하지 않은 가정이 있습니다({', '.join(missing)})" if missing
                    else f"같은 가정의 상태를 두 번 보고했습니다({', '.join(twice)})")
            raise ToolInputError(f"{what}. 모든 가정의 상태를 하나씩 보고하세요.")
        verdict_of = {v["signal_id"]: v["verdict"] for v in (self.verdicts or {}).get("verdicts", [])}
        for t in a["top_signals"]:
            sid = t["signal_id"]
            if sid not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {sid}")
            if not t["evidence_ids"]:
                raise ToolInputError(f"{sid}: 근거 ID가 필요합니다.")
            self._check_ids(t["evidence_ids"], sid)
            bad = [x for x in t.get("assumption_ids") or [] if x not in asm_ids]
            if bad:
                raise ToolInputError(f"신호 {sid}: 존재하지 않는 가정 {bad}")
            expected = verdict_of.get(sid, "NOT_REVIEWED")
            if t.get("redteam") != expected:
                raise ToolInputError(f"신호 {sid}: 적은 반대 측 판정이 반대 측 검증 결과와 다릅니다. 반대 측 판정(redteam)은 "
                                     f"'{expected}'입니다. 반대 측 검증 결과를 그대로 적으세요.")
            self._check_review_question(t)
        for d in a["discarded"]:
            if d["signal_id"] not in self.signals:
                raise ToolInputError(f"존재하지 않는 신호 {d['signal_id']}")
        self._check_no_vanishing(a, verdict_of)
        headline = " ".join(str(a["overall"].get("headline") or "").split())
        if not headline:
            raise ToolInputError(f"한 줄 결론(overall.headline)이 필요합니다. 결론을 {HEADLINE_MAX}자 이내 한 문장으로 적으세요.")
        if len(headline) > HEADLINE_MAX:
            raise ToolInputError(f"한 줄 결론(overall.headline)이 {len(headline)}자로 {HEADLINE_MAX}자를 넘습니다. {HEADLINE_MAX}자 "
                                 "이내 한 문장으로 줄이세요.")
        if count_sentences(headline) > 1:
            raise ToolInputError("한 줄 결론(overall.headline)은 한 문장이어야 합니다. 나머지 내용은 종합 요약에 쓰세요.")
        if _EVIDENCE_ID.search(headline):
            raise ToolInputError("한 줄 결론(overall.headline)에는 근거 ID(E#)를 넣지 않습니다. 근거 인용은 종합 요약에 쓰세요.")
        a["overall"]["headline"] = headline
        n_sent = count_sentences(a["overall"]["summary"])
        if n_sent > SUMMARY_MAX_SENTENCES:
            raise ToolInputError(f"종합 요약(overall.summary)이 {n_sent}문장으로 {SUMMARY_MAX_SENTENCES}문장을 넘습니다. "
                                 f"{SUMMARY_MAX_SENTENCES}문장 이내로 줄이세요. 세부 내용은 가정별 상태와 핵심 신호에 이미 있습니다.")
        self._check_followups(a.get("ddq_questions") or [], status_of)
        self._check_followup_in_brief(a)
        a["changes_since_last"] = self._check_changes(a.get("changes_since_last") or [], status_of)
        self._mark_proposed_criteria(a)
        self._check_guardrails(a, status_of)  # 구조 검사 뒤, 수치 대조 전(수치 대조 반려 횟수에 세지 않는다)
        g = self._ground_brief(a)
        self.brief_attempts += 1
        if not g.get("pass") and self.brief_attempts < 3:
            raise ToolInputError(
                "수치 대조 실패: 아래 숫자가 근거 데이터에서 확인되지 않습니다. 도구 결과의 수치로 고치거나 숫자를 빼고, "
                "빠진 근거 ID를 붙여 다시 제출하세요: "
                + "; ".join(_unmatched_text(u) for u in g.get("unmatched", [])[:10])
                + f" (수치 대조 반려 2회 중 {self.brief_attempts}회째. 세 번째 제출은 불일치가 남아도 접수되지만 맞지 않은 숫자는 "
                "'근거 미확인 수치'로 표시되어 담당자에게 그대로 보인다.)"
            )
        self.brief = a
        self.grounding = g
        since = self._since_last()  # 수치 대조 뒤에 붙인다(날짜 같은 숫자가 대조 대상이 되지 않게)
        if since:
            a["since_last"] = since
        out = {k: g.get(k) for k in ("numbers_checked", "numbers_unmatched", "pass")}
        if not g.get("pass"):
            out["unmatched"] = [_unmatched_text(u) for u in g.get("unmatched", [])[:10]]
            out["note"] = "두 번 반려된 뒤라 접수했다. 맞지 않은 숫자는 '근거 미확인 수치'로 표시되어 담당자에게 보인다."
        return {"accepted": True, "grounding": out}

    def _check_guardrails(self, a: dict, status_of: dict[str, str]) -> None:
        """경계값 가정의 훼손 판정을 반려하고, 권고가 기준표와 다르면 이유를 요구한다(두 단계 차이는 반려). 결과는 overall 에 붙인다
        (rule_recommendation, rule_basis, rule_deviation_reason). 규칙과 근거는 diligent/guardrails.py."""
        near = {c["assumption_id"]: c for c in self.checks if c.get("near_threshold")}
        bad = [aid for aid, st in status_of.items() if st == "BROKEN" and aid in near]
        if bad:
            c = near[bad[0]]
            raise ToolInputError(
                f"{', '.join(bad)}: 측정값({c.get('value_text')})이 기준({c.get('criterion_text')})의 경계(±5%) 안이라 훼손으로 쓸 수 "
                "없습니다. 분기말 한 시점의 값이고(13F 지표는 분기 중 매매를 반영하지 못한 추정치) 이 정도 차이는 오차나 일시적 변동 안입니다. "
                "기준을 넘었으면 약화로 쓰고, 가정 설명에 '기준 경계'라고 밝히고 다음 분기 값이나 위탁 계좌(수탁은행 보유내역)·펀드 자료로 "
                "확인할 다음 조치를 적으세요.")
        lag = {c["assumption_id"]: c["companion"] for c in self.checks if (c.get("companion") or {}).get("level")}
        held = [aid for aid, st in status_of.items() if st in ("HOLDS", "UNVERIFIABLE") and aid in lag]
        if held:
            comp = lag[held[0]]
            raise ToolInputError(
                f"{', '.join(held)}: 이 가정의 지표(Form ADV 규제 기준 운용자산 1년 변화율)는 보통 연 1회 갱신되는 값입니다. 같은 "
                f"운용사의 {comp['metric_label']}이 {comp['value_text']}({comp['period_start']}~{comp['period_end']})로 "
                f"{fmt_pct(_guard.LAG_WATCH)} 이하이므로 유지나 확인 불가로 쓸 수 없습니다. 약화로 쓰고(Form ADV 값도 기준을 벗어났으면 "
                "종전대로 훼손 여부를 판단), 가정 설명에 두 값을 함께 적으세요. 13F 순매도는 고객 자금 유출과 같은 말이 아니므로 위탁 "
                "계좌 자금 흐름과 운용사 확인을 다음 조치로 적으세요.")
        importance = {x["id"]: int(x.get("importance") or 3) for x in self.assumptions}
        soft = set(near) | set(self._scope_gaps())
        rule = _guard.rule_recommendation(status_of, importance, soft)
        ov = a["overall"]
        rec = ov["recommendation"]
        reason = " ".join(str(ov.get("rule_deviation_reason") or "").split())
        if rec != rule:
            gap = _guard.steps_apart(rec, rule)
            if gap > 1:
                raise ToolInputError(
                    f"권고({_guard.REC_KO[rec]})가 가정 상태로 정한 규칙 기준 권고({_guard.REC_KO[rule]})와 두 단계 다릅니다. "
                    f"{_guard.RULE_TEXT} 가정 상태를 다시 확인하거나, 규칙 기준에서 한 단계 안으로 권고하세요.")
            if not reason:
                raise ToolInputError(
                    f"권고({_guard.REC_KO[rec]})가 가정 상태로 정한 규칙 기준 권고({_guard.REC_KO[rule]})와 다릅니다. {_guard.RULE_TEXT} "
                    "규칙과 다르게 권고하려면 overall.rule_deviation_reason 에 담당자가 읽을 이유를 한두 문장으로 쓰세요(수치·근거 ID 없이). "
                    "이유가 없으면 규칙 기준 권고로 고쳐 내세요.")
            if count_sentences(reason) > 2 or re.search(r"\d", reason) or _EVIDENCE_ID.search(reason):
                raise ToolInputError("규칙과 다른 권고의 이유(overall.rule_deviation_reason)는 수치와 근거 ID 없이 두 문장 이내로 씁니다.")
        ov["rule_recommendation"] = rule
        ov["rule_basis"] = _guard.rule_basis(status_of, importance, soft)
        if rec != rule:
            ov["rule_deviation_reason"] = reason
        else:
            ov.pop("rule_deviation_reason", None)
        if near:
            ov["near_threshold"] = sorted(near, key=lambda x: int(x[1:]) if x[1:].isdigit() else 0)
        if lag:
            ov["lagging_metric"] = sorted(lag, key=lambda x: int(x[1:]) if x[1:].isdigit() else 0)

    def _mark_proposed_criteria(self, a: dict) -> None:
        """기준 수치를 선정 논리·가이드라인이 아니라 가정 분해 단계가 제안한 가정(threshold_proposed): 브리프의 가정 상태 설명 앞에
        '에이전트 제안 기준'을 밝힌다(담당자가 준 기준처럼 읽히지 않게). 조사 에이전트가 이미 그렇게 썼으면 그대로 둔다."""
        proposed = {x["id"] for x in self.assumptions if x.get("threshold_proposed")}
        for s in a["assumption_status"]:
            text = " ".join(str(s.get("summary") or "").split())
            if s["assumption_id"] in proposed and PROPOSED_TAG not in text:
                s["summary"] = f"{PROPOSED_TAG}: {text}" if text else PROPOSED_TAG

    def _since_last(self) -> dict | None:
        """브리프의 지난 점검 대비 구획(화면·메모가 읽는다): 견준 지난 점검, 또는 선정 논리가 달라 견주지 않았다는 것. 지난 점검이
        없으면 None. 조사 에이전트가 지난 점검을 불러오지 않았어도 견주지 않은 사실은 실행 결과(previous_review)에 남긴다."""
        cik = self.focus.get("cik")
        prev = self.previous_context(int(cik)) if cik else None
        if prev is None:
            return None
        if not (self.previous or {}).get("found"):
            self.previous = self._previous_record(int(cik), prev)
        out = {"comparable": bool(prev.get("comparable")), "previous_run_id": prev.get("run_id"),
               "reviewed_on": prev.get("reviewed_on"), "as_of": prev.get("as_of")}
        if not prev.get("comparable"):
            out.update(reason=prev.get("reason"), message=prev.get("message"))
        return out

    def _ground_brief(self, a: dict) -> dict:
        """브리프 수치 대조. 인용 근거 범위로 대조하는 검사(grounding.check_brief_scoped)가 있으면 그 결과를, 없으면
        근거 전체와 대조한 결과를 그대로 돌려준다(반환 키: numbers_checked, numbers_unmatched, unmatched, pass …)."""
        scoped = getattr(_grounding, "check_brief_scoped", None)
        if callable(scoped):
            return scoped(a, self.store.all(), self.assumptions, self.mandate or {})
        # 수치 대조 대상 문장. 이름은 반려 사유와 결과 화면에 그대로 나가므로 한국어로 붙인다.
        fields = {"한 줄 결론": a["overall"]["headline"], "종합 요약": a["overall"]["summary"]}
        for s in a["assumption_status"]:
            fields[f"가정 {s['assumption_id']} 상태 설명"] = s["summary"]
        for t in a["top_signals"]:
            fields[f"신호 {t['signal_id']} 제목"] = t["headline"]
            fields[f"신호 {t['signal_id']} 중요한 이유"] = t["why_it_matters"]
            fields[f"신호 {t['signal_id']} 반대 측 검증 메모"] = t.get("redteam_note", "")
        for d in a["discarded"]:
            fields[f"버린 신호 {d['signal_id']} 사유"] = d["reason"]
        return check_texts(fields, self.store.numbers(), self.store.strings())

    def _check_review_question(self, t: dict) -> None:
        """핵심 신호의 담당자 검토 질문: 열린 질문 하나, 수치 없음, 답이 든 근거는 그 신호가 인용한 근거."""
        sid = t["signal_id"]
        q = " ".join(str(t.get("review_question") or "").split())
        if not q:
            raise ToolInputError(f"신호 {sid}: 담당자 검토 질문(review_question)이 필요합니다. 담당자가 승인 전에 답해야 할 질문 "
                                 "하나를 쓰세요.")
        if not _OPEN_Q.search(q):
            raise ToolInputError(f"신호 {sid}: 담당자 검토 질문은 예·아니오로 답할 수 없는 질문이어야 합니다. '무엇', '왜', '어느', "
                                 "'얼마', '어떻게' 같은 말로 물으세요.")
        if count_sentences(q) > 1:
            raise ToolInputError(f"신호 {sid}: 담당자 검토 질문은 한 문장, 질문 하나로 씁니다.")
        nums = _grounding.extract_numbers(q, self.store.strings())
        if nums:
            raise ToolInputError(f"신호 {sid}: 담당자 검토 질문에는 수치를 쓰지 않습니다('{nums[0][0]}'). 답에 필요한 수치는 근거에 "
                                 "있습니다.")
        eid = t.get("review_evidence_id")
        if eid not in t["evidence_ids"]:
            raise ToolInputError(f"신호 {sid}: 검토 질문의 답이 든 근거(review_evidence_id) '{eid}'는 이 신호의 evidence_ids에 "
                                 "있는 근거여야 합니다.")
        t["review_question"] = q

    def _check_no_vanishing(self, a: dict, verdict_of: dict) -> None:
        """버린 신호·기각된 신호·되살린 신호가 브리프에서 말없이 사라지지 않게 한다."""
        judged = (self.assessment or {}).get("judgments", [])
        must = ({j["signal_id"] for j in judged if j["label"] == "IRRELEVANT"}
                | {sid for sid, v in verdict_of.items() if v in ("DISMISS", "REINSTATE")})
        top = {t["signal_id"] for t in a["top_signals"]}
        dropped = {d["signal_id"] for d in a["discarded"]}
        both = sorted(top & dropped, key=_signal_order)
        if both:
            raise ToolInputError(f"신호 {both}가 핵심 신호와 버린 신호에 함께 있습니다. 한 곳에만 넣으세요.")
        missing = sorted(must - top - dropped, key=_signal_order)
        if missing:
            raise ToolInputError(f"버리거나 기각되거나 되살린 신호 {missing}가 브리프에 없습니다. 핵심 신호(top_signals)나 "
                                 "버린 신호(discarded) 중 한 곳에 넣고, 버린다면 이유를 쓰세요.")

    def _check_followups(self, qs: list[dict], status_of: dict[str, str]) -> None:
        """운용사 추가 질의: 12개 이내, 우선순위, 가정·신호 연결, 번호 없는 문장, 마지막은 마무리 질문 하나."""
        if len(qs) > FOLLOWUP_MAX:
            raise ToolInputError(f"추가 질의가 {len(qs)}개로 {FOLLOWUP_MAX}개를 넘습니다. {FOLLOWUP_MAX}개 이내로 줄이세요"
                                 "(같은 가정을 묻는 질문은 합칩니다).")
        tied: set[str] = set()
        for i, q in enumerate(qs, 1):
            text = " ".join(str(q.get("question") or "").split())
            if not text:
                raise ToolInputError(f"추가 질의 {i}: 질문(question)이 비어 있습니다.")
            if _ID_IN_TEXT.search(text):
                raise ToolInputError(f"추가 질의 {i}: 운용사에 보내는 질문에는 A#·S#·E# 같은 번호를 넣지 않습니다.")
            if q.get("priority") not in FOLLOWUP_PRIORITIES:
                raise ToolInputError(f"추가 질의 {i}: 우선순위(priority)는 'must'(꼭 필요) 또는 'should'(있으면 좋음)입니다.")
            q.setdefault("signal_id", "")
            q["catch_all"] = bool(q.get("catch_all"))
            aid, sid = q.get("assumption_id") or "", q.get("signal_id") or ""
            last = i == len(qs)
            if q.get("catch_all"):
                if not last:
                    raise ToolInputError("마무리 질문(catch_all)은 목록의 마지막에 하나만 둡니다.")
                if aid or sid:
                    raise ToolInputError("마무리 질문(catch_all)은 가정이나 신호에 연결하지 않습니다. assumption_id와 signal_id를 "
                                         "빈 문자열로 두세요.")
            else:
                if last:
                    raise ToolInputError("추가 질의의 마지막은 우리가 묻지 않았지만 알아야 할 것을 묻는 마무리 질문이어야 합니다"
                                         "(catch_all=true).")
                if not aid and not sid:
                    raise ToolInputError(f"추가 질의 {i}: 연결된 가정이나 신호가 없습니다. 가정(assumption_id)이나 신호(signal_id) 중 "
                                         "하나 이상에 연결하세요.")
                if aid and aid not in status_of:
                    raise ToolInputError(f"추가 질의 {i}: 존재하지 않는 가정 {aid}")
                if sid and sid not in self.signals:
                    raise ToolInputError(f"추가 질의 {i}: 존재하지 않는 신호 {sid}")
                if aid:
                    tied.add(aid)
            q["question"] = text
        missing = [x for x, st in status_of.items() if st == "UNVERIFIABLE" and x not in tied]
        if missing:
            raise ToolInputError(f"공개 자료로 확인 불가인 가정 {missing}에 연결된 추가 질의가 없습니다. 가정마다 운용사에 확인할 "
                                 "질문을 하나 이상 넣으세요.")

    def _check_changes(self, changes: list[dict], status_of: dict[str, str]) -> list[dict]:
        """지난 점검 대비 변화: 지난 점검 기록과 이번 가정별 상태에 맞는지 코드가 대조한다."""
        cik = self.focus.get("cik")
        prev = self.find_previous_review(int(cik)) if cik else None
        if prev is None:
            other = self.previous_context(int(cik)) if cik and changes else None
            if other:  # 지난 점검은 있지만 선정 논리가 달라 견주지 않는다
                raise ToolInputError(f"{self._not_comparable_note(other)} changes_since_last를 빈 목록으로 다시 제출하세요.")
            if changes:
                raise ToolInputError("이 운용사의 지난 점검 기록이 없으므로 지난 점검 대비 변화(changes_since_last)는 빈 목록이어야 합니다.")
            return []
        consulted = bool(self.previous and self.previous.get("found") and self.previous.get("run_id") == prev["run_id"])
        if not consulted:
            raise ToolInputError(f"이 운용사의 지난 점검 기록({prev['reviewed_on']})이 있습니다. previous_review로 확인하고, 상태가 "
                                 "바뀐 가정을 changes_since_last에 적으세요(바뀐 것이 없으면 빈 목록).")
        before = {x["id"]: x for x in prev["assumptions"]}
        quoted = self.store.strings()
        out: list[dict] = []
        for i, c in enumerate(changes, 1):
            aid, pid = c.get("assumption_id"), c.get("previous_assumption_id")
            if aid not in status_of:
                raise ToolInputError(f"변화 {i}: 존재하지 않는 가정 {aid}")
            if pid not in before:
                raise ToolInputError(f"변화 {i}: 지난 점검에 '{pid}' 가정이 없습니다. previous_review 결과의 가정 id를 쓰세요.")
            if any(o["assumption_id"] == aid or o["previous_assumption_id"] == pid for o in out):
                raise ToolInputError(f"변화 {i}: 같은 가정을 두 번 적었습니다.")
            was, now = before[pid].get("status"), status_of[aid]
            if c.get("previous") != was:
                raise ToolInputError(f"변화 {i}: 적은 지난 점검 상태가 기록과 다릅니다. 지난 점검에서 {pid}의 상태는 "
                                     f"'{STATUS_WORDS.get(was, was)}'({was})였습니다. previous를 지난 점검 기록대로 적으세요.")
            if c.get("current") != now:
                raise ToolInputError(f"변화 {i}: 적은 이번 상태가 가정별 상태와 다릅니다. 이번 브리프에서 {aid}의 상태는 "
                                     f"'{STATUS_WORDS[now]}'({now})입니다. current를 가정별 상태와 같게 적으세요.")
            if was == now:
                raise ToolInputError(f"변화 {i}: 상태가 바뀌지 않은 가정은 넣지 않습니다.")
            note = " ".join(str(c.get("note") or "").split())
            if not note:
                raise ToolInputError(f"변화 {i}: 변화 설명(note)이 비어 있습니다. 무엇이 달라져 상태가 바뀌었는지 한 문장으로 적으세요.")
            nums = _grounding.extract_numbers(note, quoted)
            if nums:
                raise ToolInputError(f"변화 {i}: 변화 설명(note)에는 수치를 쓰지 않습니다('{nums[0][0]}'). 수치는 가정별 상태 설명에 씁니다.")
            out.append({"assumption_id": aid, "previous_assumption_id": pid, "previous": was, "current": now, "note": note})
        listed = {o["assumption_id"] for o in out}
        for asm in self.assumptions:
            p = None if asm["id"] in listed else _same_criterion(asm, prev["assumptions"])
            if p and p.get("status") in STATUSES and p["status"] != status_of[asm["id"]]:
                raise ToolInputError(
                    f"{asm['label']}({asm['id']})는 지난 점검의 {p['id']}와 같은 기준인데 상태가 '{STATUS_WORDS[p['status']]}'에서 "
                    f"'{STATUS_WORDS[status_of[asm['id']]]}'(으)로 바뀌었습니다. changes_since_last에 넣으세요.")
        return out

    # ------------------------------------------------------------------ 반대 측 추가 조사 요청 → 다시 조회 → 판정 갱신
    def followup_requests(self) -> list[dict]:
        """반대 측 판정 가운데 추가 조사 요청(NEEDS_MORE): 신호, 요청, 반대 측 논거·근거, 조사 단계의 판정."""
        judged = {j["signal_id"]: j for j in (self.assessment or {}).get("judgments", [])}
        out = []
        for v in (self.verdicts or {}).get("verdicts", []):
            if v.get("verdict") != "NEEDS_MORE":
                continue
            sid = v["signal_id"]
            j = judged.get(sid) or {}
            out.append({"signal_id": sid, "title": (self.signals.get(sid) or {}).get("title"),
                        "request": v.get("request") or v.get("argument") or "", "argument": v.get("argument") or "",
                        "redteam_evidence_ids": list(v.get("evidence_ids") or []), "label_before": j.get("label"),
                        "assumption_ids": list(j.get("assumption_ids") or [])})
        return out

    def start_followup(self) -> list[dict]:
        """하네스: 반대 측 판정 뒤, 추가 조사 요청이 있으면 추가 조사 단계를 연다(요청 목록을 돌려준다. 없으면 빈 목록)."""
        reqs = self.followup_requests()
        if not reqs:
            return []
        self.followup = {"status": "open", "requests": reqs, "max_lookups": FOLLOWUP_LOOKUPS_MAX, "lookups": [], "items": []}
        self._followup_known = set(self.store.ids())
        self._followup_open = True
        return reqs

    def close_followup(self) -> dict | None:
        """하네스: 추가 조사 단계를 닫는다. 결과가 제출되지 않았으면 그 사실(status=not_submitted)을 남긴다."""
        self._followup_open = False
        if self.followup is not None and self.followup["status"] == "open":
            self.followup["status"] = "not_submitted"
        return self.followup

    def submit_followup(self, a: dict) -> dict:
        f = self.followup
        if f is None or not self._followup_open:
            raise ToolInputError("지금은 반대 측의 추가 조사 요청을 처리하는 단계가 아닙니다. 이 도구는 반대 측이 추가 조사를 요청했을 때 "
                                 "최종 브리프 전에 한 번 씁니다.")
        asked = {r["signal_id"]: r for r in f["requests"]}
        looked = [x for x in f["lookups"] if x["ok"] and x.get("evidence_id")]
        looked_ids = {x["evidence_id"] for x in looked}
        items, seen = [], set()
        for it in a["followups"]:
            sid, outcome, label = it["signal_id"], it["outcome"], it["label"]
            if sid not in asked:
                raise ToolInputError(f"{sid}: 반대 측이 추가 조사를 요청한 신호가 아닙니다. 요청한 신호: {sorted(asked, key=_signal_order)}")
            if sid in seen:
                raise ToolInputError(f"{sid}: 같은 신호의 결과를 두 번 적었습니다.")
            seen.add(sid)
            eids = list(dict.fromkeys(it.get("evidence_ids") or []))
            self._check_ids(eids, sid)
            finding = " ".join(str(it.get("finding") or "").split())
            question = " ".join(str(it.get("manager_question") or "").split())
            if not finding:
                raise ToolInputError(f"{sid}: 추가 조사 결과(finding)가 비어 있습니다. 무엇을 조회했고 무엇이 나왔는지, 또는 왜 공개 "
                                     "자료로 답할 수 없는지 finding에 적으세요.")
            if outcome == "RECHECKED":
                if not looked:
                    raise ToolInputError(f"{sid}: 이번 추가 조사 단계에서 조회한 기록이 없습니다. 요청한 내용을 조회하거나, 공개 자료로 답할 수 "
                                         "없으면 outcome을 PUBLIC_DATA_UNAVAILABLE로 하고 그 이유를 적으세요.")
                if not set(eids) & looked_ids:
                    raise ToolInputError(f"{sid}: 다시 정한 판정의 근거에 이번 단계에서 조회한 근거가 없습니다. 근거(evidence_ids)에 "
                                         f"이번 단계에서 조회한 근거 {sorted(looked_ids, key=lambda x: int(x[1:]))} 가운데 이 요청에 "
                                         "답한 것을 넣으세요.")
            elif label != "UNCERTAIN":
                raise ToolInputError(f"{sid}: 공개 자료로 답할 수 없다고 했는데 판정이 판단 보류가 아닙니다. 공개 자료로 답할 수 없으면 "
                                     "판정(label)은 UNCERTAIN(판단 보류)입니다.")
            ask = outcome == "PUBLIC_DATA_UNAVAILABLE" or label == "UNCERTAIN"
            if ask and not question:
                raise ToolInputError(f"{sid}: 판단을 보류했는데 운용사에 보낼 질문이 없습니다. 운용사에 보낼 질문(manager_question)을 "
                                     "쓰세요. 이 질문은 브리프의 추가 질의로 들어갑니다.")
            if question and _ID_IN_TEXT.search(question):
                raise ToolInputError(f"{sid}: 운용사에 보내는 질문에는 A#·S#·E# 같은 번호를 넣지 않습니다.")
            g = check_texts({f"{sid} 추가 조사 결과": finding}, self.store.numbers(), self.store.strings())
            if not g["pass"]:
                raise ToolInputError(f"{sid}: 근거 데이터에 없는 숫자가 있습니다("
                                     + ", ".join(f"'{u['text']}'" for u in g["unmatched"][:5])
                                     + "). 도구 결과의 수치로 고치거나 빼세요.")
            before = asked[sid]["label_before"]
            items.append({"signal_id": sid, "outcome": outcome, "label_before": before, "label_after": label,
                          "changed": label != before, "finding": finding, "evidence_ids": eids,
                          "new_evidence_ids": [e for e in eids if e not in self._followup_known],
                          "tools": list(dict.fromkeys(x["tool"] for x in looked if x["evidence_id"] in eids)),
                          "ask_manager": ask, "manager_question": question if ask else ""})
        missing = [s for s in asked if s not in seen]
        if missing:
            raise ToolInputError(f"추가 조사 요청에 답하지 않은 신호가 있습니다: {missing}. 요청마다 결과를 하나씩 내세요.")
        items.sort(key=lambda x: _signal_order(x["signal_id"]))
        f.update(status="submitted", items=items)
        self._followup_open = False
        return {"accepted": True, "answered": len(items),
                "rechecked": sum(1 for x in items if x["outcome"] == "RECHECKED"),
                "public_data_unavailable": sum(1 for x in items if x["outcome"] == "PUBLIC_DATA_UNAVAILABLE"),
                "changed": sum(1 for x in items if x["changed"]),
                "note": "최종 브리프에서 이 판정을 핵심 신호의 방향(direction)으로 쓰고, 판단을 보류한 신호의 질문은 그 신호에 연결한 추가 질의로 "
                        "넣는다."}

    def _check_followup_in_brief(self, a: dict) -> None:
        """추가 조사 결과가 브리프에 그대로 이어지는지: 신호가 빠지지 않고, 방향이 다시 정한 판정과 같고, 판단을 보류한 신호의 질문이
        추가 질의에 있다."""
        f = self.followup
        if not f or f.get("status") != "submitted":
            return
        top = {t["signal_id"]: t for t in a["top_signals"]}
        dropped = {d["signal_id"] for d in a["discarded"]}
        linked = {q.get("signal_id") for q in a.get("ddq_questions") or [] if not q.get("catch_all")}
        for it in f["items"]:
            sid, label = it["signal_id"], it["label_after"]
            if sid not in top and sid not in dropped:
                raise ToolInputError(f"추가 조사한 신호 {sid}가 브리프에 없습니다. 핵심 신호(top_signals)나 버린 신호(discarded)에 넣으세요.")
            if sid in top and top[sid].get("direction") != label:
                if label == "IRRELEVANT":
                    raise ToolInputError(f"신호 {sid}: 추가 조사에서 무관으로 다시 판정했습니다. 버린 신호(discarded)에 이유와 함께 넣으세요.")
                raise ToolInputError(f"신호 {sid}: 추가 조사에서 다시 정한 판정은 '{LABEL_WORDS[label]}'({label})입니다. 핵심 신호의 "
                                     "direction을 그 판정과 같게 적으세요.")
            if it.get("ask_manager") and sid not in linked:
                raise ToolInputError(f"신호 {sid}: 추가 조사에서 판단을 보류하고 운용사 질문을 남겼습니다. 그 질문을 이 신호에 연결한 추가 "
                                     f"질의(ddq_questions, signal_id '{sid}')로 넣으세요.")

    # ------------------------------------------------------------------ 에이전트 도구(참고 자료, 신호 등록, 지난 점검)
    def consult_playbook(self, a: dict, role: str) -> dict:
        refs = _skills.playbooks(role)
        topic = str(a.get("topic") or "")
        if topic not in refs:
            raise ToolInputError(f"'{topic}' 참고 자료는 없습니다. 고를 수 있는 주제: {sorted(refs)}")
        ref = refs[topic]
        again = any(x["role"] == role and x["topic"] == topic for x in self.playbook_log)
        self.playbook_log.append({"role": role, "topic": topic, "title": ref.title, "skill": ref.skill})
        out = {"topic": topic, "title": ref.title, "text": ref.text}
        if again:
            out["note"] = "이미 읽은 자료다. 같은 자료를 다시 읽지 않아도 된다."
        return out

    def propose_signal(self, a: dict) -> dict:
        if self.assessment is not None:
            raise ToolInputError("판정을 제출한 뒤에는 새 신호를 등록할 수 없습니다(반대 측 검증을 거치지 않은 신호가 브리프에 "
                                 "들어가지 않게).")
        if not self.focus:
            raise ToolInputError("후보 신호 선별을 아직 하지 않았습니다. 후보 신호 선별을 먼저 하세요. 코드가 만든 신호와 같은 사실을 "
                                 "두 번 등록하지 않기 위해서입니다.")
        if sum(1 for s in self.signals.values() if s.get("origin") == "agent") >= PROPOSED_MAX:
            raise ToolInputError(f"직접 등록한 신호가 이미 {PROPOSED_MAX}건입니다. 가장 중요한 것만 남기세요.")
        title = " ".join(str(a.get("title") or "").split())
        if not title:
            raise ToolInputError("신호 제목(title)이 필요합니다.")
        if len(title) > PROPOSED_TITLE_MAX:
            raise ToolInputError(f"신호 제목이 {len(title)}자로 {PROPOSED_TITLE_MAX}자를 넘습니다. {PROPOSED_TITLE_MAX}자 이내로 줄이세요.")
        asm = {x["id"]: x for x in self.assumptions}
        aids = list(a.get("assumption_ids") or [])
        if not aids:
            raise ToolInputError("신호에 관련 가정이 없습니다. 이 신호가 건드리는 가정을 assumption_ids에 하나 이상 적으세요.")
        bad = [x for x in aids if x not in asm]
        if bad:
            raise ToolInputError(f"존재하지 않는 가정 {bad}")
        eids = list(a.get("evidence_ids") or [])
        if not eids:
            raise ToolInputError("신호의 근거 ID(evidence_ids)가 필요합니다.")
        self._check_ids(eids, "신호 등록")
        facts = a.get("facts")
        if not isinstance(facts, dict) or not facts:
            raise ToolInputError("신호를 이루는 사실(facts)이 없습니다. 사실을 하나 이상 적으세요. 값은 인용한 근거에 있는 수치나 문구입니다.")
        pool: list[float] = []
        strings: list[str] = []
        for e in eids:
            _walk_values(self.store.get(e).data, pool, strings)
        for x in aids:  # 가정의 기준값과 가이드라인 값은 근거 없이 쓸 수 있다
            for k in ("threshold", "threshold_high"):
                v = asm[x].get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    pool.append(float(v))
            strings.append(asm[x]["label"])
        pool += [float(v) for v in (self.mandate or {}).values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        texts = {"신호 제목": title}
        for k, v in facts.items():
            if isinstance(v, bool) or v is None:
                continue
            if isinstance(v, (int, float)):
                if not _num_in(float(v), pool):
                    raise ToolInputError(f"사실 '{k}'의 값 {v}가 인용한 근거 {eids}에 없습니다. 근거에 있는 값을 그대로 옮기거나 "
                                         "그 값이 있는 근거 ID를 함께 인용하세요.")
            elif isinstance(v, str):
                texts[f"사실 '{k}'"] = v
            else:
                raise ToolInputError(f"사실 '{k}'의 값은 수치나 문구여야 합니다.")
        g = check_texts(texts, pool, sorted(set(strings), key=len, reverse=True))
        if not g["pass"]:
            raise ToolInputError("인용한 근거에 없는 숫자가 있습니다: "
                                 + "; ".join(f"{u['field']}의 '{u['text']}'" for u in g["unmatched"][:5])
                                 + ". 근거에 있는 값으로 고치거나 그 값이 있는 근거 ID를 함께 인용하세요.")
        key = f"AGENT_PROPOSED|{title}"
        if any(s.get("_key") == key for s in self.signals.values()):
            raise ToolInputError("같은 제목의 신호가 이미 있습니다.")
        sid = self._add_signal("AGENT_PROPOSED", title, None, dict(facts), eids, origin="agent", key=key)
        self.signals[sid]["assumption_ids"] = aids
        return {"accepted": True, "signal_id": sid, "note": "직접 등록한 신호다. 다른 후보 신호와 함께 판정한다."}

    def previous_review(self, a: dict) -> dict:
        cik = int(a["cik"])
        prev = self.previous_context(cik)
        if prev is None:
            self.previous = {"found": False, "cik": cik}
            return {"found": False, "note": "이 운용사의 지난 점검 기록이 없다. 첫 점검으로 진행하고, 지난 점검 대비 변화는 빈 목록으로 둔다."}
        self.previous = self._previous_record(cik, prev)
        if not prev["comparable"]:
            return {"found": True, **prev, "note": self._not_comparable_note(prev)}
        return {"found": True, **prev,
                "note": "지난 점검은 이번과 같은 선정 논리로 한 점검이다. 지난 점검의 가정 id는 이번 가정과 다를 수 있다. 같은 내용을 잰 "
                        "가정끼리 견준다. 답변 기록이 없어 지난 추가 질의는 모두 답을 받지 못한 것으로 본다."}

    @staticmethod
    def _previous_record(cik: int, prev: dict) -> dict:
        """실행 결과의 previous_review 에 남기는 요약."""
        out = {"found": True, "cik": cik,
               **{k: prev.get(k) for k in ("run_id", "reviewed_on", "as_of", "period_old", "period_new", "recommendation")},
               "comparable": bool(prev.get("comparable"))}
        if not prev.get("comparable"):
            out.update(reason=prev.get("reason"), message=prev.get("message"))
        return out

    @staticmethod
    def _not_comparable_note(prev: dict) -> str:
        what = "확정한 가정이" if prev.get("reason") == "assumptions_changed" else "선정 논리가"
        return (f"이 운용사의 지난 점검({prev.get('reviewed_on')})은 이번과 {what} 달라 견주지 않는다. 지난 점검 대비 변화"
                "(changes_since_last)는 빈 목록으로 두고, 종합 요약과 가정 설명에 지난 점검과 견준 말(권고가 바뀌었다, 나아졌다 등)을 "
                "쓰지 않는다.")

    def previous_context(self, cik: int) -> dict | None:
        """이 운용사의 지난 점검. 이번과 견줄 수 있는(같은 선정 논리, 둘 다 확정한 가정이면 같은 가정, diligent/review_basis.py) 가장
        최근 점검이 있으면 그 요약(comparable=True, 가정별 상태 포함). 없고 다른 선정 논리로 한 점검만 있으면 가장 최근 것의 날짜와
        견주지 않는 까닭(comparable=False). 지난 점검이 없으면 None."""
        cur = _review_basis.basis(self.thesis, self.assumptions, (self.assumptions_source or {}).get("kind"))
        key = (cik, cur["thesis"], cur["confirmed"], cur.get("staff"))
        if key not in self._previous_cache:
            runs = self._previous_runs(cik)
            same = next((r for r in runs if _review_basis.comparable(cur, _review_basis.basis_of(r))[0]), None)
            if same is not None:
                out = _previous_payload(same)
            elif runs:
                out = _not_comparable_payload(runs[0], _review_basis.comparable(cur, _review_basis.basis_of(runs[0]))[1])
            else:
                out = None
            self._previous_cache[key] = out
        return self._previous_cache[key]

    def find_previous_review(self, cik: int) -> dict | None:
        """같은 운용사(CIK)의 지난 정기 점검 가운데 이번과 견줄 수 있는 가장 최근 것(previous_context 가 comparable=True 일 때).
        선정 논리가 다른 점검과는 견주지 않는다(지난 점검 대비 변화·권고 변화를 말하지 않는다)."""
        prev = self.previous_context(cik)
        return prev if prev and prev.get("comparable") else None

    def _previous_runs(self, cik: int) -> list[dict]:
        """같은 운용사(CIK)의 지난 정기 점검(완료된 실행), 최근 것부터. 분석 기준 시점보다 뒤의 점검은 쓰지 않는다(과거 시점 분석에
        미래 정보가 섞이지 않게). 가상 데이터 실행과 실데이터 실행, 운용사 점검과 펀드 점검은 섞지 않는다."""
        if ("runs", cik) in self._previous_cache:
            return self._previous_cache[("runs", cik)]
        ref = self.as_of or date.today()
        found, seen = [], set()
        for d in self.runs_dirs:
            d = Path(d)
            for p in sorted(d.glob("*.json")) if d.is_dir() else []:
                try:
                    doc = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                r = doc.get("result") if isinstance(doc, dict) else None
                if not isinstance(r, dict) or r.get("run_id") in seen:
                    continue
                seen.add(r.get("run_id"))
                if r.get("status") != "completed" or not r.get("brief") or (r.get("focus") or {}).get("cik") != cik:
                    continue
                if (r.get("blind") or {}).get("enabled"):  # 운용사명을 가린 평가용 실행(별칭으로 쓴 브리프)은 지난 점검으로 쓰지 않는다
                    continue
                if bool((r.get("source") or {}).get("synthetic")) != bool(self.source.synthetic):
                    continue
                if ((r.get("input") or {}).get("mode") or "manager") != getattr(self, "mode", "manager"):
                    continue  # 운용사 점검과 펀드 점검(cik 자리가 시리즈 번호)은 섞지 않는다
                when = _review_date(r)
                if when is None or when > ref:
                    continue
                keep = ("run_id", "created_at", "input", "focus", "brief", "assumptions", "assumptions_source")
                found.append(((when, str(r.get("created_at") or "")), {k: r.get(k) for k in keep}))
        out = [r for _, r in sorted(found, key=lambda x: x[0], reverse=True)]
        self._previous_cache[("runs", cik)] = out
        return out

    # ------------------------------------------------------------------ 도구 등록부의 공통 검사
    def _guarded(self, spec: ToolSpec, role: str) -> ToolSpec:
        """에이전트가 부르는 도구에 공통 검사를 씌운다: 도구가 돌려준 적 없는 법인 번호(CIK, CRD) 차단, 조사 계획 없이 판정 제출 차단.
        도구 결과에 든 법인 번호는 기억해 둔다. (테스트처럼 메서드를 직접 부르면 이 검사를 거치지 않는다.)"""

        def handler(a: dict) -> dict:
            for key in ("cik", "crd"):
                if a.get(key) is None:
                    continue
                try:
                    value = int(a[key])
                except (TypeError, ValueError):
                    raise ToolInputError(f"{key.upper()}는 숫자여야 합니다.") from None
                if value not in self._known_ids[key]:
                    raise ToolInputError(f"{key.upper()} {value}는 이번 실행에서 도구가 돌려준 번호가 아닙니다. 기억하거나 짐작한 번호는 "
                                         "쓸 수 없습니다. 먼저 운용사 검색으로 법인 번호를 확인하세요.")
            if spec.name == "submit_assessment" and not any(p.get("agent") == "investigator" for p in self.plans):
                raise ToolInputError("조사 계획이 기록되지 않았습니다. '조사 계획:'으로 시작하는 한두 문장으로 무엇을 먼저 왜 확인했는지 "
                                     "말한 뒤 다시 제출하세요.")
            # 추가 조사 단계(반대 측 요청 → 다시 조회): 조회 수 한도, 판정의 바탕을 다시 쓰는 도구 차단, 결과 제출 전 브리프 차단
            follow = self._followup_open and role == "investigator"
            lookup = follow and not spec.name.startswith("submit_") and spec.name not in NOT_LOOKUPS
            if follow:
                if spec.name in FOLLOWUP_BLOCKED:
                    raise ToolInputError("추가 조사 단계에서는 가정 수치 점검·후보 신호 선별·운용사 검색을 다시 하지 않습니다(반대 측이 검토한 "
                                         "판정의 바탕을 바꾸지 않게). 읽기 전용 조회 도구로 요청한 내용을 확인하세요.")
                if spec.name == "submit_brief":
                    raise ToolInputError("반대 측 추가 조사 요청의 결과를 먼저 submit_followup으로 제출하세요(요청마다 다시 조회한 결과나 "
                                         "공개 자료로 답할 수 없는 이유).")
                if lookup and len(self.followup["lookups"]) >= FOLLOWUP_LOOKUPS_MAX:
                    raise ToolInputError(f"추가 조사 단계의 조회 한도({FOLLOWUP_LOOKUPS_MAX}회)에 이르렀습니다. 지금까지 조회한 결과로 "
                                         "submit_followup을 제출하세요.")
            try:
                out = spec.handler(a)
            except Exception as e:
                if lookup:
                    self.followup["lookups"].append({"tool": spec.name, "input": dict(a), "ok": False, "error": str(e)[:300]})
                raise
            if lookup:
                eid = out.get("evidence_id") if isinstance(out, dict) else None
                self.followup["lookups"].append({"tool": spec.name, "input": dict(a), "ok": True, "evidence_id": eid,
                                                 "new": bool(eid) and eid not in self._followup_known})
            self._harvest_ids(out)
            return out

        return ToolSpec(spec.name, spec.description, spec.schema, handler)

    def _harvest_ids(self, v) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                if k in self._known_ids and isinstance(x, int) and not isinstance(x, bool):
                    self._known_ids[k].add(x)
                elif k in self._known_ids and isinstance(x, str) and x.isdigit():
                    self._known_ids[k].add(int(x))
                else:
                    self._harvest_ids(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                self._harvest_ids(x)

    # ------------------------------------------------------------------ specs
    def specs(self, role: str) -> list[ToolSpec]:
        cik_p = {"cik": S_INT, "period_old": S_STR, "period_new": S_STR}
        data_tools = {
            "search_manager": ToolSpec("search_manager", "운용사명으로 SEC EDGAR 법인(CIK, 13F 제출 건수)과 IAPD 등록 법인(CRD)을 찾는다.",
                                       _obj({"name": S_STR}, ["name"]), self.search_manager),
            "list_quarters": ToolSpec("list_quarters", "CIK의 13F 분기 목록(최신 16개 분기, 분석 기준 시점(as_of) 이전 접수분): 원본 공시와 제출일, "
                                      "제출 기한(분기말 + 45일, 주말·미국 연방 공휴일이면 다음 영업일)과 기한 대비 지연일, 정정 공시와 그 유형"
                                      "(전체 재작성/추가 보유), 13F-NT 여부. 비교할 분기를 고르거나 지연 제출·정정 공시를 확인할 때 부른다.",
                                      _obj({"cik": S_INT}, ["cik"]), self.list_quarters),
            "compare_quarters": ToolSpec("compare_quarters", "두 분기 13F를 비교한다. 각 분기 보유내역은 그 시점까지 공개된 정정 공시를 반영한 것이다"
                                         "(전체 재작성은 대체, 추가 보유는 더함). 돌려주는 것: 주식 보유액 변화의 주가 효과/매매 효과 분해, 순매매 비율, "
                                         "분기 회전율과 최근 4개 분기 회전율(turnover_ttm, 연간 회전율 판단용), 상위 10종목 비중, 단일 발행인 최대 비중"
                                         "(주식 종류 합산), 신규·전량 매도 종목, 분할 보정, 종목코드 변경 의심, 두 분기 공시의 품질 요약(정정 반영, 표지 "
                                         "합계 대조, 비공개 처리, 기한 대비 지연). 모두 운용사 전체 기준이고 13(f) 증권만 본다.",
                                         _obj(cik_p, list(cik_p)), self.compare_quarters),
            "position_detail": ToolSpec("position_detail", "두 분기 사이 특정 주식 종목(CUSIP 또는 이름 일부)의 주식 수·가격·비중 변화와 주가/매매 효과. "
                                        "옵션 포지션은 조회되지 않는다(분기 비교 결과의 옵션 포지션 목록을 본다).",
                                        _obj({**cik_p, "query": S_STR}, [*cik_p, "query"]), self.position_detail),
            "trend": ToolSpec("trend", "최근 n개 분기(2~16) 추이: 분기별 주식 보유액, 주가 효과·매매 효과, 순매매 비율, 종목 수, 상위 10종목 비중, "
                              "단일 발행인 최대 비중, 분기 회전율, 최근 4개 분기 회전율, 옵션 건수, 정정 반영 여부. window 에는 구간 전체의 보유액 "
                              "변화를 주가 효과와 순매매로 나눈 누적 합계가, holding_age 에는 지금 보유한 종목의 보유액 가중 보유 기간과 1년·2년 이상 "
                              "보유 비중이 있다. 일시적 현상인지 추세인지, 보유액 감소가 순매도 때문인지 주가 때문인지, 장기 보유 성향이 유지되는지 "
                              "판단할 때 부른다.",
                              _obj({"cik": S_INT, "n_quarters": S_INT}, ["cik", "n_quarters"]), self.trend),
            "adviser_profile": ToolSpec("adviser_profile", "IAPD 등록 정보: SEC 등록 여부, Form ADV 제출일, 징계·분쟁 공시 해당 여부(건수가 아님, 조회일 현재).",
                                        _obj({"crd": S_INT}, ["crd"]), self.adviser_profile),
            "form_adv": ToolSpec("form_adv", FORM_ADV_DESCRIPTION, _obj({"crd": S_INT, "cik": S_INT, "period": S_STR}, ["crd"]), self.form_adv),
            "adv_brochure": ToolSpec("adv_brochure", ADV_BROCHURE_DESCRIPTION, _obj({"crd": S_INT}, ["crd"]), self.adv_brochure),
            "fund_flows_search": ToolSpec("fund_flows_search", FUND_SEARCH_DESCRIPTION, _obj({"name": S_STR}, ["name"]), self.fund_flows_search),
            "fund_flows": ToolSpec("fund_flows", FUND_FLOWS_DESCRIPTION, _obj({"series": {"type": "string", "description": "펀드 후보 검색이 돌려준 시리즈 ID(전환 전후 시리즈는 쉼표로 이어서)"}, "quarters": {"type": "integer", "minimum": 1, "maximum": 12}}, ["series"]), self.fund_flows),
            "performance": ToolSpec("performance", _performance.TOOL_DESCRIPTION, _obj(cik_p, list(cik_p)), self.performance),
            "performance_trend": ToolSpec("performance_trend", _performance.TREND_TOOL_DESCRIPTION, _obj({"cik": S_INT, "n_quarters": S_INT}, ["cik", "n_quarters"]), self.performance_trend),
            "evaluate_assumptions": ToolSpec("evaluate_assumptions", "확정된 가정 각각을 코드로 측정해 PASS/FAIL/NOT_MEASURABLE을 낸다. 13F 지표는 "
                                             "period_new 분기 기준이고(최근 4개 분기 회전율과 보유 기간은 그 분기로 끝나는 구간), Form ADV·IAPD 지표"
                                             "(규제 기준 운용자산 변화, 13F 포착 비율, 별도 계좌 차입·파생상품, 징계·분쟁 공시)는 crd 를 넣어야 잴 수 있다.",
                                             _obj({**cik_p, "crd": S_INT}, list(cik_p)), self.evaluate_assumptions),
            "screen_signals": ToolSpec("screen_signals", "공개 임계값 기반 후보 위험 신호 + 가정 기준 이탈 신호를 만든다(신호 ID S#). 13F 공시 자체의 "
                                       "주의 사항(비공개 처리로 빠진 종목, 표지 합계 불일치, 결합 보고서·다른 운용사 포함, 정정 공시 반영, 기한 대비 "
                                       "지연 제출)도 신호로 낸다.",
                                       _obj({**cik_p, "crd": S_INT}, list(cik_p)), self.screen_signals),
        }
        asm_item = _obj({
            "id": S_STR,
            "label": {"type": "string", "description": f"화면에 쓰는 짧은 이름. {LABEL_TARGET}자 안팎의 명사구, 공백 포함 최대 {LABEL_MAX}자"
                                                       "(예: '종목 수 15~25개', '옵션 미사용')"},
            "statement": S_STR, "metric": {"type": "string", "enum": list(METRICS)},
            "operator": {"type": "string", "enum": list(OPS)},
            "threshold": {"type": ["number", "null"]}, "threshold_high": {"type": ["number", "null"]},
            "importance": {"type": "integer", "minimum": 1, "maximum": 5}, "evidence_needed": S_STR,
            "falsifier": {"type": "string", "description": "반증 조건: 무엇이 관찰되면 이 가정이 깨지는지 한 문장"},
            "falsifiable_by": {"type": "string", "enum": list(FALSIFIABLE_BY),
                               "description": "그 관찰의 출처. public_data=공개 공시(13F, IAPD·Form ADV), "
                                              "manager_answer=운용사 답변(이 경우 metric은 qualitative)"},
        }, list(ASSUMPTION_KEYS))
        bias_flag = _obj({
            "bias": {"type": "string", "enum": list(BIAS_LABELS)},
            "quote": {"type": "string", "description": "선정 논리 원문에서 한 글자도 바꾸지 않고 옮긴 구절(원문에 없으면 반려)"},
            "why": {"type": "string", "description": "이 운용사의 정기 점검에서 왜 문제가 될 수 있는지 한두 문장"},
            "question": {"type": "string", "description": "담당자가 스스로 답해 볼 열린 질문 한 문장(예·아니오로 끝나지 않게)"},
        }, ["bias", "quote", "why", "question"])
        unit = {"type": "number", "minimum": 0, "maximum": 1}
        judgment = _obj({
            "signal_id": S_STR, "assumption_ids": S_IDS,
            "label": {"type": "string", "enum": ["SUPPORTS", "CONTRADICTS", "IRRELEVANT", "UNCERTAIN"]},
            "magnitude": unit, "confidence": unit, "rationale": S_STR, "evidence_ids": S_IDS,
        }, ["signal_id", "assumption_ids", "label", "magnitude", "confidence", "rationale"])  # 근거 ID는 무관(IRRELEVANT)이면 생략 가능
        verdict = _obj({
            "signal_id": S_STR, "verdict": {"type": "string", "enum": list(VERDICTS)},
            "checks_performed": {**S_IDS, "description": "실제로 점검한 항목 번호(예: '①', '⑧'). 판정한 신호는 ⑧, 버린 신호는 ⑨ 필수"},
            "reasoning_flags": {"type": "array", "items": {"type": "string", "enum": list(REASONING_FLAGS)},
                                "description": "찾은 조사 판단의 추론 오류. 없으면 빈 목록"},
            "assumption_ids": {**S_IDS, "description": "REINSTATE일 때 되살린 신호가 건드리는 가정. 다른 판정에서는 빈 목록"},
            "argument": S_STR, "evidence_ids": S_IDS,
            "request": {"type": "string", "description": "NEEDS_MORE일 때: 무엇을 확인하면 판정이 정해지는지 한 문장(어느 자료의 무엇). "
                                                         "조사 에이전트가 브리프 전에 이 요청으로 다시 조회한다. 다른 판정에서는 빈 문자열"},
        }, ["signal_id", "verdict", "checks_performed", "argument", "evidence_ids"])
        followup_item = _obj({
            "signal_id": S_STR,
            "outcome": {"type": "string", "enum": list(FOLLOWUP_OUTCOMES),
                        "description": "RECHECKED=이번 단계에서 요청한 내용을 다시 조회함, PUBLIC_DATA_UNAVAILABLE=공개 자료로 답할 수 없어 "
                                       "조회하지 않음"},
            "label": {"type": "string", "enum": list(FOLLOWUP_LABELS),
                      "description": "다시 정한 판정. 공개 자료로 답할 수 없거나 조회해도 판단할 수 없으면 UNCERTAIN"},
            "finding": {"type": "string", "description": "무엇을 조회했고 무엇이 나왔는지, 또는 왜 공개 자료로 답할 수 없는지(어느 공시에 그 "
                                                         "자료가 없는지) 한두 문장. 숫자는 도구 결과의 값만 쓴다"},
            "evidence_ids": {**S_IDS, "description": "다시 정한 판정의 근거 ID. RECHECKED면 이번 단계에서 조회한 근거를 넣는다"},
            "manager_question": {"type": "string", "description": "UNCERTAIN이면 운용사에 보낼 질문 한두 문장(A#·S#·E# 번호 없이). "
                                                                  "브리프의 추가 질의로 들어간다. 판정이 정해졌으면 빈 문자열"},
        }, ["signal_id", "outcome", "label", "finding", "evidence_ids", "manager_question"])
        status_enum = {"type": "string", "enum": list(STATUSES)}
        brief = _obj({
            "overall": _obj({
                "recommendation": {"type": "string", "enum": ["MAINTAIN", "WATCH", "REVIEW"]},
                "headline": {"type": "string", "description": f"결론 한 문장. {HEADLINE_MAX}자 이내, 근거 ID 없이"},
                "summary": {"type": "string",
                            "description": f"요약. {SUMMARY_MAX_SENTENCES}문장을 넘으면 반려된다. 근거는 (E#)로 인용"},
                "rule_deviation_reason": {"type": "string",
                                          "description": "권고가 규칙 기준 권고와 다를 때만: 담당자가 읽을 이유 한두 문장(수치·근거 ID 없이)"},
            }, ["recommendation", "headline", "summary"]),
            "assumption_status": {"type": "array", "items": _obj({
                "assumption_id": S_STR, "status": status_enum,
                "summary": S_STR, "evidence_ids": S_IDS}, ["assumption_id", "status", "summary", "evidence_ids"])},
            "top_signals": {"type": "array", "items": _obj({
                "signal_id": S_STR, "headline": S_STR, "assumption_ids": S_IDS,
                "direction": {"type": "string", "enum": ["CONTRADICTS", "SUPPORTS", "UNCERTAIN"]},
                "why_it_matters": S_STR, "evidence_ids": S_IDS,
                "redteam": {"type": "string", "enum": [*VERDICTS, "NOT_REVIEWED"]},
                "redteam_note": S_STR,
                "review_question": {"type": "string",
                                    "description": "담당자가 승인 전에 답해야 할 열린 질문 하나(수치 없이)"},
                "review_evidence_id": {"type": "string", "description": "그 질문의 답이 든 근거 ID(이 신호의 evidence_ids 중 하나)"}},
                ["signal_id", "headline", "assumption_ids", "direction", "why_it_matters", "evidence_ids", "redteam",
                 "redteam_note", "review_question", "review_evidence_id"])},
            "discarded": {"type": "array", "items": _obj({"signal_id": S_STR, "reason": S_STR}, ["signal_id", "reason"])},
            "changes_since_last": {"type": "array", "items": _obj({
                "assumption_id": {"type": "string", "description": "이번 가정 id"},
                "previous_assumption_id": {"type": "string", "description": "지난 점검에서 같은 내용을 잰 가정 id"},
                "previous": status_enum, "current": status_enum,
                "note": {"type": "string", "description": "무엇이 달라져 상태가 바뀌었는지 한 문장(수치 없이)"}},
                ["assumption_id", "previous_assumption_id", "previous", "current", "note"]),
                "description": "지난 점검 대비 상태가 바뀐 가정. 지난 점검이 없으면 빈 목록"},
            "ddq_questions": {"type": "array", "items": _obj({
                "question": S_STR, "priority": {"type": "string", "enum": list(FOLLOWUP_PRIORITIES)},
                "assumption_id": {"type": "string", "description": "연결한 가정 id. 없으면 빈 문자열"},
                "signal_id": {"type": "string", "description": "연결한 신호 id. 없으면 빈 문자열"},
                "reason": S_STR,
                "catch_all": {"type": "boolean", "description": "목록 마지막의 마무리 질문이면 true, 나머지는 false"}},
                ["question", "priority", "assumption_id", "reason"]),
                "description": f"운용사 추가 질의 {FOLLOWUP_MAX}개 이내. 마지막은 마무리 질문 하나"},
        }, ["overall", "assumption_status", "top_signals", "discarded", "changes_since_last", "ddq_questions"])
        submit = {
            "submit_assumptions": ToolSpec("submit_assumptions", "선정 논리에서 분해한 가정 목록과 선정 논리 편향 표시(없으면 빈 목록)를 "
                                           "제출한다(마지막에 한 번).",
                                           _obj({"assumptions": {"type": "array", "items": asm_item},
                                                 "thesis_bias_flags": {"type": "array", "items": bias_flag,
                                                                       "description": f"최대 {BIAS_FLAGS_MAX}건. 없으면 빈 목록"}},
                                                ["assumptions", "thesis_bias_flags"]),
                                           self.submit_assumptions),
            "submit_assessment": ToolSpec("submit_assessment", "모든 후보 신호(직접 등록한 신호 포함)에 대한 (신호×가정) 판정을 제출한다.",
                                          _obj({"judgments": {"type": "array", "items": judgment},
                                                "investigation_summary": S_STR}, ["judgments", "investigation_summary"]),
                                          self.submit_assessment),
            "submit_verdicts": ToolSpec("submit_verdicts", "반대 측 검증 판정을 제출한다(무관하다고 버린 신호 포함, 판정마다 하나).",
                                        _obj({"verdicts": {"type": "array", "items": verdict}}, ["verdicts"]),
                                        self.submit_verdicts),
            "submit_followup": ToolSpec("submit_followup", "반대 측이 추가 조사를 요청한(NEEDS_MORE) 신호마다 다시 조회해 정한 판정, 또는 "
                                        "공개 자료로 답할 수 없는 이유와 운용사 질문을 제출한다. 반대 측 검증 뒤 추가 조사 요청을 받았을 때만, "
                                        "최종 브리프 전에 한 번 쓴다.",
                                        _obj({"followups": {"type": "array", "items": followup_item}}, ["followups"]),
                                        self.submit_followup),
            "submit_brief": ToolSpec("submit_brief", "최종 브리프를 제출한다. 문장 속 숫자는 그 항목이 인용한 근거와 자동 대조된다.",
                                     brief, self.submit_brief),
        }
        refs = _skills.playbooks(role)
        agent_tools = {
            "consult_playbook": ToolSpec(
                "consult_playbook",
                "참고 자료(플레이북)를 읽는다. 해석이 갈리는 대목에서 필요한 주제만 골라 읽는다. 읽은 기록은 실행 기록에 남는다. 주제: "
                + " / ".join(f"{t}: {r.title}(읽을 때: {r.when})" for t, r in refs.items()),
                _obj({"topic": {"type": "string", "enum": list(refs)}}, ["topic"]),
                lambda a: self.consult_playbook(a, role)),
            "propose_signal": ToolSpec(
                "propose_signal",
                "후보 신호 선별에 잡히지 않았지만 선정 논리의 가정을 건드리는 사실을 신호로 직접 등록한다(신호 ID S#). 제목, 관련 가정, "
                "사실(근거에 있는 값만), 근거 ID를 넣는다. 제목과 사실의 숫자는 인용한 근거와 코드가 대조한다. 후보 신호 선별 뒤, 판정 "
                f"제출 전에만 쓸 수 있고 {PROPOSED_MAX}건까지다.",
                _obj({"title": {"type": "string", "description": f"신호 제목. {PROPOSED_TITLE_MAX}자 이내 한국어"},
                      "assumption_ids": {**S_IDS, "description": "이 신호가 건드리는 가정 id"},
                      "facts": {"type": "object", "additionalProperties": {"type": ["number", "string", "boolean", "null"]},
                                "description": "신호를 이루는 사실. 키는 짧은 이름, 값은 인용한 근거에 있는 수치(그대로)나 문구"},
                      "evidence_ids": {**S_IDS, "description": "사실이 들어 있는 근거 ID"}},
                     ["title", "assumption_ids", "facts", "evidence_ids"]),
                self.propose_signal),
            "previous_review": ToolSpec(
                "previous_review",
                "이 운용사(CIK)의 지난 정기 점검 결과를 본다: 점검일, 비교한 분기, 가정별 상태, 답을 받지 못한 추가 질의. 분석 기준 시점보다 "
                "뒤의 점검은 보이지 않는다. 지난 점검이 없으면 없다고 알려 준다.",
                _obj({"cik": S_INT}, ["cik"]), self.previous_review),
        }
        data_names = list(data_tools)  # 조회 도구는 데이터 쪽에서 늘어나도 그대로 역할에 들어간다
        roles = {
            "decomposer": ["consult_playbook", "submit_assumptions"],
            "investigator": [*data_names, "consult_playbook", "previous_review", "propose_signal", "submit_assessment",
                             "submit_followup", "submit_brief"],
            "redteam": [n for n in data_names if n not in REDTEAM_EXCLUDED] + ["consult_playbook", "submit_verdicts"],
        }
        allt = {**data_tools, **submit, **agent_tools}
        return [self._guarded(allt[n], role) for n in roles[role]]


def _options(h, limit: int = 10) -> list[dict]:
    """옵션 포지션(금액은 기초자산 기준) — 주식 집계에서 빠지므로 따로 보여준다."""
    rows = [p for p in h.positions if p.put_call]
    rows.sort(key=lambda p: p.value_usd, reverse=True)
    return [{"issuer": p.issuer, "cusip": p.cusip, "put_call": p.put_call, "underlying_value_usd": round(p.value_usd),
             "shares_underlying": _whole(p.shares)} for p in rows[:limit]]


def _top_holdings(h, n: int = 15) -> list[dict]:
    """화면용: 보유액 상위 주식 종목(옵션 제외, 같은 종목은 합산)."""
    book = equity_book(h.positions)
    total = sum(x.value_usd for x in book.values())
    ranked = sorted(book.values(), key=lambda x: x.value_usd, reverse=True)[:n]
    return [{"issuer": x.issuer, "cusip": x.cusip, "value_usd": round(x.value_usd),
             "weight": _r(x.value_usd / total) if total else None, "shares": _whole(x.shares)} for x in ranked]


def _cmp_display(c: dict, n: int = 60) -> dict:
    """화면용: 비중 변화가 큰 순서로 종목별 변화(최대 n개)."""
    rows = sorted(c["_rows"], key=lambda r: abs(r["weight_change_pp"]), reverse=True)
    return {
        "positions_total": len(rows),
        "positions": [{
            "issuer": r["issuer"], "cusip": r["cusip"], "status": r["status"],
            "weight_old": _r(r["weight_old"]), "weight_new": _r(r["weight_new"]),
            "value_old_usd": round(r["value_old_usd"]), "value_new_usd": round(r["value_new_usd"]),
            "price_effect_usd": round(r["price_effect_usd"]), "trade_effect_usd": round(r["trade_effect_usd"]),
            "split_adjusted": r["split_adjusted"], "identifier_change_suspect": r["identifier_change_suspect"],
        } for r in rows[:n]],
    }


def _cmp_view(c: dict) -> dict:
    mo, mn = c["metrics_old"], c["metrics_new"]

    def mp(m):  # 단일 발행인(종목코드 앞 6자리가 같은 주식 종류 합산) 최대 비중
        x = m.get("max_issuer")
        return {"issuer": x["issuer"], "cusip": x["cusip"], "cusips": x["cusips"], "weight": _r(x["weight"])} if x else None

    def mp_cusip(m):  # 종목코드(CUSIP) 단위 최대 비중(참고)
        x = m.get("max_position")
        return {"issuer": x["issuer"], "cusip": x["cusip"], "weight": _r(x["weight"])} if x else None

    def brief_rows(rows, keys):
        return [{k: (_r(r[k]) if isinstance(r[k], float) else r[k]) for k in keys} for r in rows[:5]]

    old_eq = mo["equity_value_usd"]
    to = c["turnover_estimate"]
    view = {
        "period_old": c["period_old"],
        "period_new": c["period_new"],
        "equity_value_usd": {"old": round(old_eq), "new": round(mn["equity_value_usd"])},
        "equity_value_change_pct": _r(c["equity_value_change_pct"]),
        "price_effect_usd": round(c["price_effect_total_usd"]),
        "trade_effect_usd": round(c["trade_effect_total_usd"]),
        "net_flow_ratio": _r(c["trade_effect_total_usd"] / old_eq) if old_eq else None,
        "quarterly_turnover": _r(to),
        "annualized_turnover": _r(to * 4) if to is not None else None,
        "n_equity_positions": {"old": mo["n_equity_positions"], "new": mn["n_equity_positions"]},
        "top10_weight": {"old": _r(mo["top10_weight"]), "new": _r(mn["top10_weight"])},
        "max_position": {"old": mp(mo), "new": mp(mn)},
        "max_position_cusip": {"old": mp_cusip(mo), "new": mp_cusip(mn)},
        "option_rows": mn["option_rows"],
        "option_value_share": _r(mn["option_value_share"]),
        "new_positions_count": sum(1 for r in c["_rows"] if r["status"] == "new"),
        "new_positions_total_weight": _r(sum(r["weight_new"] for r in c["_rows"] if r["status"] == "new")),
        "new_positions_top5": brief_rows(c["new_positions"], ["issuer", "cusip", "weight_new"]),
        "exited_positions_count": sum(1 for r in c["_rows"] if r["status"] == "exited"),
        "exited_positions_top5": brief_rows(c["exited_positions"], ["issuer", "cusip", "weight_old"]),
        "largest_weight_changes_top5": brief_rows(
            c["largest_weight_changes"],
            ["issuer", "cusip", "status", "weight_old", "weight_new", "price_effect_usd", "trade_effect_usd",
             "split_adjusted"]),
        "split_adjusted_positions": [{"issuer": r["issuer"], "ratio": r["split_ratio_guess"]} for r in c["split_suspects"]],
        "identity_residual_usd": _r(c["identity_residual_usd"], 2),
    }
    if c.get("quarters_apart", 1) != 1:
        view["quarters_apart"] = c["quarters_apart"]  # 한 분기를 넘는 비교: 회전율은 그 기간 전체의 값
    if c.get("identifier_changes"):
        # 같은 분기에 사라진 종목과 같은 발행인의 새 종목: 종목코드 변경·주식 종류 교체일 수 있어 매매로 단정하지 않는다
        view["identifier_changes"] = [{
            "issuer": g["issuer"], "basis": g["basis"], "exited_cusips": [x["cusip"] for x in g["exited"]],
            "new_cusips": [x["cusip"] for x in g["new"]], "shares_unchanged": g["shares_unchanged"],
            "matched_usd": round(g["matched_usd"])} for g in c["identifier_changes"]]
        view["quarterly_turnover_ex_identifier_changes"] = _r(c["turnover_ex_identifier_changes"])
    excluded = c.get("excluded_rows") or {}
    if any(v["rows"] for v in excluded.values()):
        # 주식 수가 0이거나 금액이 없어 주가를 알 수 없는 행: 보유액·회전율 계산에서 뺐다
        view["unpriced_rows_excluded"] = {k: {"rows": v["rows"], "value_usd": round(v["value_usd"])} for k, v in excluded.items()}
    return view

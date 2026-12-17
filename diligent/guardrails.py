"""판정 안정 장치: 경계값과 권고 기준표.

같은 입력을 여러 번 돌리면 판정이 갈리는 곳이 두 군데였다(docs/eval/akre_repeat.json, Claude Opus 5.5 6회).
- 기준 바로 옆의 측정값: 회전율 20.5%(기준 20% 이하)를 약화 4회, 훼손 2회로 판정했다. 13F 분기말 보유내역으로 만든 추정치는 분기 중
  매매·배당·계좌 차이를 반영하지 못해, 기준과 몇 % 차이는 오차 안이다.
- 가정 상태 → 권고: 여섯 번 모두 같은 가정 두 개를 훼손으로 판정했는데 한 번은 관찰대상 검토를, 다섯 번은 심층 점검을 권고했다.

그래서
1. 경계값(near_threshold): 추정 지표의 측정값이 기준의 ±BOUNDARY_REL(상대) 안이면 코드가 표시한다. 그런 가정은 훼손으로 쓸 수 없다
   (기준을 넘었으면 약화로 쓰고 위탁 계좌 수치나 다음 분기 값으로 확인한다). 공시 그대로의 값(제출 지연 일수, 옵션 행 수, 여부)은 대상이
   아니다.
2. 권고 기준표(rule_recommendation): 최종 가정 상태로 권고를 정하는 규칙. 에이전트는 한 단계까지 다르게 권고할 수 있지만 그 이유
   (overall.rule_deviation_reason)를 써야 하고, 담당자 화면에 규칙 기준 권고와 이유가 함께 보인다. 두 단계 차이는 반려한다.
   규칙은 저장된 점검 89건(2026-11-11~12, Claude·GPT)의 권고와 76건이 같고 두 단계 차이는 없었다(scripts/rule_calibration.py).
3. 늦은 지표 보완(lag_level): 운용 규모 안정 가정의 지표(Form ADV 규제 기준 운용자산 1년 변화율)는 보통 연 1회 갱신된다. 사후 적중
   시험(docs/eval/hit_test/README.md 9.5절)에서 운용자산 이탈 사건 8곳 가운데 5곳이 자료에 반영된 뒤에도 유지로 판정됐는데, 같은
   날짜에 13F 네 분기 누적 순매도는 27~35%였고 에이전트도 그 값을 읽었다. 그래서 코드가 이 가정에 13F 최근 4개 분기 누적 순매매
   비율을 보조 지표로 함께 재고, 그 값이 LAG_WATCH 이하이면 유지나 확인 불가로 쓸 수 없게 한다(약화 이상). 두 기준(−15%, −25%)은
   시험 설계에서 '근접'과 '사건'으로 미리 정해 둔 값이다. 13F 순매도는 고객 자금 유출과 같은 말이 아니므로 훼손 여부는 종전대로
   에이전트가 판단한다. 운용사 점검에만 쓴다(펀드 점검은 N-PORT 순유출입, 계좌 점검은 계좌 자료를 본다).
"""

from __future__ import annotations

BOUNDARY_REL = 0.05  # 기준값의 ±5%(상대). 회전율 기준 20%면 19~21%
BOUNDARY_MIN_COUNT = 1  # 개수 지표(종목 수)는 최소 ±1개
BOUNDARY_BAND_SHARE = 0.1  # 범위 기준(between)은 범위 너비의 10%를 넘지 않게: 좁은 범위(490~520개)가 통째로 경계가 되지 않는다
# 경계값을 따지지 않는 단위: 공시에 적힌 그대로의 값(여부, 건수, 일수)
EXACT_UNITS = ("여부", "건", "일", "")
REC_ORDER = ("MAINTAIN", "WATCH", "REVIEW")
REC_KO = {"MAINTAIN": "유지", "WATCH": "관찰대상 편입 검토", "REVIEW": "심층 점검 상정"}
DECISIVE_IMPORTANCE = 4  # 이 중요도 이상인 가정이 훼손이면 심층 점검

BOUNDARY_NOTE = ("near_threshold=true 인 가정은 측정값이 기준의 ±5% 안이다. 분기말 한 시점의 값이고, 13F 지표는 분기 중 매매·배당·"
                 "계좌 차이를 반영하지 못한 추정치라 이 정도 차이는 오차나 일시적 변동 안이다. 이런 가정은 훼손으로 쓰지 않는다(제출하면 "
                 "반려된다). 기준을 넘었으면 약화, 기준 안이면 유지로 쓰고, 가정 설명에 '기준 경계'라고 밝히고 다음 분기 값이나 위탁 계좌"
                 "(수탁은행 보유내역)·펀드 자료로 확인할 다음 조치를 적는다.")

LAG_METRICS = ("raum_change_pct",)  # 보통 연 1회 갱신되는 지표: 13F 누적 순매매를 보조 지표로 함께 잰다
LAG_COMPANION = "net_trade_4q_ratio"
LAG_COMPANION_LABEL = "13F 최근 4개 분기 누적 순매매 비율"
LAG_WATCH = -0.15   # 이 값 이하이면 유지로 쓸 수 없다(사후 적중 시험 설계의 '근접' 수준)
LAG_BREACH = -0.25  # 사후 적중 시험이 운용자산 이탈 사건으로 본 수준
LAG_NOTE = ("companion.level 이 있는 가정은 지표(Form ADV 규제 기준 운용자산 1년 변화율)가 보통 연 1회 갱신되는 값이라 최근 변화를 늦게 "
            "보여 준다. 같은 운용사의 13F 최근 4개 분기 누적 순매매 비율(companion.value, 음수는 순매도)이 −15% 이하이면 이 가정을 "
            "유지나 확인 불가로 쓰지 않는다(제출하면 반려된다). 약화로 쓰고, Form ADV 값도 기준을 벗어났으면 종전대로 훼손 여부를 "
            "판단한다. 가정 설명에 Form ADV 값과 13F 누적 순매매 비율을 함께 적는다. 13F 순매도는 고객 자금 유출과 같은 말이 아니므로"
            "(현금 비중 확대나 13F 대상이 아닌 자산으로의 이동일 수 있다) 위탁 계좌 자금 흐름과 운용사 확인을 다음 조치로 적는다.")

RULE_TEXT = ("권고 기준표: 중요도 4 이상인 가정이 훼손이면 심층 점검 상정, 그 밖에 약화나 훼손이 하나라도 있으면 관찰대상 편입 검토, 둘 다 "
             "없으면 유지. 공개 자료로 확인 불가인 가정은 권고를 올리지 않는다.")


def lag_level(value) -> str | None:
    """13F 최근 4개 분기 누적 순매매 비율의 수준: −25% 이하 'breach', −15% 이하 'watch', 그 밖(값 없음 포함)은 None."""
    if value is None:
        return None
    v = float(value)
    return "breach" if v <= LAG_BREACH + 1e-12 else "watch" if v <= LAG_WATCH + 1e-12 else None


def near_threshold(op: str, value, lo, hi=None, unit: str = "") -> bool:
    """측정값이 기준(하한·상한) 가운데 하나의 경계 안에 있는가. 비교 방식 '=='·'none', 공시 그대로의 단위, 기준 0 은 대상이 아니다."""
    if value is None or lo is None or op not in ("<=", "<", ">=", ">", "between") or unit in EXACT_UNITS:
        return False
    bounds = [lo] + ([hi] if op == "between" and hi is not None else [])
    width = abs(float(hi) - float(lo)) if op == "between" and hi is not None else None
    for b in bounds:
        if not b:
            continue
        tol = abs(b) * BOUNDARY_REL
        if width:
            tol = min(tol, width * BOUNDARY_BAND_SHARE)
        if unit == "개":
            tol = max(tol, BOUNDARY_MIN_COUNT)
        if abs(float(value) - float(b)) <= tol + 1e-12:
            return True
    return False


def rule_recommendation(statuses: dict[str, str], importance: dict[str, int], soft: set[str] | None = None) -> str:
    """최종 가정 상태 → 규칙 기준 권고. soft: 훼손이어도 심층 점검의 근거로 세지 않는 가정(경계값, 운용사 전체 값으로만 본 전략 단위 약속)."""
    soft = soft or set()
    broken = [a for a, s in statuses.items() if s == "BROKEN"]
    weak = [a for a, s in statuses.items() if s == "WEAKENED"]
    if any(importance.get(a, 3) >= DECISIVE_IMPORTANCE and a not in soft for a in broken):
        return "REVIEW"
    if broken or weak:
        return "WATCH"
    return "MAINTAIN"


def rule_basis(statuses: dict[str, str], importance: dict[str, int], soft: set[str] | None = None) -> list[str]:
    """규칙 기준 권고를 정한 가정 id(화면의 '규칙 기준' 설명용)."""
    soft = soft or set()
    rec = rule_recommendation(statuses, importance, soft)
    if rec == "REVIEW":
        return [a for a, s in statuses.items() if s == "BROKEN" and importance.get(a, 3) >= DECISIVE_IMPORTANCE and a not in soft]
    if rec == "WATCH":
        return [a for a, s in statuses.items() if s in ("BROKEN", "WEAKENED")]
    return []


def steps_apart(a: str, b: str) -> int:
    return abs(REC_ORDER.index(a) - REC_ORDER.index(b))

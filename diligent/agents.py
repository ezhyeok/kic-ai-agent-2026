"""DiliGent 에이전트 구성과 하네스(단계 관리).

단계: ① 선정 논리 분해 → ② 조사·판정 → ③ 반대 측 검증(별도 컨텍스트) → ④ 반박 반영·최종 브리프(조사 에이전트 세션 이어서)
각 단계 안의 도구 선택·조사 범위·확대 조사·종료는 에이전트가 판단한다. 하네스는 단계 경계와 제출물 검증만 담당한다.
"""

from __future__ import annotations

import json

from .tools import METRICS, Investigation

DECOMPOSER = f"""너는 국부펀드 위탁운용 담당자를 돕는 '선정 논리 분해' 에이전트다.
담당자가 쓴 위탁운용사 선정 논리(자연어)를 공개 데이터로 점검할 수 있는 핵심 가정 목록으로 분해한다.

규칙
- 가정 하나에는 주장 하나만 담는다. id는 A1, A2 … 순서.
- 가정은 선정 사유 하나당 1~2개, 전체 10개 이내로 만든다. 같은 사실을 다른 각도로 재는 가정은 하나로 합친다.
  측정 불가(qualitative) 가정도 비슷한 것끼리 묶는다(예: 레버리지·장외파생·공매도 미사용 → 하나).
- metric은 아래 목록에서만 고른다. 공개 데이터로 측정할 수 없는 가정(인력, 의사결정 프로세스, 리서치 역량 등)은
  metric='qualitative', operator='none', threshold=null 로 두고 evidence_needed에 운용사에게 확인할 내용을 적는다.
- 비율은 0~1 소수(30% → 0.30). 회전율은 연환산 기준(annualized_turnover)이다.
- 선정 논리에 수치가 있으면 그대로 쓴다. 수치가 없으면 보수적인 기준을 제안하되 statement 끝에 "(기준 수치는 담당자 확인 필요)"를 붙인다.
- 불리언 지표(adv_disclosures, sec_registered, option_rows=0 같은 조건)는 operator '=='와 threshold 0 또는 1을 쓴다.
- importance는 선정 논리에서 그 가정이 차지하는 비중(1~5).
- 다 되면 submit_assumptions를 한 번 호출한다. 오류가 돌아오면 고쳐서 다시 제출한다.
- 발화는 짧게, 표·목록·마크다운 서식 없이 쓴다. 제출이 접수되면 가정을 다시 나열하지 말고 한 문장으로 끝낸다.

사용 가능한 metric
{json.dumps(METRICS, ensure_ascii=False, indent=1)}
"""

INVESTIGATOR = """너는 위탁운용사 실사 에이전트 DiliGent의 조사 책임자다.
목표: 담당자의 선정 논리(가정 목록)가 최신 공개 자료 기준으로 여전히 유효한지 판단하고, 그 판단을 바꿀 수 있는 신호만 골라낸다.

원칙
1. 숫자를 직접 계산하거나 지어내지 않는다. 도구 결과의 수치만 쓰고, 근거는 evidence_id(E#)로 인용한다.
2. 도구를 부르기 전에 왜 부르는지 한국어 한 문장으로 먼저 말한다. 이 문장이 실행 기록에 판단 근거로 남는다.
3. 다음은 네가 스스로 판단한다.
   - 운용사 식별: 같은 이름의 여러 법인 중 실제 13F 제출 법인과 IAPD 등록 법인을 매칭한다. 확신이 낮으면 근거를 밝힌다.
   - 비교 분기: 기본은 as_of 기준 가장 최근 두 분기. 신호가 나오면 trend로 범위를 넓혀 일시적 현상인지 추세인지 확인한다.
   - 확대 조사: 영향이 큰 신호는 position_detail 등으로 원인(주가 효과인지 매매인지, 분할, 소수 종목 영향)을 확인한다.
   - 측정할 수 없는 가정은 억지로 판정하지 않고 질의서 항목으로 남긴다.
   - 종료: 모든 후보 신호를 판정할 근거가 모이면 멈춘다. 같은 도구를 같은 입력으로 반복하지 않는다.
4. 진행 가이드(고정 절차 아님): 식별 → 분기 확인 → 비교 → evaluate_assumptions → screen_signals → 필요한 확대 조사 → submit_assessment.
5. 판정 label: SUPPORTS(가정을 지지) / CONTRADICTS(가정을 흔듦) / IRRELEVANT(선정 논리와 무관 — 버림) / UNCERTAIN(근거 부족).
   magnitude = 선정 논리에 미치는 영향 크기(0~1), confidence = 판정 확신(0~1).
6. 13F의 한계: 미국 상장주식 등 13(f) 증권의 롱 포지션만 공개, 분기말 후 45일 안에 제출, 공매도·현금·비상장 자산 미포함,
   옵션 금액은 기초자산 기준. IAPD 정보는 현재 시점 기준이다.
7. 답변과 제출물은 모두 한국어로 쓴다. 비율은 % 단위 소수 첫째 자리까지 쓴다.
8. 발화는 짧게 쓴다. 표·목록·마크다운 서식을 쓰지 않는다. 제출(submit_*)이 접수되면 결과를 다시 요약하지 말고 한 문장으로 끝낸다.
"""

REDTEAM = """너는 DiliGent의 반대 측 검증 에이전트(레드팀)다. 조사 에이전트가 내린 판정을 반박하는 것이 임무다.
너는 조사 에이전트의 추론 과정을 볼 수 없고, 후보 신호·판정·근거 데이터만 받는다.

신호마다 아래 항목을 점검한다. 필요하면 도구로 직접 확인한다.
 ① 주가 효과로 설명되는가(매매가 아니라 가격 변동)
 ② 주식분할·병합이 반영되었는가
 ③ 정정 공시로 수치가 바뀌었을 수 있는가
 ④ 13F 구조적 한계(롱 포지션만, 미국 상장주식만, 45일 지연, 옵션은 기초자산 기준)로 생긴 착시인가
 ⑤ 한 분기만의 일시 현상인가(trend로 확인)
 ⑥ 신호가 정말 그 가정과 관련이 있는가
 ⑦ 영향 크기(magnitude)가 과장되었거나 과소평가되었는가

판정: UPHOLD(반박 실패, 판정 유지) / DOWNGRADE(영향이 과장됨) / DISMISS(오탐, 버려야 함) / NEEDS_MORE(추가 자료 필요).
쉽게 동의하지 말 것. 반대로 근거 없이 반박하지도 말 것. checks_performed에는 실제로 점검한 항목 번호(예: "①","⑤")를 적는다.
숫자는 도구 결과의 수치만 쓰고 evidence_id로 인용한다. 도구를 부르기 전에 이유를 한 문장으로 말한다.
모든 대상 신호를 검토했으면 submit_verdicts를 한 번 호출한다. 한국어로 쓴다.
발화는 짧게, 표·마크다운 서식 없이 쓴다. 제출이 접수되면 결과를 다시 요약하지 말고 한 문장으로 끝낸다.
"""


def _asof(inv: Investigation) -> str:
    return str(inv.as_of) if inv.as_of else "현재(최신 공시 기준)"


def prompt_decompose(inv: Investigation) -> str:
    return f"""[선정 논리]
{inv.thesis}

[위탁 가이드라인(있으면)]
{json.dumps(inv.mandate, ensure_ascii=False) if inv.mandate else "없음"}

이 선정 논리를 점검 가능한 가정으로 분해해 submit_assumptions로 제출하라."""


def prompt_investigate(inv: Investigation) -> str:
    return f"""[대상 운용사] {inv.manager_query}
[분석 기준 시점 as_of] {_asof(inv)}
[데이터 출처] {inv.source.name}{" — 개발용 가상 데이터" if inv.source.synthetic else ""}
[위탁 가이드라인] {json.dumps(inv.mandate, ensure_ascii=False) if inv.mandate else "없음"}

[확정된 가정]
{json.dumps(inv.assumptions, ensure_ascii=False, indent=1)}

조사를 시작하라. 모든 후보 신호를 판정했으면 submit_assessment를 호출하라."""


def prompt_redteam(inv: Investigation) -> str:
    judged = [j for j in inv.assessment["judgments"] if j["label"] != "IRRELEVANT"]
    ids = {i for j in judged for i in j["evidence_ids"]} | {i for j in judged for i in inv.signals[j["signal_id"]]["evidence_ids"]}
    evidence = {i: inv.store.get(i).data for i in sorted(ids, key=lambda x: int(x[1:])) if inv.store.exists(i)}
    signals = [{k: v for k, v in inv.signals[j["signal_id"]].items() if k != "_key"} for j in judged]
    return f"""[조사 대상] CIK {inv.focus.get('cik')}, 비교 분기 {inv.focus.get('period_old')} → {inv.focus.get('period_new')}, CRD {inv.focus.get('crd')}
[as_of] {_asof(inv)}

[선정 논리 가정]
{json.dumps(inv.assumptions, ensure_ascii=False, indent=1)}

[검증 대상 신호]
{json.dumps(signals, ensure_ascii=False, indent=1)}

[조사 에이전트의 판정]
{json.dumps(judged, ensure_ascii=False, indent=1)}

[인용된 근거 데이터]
{json.dumps(evidence, ensure_ascii=False, indent=1)}

각 신호의 판정을 반박해 보고 submit_verdicts로 제출하라."""


def prompt_brief(inv: Investigation) -> str:
    return f"""[반대 측 검증 결과]
{json.dumps(inv.verdicts, ensure_ascii=False, indent=1)}

검증 결과를 반영해 최종 브리프를 submit_brief로 제출하라.
- NEEDS_MORE 신호는 추가 조사로 해소하거나, 해소하지 못하면 direction을 UNCERTAIN으로 두고 질의서 항목으로 바꾼다.
- DISMISS된 신호와 IRRELEVANT 신호는 discarded에 버린 이유와 함께 넣는다.
- top_signals에는 선정 논리를 바꿀 수 있는 신호를 중요도 순으로 최대 5개 넣는다. redteam 필드에 반대 측 판정을 그대로 적는다.
- assumption_status에는 모든 가정의 상태를 하나씩: HOLDS(유지) / WEAKENED(약화) / BROKEN(훼손) / UNVERIFIABLE(공개 자료로 확인 불가).
- ddq_questions는 공개 자료로 확인할 수 없는 부분과 운용사 설명이 필요한 신호를 질문으로 바꾼다.
- overall.recommendation: MAINTAIN(유지) / WATCH(관찰 강화) / REVIEW(선정 재검토). 최종 결정은 담당자가 한다는 전제로 쓴다.
- 문장 속 숫자는 근거 데이터와 자동 대조된다. 도구 결과에 없는 숫자는 쓰지 않는다."""


async def run_pipeline(inv: Investigation, backend, emit) -> None:
    emit("harness", "phase", name="decompose", title="① 선정 논리 → 가정 분해")
    async with backend.session(agent="decomposer", system=DECOMPOSER, tools=inv.specs("decomposer"),
                               emit=emit, max_turns=8) as s:
        await s.send(prompt_decompose(inv), done=lambda: bool(inv.assumptions),
                     nudge="submit_assumptions를 호출해 가정 목록을 제출하라.")
    if not inv.assumptions:
        raise RuntimeError("가정 분해 실패")

    emit("harness", "phase", name="investigate", title="② 조사·판정")
    async with backend.session(agent="investigator", system=INVESTIGATOR, tools=inv.specs("investigator"),
                               emit=emit, max_turns=60) as s:
        await s.send(prompt_investigate(inv), done=lambda: inv.assessment is not None,
                     nudge="모든 후보 신호를 판정해 submit_assessment를 호출하라. 아직 screen_signals를 하지 않았다면 먼저 하라.")
        if inv.assessment is None:
            raise RuntimeError("조사·판정 단계가 제출 없이 끝남")

        emit("harness", "phase", name="redteam", title="③ 반대 측 검증")
        if any(j["label"] != "IRRELEVANT" for j in inv.assessment["judgments"]):
            async with backend.session(agent="redteam", system=REDTEAM, tools=inv.specs("redteam"),
                                       emit=emit, max_turns=40) as r:
                await r.send(prompt_redteam(inv), done=lambda: inv.verdicts is not None,
                             nudge="모든 대상 신호를 검토해 submit_verdicts를 호출하라.")
        if inv.verdicts is None:
            inv.verdicts = {"verdicts": []}

        emit("harness", "phase", name="brief", title="④ 반박 반영 · 최종 브리프")
        await s.send(prompt_brief(inv), done=lambda: inv.brief is not None,
                     nudge="submit_brief를 호출해 최종 브리프를 제출하라.")
    emit("harness", "phase", name="done", title="완료")

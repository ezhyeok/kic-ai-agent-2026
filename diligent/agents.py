"""DiliGent 에이전트 구성과 하네스(단계 관리). 이미 선정된 위탁운용사의 정기 점검(사후관리)용.

단계: ① 선정 논리 분해(또는 담당자가 확정한 가정 불러오기) → ② 조사·판정 → ③ 반대 측 검증(별도 컨텍스트)
      → [③-1 반대 측이 추가 조사를 요청했으면: 다시 조회 → 판정 갱신(조사 에이전트 세션 이어서, 한 번, 조회 수 한도)]
      → ④ 반박 반영·최종 브리프(조사 에이전트 세션 이어서)
역할 지시문은 diligent/skills/ 의 Agent Skills(SKILL.md)에 있다. 여기서는 스킬 본문에 코드가 가진 값(지표 목록, 편향 목록)과
실행마다 달라지는 자료를 붙인다. 단계 안의 조사 경로·도구 선택·계획 변경·종료는 에이전트가 정하고, 하네스는 단계 경계와
제출물 검증(도구 쪽)만 맡는다.
"""

from __future__ import annotations

import json
import re

from . import skills
from .fund_review import FUND_METRICS, FUND_SKILL
from .tools import BIAS_LABELS, FOLLOWUP_LOOKUPS_MAX, LABEL_WORDS, METRICS, Investigation

# 세 에이전트가 함께 따르는 규칙(점검의 범위, 해석 규칙, 도구 결과를 다루는 규칙, 글쓰기 규칙)
SHARED = skills.load_skill(skills.SHARED)
POSITIONING = skills.section(SHARED, "점검의 범위")
DOMAIN = skills.section(SHARED, "해석 규칙")
TOOL_RULES = skills.section(SHARED, "도구 결과를 다루는 규칙")
WRITING = skills.section(SHARED, "글쓰기 규칙")


def _system(skill: str, *extra: str) -> str:
    """역할 스킬 본문 + 코드가 붙이는 값 + 공통 규칙."""
    return "\n\n".join([skills.load_skill(skill).strip(), *[x.strip() for x in extra], SHARED.strip()]) + "\n"


DECOMPOSER = _system(
    skills.ROLE_SKILLS["decomposer"][0],
    "## 편향 목록 (bias 필드에 넣는 값: 한국어 이름. 문장에는 한국어 이름을 쓴다)\n"
    + json.dumps(BIAS_LABELS, ensure_ascii=False, indent=1),
    "## 지표 목록 (metric 필드에 넣는 값: 설명. 문장에는 쓰지 않는다)\n" + json.dumps(METRICS, ensure_ascii=False, indent=1),
)
INVESTIGATOR = _system(skills.ROLE_SKILLS["investigator"][0])
REDTEAM = _system(skills.ROLE_SKILLS["redteam"][0])
BRIEF = skills.load_skill(skills.ROLE_SKILLS["investigator"][1])  # ④ 단계 지시문(조사 에이전트 세션에 이어서 보낸다)

# ---------------------------------------------------------------- 펀드 모드(등록 펀드 한 개가 투자설명서의 약속대로 운용되는지)
# 운용사 모드 스킬 본문은 그대로 두고, 운용사 전체 기준(13F)에 관한 구획만 펀드 스킬(reviewing-registered-funds)의 '단계 — 제목'
# 구획으로 바꿔 넣는다. 단계: 분해 / 조사 / 반대 측 / 브리프 / 공통. '단계 — 역할'은 본문 첫머리(제목·소개)를 바꾼다.
FUND = skills.load_skill(FUND_SKILL)


def _sections(body: str) -> tuple[str, list[tuple[str, str]]]:
    """스킬 본문 → (첫 '## ' 앞부분, [(구획 제목, 내용)])."""
    head: list[str] = []
    secs: list[tuple[str, list[str]]] = []
    for line in body.splitlines():
        if line.startswith("## "):
            secs.append((line[3:].strip(), []))
        elif secs:
            secs[-1][1].append(line)
        else:
            head.append(line)
    return "\n".join(head).strip(), [(t, "\n".join(lines).strip()) for t, lines in secs]


def fund_variant(body: str, stage: str) -> str:
    """운용사 모드 스킬 본문 → 펀드 모드 본문. 같은 제목의 구획이 없는 펀드 구획은 끝에 붙인다."""
    fund = {t: x for t, x in _sections(FUND)[1] if t.startswith(f"{stage} — ")}
    head, secs = _sections(body)
    used = {f"{stage} — 역할"}
    out = [fund.get(f"{stage} — 역할", head)]
    for title, text in secs:
        used.add(f"{stage} — {title}")
        out.append(f"## {title}\n\n{fund.get(f'{stage} — {title}', text)}")
    out += [f"## {t.split(' — ', 1)[1]}\n\n{x}" for t, x in fund.items() if t not in used]
    return "\n\n".join(p for p in out if p) + "\n"


FUND_SHARED = fund_variant(SHARED, "공통")


def _fund_system(skill: str, stage: str, *extra: str) -> str:
    """펀드 모드: 역할 스킬 본문(펀드 구획으로 바꾼 것) + 코드가 붙이는 값 + 공통 규칙(펀드 구획으로 바꾼 것)."""
    return "\n\n".join([fund_variant(skills.load_skill(skill), stage).strip(), *[x.strip() for x in extra],
                        FUND_SHARED.strip()]) + "\n"


FUND_DECOMPOSER = _fund_system(
    skills.ROLE_SKILLS["decomposer"][0], "분해",
    "## 편향 목록 (bias 필드에 넣는 값: 한국어 이름. 문장에는 한국어 이름을 쓴다)\n"
    + json.dumps(BIAS_LABELS, ensure_ascii=False, indent=1),
    "## 지표 목록 (metric 필드에 넣는 값: 설명. 문장에는 쓰지 않는다. 펀드 모드에서 고를 수 있는 지표)\n"
    + json.dumps(FUND_METRICS, ensure_ascii=False, indent=1),
)
FUND_INVESTIGATOR = _fund_system(skills.ROLE_SKILLS["investigator"][0], "조사")
FUND_REDTEAM = _fund_system(skills.ROLE_SKILLS["redteam"][0], "반대 측")
FUND_BRIEF = fund_variant(BRIEF, "브리프")

SYSTEMS = {
    "manager": {"decomposer": DECOMPOSER, "investigator": INVESTIGATOR, "redteam": REDTEAM, "brief": BRIEF},
    "fund": {"decomposer": FUND_DECOMPOSER, "investigator": FUND_INVESTIGATOR, "redteam": FUND_REDTEAM, "brief": FUND_BRIEF},
}


def mode_of(inv) -> str:
    """실행 모드: 'fund'(등록 펀드 한 개) 또는 'manager'(위탁운용사, 기본)."""
    return "fund" if getattr(inv, "mode", "manager") == "fund" else "manager"


def skills_used(mode: str = "manager") -> dict[str, list[str]]:
    """실행 결과에 남기는 역할별 스킬 이름(펀드 모드는 펀드 스킬이 공통 규칙 앞에 들어간다)."""
    out = {role: [*names, skills.SHARED] for role, names in skills.ROLE_SKILLS.items()}
    if mode == "fund":
        out = {role: [*names[:-1], FUND_SKILL, names[-1]] for role, names in out.items()}
    return out


def _fund_target(inv) -> str:
    src = inv.source
    s = src.fund
    if s is None:
        return (f"'{getattr(inv, 'fund_query', '') or inv.manager_query}' — 시리즈가 아직 정해지지 않았다. 펀드 검색으로 시리즈 ID를 정하고 "
                "무엇으로 정했는지 밝힌다.")
    c = src.fund_class
    return f"{src.fund_label()} — 시리즈 ID {s.series_id}{f', 클래스 {c.class_id}' if c else ''}, 등록 법인 {s.registrant_name}"


def _promise_source(inv) -> str:
    t = getattr(inv, "thesis_source", None) or {}
    if t.get("kind") == "prospectus":
        parts = [t.get("form") or "투자설명서", f"{t['filing_date']} 제출" if t.get("filing_date") else "", t.get("source_url") or ""]
        return "펀드 투자설명서의 투자목적·주요 투자전략 원문(" + ", ".join(p for p in parts if p) + ")"
    return "담당자가 입력한 투자 논리(투자설명서 원문이 아님)"

# 에이전트가 말한 계획: "조사 계획: …", "검증 계획: …", "계획 변경: …"(줄 첫머리). 빈 줄이나 다음 표지 앞까지를 한 계획으로 본다.
_PLAN = re.compile(
    r"^[ \t]*(?P<kind>(?:조사|검증)[ \t]*계획|계획[ \t]*변경)[ \t]*[:：][ \t]*(?P<text>.+?)"
    r"(?=\n[ \t]*\n|\n[ \t]*(?:(?:조사|검증)[ \t]*계획|계획[ \t]*변경)[ \t]*[:：]|\Z)",
    re.M | re.S,
)


class Prompt(str):
    """에이전트에게 보내는 요청 글. 값(str)은 지금까지와 같은 글(실행 자료 → 지시문)이고, 끝부분의 지시문(head: 실행·운용사가
    달라도 같은 글)과 그 앞의 실행 자료(body)를 따로 들고 있다.

    Codex 실행 계층(codex_backend.compose)은 지시문을 앞에 두고 실행 자료를 뒤에 보낸다(lead → body). 그러면 실행이 바뀌어도
    요청의 앞부분(도구 정의 → developer 지시문 → 이 지시문)이 같아져 OpenAI 프롬프트 캐시(같은 앞부분 1024토큰 이상)를 더 쓴다.
    lead 는 지시문을 앞에 둘 때의 문구다(위치를 가리키는 말만 다르다. 없으면 head). Claude 경로는 값을 그대로 보낸다."""

    head: str
    body: str
    lead: str

    def __new__(cls, text: str, head: str, lead: str | None = None):
        if not text.endswith(head):
            raise ValueError("head 는 요청 글의 끝부분이어야 한다")
        obj = super().__new__(cls, text)
        obj.head = head
        obj.body = text[: len(text) - len(head)].rstrip()
        obj.lead = (lead or head).strip()
        return obj


# 요청마다 끝에 붙는 지시문(실행마다 같은 글). Codex 경로는 이것을 요청의 맨 앞에 둔다(Prompt.lead).
DECOMPOSE_HEAD = """이 선정 논리를 점검 가능한 가정으로 분해하고, 가정마다 반증 조건을 붙여라. 선정 논리 문장에 판단 편향의 흔적이 뚜렷하면 함께 표시하고,
없으면 빈 목록으로 둔다. 둘을 submit_assumptions로 한 번에 제출하라.
접수되면 "가정 N개를 제출했다." 한 문장만 쓰고 끝낸다(제출한 가정은 화면에 그대로 표시된다)."""
FUND_DECOMPOSE_HEAD = """이 약속을 점검 가능한 가정으로 분해하고, 가정마다 반증 조건을 붙여라. 약속 문구는 원문 그대로 인용한다. 홍보성 문구나 판단 편향의 흔적이
뚜렷하면 함께 표시하고, 없으면 빈 목록으로 둔다. 둘을 submit_assumptions로 한 번에 제출하라.
접수되면 "가정 N개를 제출했다." 한 문장만 쓰고 끝낸다(제출한 가정은 화면에 그대로 표시된다)."""
INVESTIGATE_HEAD = """첫 발화는 "조사 계획:"으로 시작하는 한두 문장이다. 그다음 조사를 시작하라. 계획을 바꾸면 "계획 변경:"으로 이유를 말한다.
모든 후보 신호(직접 등록한 신호 포함)를 판정했으면 submit_assessment를 호출하라.
접수되면 "판정 N건을 제출했다." 한 문장만 쓰고 끝낸다(판정 내용은 화면에 그대로 표시되므로 다시 설명하지 않는다)."""
REDTEAM_HEAD = """첫 발화는 "검증 계획:"으로 시작하는 한두 문장이다. 근거에서 네 판단을 먼저 세우고 주장과 견준다.
판정마다 다른 설명이 가능한지 따지고, 버린 신호는 되살릴지 판단해 submit_verdicts로 한 번에 제출하라.
접수되면 "검증 결과 N건을 제출했다." 한 문장만 쓰고 끝낸다(검증 내용은 화면에 그대로 표시되므로 다시 설명하지 않는다)."""
BRIEF_HEAD = "검증 결과를 반영해 아래 지침대로 최종 브리프를 submit_brief로 제출하라.\n\n"
BRIEF_LEAD = "요청 끝의 [반대 측 검증 결과]를 반영해 아래 지침대로 최종 브리프를 submit_brief로 제출하라.\n\n"
# 반대 측 추가 조사 요청(NEEDS_MORE) → 브리프 전 추가 조사 단계(한 번, 조회 FOLLOWUP_LOOKUPS_MAX 번까지). 조사 세션에 이어서 보낸다.
_FOLLOWUP_RULES = f"""최종 브리프를 쓰기 전에 요청마다 한 번 더 확인하라. 이 단계는 한 번뿐이고 조회는 모두 합쳐 {FOLLOWUP_LOOKUPS_MAX}번까지다.
- 공개 자료(이 세션의 조회 도구)로 답할 수 있으면 요청한 내용을 겨냥해 조회하고, 그 결과로 판정(label)을 다시 정한다.
  evidence_ids에 이번에 조회한 근거 ID를 넣는다(outcome: RECHECKED). 조회해도 판단할 수 없으면 label을 UNCERTAIN으로 두고 운용사 질문을 쓴다.
- 공개 자료로 답할 수 없으면 조회하지 않는다. 어느 공시에 왜 그 자료가 없는지 finding에 적고, label은 UNCERTAIN, 운용사에 보낼 질문을
  manager_question에 쓴다(outcome: PUBLIC_DATA_UNAVAILABLE). 이 질문은 브리프의 추가 질의로 들어간다. 조회 횟수를 채우려고 조회하지 않는다.
- 가정 수치 점검·후보 신호 선별·운용사 검색은 다시 하지 않는다(반대 측이 검토한 판정의 바탕을 바꾸지 않는다).
- 조회하기 전에 무엇을 확인하려는지 한 문장으로 말한다. finding의 숫자는 도구 결과의 값만 쓴다.
요청마다 결과 하나씩 submit_followup으로 한 번에 제출하라. 접수되면 "추가 조사 결과 N건을 제출했다." 한 문장만 쓰고 끝낸다.
최종 브리프는 다음 요청에서 쓴다."""
FOLLOWUP_HEAD = "반대 측이 위 [반대 측 추가 조사 요청]의 신호에 자료가 더 필요하다고 했다. " + _FOLLOWUP_RULES
FOLLOWUP_LEAD = "반대 측이 요청 끝의 [반대 측 추가 조사 요청]에 적힌 신호에 자료가 더 필요하다고 했다. " + _FOLLOWUP_RULES


def _asof(inv: Investigation) -> str:
    return str(inv.as_of) if inv.as_of else "현재(최신 공시 기준)"


def _json(x) -> str:
    return json.dumps(x, ensure_ascii=False, indent=1)


def watch_plans(inv: Investigation, emit):
    """실행 기록에 남기는 함수(emit)를 감싸, 조사·반대 측 에이전트가 말한 계획과 계획 변경을 따로 기록한다.

    기록: inv.plans 에 {agent, change, text}, 실행 기록에 kind="plan" 이벤트(text, change)."""

    def watched(agent: str, kind: str, **data):
        emit(agent, kind, **data)
        if kind != "text" or agent not in ("investigator", "redteam"):
            return
        for m in _PLAN.finditer(str(data.get("text") or "").replace("**", "")):
            text = " ".join(m.group("text").split())
            if not text:
                continue
            change = m.group("kind").startswith("계획")
            inv.plans.append({"agent": agent, "change": change, "text": text})
            emit(agent, "plan", text=text, change=change)

    return watched


def prompt_decompose(inv: Investigation) -> Prompt:
    mandate = json.dumps(inv.mandate, ensure_ascii=False) if inv.mandate else "없음"
    if mode_of(inv) == "fund":
        # 지수 추종 약속을 '최근 12개월 벤치마크 대비 차이'로 잴 수 있는지(벤치마크가 같은 지수를 따르는지)는 코드가 정해 알린다
        note = inv.benchmark_note() if callable(getattr(inv, "benchmark_note", None)) else None
        bench = f"[벤치마크] {note}\n" if note else ""
        text = f"""[펀드의 약속] 출처: {_promise_source(inv)}
{inv.thesis}

[대상 펀드] {_fund_target(inv)}
{bench}[위탁 가이드라인(있으면)]
{mandate}

""" + FUND_DECOMPOSE_HEAD
        return Prompt(text, FUND_DECOMPOSE_HEAD, FUND_DECOMPOSE_HEAD.replace("이 약속을", "아래 약속을", 1))
    # 13F 가 아닌 자료로 하는 점검: 어떤 자료로 재는지(무엇을 잴 수 없는지)를 가정을 나누는 단계에도 알린다
    scope = f"[데이터 출처] {inv.source.name}{_scope_note(inv)}\n\n" if _scope_note(inv) else ""
    text = f"""[선정 논리]
{inv.thesis}

[위탁 가이드라인(있으면)]
{mandate}

{scope}""" + DECOMPOSE_HEAD
    return Prompt(text, DECOMPOSE_HEAD, DECOMPOSE_HEAD.replace("이 선정 논리를", "아래 선정 논리를", 1))


def _manager_hint(inv: Investigation) -> str:
    """담당자가 운용사 자동완성 후보에서 고른 법인 번호(있으면). 검색 결과로 확인한 번호만 도구에 쓸 수 있다."""
    h = getattr(inv, "manager_hint", None) or {}
    ids = " · ".join(f"{k.upper()} {h[k]}" for k in ("cik", "crd") if h.get(k))
    if ids and h.get("name"):
        ids = f"{h['name']} ({ids})"
    if ids and h.get("by") == "name":  # 담당자는 이름만 적었고, 그 이름과 맞는 최근 13F 제출 법인이 하나뿐이라 서버가 정했다(resolve)
        return (f"\n[이름으로 정한 법인] {ids} (담당자가 목록에서 고르지 않고 이름만 적었다. 그 이름과 맞는 최근 13F 제출 법인이 이 법인 "
                "하나뿐이다. 운용사 검색 결과에서 같은 번호를 확인한 뒤 그 법인으로 점검한다. 검색 결과에 없으면 그 사실을 밝힌다)")
    return (f"\n[담당자가 고른 법인] {ids} (운용사 후보 목록에서 선택. 운용사 검색 결과에서 같은 번호를 확인한 뒤 그 법인으로 점검한다. "
            f"검색 결과에 없으면 그 사실을 밝힌다)") if ids else (
        "\n[법인] 담당자가 정하지 않았다(목록에서 고르지 않았고 이름으로도 하나로 정해지지 않았다). 운용사 검색에서 이름이 맞는 최근 13F "
        "제출 법인이 하나뿐일 때만 그 법인으로 점검한다. 여럿이면 하나를 고르지 않고 후보를 밝힌 뒤 멈춘다")


def _scope_note(inv: Investigation) -> str:
    """데이터 소스가 스스로 밝히는 자료의 범위(scope_note). 13F 가 아닌 자료로 점검할 때만 있다(예: 올린 위탁 계좌 파일, diligent/custody.py)."""
    note = str(getattr(inv.source, "scope_note", "") or "").strip()
    return f" — {note}" if note else ""


def prompt_investigate(inv: Investigation) -> Prompt:
    src = inv.assumptions_source or {}
    origin = ("담당자가 확정한 가정" + (f"(실행 {src['from_run']}에서 불러옴)" if src.get("from_run") else "")
              if src.get("kind") == "confirmed" else "이번 실행에서 선정 논리를 분해한 가정")
    if src.get("kind") == "confirmed" and isinstance(src.get("staff"), dict):
        # 담당자가 가정 점검 화면에서 기준을 확인·확정했다: 그 기준을 에이전트가 제안한 값처럼 쓰지 않게 알린다
        origin += ". 담당자가 수치 기준을 모두 확인해 확정했다(threshold_origin이 confirmed). 상태를 설명할 때 '담당자 확정 기준'이라고 쓴다"
    flags = [{k: f[k] for k in ("bias_label", "quote", "why")} for f in inv.thesis_bias_flags]
    # 기준 수치를 가정 분해 단계가 제안한 가정(tools.Investigation._threshold_origin): 담당자가 준 기준처럼 쓰지 않게 알린다
    proposed_note = (". threshold_proposed가 true인 가정의 기준 수치는 선정 논리·가이드라인에 없어 가정 분해 단계가 제안한 값이다. 그 "
                     "가정의 상태를 설명할 때는 '에이전트 제안 기준'이라고 밝힌다"
                     if any(a.get("threshold_proposed") for a in inv.assumptions) else "")
    if mode_of(inv) == "fund":
        origin = origin.replace("선정 논리를 분해한", "펀드의 약속을 분해한")
        text = f"""[대상 펀드] {_fund_target(inv)}
[분석 기준 시점 as_of] {_asof(inv)}
[데이터 출처] {inv.source.name}{" — 개발용 가상 데이터" if inv.source.synthetic else ""}
[약속의 출처] {_promise_source(inv)}
[위탁 가이드라인] {json.dumps(inv.mandate, ensure_ascii=False) if inv.mandate else "없음"}
[가정의 출처] {origin}

[확정된 가정] (importance는 약속에서의 비중 1~5, falsifier는 반증 조건{proposed_note})
{_json(inv.assumptions)}

[문구 편향 점검] {"표시 없음" if not flags else ""}
{_json(flags) if flags else ""}

""" + INVESTIGATE_HEAD
        return Prompt(text, INVESTIGATE_HEAD)
    text = f"""[대상 운용사] {inv.manager_query}{_manager_hint(inv)}
[분석 기준 시점 as_of] {_asof(inv)}
[데이터 출처] {inv.source.name}{" — 개발용 가상 데이터" if inv.source.synthetic else ""}{_scope_note(inv)}
[위탁 가이드라인] {json.dumps(inv.mandate, ensure_ascii=False) if inv.mandate else "없음"}
[가정의 출처] {origin}

[확정된 가정] (importance는 선정 논리에서의 비중 1~5, falsifier는 반증 조건{proposed_note})
{_json(inv.assumptions)}

[선정 논리 편향 점검] {"표시 없음" if not flags else ""}
{_json(flags) if flags else ""}

""" + INVESTIGATE_HEAD
    return Prompt(text, INVESTIGATE_HEAD)


# 반대 측에 넘기는 판정 항목: 주장만(판정 사유 rationale 과 조사 요약은 넘기지 않는다)
CLAIM_KEYS = ("signal_id", "label", "assumption_ids", "magnitude", "confidence", "evidence_ids")


def prompt_redteam(inv: Investigation) -> Prompt:
    judgments = inv.assessment["judgments"]
    claims = [{k: j[k] for k in CLAIM_KEYS if k in j} for j in judgments]
    kept = [c for c in claims if c["label"] != "IRRELEVANT"]
    dropped = [c for c in claims if c["label"] == "IRRELEVANT"]
    ids = ({i for j in judgments for i in j["evidence_ids"]}
           | {i for j in judgments for i in inv.signals[j["signal_id"]]["evidence_ids"]})
    evidence = {i: inv.store.get(i).data for i in sorted(ids, key=lambda x: int(x[1:])) if inv.store.exists(i)}
    signals = [{k: v for k, v in inv.signals[j["signal_id"]].items() if k != "_key"} for j in judgments]
    fund = mode_of(inv) == "fund"
    target = (f"[조사 대상] 펀드 {inv.source.fund_label()}, 시리즈 ID {inv.focus.get('series_id')}, 비교 공시 분기 "
              f"{inv.focus.get('period_old')} → {inv.focus.get('period_new')}, 투자자문사 CRD {inv.focus.get('crd') or '없음'}" if fund else
              f"[조사 대상] CIK {inv.focus.get('cik')}, 비교 분기 {inv.focus.get('period_old')} → {inv.focus.get('period_new')}, CRD {inv.focus.get('crd')}")
    if not fund and _scope_note(inv):  # 13F 가 아닌 자료로 한 점검: 반대 측도 수치의 범위를 알고 검증한다
        target += f"\n[데이터 출처] {inv.source.name}{_scope_note(inv)}"
    text = f"""{target}
[as_of] {_asof(inv)}

[{"펀드의 약속에서 나온 가정" if fund else "선정 논리 가정"}]
{_json(inv.assumptions)}

[검증 대상 신호]
{_json(signals)}

[조사 에이전트의 판정 — 주장만. 판정 사유는 일부러 주지 않는다]
{_json(kept) if kept else "없음"}

[조사 에이전트가 선정 논리와 무관하다고 버린 신호]
{_json(dropped) if dropped else "없음"}

[인용된 근거 데이터]
{_json(evidence)}

""" + REDTEAM_HEAD
    return Prompt(text, REDTEAM_HEAD)


def prompt_followup(inv: Investigation) -> Prompt:
    """반대 측 추가 조사 요청을 조사 에이전트에게 넘기는 요청(브리프 전, 같은 세션). 요청·반대 측 논거·근거 ID와 조사 단계의 판정."""
    reqs = [{"signal_id": r["signal_id"], "title": r["title"], "your_label": r["label_before"], "request": r["request"],
             "redteam_argument": r["argument"], "redteam_evidence_ids": r["redteam_evidence_ids"]}
            for r in (inv.followup or {}).get("requests", [])]
    text = f"""[반대 측 추가 조사 요청] 반대 측이 판정을 정하려면 자료가 더 필요하다고 본 신호다(your_label은 조사 단계에서 네가 낸 판정).
{_json(reqs)}

""" + FOLLOWUP_HEAD
    return Prompt(text, FOLLOWUP_HEAD, FOLLOWUP_LEAD)


def followup_summary(f: dict | None) -> dict:
    """실행 기록용 추가 조사 결과 요약(화면의 '조사 과정'이 그린다): 다시 조회한 수와 도구, 신호별로 다시 정한 판정."""
    f = f or {}
    looked = [x for x in f.get("lookups") or [] if x.get("ok")]
    items = [{k: it.get(k) for k in ("signal_id", "outcome", "label_before", "label_after", "changed", "evidence_ids",
                                     "new_evidence_ids", "tools", "ask_manager", "manager_question", "finding")}
             for it in f.get("items") or []]
    if f.get("status") != "submitted":
        text = (f"추가 조사 결과가 제출되지 않았다(조회 {len(looked)}회). 요청한 신호는 반대 측 판정대로 브리프에서 판단 보류로 다룬다.")
    else:
        parts = [f"다시 조회 {len(looked)}회"]
        changed = [it for it in items if it["changed"]]
        if changed:
            parts.append("판정 갱신 " + ", ".join(f"{it['signal_id']} {LABEL_WORDS.get(it['label_before'], it['label_before'])}"
                                              f" → {LABEL_WORDS[it['label_after']]}" for it in changed))
        kept = [it["signal_id"] for it in items if not it["changed"]]
        if kept:
            parts.append(f"판정 유지 {', '.join(kept)}")
        unavailable = [it["signal_id"] for it in items if it["outcome"] == "PUBLIC_DATA_UNAVAILABLE"]
        if unavailable:
            parts.append(f"공개 자료로 확인 불가 {', '.join(unavailable)}(운용사 질의로)")
        text = " · ".join(parts)
    return {"status": f.get("status"), "lookups": len(looked), "tools": list(dict.fromkeys(x["tool"] for x in looked)),
            "changed": sum(1 for it in items if it["changed"]), "items": items, "text": text}


def prompt_brief(inv: Investigation) -> Prompt:
    verdicts = (inv.verdicts or {}).get("verdicts", [])
    reinstated = [v["signal_id"] for v in verdicts if v.get("verdict") == "REINSTATE"]
    dropped = [j["signal_id"] for j in (inv.assessment or {}).get("judgments", []) if j.get("label") == "IRRELEVANT"]
    who = "펀드" if mode_of(inv) == "fund" else "운용사"
    previous = f"확인할 {who}가 정해지지 않았다."
    cik = inv.focus.get("cik")
    if cik:
        prev = inv.find_previous_review(int(cik))
        other = inv.previous_context(int(cik)) if prev is None and callable(getattr(inv, "previous_context", None)) else None
        if other:  # 지난 점검은 있지만 선정 논리(또는 확정한 가정)가 달라 견주지 않는다
            previous = inv._not_comparable_note(other).replace("이 운용사의", f"이 {who}의", 1)
        elif prev is None:
            previous = f"이 {who}의 지난 점검 기록이 없다. changes_since_last는 빈 목록으로 낸다."
        elif inv.previous and inv.previous.get("run_id") == prev["run_id"]:
            previous = f"지난 점검({prev['reviewed_on']})을 이미 확인했다. 상태가 바뀐 가정을 changes_since_last에 적는다."
        else:
            previous = (f"이 {who}의 지난 점검 기록({prev['reviewed_on']})이 있다. previous_review로 확인한 뒤 "
                        "상태가 바뀐 가정을 changes_since_last에 적는다.")
    notes = inv.brief_notes() if mode_of(inv) == "fund" and callable(getattr(inv, "brief_notes", None)) else []
    # '브리프 지침보다': Codex 경로는 지침을 요청 맨 앞에 두므로 위치('아래')를 가리키지 않는다
    extra = ("\n[이 펀드의 참고 사항] 브리프 지침보다 먼저 지킨다.\n" + "\n".join(f"- {n}" for n in notes) + "\n") if notes else ""
    guide = SYSTEMS[mode_of(inv)]["brief"]
    f = getattr(inv, "followup", None)
    follow = ""
    if f and f.get("status") == "submitted":
        rows = [{k: it[k] for k in ("signal_id", "outcome", "label_before", "label_after", "finding", "evidence_ids",
                                    "manager_question")} for it in f["items"]]
        follow = ("\n[추가 조사 결과] 반대 측 추가 조사 요청을 브리프 전에 처리한 결과다. 핵심 신호의 direction은 label_after와 같게 쓰고"
                  "(IRRELEVANT면 discarded), manager_question이 있는 신호는 그 질문을 그 신호에 연결한 추가 질의로 넣는다.\n" + _json(rows) + "\n")
    elif f:
        follow = ("\n[추가 조사 결과] 제출되지 않았다. 추가 조사를 요청받은 신호는 direction을 UNCERTAIN으로 두고 추가 질의로 넘긴다.\n")
    text = f"""[반대 측 검증 결과]
{_json(verdicts)}

[조사 단계에서 무관하다고 버린 신호] {", ".join(dropped) if dropped else "없음"}
[반대 측이 되살린 신호] {", ".join(reinstated) if reinstated else "없음"}
[지난 점검] {previous}
{follow}{extra}
""" + BRIEF_HEAD + guide
    return Prompt(text, BRIEF_HEAD + guide, BRIEF_LEAD + guide)


async def run_pipeline(inv: Investigation, backend, emit) -> None:
    emit = watch_plans(inv, emit)
    system = SYSTEMS[mode_of(inv)]  # 펀드 모드는 펀드 스킬 구획으로 바꾼 지시문을 쓴다
    if (inv.assumptions_source or {}).get("kind") == "confirmed" and inv.assumptions:
        # 담당자가 확정한 가정: 선정 논리 분해를 건너뛰고 그대로 쓴다(검증은 불러올 때 submit_assumptions 와 같게 했다)
        src = inv.assumptions_source.get("from_run")
        emit("harness", "phase", name="decompose", title="① 확정된 가정 불러오기")
        staff = inv.assumptions_source.get("staff")
        changed = ""
        if isinstance(staff, dict):  # 담당자가 가정 점검 화면에서 기준을 확인·확정한 점검
            moved = len({c.get("id") for c in staff.get("changes") or []})
            dropped = len(staff.get("excluded") or [])
            changed = " 담당자가 기준을 확인해 확정했다" + (f"(값을 바꾼 가정 {moved}개, 뺀 가정 {dropped}개)" if moved or dropped else "") + "."
        emit("harness", "assumptions_loaded", count=len(inv.assumptions), from_run=src,
             text=f"담당자가 확정한 가정 {len(inv.assumptions)}개를 불러왔다" + (f"(실행 {src}의 가정)" if src else "")
             + ". 선정 논리 분해 단계는 건너뛴다." + changed)
    else:
        emit("harness", "phase", name="decompose",
             title="① 펀드의 약속 → 가정 분해" if mode_of(inv) == "fund" else "① 선정 논리 → 가정 분해")
        async with backend.session(agent="decomposer", system=system["decomposer"], tools=inv.specs("decomposer"),
                                   emit=emit, max_turns=10) as s:
            await s.send(prompt_decompose(inv), done=lambda: bool(inv.assumptions),
                         nudge="아직 가정 목록이 제출되지 않았다. 가정 목록과 편향 표시(없으면 빈 목록)를 제출하라.")
        if not inv.assumptions:
            raise RuntimeError("가정 분해 실패")

    emit("harness", "phase", name="investigate", title="② 조사·판정")
    async with backend.session(agent="investigator", system=system["investigator"], tools=inv.specs("investigator"),
                               emit=emit, max_turns=60) as s:
        await s.send(prompt_investigate(inv), done=lambda: inv.assessment is not None,
                     nudge="아직 판정이 제출되지 않았다. 조사 계획을 말하지 않았다면 먼저 말하고, 가정 수치 점검과 후보 신호 선별을 "
                           "아직 하지 않았다면 하고, 모든 후보 신호를 판정해 제출하라.")
        if inv.assessment is None:
            raise RuntimeError("조사·판정 단계가 제출 없이 끝남")

        emit("harness", "phase", name="redteam", title="③ 반대 측 검증")
        if inv.assessment["judgments"]:
            async with backend.session(agent="redteam", system=system["redteam"], tools=inv.specs("redteam"),
                                       emit=emit, max_turns=40) as r:
                await r.send(prompt_redteam(inv), done=lambda: inv.verdicts is not None,
                             nudge="아직 검증 결과가 제출되지 않았다. 버린 신호를 포함해 모든 판정을 검토해 검증 결과를 제출하라.")
        if inv.verdicts is None:
            inv.verdicts = {"verdicts": []}

        # 반대 측이 추가 조사를 요청했으면(NEEDS_MORE) 브리프 전에 한 번(조회 FOLLOWUP_LOOKUPS_MAX 번까지) 다시 조회하게 한다.
        # 요청마다 다시 조회해 판정을 정하거나 공개 자료로 답할 수 없는 이유와 운용사 질문을 남긴다(submit_followup 이 검증).
        requests = inv.start_followup() if callable(getattr(inv, "start_followup", None)) else []
        if requests:
            ids = ", ".join(r["signal_id"] for r in requests)
            emit("harness", "phase", name="followup", title="③-1 반대 측 추가 조사 요청 → 다시 조회 → 판정 갱신")
            emit("harness", "followup_requested", count=len(requests), max_lookups=FOLLOWUP_LOOKUPS_MAX,
                 requests=[{k: r[k] for k in ("signal_id", "title", "request", "label_before")} for r in requests],
                 text=f"반대 측이 신호 {ids}에 추가 조사를 요청했다. 브리프 전에 조사 에이전트가 한 번 더 조회한다"
                      f"(한 번, 조회 최대 {FOLLOWUP_LOOKUPS_MAX}회).")
            try:
                await s.send(prompt_followup(inv), done=lambda: (inv.followup or {}).get("status") == "submitted",
                             nudge="아직 추가 조사 결과가 제출되지 않았다. 요청마다 다시 조회해 정한 판정이나 공개 자료로 답할 수 없는 이유를 "
                                   "submit_followup으로 제출하라.", max_nudges=1)
            finally:
                inv.close_followup()
            emit("harness", "followup_done", **followup_summary(inv.followup))

        emit("harness", "phase", name="brief", title="④ 반박 반영 · 최종 브리프")
        await s.send(prompt_brief(inv), done=lambda: inv.brief is not None,
                     nudge="아직 최종 브리프가 제출되지 않았다. 최종 브리프를 제출하라.")
    emit("harness", "phase", name="done", title="완료")

"""스킬 로더. 에이전트의 역할 지시문과 참고 자료를 공개 형식인 Agent Skills(https://agentskills.io/specification)로 둔다.

스킬 하나 = 폴더 하나.
    <스킬 이름>/SKILL.md          머리말(YAML: name, description) + 본문(지시문)
    <스킬 이름>/references/*.md   참고 자료(한 단계). 첫 줄 '# 제목', 이어서 '읽을 때: …' 한 줄
    <스킬 이름>/NOTICE.md         외부 공개 자료에서 가져온 생각의 출처와 라이선스(있을 때)

쓰는 방식
- 본문은 역할별 시스템 프롬프트(또는 단계 지시문)로 그대로 들어간다. 지표 목록처럼 코드가 가진 값은 코드가 덧붙인다.
- 참고 자료는 항상 싣지 않는다. 에이전트가 consult_playbook 도구로 필요한 주제만 읽고, 그 호출이 실행 기록에 남는다.
- 스킬은 이 저장소 안의 것만 쓴다(실행 파일 없음).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).parent
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")  # 소문자·숫자·하이픈, 하이픈으로 시작·끝나거나 겹치지 않는다
NAME_MAX, DESCRIPTION_MAX, BODY_MAX_LINES = 64, 1024, 500

# 모든 역할이 함께 따르는 규칙(점검의 범위, 해석 규칙, 자료를 다루는 규칙, 글쓰기 규칙)
SHARED = "writing-oversight-findings"
# 역할(에이전트)별 스킬. 앞의 것이 역할 지시문이고, 조사 에이전트의 둘째 스킬은 ④ 브리프 단계에서 지시문으로 들어간다.
ROLE_SKILLS = {
    "decomposer": ("decomposing-selection-thesis",),
    "investigator": ("investigating-13f-signals", "drafting-oversight-brief"),
    "redteam": ("red-teaming-13f-signals",),
}
# 역할별로 읽을 수 있는 참고 자료가 든 스킬(반대 측은 조사 에이전트와 같은 자료를 보고 따진다)
PLAYBOOK_SKILLS = {
    "decomposer": ("decomposing-selection-thesis",),
    "investigator": ("investigating-13f-signals", "drafting-oversight-brief"),
    "redteam": ("investigating-13f-signals", "red-teaming-13f-signals"),
}


class SkillFormatError(ValueError):
    """SKILL.md 나 참고 자료가 형식에 맞지 않는다."""


@dataclass(frozen=True)
class Reference:
    topic: str  # 파일 이름(확장자 제외). consult_playbook 의 topic 값
    title: str
    when: str  # 언제 읽는 자료인지 한 줄
    text: str
    skill: str


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    path: Path
    references: dict[str, Reference] = field(default_factory=dict)


def parse_skill_md(text: str) -> tuple[dict[str, str], str]:
    """SKILL.md → (머리말, 본문). 머리말은 'key: value' 한 줄짜리 항목만 쓴다(따옴표는 벗긴다)."""
    if not text.startswith("---\n"):
        raise SkillFormatError("SKILL.md 는 '---' 머리말로 시작해야 한다")
    head, sep, body = text[4:].partition("\n---\n")
    if not sep:
        raise SkillFormatError("머리말을 닫는 '---' 가 없다")
    meta: dict[str, str] = {}
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, colon, value = line.partition(":")
        if not colon or not key.strip() or key != key.strip():
            raise SkillFormatError(f"머리말 줄을 읽을 수 없다: {line!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        meta[key] = value
    return meta, body.strip() + "\n"


def _reference(path: Path, skill: str) -> Reference:
    text = path.read_text(encoding="utf-8").strip() + "\n"
    lines = text.splitlines()
    if not lines or not lines[0].startswith("# "):
        raise SkillFormatError(f"{path.name}: 첫 줄은 '# 제목' 이어야 한다")
    when = next((ln.removeprefix("읽을 때:").strip() for ln in lines[1:6] if ln.startswith("읽을 때:")), "")
    if not when:
        raise SkillFormatError(f"{path.name}: 제목 아래에 '읽을 때: …' 한 줄이 있어야 한다")
    return Reference(topic=path.stem, title=lines[0][2:].strip(), when=when, text=text, skill=skill)


@lru_cache(maxsize=None)
def load(name: str) -> Skill:
    path = ROOT / name / "SKILL.md"
    if not path.exists():
        raise SkillFormatError(f"스킬이 없다: {name}")
    meta, body = parse_skill_md(path.read_text(encoding="utf-8"))
    refs = {}
    ref_dir = path.parent / "references"
    for p in sorted(ref_dir.glob("*.md")) if ref_dir.is_dir() else []:
        refs[p.stem] = _reference(p, name)
    return Skill(name=meta.get("name", ""), description=meta.get("description", ""), body=body, path=path.parent,
                 references=refs)


def load_skill(name: str) -> str:
    """스킬 본문(머리말 제외). 시스템 프롬프트나 단계 지시문으로 그대로 쓴다."""
    return load(name).body


def list_skills() -> list[str]:
    return sorted(p.parent.name for p in ROOT.glob("*/SKILL.md"))


def section(body: str, heading: str) -> str:
    """본문에서 '## heading' 아래 내용(다음 '## ' 전까지). 제목 줄은 빼고 돌려준다."""
    out, on = [], False
    for line in body.splitlines():
        if line.startswith("## "):
            if on:
                break
            on = line[3:].strip() == heading
            continue
        if on:
            out.append(line)
    if not on and not out:
        raise SkillFormatError(f"본문에 '## {heading}' 이 없다")
    return "\n".join(out).strip() + "\n"


def playbooks(role: str) -> dict[str, Reference]:
    """그 역할이 읽을 수 있는 참고 자료(topic → Reference). 주제 이름은 스킬 사이에 겹치지 않아야 한다."""
    out: dict[str, Reference] = {}
    for name in PLAYBOOK_SKILLS[role]:
        for topic, ref in load(name).references.items():
            if topic in out:
                raise SkillFormatError(f"참고 자료 이름이 겹친다: {topic}")
            out[topic] = ref
    return out


def describe(role: str) -> list[dict]:
    """실행 기록·결과에 남기는 스킬 목록: 그 역할이 쓰는 스킬과 읽을 수 있는 참고 자료."""
    names = list(ROLE_SKILLS[role]) + [SHARED]
    return [{"name": s.name, "description": s.description, "references": sorted(s.references)}
            for s in (load(n) for n in names)]

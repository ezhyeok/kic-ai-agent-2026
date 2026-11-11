"""스킬 형식(Agent Skills: https://agentskills.io/specification)과 로더, 참고 자료 도구."""

import re
from pathlib import Path

import pytest

from diligent import agents, skills
from diligent.sources import FixtureSource
from diligent.tools import METRICS, Investigation, ToolInputError

FX = Path(__file__).parent / "fixtures" / "dev_manager"
NAMES = skills.list_skills()


def test_expected_skills_exist():
    assert NAMES == ["decomposing-selection-thesis", "drafting-oversight-brief", "investigating-13f-signals",
                     "red-teaming-13f-signals", "reviewing-registered-funds", "writing-oversight-findings"]
    for names in skills.ROLE_SKILLS.values():
        assert set(names) <= set(NAMES)
    # 펀드 모드 스킬은 역할 스킬이 아니다: 펀드 모드에서 운용사 모드 지시문의 구획을 바꾼다(diligent/agents.py fund_variant)
    assert all("reviewing-registered-funds" not in names for names in skills.ROLE_SKILLS.values())


@pytest.mark.parametrize("name", NAMES)
def test_skill_format(name):
    path = skills.ROOT / name / "SKILL.md"
    meta, body = skills.parse_skill_md(path.read_text(encoding="utf-8"))
    # name: 소문자·숫자·하이픈, 64자 이내, 폴더 이름과 같고, 예약어를 쓰지 않는다
    assert meta["name"] == name == path.parent.name
    assert skills.NAME_RE.fullmatch(meta["name"]) and len(meta["name"]) <= skills.NAME_MAX
    assert "claude" not in name and "anthropic" not in name
    # description: 1~1024자, 언제 쓰고 언제 쓰지 않는지
    assert 1 <= len(meta["description"]) <= skills.DESCRIPTION_MAX
    assert "쓴다" in meta["description"] and "쓰지 않는다" in meta["description"]
    assert set(meta) <= {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    # 본문은 500줄 미만
    assert body.strip() and len(body.splitlines()) < skills.BODY_MAX_LINES


@pytest.mark.parametrize("name", NAMES)
def test_references_are_one_level_deep_and_titled(name):
    folder = skills.ROOT / name
    for p in folder.rglob("*"):
        rel = p.relative_to(folder)
        assert len(rel.parts) <= 2, rel  # SKILL.md, NOTICE.md, references/<파일>
        if len(rel.parts) == 2:
            assert rel.parts[0] == "references" and p.suffix == ".md", rel
    for ref in skills.load(name).references.values():
        assert ref.title and ref.when and len(ref.text.splitlines()) < skills.BODY_MAX_LINES
        assert not re.search(r"[A-Za-z]+_[a-z_]+\(", ref.text)  # 코드 조각 없음


def test_skills_adapting_outside_material_carry_attribution():
    for name in NAMES:
        notice = (skills.ROOT / name / "NOTICE.md").read_text(encoding="utf-8")
        assert "라이선스" in notice and "관계가 없으며" in notice
    bias = (skills.ROOT / "decomposing-selection-thesis" / "NOTICE.md").read_text(encoding="utf-8")
    assert "CFA-Institute-RPC/skills" in bias and "Apache License 2.0" in bias
    brief = (skills.ROOT / "drafting-oversight-brief" / "NOTICE.md").read_text(encoding="utf-8")
    assert "janestreet/agent_skills" in brief and "MIT" in brief


def test_parse_skill_md_rejects_missing_frontmatter():
    with pytest.raises(skills.SkillFormatError):
        skills.parse_skill_md("본문만 있다")
    with pytest.raises(skills.SkillFormatError):
        skills.parse_skill_md("---\nname: x\n본문")
    meta, body = skills.parse_skill_md('---\nname: a-b\ndescription: "따옴표"\n---\n# 제목\n본문\n')
    assert meta == {"name": "a-b", "description": "따옴표"} and body == "# 제목\n본문\n"


def test_loader_returns_body_without_frontmatter():
    body = skills.load_skill("investigating-13f-signals")
    assert not body.startswith("---") and "name:" not in body.splitlines()[0]
    assert body.startswith("# 13F 신호 조사와 판정")


def test_role_prompts_come_from_skills_and_metrics_are_injected_by_code():
    assert skills.load_skill("decomposing-selection-thesis").strip() in agents.DECOMPOSER
    assert skills.load_skill("investigating-13f-signals").strip() in agents.INVESTIGATOR
    assert skills.load_skill("red-teaming-13f-signals").strip() in agents.REDTEAM
    for metric in METRICS:  # 지표 목록은 코드(tools.METRICS)가 붙인다. 스킬 파일에는 없다
        assert f'"{metric}"' in agents.DECOMPOSER
    assert "n_equity_positions" not in skills.load_skill("decomposing-selection-thesis")
    for system in (agents.DECOMPOSER, agents.INVESTIGATOR, agents.REDTEAM):
        assert agents.TOOL_RULES in system
    # 고정 절차가 사라지고, 계획을 먼저 말하게 한다
    assert "진행 가이드" not in agents.INVESTIGATOR and "조사 계획:" in agents.INVESTIGATOR
    assert "계획 변경:" in agents.INVESTIGATOR
    # 도구 실패·빈 결과·비슷한 이름의 법인에 관한 규칙
    for must in ("도구 실패는 신호가 아니다", "빈 결과는 빈 결과로", "이름이 비슷한 법인으로 대신하지 않는다", "도구가 돌려준 값만"):
        assert must in agents.TOOL_RULES


def test_prompts_do_not_hard_code_data_tool_names():
    data_tools = ("search_manager", "list_quarters", "compare_quarters", "position_detail", "trend", "adviser_profile",
                  "evaluate_assumptions", "screen_signals", "form_adv")
    for name in NAMES:
        text = (skills.ROOT / name / "SKILL.md").read_text(encoding="utf-8")
        text += "".join(r.text for r in skills.load(name).references.values())
        for tool in data_tools:
            assert tool not in text, (name, tool)


def test_playbook_topics_are_unique_per_role():
    for role in skills.ROLE_SKILLS:
        topics = skills.playbooks(role)
        assert topics and all(re.fullmatch(r"[a-z0-9-]+", t) for t in topics)
    assert "thesis-bias-taxonomy" in skills.playbooks("decomposer")
    assert {"13f-limits-and-pitfalls", "firm-wide-vs-account", "turnover-and-decomposition",
            "amendments-and-confidential-treatment", "form-adv-items", "reviewer-questions"} <= set(skills.playbooks("investigator"))
    assert "reasoning-failure-modes" in skills.playbooks("redteam")


def test_consult_playbook_returns_text_and_is_logged():
    inv = Investigation(source=FixtureSource(FX), manager_query="x", thesis="t")
    spec = next(t for t in inv.specs("investigator") if t.name == "consult_playbook")
    assert set(spec.schema["properties"]["topic"]["enum"]) == set(skills.playbooks("investigator"))
    assert "13f-limits-and-pitfalls" in spec.description and "읽을 때" in spec.description
    out = spec.handler({"topic": "13f-limits-and-pitfalls"})
    assert out["title"] == "13F의 한계와 흔한 함정" and "운용사가 투자 재량을 가진 모든 계좌" in out["text"]
    again = spec.handler({"topic": "13f-limits-and-pitfalls"})
    assert "이미 읽은 자료" in again["note"]
    assert [x["topic"] for x in inv.playbook_log] == ["13f-limits-and-pitfalls"] * 2
    assert inv.playbook_log[0]["role"] == "investigator"
    with pytest.raises(ToolInputError, match="참고 자료는 없습니다"):
        spec.handler({"topic": "nope"})
    # 반대 측은 조사 자료와 추론 오류 자료를 본다. 분해 에이전트는 편향 자료만 본다
    red = next(t for t in inv.specs("redteam") if t.name == "consult_playbook")
    assert "reasoning-failure-modes" in red.schema["properties"]["topic"]["enum"]
    dec = next(t for t in inv.specs("decomposer") if t.name == "consult_playbook")
    assert set(dec.schema["properties"]["topic"]["enum"]) == {"thesis-bias-taxonomy", "falsifiers-and-public-data"}

# 출처와 라이선스

이 스킬은 아래 공개 자료의 생각을 우리말로 다시 써서 13F 신호 반대 측 검증에 맞게 바꿨다. 원문 문장은 옮기지 않았다.

## CFA Institute Research and Policy Center — bias-detection
- 저장소: https://github.com/CFA-Institute-RPC/skills (`skills/bias-detection/SKILL.md`)
- 확인한 커밋: c7f712fcac (2026-03-12)
- 라이선스: Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0)
- 가져온 생각: 언어 모델이 투자 판단 글을 쓸 때 반복하는 네 가지 실패 유형(이야기의 일관성에 끌림, 근거보다 강한 확신의 어조,
  주어진 자료에 대한 기준점 고정, 형식만 갖춘 위험 서술).
- 바꾼 점: 반대 측은 조사 에이전트의 판정 사유를 보지 못하므로, 네 유형을 판정 묶음과 인용 근거의 모양에서 찾는 점검 항목(⑧)과
  표시 값(NARRATIVE, OVERCONFIDENCE, ANCHORING, PRO_FORMA)으로 바꿨다(`references/reasoning-failure-modes.md`).
  각 판정에 이 점검을 했는지 코드가 확인한다(`diligent/tools.py` submit_verdicts).

## Jane Street — agent_skills (socratic-tutor)
- 저장소: https://github.com/janestreet/agent_skills
- 확인한 커밋: 7c6715c295
- 라이선스: MIT, Copyright (c) 2026 Jane Street Group, LLC
- 가져온 생각: 맞게 답한 것도 다시 따져 묻고, 예고 없이 다시 점검한다.
- 바꾼 점: 조사 에이전트가 무관하다고 버린 신호도 반대 측이 다시 검토하고, 근거가 있으면 되살린다(REINSTATE, 점검 항목 ⑨).

## 형식
- Agent Skills 형식(https://agentskills.io/specification, 문서는 CC-BY-4.0)을 따랐다.
- 위 기관들과 이 프로젝트는 관계가 없으며, 이 스킬은 그 기관들의 검토나 보증을 받지 않았다.

# 출처와 라이선스

이 스킬은 아래 공개 자료의 생각을 우리말로 다시 써서 위탁운용사 선정 논리에 맞게 바꿨다. 원문 문장은 옮기지 않았다.

## CFA Institute Research and Policy Center — bias-detection
- 저장소: https://github.com/CFA-Institute-RPC/skills (`skills/bias-detection/SKILL.md`, `references/bias-taxonomy.md`)
- 확인한 커밋: c7f712fcac (2026-03-12)
- 라이선스: Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0)
- 가져온 생각: 투자 판단 글을 행동재무학의 편향 목록으로 훑는 방식, 편향마다 글에 드러나는 흔적과 생각을 바로잡는 질문을 두는 구성,
  "없는 것을 만들어 내지 않는다"와 "표시의 무게를 영향에 맞춘다"는 절제 규칙.
- 바꾼 점: 원래 15가지 편향을 선정 논리 글에 맞는 10가지로 줄이고 설명을 새로 썼다(`references/thesis-bias-taxonomy.md`).
  표시마다 선정 논리 원문을 그대로 인용하게 하고, 인용이 원문에 있는지 코드가 확인한다(`diligent/tools.py` submit_assumptions).
  표시는 최대 3건이며 하나도 없을 수 있다.

## Anthropic — financial-services (equity-research/skills/thesis-tracker)
- 저장소: https://github.com/anthropics/financial-services
- 확인한 커밋: 6056506455
- 라이선스: Apache License 2.0
- 가져온 생각: "투자 논리는 반증할 수 있어야 한다", 뒷받침하는 증거만큼 반대 증거를 추적한다.
- 바꾼 점: 가정마다 반증 조건(falsifier)과 그 관찰의 출처(공개 공시 또는 운용사 답변)를 적게 하고,
  공개 자료로 반증할 수 없는 가정은 측정 불가 가정으로 두도록 코드가 확인한다.

## 형식
- Agent Skills 형식(https://agentskills.io/specification, 문서는 CC-BY-4.0)의 폴더 구조와 머리말 규칙을 따랐다. 내용은 이 저장소에서 새로 썼다.
- 위 기관들과 이 프로젝트는 관계가 없으며, 이 스킬은 그 기관들의 검토나 보증을 받지 않았다.

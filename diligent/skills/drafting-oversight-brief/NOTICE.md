# 출처와 라이선스

이 스킬은 아래 공개 자료의 생각을 우리말로 다시 써서 정기 점검 브리프에 맞게 바꿨다. 원문 문장은 옮기지 않았다.

## Jane Street — agent_skills (socratic-tutor)
- 저장소: https://github.com/janestreet/agent_skills
- 확인한 커밋: 7c6715c295
- 라이선스: MIT, Copyright (c) 2026 Jane Street Group, LLC
- 가져온 생각: 한 번에 질문 하나, 답을 먼저 알려 주지 않기, 질문의 종류(결과 예측, 이유 설명, 그럴듯한 주장의 허점 찾기,
  새 경우에 적용, 두 생각 연결).
- 바꾼 점: 핵심 신호마다 담당자가 승인 전에 답할 질문 하나(review_question)와 그 답이 든 근거 ID(review_evidence_id)를 붙인다.
  질문은 열린 질문이어야 하고 수치를 담지 않으며, 근거는 그 신호가 인용한 것이어야 한다(코드가 확인, `diligent/tools.py` submit_brief).

## Anthropic — financial-services (private-equity/skills/dd-meeting-prep)
- 저장소: https://github.com/anthropics/financial-services
- 확인한 커밋: 6056506455
- 라이선스: Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0)
- 가져온 생각: 열린 질문 먼저, 답을 유도하지 않기, 질문 수의 상한, "우리가 묻지 않았지만 물어야 할 것은 무엇인가"로 끝맺기.
- 바꾼 점: 추가 질의마다 우선순위(must, should)를 두고 가정이나 신호에 연결하며, 12개 이내, 마지막은 마무리 질문 하나로 정했다(코드가 확인).

## BlackRock — advisor-center-agent-skills (portfolio-review)
- 저장소: https://github.com/blackrock/advisor-center-agent-skills
- 확인한 커밋: 591c758960
- 라이선스: Apache License 2.0 (NOTICE 파일: 수정본에서 BlackRock 상표를 빼고 관계를 암시하지 않을 것)
- 가져온 생각: 어떤 항목도 말없이 사라지지 않게 한다, 후속 질문은 이번 검토에서 찾은 것에서 나와야 한다, 안심시키는 포장을 하지 않는다.
- 바꾼 점: 기각·버림·되살림 대상 신호가 핵심 신호나 버린 신호 중 한 곳에 반드시 있게 코드가 확인한다.

## 형식
- Agent Skills 형식(https://agentskills.io/specification, 문서는 CC-BY-4.0)을 따랐다.
- 위 기관들과 이 프로젝트는 관계가 없으며, 이 스킬은 그 기관들의 검토나 보증을 받지 않았다.

# 출처와 라이선스

'도구 결과를 다루는 규칙'은 아래 공개 자료의 생각을 우리말로 다시 쓴 것이다. 원문 문장은 옮기지 않았다.
해석 규칙과 글쓰기 규칙은 이 프로젝트의 위탁운용 실무 검토에서 나왔다.

## J.P. Morgan — dataquery-sdk (dataquery/skills/dataquery/SKILL.md)
- 저장소: https://github.com/jpmorganchase/dataquery-sdk
- 확인한 커밋: bdf378f3b5
- 라이선스: Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0)
- 가져온 생각: 식별자는 실제 도구 응답이나 사용자 입력에서만 가져온다, 조회 결과가 없으면 멈춘다, 성공했지만 빈 결과는 빈 결과로 보고한다.
- 바꾼 점: 법인 번호(CIK, CRD)는 이번 실행에서 도구가 돌려준 값만 쓸 수 있게 코드가 막는다(`diligent/tools.py` 도구 등록부).

## BlackRock — advisor-center-agent-skills (portfolio-review)
- 저장소: https://github.com/blackrock/advisor-center-agent-skills
- 확인한 커밋: 591c758960
- 라이선스: Apache License 2.0 (NOTICE 파일: 수정본에서 BlackRock 상표를 빼고 관계를 암시하지 않을 것)
- 가져온 생각: 이름이 같은 두 대상 사이에서 짐작으로 고르지 않는다, 접속·권한 실패는 배관 문제이지 발견 사항이 아니다.

## 형식
- Agent Skills 형식(https://agentskills.io/specification, 문서는 CC-BY-4.0)을 따랐다.
- 위 기관들과 이 프로젝트는 관계가 없으며, 이 스킬은 그 기관들의 검토나 보증을 받지 않았다.

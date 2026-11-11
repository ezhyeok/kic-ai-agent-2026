# DiliGent 평가

케이스 정의는 `docs/eval/cases/`, 결과 요약은 `docs/eval/`에 있다. 이 문서의 표는 아래 출처 파일에서 옮긴다.
`TODO(평가 확정 후)` 칸은 다시 돌린 실행의 요약이 확정되면 채운다.

> [!NOTE]
> 모든 실험의 선정 논리는 각 운용사의 공개된 운용 방식을 바탕으로 쓴 **가상** 글이다(`examples/`). KIC나 어느 기관의 실제 선정 사유가 아니며 투자 의견이 아니다. 데이터는 SEC 공개 공시다.

## 무엇을 재는가

| 실험 | 질문 | 케이스 정의 | 결과 파일 |
|---|---|---|---|
| 여섯 운용사 | 규모·스타일이 다른 운용사 여섯 곳에서 같은 에이전트가 끝까지 돌고, 브리프의 숫자가 근거와 맞는가 | `cases/six_managers.json` | `six_managers.json` |
| Akre 과거 시점 6개 | 확정한 같은 가정으로 시점을 옮기면 판정이 어떻게 바뀌는가(미래 공시 차단, 지난 점검 기억) | `cases/akre_point_in_time.json` | `akre_point_in_time.json` |
| Akre 반복 6회 | 같은 입력을 여섯 번 돌리면 권고와 판정이 같은가 | `cases/akre_repeat.json` | `akre_repeat.json` |
| 단일 LLM 기준선 | 같은 모델에 같은 자료를 붙여 넣고 한 번 부르면 무엇이 빠지는가 | `scripts/baseline_single_llm.py` | `baseline_akre_plain.json`, `baseline_akre_rich.json` |
| 수치 대조 주입 | 브리프의 숫자 하나를 바꾸면 수치 대조가 잡아내는가 | `scripts/eval_grounding.py` | `grounding_injection.json` |

## 돌리는 법

```bash
# 케이스 실행: 케이스마다 python -m diligent.run 을 그대로 부른다(모델 호출). 결과: docs/eval/<name>.runs.json(케이스 → 실행 번호)
uv run python scripts/run_cases.py run docs/eval/cases/six_managers.json
# 과거 시점은 앞선 시점의 점검을 지난 점검으로 쓰므로 한 번에 하나씩 순서대로(--jobs 1, 기본값) 돌린다
uv run python scripts/run_cases.py run docs/eval/cases/akre_point_in_time.json

# 요약: 저장된 실행 파일만 읽어 비교표 docs/eval/<name>.json 을 만든다(모델 호출 없음)
uv run python scripts/run_cases.py summarize docs/eval/cases/six_managers.json

# 단일 LLM 기준선(모델 호출 한 번). plain: 13F 두 분기 표만, rich: DiliGent 실행이 모은 자료와 같은 해석 규칙까지
PYTHONPATH=. uv run python scripts/baseline_single_llm.py --out docs/eval/baseline_akre_plain.json
PYTHONPATH=. uv run python scripts/baseline_single_llm.py --from-run runs/<실행 번호>.json --out docs/eval/baseline_akre_rich.json

# 수치 대조 주입 실험(모델 호출 없음). 입력: runs/2026*.json, demo_runs/*.json. 출력: docs/eval/grounding_injection.json(--out 으로 바꾼다)
uv run python scripts/eval_grounding.py
```

- `run`의 다른 옵션: `--jobs N`(동시 실행 수), `--only <케이스 id…>`(일부만), `--out <폴더>`(실행 결과 폴더). 케이스 파일의 `defaults`를 케이스마다 덮어쓸 수 있고, 케이스에 `out`을 주면 그 폴더에 저장한다(`akre_repeat`은 실행마다 다른 폴더를 써서 서로를 지난 점검으로 보지 않게 한다).
- 기준선 스크립트는 패키지를 설치하지 않은 채로 `diligent`를 불러오므로 `PYTHONPATH=.`가 필요하다.
- 실행 로그는 `runs/logs/<name>/`에 남는다(저장소에 올리지 않음).

## 1. 여섯 운용사

같은 에이전트로 운용사 여섯 곳을 최신 공시로 점검했다. 위탁 가이드라인은 단일 종목 비중 한도(Akre 20%, Polen 12%, Weitz 10%, Gardner Russo & Quinn 15%, Davis 10%, Dodge & Cox 5%)와 옵션 사용 금지다.
출처: `docs/eval/six_managers.json`의 `runs[]`.

요약: 완료 TODO(평가 확정 후)/6 · 브리프 숫자 근거 일치 합계 TODO(평가 확정 후) (`grounding.numbers_checked` 합계 대비 `grounding.numbers_unmatched` 합계)

| 운용사 | 비교 분기 `periods` | 권고 `recommendation` | 가정 상태 유지·약화·훼손·확인 불가 `status_counts` | 핵심 신호 `top_signals` | 버린 신호 `discarded` | 반대 측 판정 `redteam` |
|---|---|---|---|---|---|---|
| Akre Capital Management | TODO | TODO | TODO | TODO | TODO | TODO |
| Polen Capital Management | TODO | TODO | TODO | TODO | TODO | TODO |
| Weitz Investment Management | TODO | TODO | TODO | TODO | TODO | TODO |
| Gardner Russo & Quinn | TODO | TODO | TODO | TODO | TODO | TODO |
| Davis Selected Advisers | TODO | TODO | TODO | TODO | TODO | TODO |
| Dodge & Cox | TODO | TODO | TODO | TODO | TODO | TODO |

| 운용사 | 조회 수 `lookups` | 직접 등록한 신호 `signals_proposed_by_agent` | 반려 `rejections` | 추가 질의 `questions` | 걸린 시간 `duration_s` | 비용(정가) `cost_usd` | 숫자 확인·불일치 `grounding` |
|---|---|---|---|---|---|---|---|
| Akre Capital Management | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| Polen Capital Management | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| Weitz Investment Management | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| Gardner Russo & Quinn | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| Davis Selected Advisers | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| Dodge & Cox | TODO | TODO | TODO | TODO | TODO | TODO | TODO |

## 2. Akre 과거 시점 6개

담당자가 확정한 같은 가정 10개(`cases/akre_confirmed_assumptions.json`, 가상의 선정 논리에서 분해한 것)로 여섯 시점을 시간 순서대로 점검했다. 시점마다 그날까지 SEC에 접수된 공시만 쓰고, 지난 점검으로는 그 이전 시점의 점검만 참고한다.
출처: `docs/eval/akre_point_in_time.json`의 `matrix`(가정 × 기준 시점, 칸마다 최종 상태 `status`, 코드 점검 `check`, 측정값 `value`).

| 가정 | 2025-05-20 | 2025-08-20 | 2025-11-20 | 2026-02-20 | 2026-05-20 | 2026-08-20 |
|---|---|---|---|---|---|---|
| 비교 분기 | TODO | TODO | TODO | TODO | TODO | TODO |
| 권고 | TODO | TODO | TODO | TODO | TODO | TODO |
| A1 종목 수 15~25개 | TODO | TODO | TODO | TODO | TODO | TODO |
| A2 단일 종목 20% 이하 | TODO | TODO | TODO | TODO | TODO | TODO |
| A3 회전율 20% 이하 | TODO | TODO | TODO | TODO | TODO | TODO |
| A4 2년 보유 비중 60%↑ | TODO | TODO | TODO | TODO | TODO | TODO |
| A5 운용자산 감소 20% 이내 | TODO | TODO | TODO | TODO | TODO | TODO |
| A6 옵션 미사용 | TODO | TODO | TODO | TODO | TODO | TODO |
| A7 별도 계좌 차입 없음 | TODO | TODO | TODO | TODO | TODO | TODO |
| A8 공매도·옵션매도 미사용 | TODO | TODO | TODO | TODO | TODO | TODO |
| A9 징계·분쟁 공시 없음 | TODO | TODO | TODO | TODO | TODO | TODO |
| A10 핵심 운용역 유지 | TODO | TODO | TODO | TODO | TODO | TODO |

A8과 A10은 운용사 답변으로만 반증할 수 있는 가정이다(`falsifiable_by: manager_answer`). 코드 점검은 '공시로 측정 불가'가 되고, 최종 상태가 확인 불가이면 그 가정에 연결된 추가 질의가 있어야 브리프가 접수된다.

## 3. Akre 반복 6회

같은 입력(가상의 선정 논리, 같은 가이드라인, 최신 공시)을 여섯 번 돌렸다. 실행마다 다른 폴더에 저장해 모두 첫 점검으로 돌았다. 확정 가정을 주지 않았으므로 가정은 실행마다 새로 분해한다.
출처: `docs/eval/akre_repeat.json`의 `runs[]`.

요약: 권고 일치 TODO(평가 확정 후)/6

| 반복 | 권고 | 가정 수 | 가정 상태 유지·약화·훼손·확인 불가 | 핵심 신호 | 반대 측 판정 | 걸린 시간 | 비용(정가) |
|---|---|---|---|---|---|---|---|
| r1 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| r2 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| r3 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| r4 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| r5 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |
| r6 | TODO | TODO | TODO | TODO | TODO | TODO | TODO |

## 4. 단일 LLM 기준선

같은 모델(`ClaudeCodeBackend`, 결과의 `model`)을 도구 없이 한 번 부른다. 두 조건이 있다.
- plain: 담당자가 일반 챗봇에 선정 논리, 가이드라인, 13F 두 분기 보유내역 표를 붙여 넣는 상황.
- rich(`--from-run`): 공정한 비교용. DiliGent 실행이 모은 자료(여러 분기 추이, 13F 제출 이력, IAPD 등록 정보, Form ADV 정보)를 사람이 미리 다 모아 붙여 주고, 해석 규칙도 DiliGent 에이전트와 같은 것을 준다. 남는 차이는 반대 측 검증, 근거 번호와 수치 대조, 조사 범위를 스스로 정하는지다.

rich 조건의 답변 숫자는 그 실행의 근거 데이터 전체와 대조한다(기준선은 근거 번호를 달지 않으므로 옛 대조 `check_texts`를 쓴다). plain 조건은 대조할 근거가 없어 `numbers_vs_data`가 비어 있다.

| 항목 | DiliGent(rich의 `from_run` 실행) | 기준선 rich | 기준선 plain |
|---|---|---|---|
| 도구·조사 범위 | 에이전트가 정함 | 없음(붙여 준 자료만) | 없음(13F 두 분기 표만) |
| 반대 측 검증 | 있음 | 없음 | 없음 |
| 근거 번호 인용·수치 대조 | 항목별 인용 근거 안에서 대조 | 없음 | 없음 |
| 답변·브리프 숫자의 자료 일치 | TODO | TODO(`numbers_vs_data`) | 해당 없음 |
| 걸린 시간 | TODO | TODO(`elapsed_s`) | TODO(`elapsed_s`) |
| 비용(정가) | TODO | TODO(`cost_usd`) | TODO(`cost_usd`) |

## 5. 수치 대조 주입 실험

저장된 실행의 접수된 브리프에서 숫자를 하나씩 바꿔(고정 시드 20261111), 옛 대조(`check_texts`: 근거 저장소 전체의 숫자와 대조, 추가 질의는 보지 않음)와 지금의 대조(`check_brief_scoped`: 그 항목이 인용한 근거 안에서 지표·종목·자릿수를 맞춰 대조, 추가 질의 포함)가 바뀐 숫자를 잡는지 잰다. 모델을 부르지 않는다.
출처: `docs/eval/grounding_injection.json`의 `kinds`, `breakdown`, `original_briefs`.

| 바꾼 방식 | 사례 수 | 옛 대조 탐지 | 지금 대조 탐지 |
|---|---|---|---|
| (a) 근거 어디에도 없는 값 | TODO | TODO | TODO |
| (b) 근거에 있는 다른 항목의 값 | TODO | TODO | TODO |
| (b') 그 항목이 인용한 근거 안의 다른 항목 값 | TODO | TODO | TODO |
| 그 가운데 b3: 인용 근거의 같은 필드, 다른 분기·행의 값 | TODO | TODO | TODO |
| 바꾸지 않은 원래 브리프에서 반려된 숫자(오탐) | TODO | TODO | TODO |

b3(같은 필드의 다른 분기 값을 이번 분기 값이라고 쓴 경우)는 문맥 대조로도 구별하기 어려운 경우라 따로 센다(`scripts/eval_grounding.py` 머리말).

## 해석할 때 주의

- 비용은 SDK가 보고한 정가 기준 금액(`cost_usd_list_price`)을 더한 값이다. 실제 청구액과 다를 수 있다(구독 로그인 실행은 사용량별로 청구되지 않는다).
- 결과 요약(`docs/eval/*.json`)은 저장소에 있지만, 요약의 바탕인 실행 파일 전체는 `runs/`(저장소에 올리지 않음)에 있다. 저장소에 포함된 실행 결과는 `demo_runs/`뿐이다.
- 주식분할 판정 규칙(`analytics._split_guess`)을 고친 뒤 다시 돌린 실행만 싣는다. 그 전 실행의 Akre 회전율 수치는 쓰지 않는다.
- `cases/akre_repeat_dev.json`과 `akre_repeat_dev.json`은 개발 중 같은 입력으로 돌린 실행 6건이다. 실행 사이에 코드가 바뀌었으므로 반복 안정성 지표로 쓰지 않는다. `baseline_akre_single_llm.json`은 plain·rich 조건으로 나누기 전의 기준선(이전 형식, 참고용)이다.
- 13F는 운용사 전체의 분기말 롱 포지션이다. 위탁 계좌 하나의 숫자가 아니며, 회전율과 보유 종목 기준 수익률은 추정치다(README의 '데이터와 한계').

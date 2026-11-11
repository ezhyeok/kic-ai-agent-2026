# DiliGent

**선정 논리를 분기마다 다시 검증하는 위탁운용사 점검 에이전트** · 국부펀드 KIC 「AI 에이전트 공모전」 출품작

담당자가 쓴 위탁운용사 선정 논리를 점검할 수 있는 가정으로 나누고, SEC 공개 공시를 스스로 조사해 가정마다 판정한다.
그 판정을 별도 맥락의 반대 측 에이전트가 근거만 보고 반박하고, 살아남은 신호·버린 신호·운용사 추가 질의 초안을 근거 번호와 함께 브리프로 낸다.
펀드 모드에서는 등록 펀드·ETF 한 개가 투자설명서에 밝힌 약속대로 운용되는지 보유 종목·자금 흐름·성과로 점검한다. 화면과 결과물은 모두 한국어다.

> 숫자는 코드가 만들고, 판단은 에이전트가 하고, 그 판단은 반대 측 에이전트가 반박한다. 최종 결정은 담당자가 한다.

> [!NOTE]
> `examples/`의 선정 논리는 시연용 **가상** 글이다. KIC나 어느 기관의 실제 선정 사유가 아니며 투자 의견이 아니다. 데이터는 SEC 공개 공시다(`examples/README_examples.txt`).

## 왜 필요한가: KIC의 위탁운용 사후관리

KIC는 위탁받은 자산의 일부를 해외 외부 운용사에 맡긴다. 담당자는 분기마다 운용사가 약속한 전략대로 운용하는지, 조직·규제상 이상은 없는지 점검하고, 이상이 보이면 운용사에 질의서(DDQ)를 보낸다.

| 지금 어려운 점 | DiliGent가 하는 일 |
|---|---|
| 13F 보유내역, Form ADV·IAPD, 정정·지연 공시, 펀드 N-PORT가 서로 다른 곳에 흩어져 있다 | 한 번의 점검에서 모두 조회하고, 모든 수치에 출처(원문 주소·수집 시각)와 근거 번호(E#)를 붙인다 |
| 비중이 늘어난 것이 매수 때문인지 주가 때문인지, 주식 수 급증이 매수인지 분할인지 일일이 계산해야 한다 | 보유액 변화를 주가 효과와 매매 효과로 나누고 분할을 보정하는 계산을 코드가 한다 |
| 이미 고른 운용사의 경고 신호는 가볍게 보기 쉽고, 단순 수치 경보는 오탐이 많다 | 신호를 선정 논리의 가정에 비춰 판정하고, 반대 측 에이전트가 다른 설명을 찾는다 |
| 무엇을 근거로 어떻게 판단했는지 남지 않는다 | 발화·도구 호출·결과·반려를 모두 저장하고 해시 체인으로 변경 여부를 확인한다 |

같은 회전율 상승도 장기 보유를 이유로 고른 운용사에는 중대한 신호이고, 전술적으로 매매하는 운용사에는 무관하다. 그래서 신호의 무게는 신호 자체가 아니라 그 신호가 건드리는 선정 논리의 가정으로 정한다.

## 동작 방식

```
선정 논리(자연어) ─▶ ① 가정 분해     가정 A1…An(측정 지표·기준·반증 조건) + 선정 논리의 편향 표시(원문 인용)
                       │             담당자가 확정한 가정을 주면 이 단계를 건너뛴다
운용사명, as_of ───▶ ② 조사·판정     법인 식별 → 비교 분기 선택 → 공시 조회·계산 → 가정 수치 점검
                       │             → 후보 신호 선별·직접 등록 → (신호 × 가정) 판정
                       ▼
                     ③ 반대 측 검증  별도 세션. 판정 사유 없이 주장과 인용 근거만 받는다
                       │             → 유지 / 하향 / 기각 / 추가 조사 / 버린 신호 되살림
                       ▼
                     ④ 최종 브리프   조사 세션을 이어서: 권고, 가정별 상태, 핵심 신호와 검토 질문,
                       │             버린 신호, 지난 점검 대비 변화, 운용사 추가 질의
                       ▼
                     수치 대조(코드) ─▶ 담당자 승인·기각
```

하네스(`diligent/agents.py`)는 단계 경계와 제출물 검증만 맡는다. 단계 안에서 무엇을 어떤 도구로 얼마나 깊게 볼지, 계획을 언제 바꾸고 언제 멈출지는 에이전트가 정한다. 조사 에이전트는 "조사 계획:"으로 시작하고 계획을 바꾸면 "계획 변경:"으로 이유를 남긴다(실행 기록에 따로 저장). 계획을 말하지 않으면 판정을 제출할 수 없다.

에이전트가 쓰는 도구(`diligent/tools.py`, 펀드 모드는 `diligent/fund_review.py`)
- 조회·계산: 운용사 검색, 13F 분기 목록·분기 비교·종목 상세·여러 분기 추이, IAPD 등록 정보, Form ADV Part 1, 브로셔(Part 2A/2B), 등록 펀드 찾기·자금 유출입, 보유 종목 기준 성과·성과 추이, 가정 수치 점검, 후보 신호 선별
- 판단 보조: 참고 자료 읽기(`consult_playbook`), 신호 직접 등록(`propose_signal`, 5건까지), 지난 점검 보기(`previous_review`)
- 제출: `submit_assumptions`, `submit_assessment`, `submit_verdicts`, `submit_brief`. 구조 검증과 수치 대조를 통과해야 접수된다

### 신뢰성 장치

| 장치 | 내용 |
|---|---|
| 숫자는 코드가 만든다 | 공시 원문에서 코드가 계산한 사실·수치를 근거 저장소에 근거 번호(E#)로 등록한다. 에이전트는 근거 번호로만 인용한다(`analytics.py`, `evidence.py`) |
| 제출 검증 | 반려 사유: 없는 가정·신호·근거 번호 인용, 빠진 가정 상태, 버리거나 기각하거나 되살린 신호가 브리프에서 사라짐, 한 줄 결론 60자 초과·두 문장 이상, 요약 4문장 초과, 검토 질문이 열린 질문 하나가 아니거나 수치를 담음, 추가 질의 12개 초과·가정이나 신호에 연결 안 됨·마지막이 마무리 질문이 아님, 확인 불가 가정에 질의 없음, 지난 점검 대비 변화가 기록과 다름(`tools.py`) |
| 법인 번호 고정 | CIK·CRD는 이번 실행에서 도구가 돌려준 값만 쓸 수 있다. 기억하거나 짐작한 번호는 반려한다 |
| 최소 권한 | 실행 계층 자체의 도구(Codex: 셸·파일 편집·웹 검색·플러그인 등을 실행 인자로 끄고 읽기 전용 샌드박스, Claude Code: 파일·셸·웹)는 모두 끄고 역할별 DiliGent 도구만 준다. 반대 측에는 조사 상태를 바꾸는 도구(운용사 검색, 가정 수치 점검, 후보 신호 선별)를 주지 않는다. 에이전트는 빈 작업 폴더에서 돌아 저장소의 설정·메모리가 섞이지 않는다(`codex_backend.py`, `llm.py`) |
| 턴 한도 | 세션마다 분해 10턴, 조사·브리프 60턴, 반대 측 40턴. 제출 없이 끝나면 두 번까지 다시 요청하고, 그래도 없으면 실패(분해·조사) 또는 미완료(브리프)로 기록한다 |
| 인용 범위 수치 대조 | 브리프의 숫자를 그 항목이 인용한 근거 안에서만 찾는다(추가 질의 포함). 지표·종목·자리(기준값/측정값)까지 맞아야 한다. 맞지 않으면 사유와 함께 반려하고, 두 번 반려된 뒤 세 번째 제출은 접수하되 맞지 않은 숫자를 '근거 미확인 수치'로 표시해 담당자에게 그대로 보인다(`grounding.py`의 `check_brief_scoped`) |
| 반대 측 검증 | 조사 에이전트의 판정 사유는 주지 않고 주장(신호, 판정, 영향 크기, 확신, 관련 가정, 근거 번호)과 인용 근거만 준다. 점검 항목 ①~⑨(주가 효과, 분할·병합, 정정 공시, 13F 한계, 일시 현상, 관련성, 과장, 추론 오류, 버린 신호 재검토)와 추론 오류 표시(이야기 맞추기, 과한 확신, 기준점 고정, 형식적 처리)를 쓴다 |
| 실행 기록 무결성 | 모든 이벤트를 SHA-256 해시 체인으로 잇고 마지막 해시와 이벤트 수를 결과의 `integrity`에 남긴다. `diligent.run.verify_integrity`로 확인한다 |
| 과거 시점(as_of) | SEC 접수 시각 기준으로 그날 뒤의 공시를 막는다. 13F 정정, Form ADV 월간 자료, 브로셔, N-PORT도 그날까지 공개된 것만, 지난 점검도 그날 이전 것만 쓴다 |
| 지난 점검 기억 | 같은 운용사(CIK)의 완료된 지난 점검 가운데 as_of 이전 것만 불러온다. 상태가 바뀐 가정을 적게 하고 기록과 맞는지 코드가 대조한다. 가상 데이터와 실데이터, 운용사 모드와 펀드 모드는 섞지 않는다 |
| 사람의 결정 | 권고(유지 / 관찰대상 검토 / 심층 점검)는 제안이다. 담당자가 신호마다 승인·기각과 메모를 남긴다 |

### 스킬(Agent Skills 형식)

역할 지시문과 참고 자료는 공개 형식인 [Agent Skills](https://agentskills.io/specification)로 `diligent/skills/`에 둔다. 스킬 하나가 폴더 하나다(`SKILL.md` + `references/*.md` + `NOTICE.md`). 지시문은 역할별 시스템 프롬프트로 들어가고, 참고 자료는 항상 싣지 않고 에이전트가 `consult_playbook`으로 필요한 주제만 골라 읽는다(읽은 기록은 실행 결과에 남는다).

| 스킬 | 쓰는 곳 |
|---|---|
| `decomposing-selection-thesis` | ① 가정 분해. 참고: 반증 조건과 공개 자료, 선정 논리 편향 분류 |
| `investigating-13f-signals` | ② 조사·판정. 참고: 13F 한계, 정정·기밀 처리, 운용사 전체 대 계좌, Form ADV 항목, 법인 식별, 회전율·분해 |
| `red-teaming-13f-signals` | ③ 반대 측 검증. 참고: 추론 오류 유형 |
| `drafting-oversight-brief` | ④ 최종 브리프. 참고: 운용사 추가 질의, 담당자 검토 질문 |
| `writing-oversight-findings` | 모든 단계의 공통 규칙(점검 범위, 해석 규칙, 도구 결과 다루기, 글쓰기) |
| `reviewing-registered-funds` | 펀드 모드. 운용사 기준(13F) 구획을 펀드 기준으로 바꾼다. 참고: 투자설명서의 약속, N-PORT, ETF 설정·환매, 투자자문사와 N-CEN, 벤치마크 비교 |

### 점검 모드 두 가지

| | 운용사 모드(기본) | 펀드 모드 `--mode fund` |
|---|---|---|
| 대상 | 위탁운용사(운용사명) | 등록 펀드·ETF 한 개(티커, 시리즈 ID `S…`, 클래스 ID `C…`) |
| 점검 기준 | 담당자가 쓴 선정 논리 | 투자설명서의 투자목적·주요 투자전략(요약 투자설명서 497K, 없으면 485BPOS). 담당자가 투자 논리를 주면 그것 |
| 보유·매매 | 13F(운용사 전체, 분기말) | N-PORT 공개분 보유 종목과 자산 구성(주식·현금성·파생상품·공정가치 3단계) |
| 성과 | 13F 보유 종목 기준 분기 수익률 추정, 종목·업종 기여도, 벤치마크 대비 | 펀드가 N-PORT에 보고한 월간 총수익률과 벤치마크 ETF의 같은 달 수익률 |
| 운용사 정보 | IAPD, Form ADV Part 1, 브로셔(Part 2A/2B), 그 운용사 등록 펀드의 자금 유출입 | N-CEN에 적힌 투자자문사에 한해 IAPD, Form ADV, 브로셔 |
| 시작 | 명령줄, 웹 새 점검 화면, API | 명령줄, API(`POST /api/runs`에 `"mode": "fund"`, 펀드 찾기 `GET /api/funds/search`) |

## 데이터와 한계

| 자료 | 제공처 | 쓰는 곳 | 과거 시점 분석 |
|---|---|---|---|
| Form 13F(표지, 보유내역), 공시 목록, 법인 검색 | SEC EDGAR | 분기 보유내역, 정정·지연 공시, 회전율·집중도 | 접수 시각 기준. 정정은 그 시점까지 공개된 것만 반영(전체 재작성은 대체, 추가 보유는 더함) |
| 등록 정보, 징계·분쟁 공시 여부 | SEC IAPD | 등록 상태, Form ADV 제출일 | 조회일 현재 값만 있다 |
| Form ADV Part 1 | IAPD 운용사별 PDF(최신), SEC 월간 등록 투자자문사 자료 | 규제 기준 운용자산과 1년 변화, 직원·계좌 수, 별도 계좌 차입·파생상품, 징계 문항, 지배 주주·임원, 13F 포착 비율 | 기준일이 as_of 이전인 월간 파일만 |
| Form ADV Part 2A/2B(브로셔) | IAPD 월간 브로셔 묶음(2025년 1월분부터) | 중요 변경, 운용 규모, 투자 전략 문구의 1년 전 대비 유사도, 핵심 인력과 그 변화 | 그날까지 제출된 판 |
| Form N-PORT(NPORT-P), 시리즈·클래스 목록 | SEC EDGAR | 등록 펀드 자금 유출입, 월간 수익률, 보유 종목, 벤치마크 수익률 | 접수 시각 기준 |
| Form N-CEN, 투자설명서(497K·485BPOS) | SEC EDGAR | 펀드 모드의 투자자문사와 약속 문구 | 그날까지 접수된 것 |
| 종목코드 → 티커 | OpenFIGI(키 없이) | 업종 분류 | 지금 거래되는 종목만 찾는다 |
| 티커 → CIK → SIC | SEC `company_tickers.json`, submissions | 넓은 업종(SIC 대·중분류로 정한 표, GICS 미사용) | 조회일 현재 분류 |

13F 계산에서 코드가 보장하는 것(`edgar.py`, `analytics.py`)
- 제출 기한은 분기말 + 45일, 그날이 주말·미국 연방 공휴일이면 다음 영업일이다. 지연 일수는 이 기한 대비로 센다.
- 표지 합계와 실제로 읽은 행 수·금액을 대조하고, 2023-01-03 이전 제출분은 '천 달러' 단위로 읽는다. 공시마다 보통주의 주당 금액(금액 ÷ 주식 수) 중앙값으로 단위를 확인해, 2023년 이후에도 천 달러로 적은 공시는 1,000배로 환산하고 그 사실과 근거(주당 가격 중앙값)를 공시 근거에 적는다. 표지 합계와 어느 단위로도 맞지 않으면 고쳐 쓰지 않고 알린다.
- 주식분할을 주식 수 비율 × 가격 비율로 판정해 보정하고, 종목코드 변경이 의심되면 표시한다.
- 단일 발행인 비중은 같은 발행인(종목코드 앞 6자리)의 주식 종류를 합산해 잰다.
- 최근 4개 분기 회전율 = min(매수 합, 매도 합) ÷ 다섯 분기말 주식 보유액의 평균.
- 보유액 변화 = 주가 효과 + 매매 효과(잔차 0).

한계
- 13F는 13(f) 증권의 롱 포지션만, 분기말 기준으로, 분기말 후 최대 45일 뒤에 공개된다. 공매도·현금·비상장 자산은 보이지 않고 옵션은 기초자산 금액으로 적힌다. 운용사 전체 기준이라 위탁 계좌 하나의 숫자가 아니다.
- 회전율과 보유 종목 기준 수익률은 분기말 보유내역으로 만든 추정치다. 분기 중 매매, 배당, 보수를 반영하지 못하고, 매도한 종목이 빠져 선택 편향이 있을 수 있다.
- IAPD 등록·징계 여부와 업종(SIC)은 조회일 현재 값이라 과거 시점 분석에서도 지금 값을 쓴다.
- N-PORT는 회계 분기 셋째 달 보고서만 약 60일 뒤 공개된다. 등록 펀드 한 개의 값이라 운용사 전체와 규모가 다르다. 펀드 찾기는 이름으로 찾은 후보일 뿐 운용사와 펀드를 잇는 공식 연결이 아니다.
- 브로셔 Part 2B는 SEC 제출 의무가 없어 빠진 운용사가 많다. 그때 핵심 인력은 추가 질의로 넘긴다.

SEC 접근 규칙(`diligent/sec_client.py`)
- 모든 요청에 `SEC_USER_AGENT`의 연락처를 싣는다(SEC 웹사이트 이용 정책, EDGAR 공정 접근 정책).
- 요청 시작 간격을 0.15초 이상(초당 10회 미만)으로 둔다. 캐시 폴더의 잠금 파일(`.sec-throttle`)로 같은 서버의 모든 프로세스(웹 서버, 일괄 점검, 명령줄 실행)가 이 간격을 함께 지킨다.
- 받은 원문은 수집 URL·수집 시각과 함께 `data/cache/`에 그대로 저장한다. `DILIGENT_OFFLINE=1`이면 네트워크 없이 캐시만 쓴다.
- OpenFIGI에는 종목코드만 보내고 일반 User-Agent를 쓴다(SEC 연락처를 보내지 않는다). 키 없는 사용 한도(1분 25회)를 지킨다.

## 빠른 시작

필요한 것: Python 3.12 이상, [uv](https://docs.astral.sh/uv/). 에이전트 실행에는 이 서버에 로그인된 Codex CLI(기본, OpenAI GPT) 또는 Claude Code(`DILIGENT_BACKEND=claude`)가, SEC 실데이터에는 `SEC_USER_AGENT`가 필요하다.

```bash
uv sync
cp .env.example .env      # 처음 한 번. SEC_USER_AGENT 등을 채운다
uv run pytest             # 단위 테스트
```

**LLM 실행 방식.** 기본은 서버에 로그인된 Codex CLI(ChatGPT 계정)로 OpenAI GPT를 부른다(`diligent/codex_backend.py`의 `CodexBackend`, 기본 모델 `gpt-6.1-terra`, 추론 노력 medium). 세션마다 이 프로세스 안에 MCP 서버(127.0.0.1 임의 포트)를 열어 그 역할의 DiliGent 도구만 내보내고, `codex exec --json`이 그 도구를 부른다. 설정은 실행 인자로만 바꾸며 `~/.codex`의 파일은 건드리지 않는다. 구독 로그인이라 요청별 금액이 없어 토큰 수와 요금제 한도 사용률을 기록한다. 자세한 내용과 모델 비교는 [docs/codex_backend.md](docs/codex_backend.md). `DILIGENT_BACKEND=claude`이면 예전처럼 서버에 로그인된 Claude Code를 [Claude Agent SDK](https://pypi.org/project/claude-agent-sdk/)로 구동한다(`diligent/llm.py`의 `ClaudeCodeBackend`, 기본 모델 `claude-opus-5-5`). SDK가 Claude Code를 하위 프로세스로 띄우고, 그 프로세스가 이 서버 계정의 Claude Code 로그인으로 모델을 부른다. 구독 로그인은 개인 사용 용도이므로 공개 배포에서는 API 키를 써야 한다. `.env`에 `ANTHROPIC_API_KEY`를 넣으면 같은 경로에서 로그인 대신 이 키를 쓴다(`.env` 값은 프로세스 환경 변수로 올라가 하위 프로세스에 그대로 전달된다). 에이전트·도구 코드는 이 실행 계층(`session`, `send`)에만 기댄다.

### 1) 가상 데이터로 실행(명령줄)

`tests/fixtures/dev_manager`의 개발용 가상 운용사(Sample Value Partners)로 돈다. 실존 기업·운용사와 무관하며 결과에 '가상 데이터' 표시가 붙는다.

```bash
uv run python -m diligent.run --source fixture --manager "Sample Value Partners" \
  --thesis-file examples/sample_thesis.txt \
  --mandate '{"max_position_weight":0.10,"allow_options":false}'

# 펀드 모드(가상 ETF): 선정 논리를 주지 않으면 투자설명서의 투자목적·주요 투자전략 문구를 쓴다
uv run python -m diligent.run --source fixture --mode fund --fund SINV
```

진행 과정이 한 줄씩 찍히고, 마지막 줄에 `status`, `run_id`, 수치 대조 결과가 나온다. 결과와 실행 기록 전체는 `runs/<run_id>.json`에 저장된다.

### 2) SEC 실데이터로 실행

```bash
uv run python -m diligent.run --source sec --manager "Akre Capital Management" \
  --thesis-file examples/akre_thesis_hypothetical.txt \
  --mandate '{"max_position_weight":0.20,"allow_options":false}'
```

| 옵션 | 하는 일 |
|---|---|
| `--as-of 2025-11-20` | 과거 시점 분석. 그날까지 SEC에 접수된 공시와 그 이전 점검 기록만 쓴다 |
| `--assumptions-file docs/eval/cases/akre_confirmed_assumptions.json` | 담당자가 확정한 가정으로 점검한다(가정 목록 JSON 또는 저장된 실행 결과 `runs/<id>.json`). 모델을 부르기 전에 검증하고 선정 논리 분해를 건너뛴다. 선정 논리를 따로 주지 않으면 파일에 든 선정 논리를 쓴다 |
| `--mode fund --fund <티커 또는 시리즈 ID>` | 펀드 모드. `--thesis`·`--thesis-file`을 주지 않으면 투자설명서 문구를 쓴다 |
| `--out <폴더>` | 결과 폴더(기본 `runs`). 지난 점검도 이 폴더와 `demo_runs/`에서 찾는다 |

### 3) 웹 화면

```bash
uv run python -m diligent.serve        # http://127.0.0.1:8767
```

화면(`web/`, Preact + htm, 빌드 단계 없음)
- 소개 `#/`: 저장된 SEC 실데이터 점검 한 건에서 수치와 사례를 그 자리에서 계산해 보여 준다(그런 점검이 없으면 일반 설명).
- 새 점검 `#/new`: SEC EDGAR 법인과 IAPD 자문사를 이름으로 찾는 운용사 자동완성, 선정 메모 형식의 템플릿과 공시로 계산한 운용사의 현재 특징을 주는 선정 논리 작성 도우미. 개발용 가상 데이터는 주소에 `?dev=1`이 있을 때만 고를 수 있다.
- 실행 화면 `#/runs/<실행 번호>/<탭>`: 진행 중인 실행은 실시간으로 채워진다. 주소에 `?replay=20`처럼 배속을 붙이면 저장된 실행을 방금 시작한 것처럼 다시 흘려 보낸다.
  - 머리: 권고, 요약, 핵심 수치, 브리프 숫자 대조(숫자마다 어느 근거의 어느 값인지 보여 주는 서랍), 내려받기(점검 메모 Word, 표 Excel)
  - 브리프: 반대 측 검증을 거쳐 남은 신호(담당자 승인·기각), 버린 신호와 이유
  - 가정 점검: 가정마다 코드의 수치 점검과 에이전트의 최종 판정을 나란히, 반증 조건, 선정 논리 원문의 편향 구절 표시
  - 조사 과정: 세 에이전트와 검증기가 한 일을 사람이 읽는 말로 시간 순서대로
  - 근거 자료: 근거 종류별 전시와 근거 서랍(원자료 JSON은 화면에 그리지 않고 내려받기만 둔다)
  - 추가 질의: 운용사 면담용 질문 문서(복사, 글 파일 받기)
- 운용사 현황 `#/portfolio`: 이 서버에서 점검한 운용사마다 최근 권고, 가정 상태, 지난 점검 대비 변화, 새 13F 공시 여부. 여러 운용사를 골라 최근 점검의 선정 논리·가이드라인·확정 가정으로 다시 점검한다(서버가 한 곳씩 차례로 돌린다).

API(`diligent/server.py`)

| 경로 | 하는 일 |
|---|---|
| `GET /api/runs`, `GET /api/runs/{id}` | 실행 목록, 실행 결과와 기록 |
| `POST /api/runs` | 점검 시작. 본문: `manager`, `thesis`, `mode`(`manager`·`fund`), `fund`, `as_of`, `mandate`, `source`(`sec`·`fixture`), `assumptions`(확정 가정), `manager_cik`·`manager_crd`(자동완성에서 고른 법인) |
| `GET /api/runs/{id}/events` | 실행 기록 실시간 스트림(SSE). `Last-Event-ID`로 이어받는다 |
| `POST /api/runs/{id}/review` | 신호별 담당자 승인·기각과 메모 저장 |
| `GET /api/runs/{id}/export.docx`, `export.xlsx` | 점검 메모(Word), 표(Excel). 진행 중이면 409 |
| `GET /api/managers/search?q=`, `/api/managers/suggestions`, `/api/managers/profile?cik=&crd=` | 운용사 자동완성, 최근 점검한 운용사, 공시로 계산한 현재 특징(계산 중이면 202) |
| `GET /api/funds/search?q=` | 펀드 모드의 펀드 찾기(티커·시리즈 ID·클래스 ID, 이름) |
| `GET /api/portfolio`, `GET /api/portfolio/freshness?cik=` | 운용사 현황, 운용사별 13F 신선도 |
| `GET`·`POST`·`DELETE /api/portfolio/reviews` | 일괄 다시 점검 대기열 보기·추가·취소 |

## 설정

`.env`(예시는 `.env.example`)나 셸 환경 변수로 준다. `diligent` 패키지를 불러올 때 프로젝트 루트의 `.env`를 읽으며, 값이 빈 줄은 건너뛰고 셸에 이미 있는 변수는 덮어쓰지 않는다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| `SEC_USER_AGENT` | 없음 | SEC 요청에 싣는 연락처. 예: `SEC_USER_AGENT="Hong Gildong hong@example.com"`. HTTP 헤더라 ASCII만 쓸 수 있다. 비어 있으면 www.sec.gov가 요청을 막는다 |
| `DILIGENT_OFFLINE` | `0` | `1`이면 네트워크 없이 캐시만 쓴다 |
| `DILIGENT_CACHE_DIR` | `data/cache` | SEC·OpenFIGI 원문 캐시, 요청 간격 잠금 파일 |
| `DILIGENT_BACKEND` | `codex` | 실행 계층: `codex`(OpenAI GPT, Codex CLI) 또는 `claude`(Claude Agent SDK) |
| `DILIGENT_CODEX_MODEL` | `gpt-6.1-terra` | GPT 모델(claude-* 가 아닌 `DILIGENT_MODEL`도 받는다). 쓸 수 있는 모델: `scripts/codex_models.py`, 모델 비교: `docs/eval/eval_models.json` |
| `DILIGENT_CODEX_EFFORT` | `medium` | 추론 노력. 역할별 `DILIGENT_CODEX_EFFORT_<역할>` |
| `DILIGENT_MODEL_<역할>` | 없음 | 역할(DECOMPOSER, INVESTIGATOR, REDTEAM)별 모델. 브리프는 조사 세션이 이어 쓴다. Codex 실행 계층에서 claude-* 로 정한 역할만 Claude |
| `DILIGENT_CODEX_TIMEOUT` | `1800` | Codex 한 번의 최대 시간(초) |
| `ANTHROPIC_API_KEY` | 없음 | `claude` 실행 계층: 있으면 Claude Code가 로그인 대신 이 키로 모델을 부른다(공개 배포용) |
| `DILIGENT_CLAUDE_MODEL` | `claude-opus-5-5` | `claude` 실행 계층의 모델(claude 로 시작하는 `DILIGENT_MODEL`도 받는다) |
| `DILIGENT_CLAUDE_CLI` | SDK에 든 실행 파일 | Claude Code 실행 파일 경로(SDK에 없으면 `PATH`의 `claude`) |
| `DILIGENT_AGENT_CWD` | `data/agent_cwd` | 에이전트 작업 폴더. 빈 폴더라 저장소의 설정·메모리가 섞이지 않는다 |
| `DILIGENT_PORT` | `8767` | 로컬 포트(127.0.0.1, 비밀 헤더 없음) |
| `DILIGENT_PUBLIC_PORT` | 없음 | 공개용 포트(127.0.0.1). 터널·프록시만 연결한다 |
| `DILIGENT_ORIGIN_SECRET` | 없음 | `DILIGENT_ORIGIN_SECRET=<32자 이상 임의 문자열>`. 공개용 포트 요청의 `x-origin-secret` 헤더와 비교한다 |
| `DILIGENT_MAX_ACTIVE_RUNS` | `1` | 동시에 진행할 수 있는 실행 수(넘으면 429) |
| `DILIGENT_PUBLIC_DAILY_RUNS` | `20` | 공개용 포트로 하루에 시작할 수 있는 실행 수(서버 메모리에서 센다) |
| `DILIGENT_PUBLIC_RUNS_PER_IP` | `2` | 같은 접속 위치(IP)에서 공개용 포트로 하루에 시작할 수 있는 실행 수(0이면 제한 없음). IP는 소금 친 해시로만 메모리에 센다. 남은 횟수는 `GET /api/limits` |
| `DILIGENT_PUBLIC_RUN_CODE` | 없음 | 정하면 공개용 포트에서 실행을 시작할 때 이 접근 코드가 필요하다(요청 본문 `access_code` 또는 헤더 `x-diligent-run-code`) |
| `DILIGENT_ALLOW_PUBLIC_BATCH` | 꺼짐 | `1`이면 공개용 포트에서도 일괄 점검을 시작·취소할 수 있다 |
| `DILIGENT_RUNS_DIR` | `runs` | 서버의 실행 결과 폴더 |
| `DILIGENT_WEB_DIR` | `web` | 서버가 내보내는 화면 폴더 |
| `DILIGENT_FIXTURE_DIR`, `DILIGENT_FUND_FIXTURE_DIR` | `tests/fixtures/dev_manager`, `tests/fixtures/dev_fund` | 서버에서 가상 데이터로 실행할 때 쓰는 폴더 |
| `DILIGENT_PUBLIC_BASE_URL` | 없음 | 분석 서버의 공개 주소(`https://<분석 서버 공개 주소>`). `scripts/deploy_vercel.sh`가 읽으므로 따옴표 없이 쓴다 |
| `DILIGENT_BENCHMARK_FUND`, `_CLASS`, `_LABEL` | `S000004310`, `IVV`, 자동 | 성과 비교 벤치마크 ETF(시리즈 ID·클래스 ID·티커). 기본은 iShares Core S&P 500 ETF |
| `DILIGENT_SEARCH_BUDGET_S` | `1.5` | 운용사 자동완성 요청 하나의 시간 한도(초). 넘으면 '확인 중'으로 돌려주고 뒤에서 이어 확인한다 |
| `DILIGENT_PROFILE_WAIT_S` | `8` | 운용사 현재 특징 계산을 기다리는 시간(초). 넘으면 202와 진행 정도 |
| `DILIGENT_FRESHNESS_BUDGET_S`, `DILIGENT_FRESHNESS_HTTP_TIMEOUT` | `5`, `4` | 운용사 현황의 13F 신선도 확인 시간 한도, HTTP 제한 시간(초) |
| `DILIGENT_BATCH_POLL_S` | `2` | 일괄 점검 대기열이 다른 실행이 끝나기를 확인하는 간격(초) |
| `DILIGENT_FAKE_BATCH`, `_SECONDS`, `_FAIL` | 꺼짐, `8`, 없음 | 개발용. `1`이면 일괄 점검이 모델·네트워크 없이 가짜 실행기로 돈다(화면 점검용) |

배포 스크립트만 쓰는 셸 변수: `WEB_DIR`(올릴 화면 폴더, 기본 `web`, 운영 배포는 `deploy/release/web`), `VERCEL_CLI`(Vercel CLI 경로, 기본 `vercel`).

## 배포

### 분석 서버: 로컬 포트와 공개용 포트

```bash
uv run python -m diligent.serve
```

- 한 프로세스가 두 포트를 연다. 둘 다 `127.0.0.1`에만 바인딩한다.
  - 로컬 포트 `DILIGENT_PORT`(기본 8767): 비밀 헤더 없이 쓴다. 개발과 화면 확인용이다.
  - 공개용 포트 `DILIGENT_PUBLIC_PORT`(선택): 터널이나 리버스 프록시만 이 포트에 연결한다. 이 포트로 온 요청은 `x-origin-secret` 헤더가 `DILIGENT_ORIGIN_SECRET`과 같아야 하고, 아니면 403이다. 어느 포트로 들어왔는지는 요청 헤더가 아니라 연결을 받은 소켓 주소로 판단하므로 호출자가 꾸밀 수 없다(`diligent/server.py`의 `OriginGate`). 비밀값이 32자 미만이거나 두 포트가 같으면 서버가 뜨지 않는다.
- 동시에 진행되는 실행은 `DILIGENT_MAX_ACTIVE_RUNS`(기본 1)개까지, 공개용 포트로 시작하는 실행은 하루 `DILIGENT_PUBLIC_DAILY_RUNS`(기본 20)건까지다(넘으면 429). 공개용 포트에서는 여러 운용사 일괄 점검을 막는다.
- API 응답에는 `Cache-Control: no-store`, 화면 파일에는 `no-cache`를 붙인다. 프록시가 보낸 `X-Forwarded-*` 헤더로 요청 정보를 바꾸지 않는다.
- 실행 기록 스트림은 `Last-Event-ID`로 이어받으므로 프록시가 연결을 끊어도 중복 없이 계속된다.
- 공개 배포 전에는 `.env`에 `ANTHROPIC_API_KEY`를 넣는다(구독 로그인은 개인 사용 용도).

### 운영 서버: 배포 폴더에서 돌린다

운영 서버는 저장소가 아니라 배포 폴더 `deploy/release/`에서 돈다. 저장소에서 코드를 고치는 중이어도 운영 서버는 마지막으로 만든 배포 폴더의 코드로만 동작한다(반쯤 고친 파일을 불러오지 않게). 배포는 두 단계다.

```bash
python3 scripts/make_release.py       # 배포 폴더를 새로 만든다(이전 것은 deploy/release.prev/로 남는다)
systemctl --user restart diligent     # 운영 서버가 새 배포 폴더의 코드로 다시 뜬다
```

- `scripts/make_release.py`는 지금 작업 트리의 코드(`diligent/`, `scripts/`, `examples/`, `docs/`, `tests/` 등)를 복사하고, 화면은 `web/`을 복사한다. 실행 기록(`runs`), 원문 캐시(`data`), 시연 실행(`demo_runs`), `.env`, `.venv`는 저장소 것을 가리키는 링크로 둔다. 만든 시각과 git 커밋은 `deploy/release/RELEASE.txt`에 적힌다. 배포 폴더는 저장소에 올리지 않는다(`.gitignore`).
- `.env`만 바꿨으면 배포 폴더를 다시 만들 필요 없이 다시 시작만 한다(배포 폴더의 `.env`는 저장소 것을 가리키는 링크다).
- 상시 실행은 systemd 사용자 서비스(`deploy/diligent.service`)로 하고, 드롭인으로 작업 폴더를 배포 폴더로 바꾼다. 서비스는 저장소 `.venv`의 파이썬으로 `python -m diligent.serve`를 실행하므로 작업 폴더에 있는 배포 폴더의 코드를 불러온다.

드롭인 `~/.config/systemd/user/diligent.service.d/release.conf`(저장소의 예시: `deploy/diligent.service.d/release.conf`):

```ini
[Service]
# 운영 서버는 저장소 대신 배포 폴더에서 돈다(scripts/make_release.py 가 만든 코드 사본, 실행 기록·캐시·.env 는 링크)
WorkingDirectory=<저장소>/deploy/release
```

처음 설치할 때는 두 파일의 경로를 이 서버에 맞춘 뒤 복사한다(`deploy/diligent.service`에도 이 서버의 경로가 적혀 있다).

```bash
mkdir -p ~/.config/systemd/user/diligent.service.d
cp deploy/diligent.service ~/.config/systemd/user/
cp deploy/diligent.service.d/release.conf ~/.config/systemd/user/diligent.service.d/
systemctl --user daemon-reload
systemctl --user enable --now diligent
```

### 화면: Vercel

화면은 정적 파일이라 Vercel에 올리고, `/api/*` 요청은 Vercel이 분석 서버의 공개 주소로 넘기면서 `x-origin-secret` 헤더를 붙인다(`deploy/vercel.template.json`). 분석 코드와 데이터는 분석 서버에서만 돈다. 운영 화면은 배포 폴더의 화면을 올린다.

```bash
WEB_DIR=deploy/release/web scripts/deploy_vercel.sh       # 운영 배포
```

- 스크립트는 `WEB_DIR`(주지 않으면 `web/`)의 화면 파일을 `deploy/vercel_site/`로 복사하고, 템플릿의 `__BACKEND_BASE__`를 `.env`의 `DILIGENT_PUBLIC_BASE_URL`로 바꿔 `vercel.json`을 만든 뒤 `vercel deploy --prod --yes`를 실행한다.
- 처음에는 `deploy/vercel_site/`에서 `vercel link`로 Vercel 프로젝트를 연결해 둔다(연결 정보가 없으면 스크립트가 멈춘다). 이 폴더에는 서버 주소가 든 설정과 프로젝트 연결 정보가 있으므로 저장소에 올리지 않는다(`.gitignore`).
- Vercel 프로젝트 환경 변수에 `DILIGENT_ORIGIN_SECRET`을 서버 `.env`와 같은 값으로 등록한다.
- 주소 뒤에 `#/runs/<실행 번호>`를 붙이면 그 실행이 바로 열린다(예전 형식 `#run=<실행 번호>`도 열린다).

## 평가

케이스 정의는 `docs/eval/cases/`, 결과 요약은 `docs/eval/`에 있다. 방법, 돌리는 명령, 결과 표 전체는 [docs/README_eval.md](docs/README_eval.md)에 있다. 에이전트 실행(여섯 운용사, 과거 시점, 반복, 기준선)은 모두 SEC 실데이터와 같은 모델(`claude-opus-5-5`)로 돌렸고, 비용은 SDK가 보고한 정가 기준이다.

| 실험 | 보는 것 | 결과 | 출처 |
|---|---|---|---|
| 여섯 운용사 | 규모·스타일이 다른 운용사 여섯 곳에서 같은 에이전트가 끝까지 도는가 | 6곳 모두 완료. 권고는 심층 점검 2, 관찰대상 검토 3, 유지 1. 브리프 숫자 170개가 모두 인용 근거와 맞았다. 실행당 평균 4분 46초, 정가 $1.45 | `docs/eval/six_managers.json` |
| Akre 과거 시점 6개 | 확정한 같은 가정으로 시점마다 판정이 어떻게 바뀌는가 | 관찰대상 검토 4회 뒤 심층 점검 2회. 회전율 가정은 유지 → 약화 → 훼손, 옵션 미사용은 2026-05-20 시점부터 훼손, 핵심 운용역 유지는 1년 전 브로셔가 생긴 뒤 확인 불가에서 유지로 바뀌었다 | `docs/eval/akre_point_in_time.json` |
| Akre 반복 6회 | 같은 입력에서 권고와 가정 판정이 같은가 | 권고는 심층 점검 5, 관찰대상 검토 1. 여섯 번 모두 잰 지표 7개 가운데 5개는 판정이 같았고, 회전율(20.5%, 기준 20%)과 운용자산 감소는 판정이 갈렸다 | `docs/eval/akre_repeat.json` |
| 단일 LLM 기준선 | 같은 모델에 같은 자료를 붙여 넣고 한 번 부르면 무엇이 다른가 | 권고는 같고(심층 점검) 기준선이 더 싸고 빠르다(rich 조건 108.9초·$0.30, DiliGent 217.6초·$1.32). 기준선 답변 숫자 156개는 출처 표시가 없어 기계로 대조할 수 없다. 붙여 준 자료로 사람이 다시 계산하니 Akre는 틀린 값이 없었고, 같은 조건으로 돌린 운용사 3곳 중 Dodge & Cox에서 틀린 숫자 3개가 나왔다(`docs/eval/baseline_audit.json`). 처음 쓴 '자료에 없는 숫자 23개'는 DiliGent 근거 전체와 ±1.5%로 견준 값이라 이 표현을 고쳤다. DiliGent에만 있는 것은 자료 조립, 인용 범위 수치 대조, 반대 측 검증, 시점 간 구조화된 비교, 옵션과 별도 계좌 차입의 분리 판정이다 | `docs/eval/baseline_akre_rich.json`, `docs/eval/baseline_akre_plain.json` |
| 수치 대조 주입 | 브리프 숫자 하나를 바꾸면 대조가 잡아내는가(옛 대조와 비교, 저장소에 있는 실행 15건, 변형 1,335개) | 탐지율(옛 대조 → 지금 대조): 근거에 없는 값 73.9% → 100%, 근거의 다른 항목 값 0.4% → 90.5%, 인용 근거 안 다른 항목 값 0.2% → 81.9%. 같은 필드의 다른 분기 값은 지금 대조도 거의 잡지 못한다 | `docs/eval/grounding_injection.json` |

## 거버넌스와 라이선스

- **FINOS AI Governance Framework 대응표** `docs/governance/finos_mapping.json`: 통제 항목(MI-…)마다 DiliGent의 대응과 한계를 적었다(대응 9개, 해당 없음 1개). 프레임워크 v3, © FINOS, CC BY 4.0.
- **가져온 공개 자료 목록** `docs/governance/oss_adoptions.json`: 에이전트 자료, 디자인, 소프트웨어, 데이터별 이름·소유자·라이선스·쓴 곳.
- **스킬 출처** `diligent/skills/*/NOTICE.md`: 공개 자료의 생각을 우리말로 다시 썼고 원문 문장은 옮기지 않았다. CFA Institute Research and Policy Center bias-detection(Apache-2.0), Anthropic financial-services(Apache-2.0), Jane Street agent_skills(MIT), BlackRock advisor-center-agent-skills(Apache-2.0, NOTICE에 따라 상표를 쓰지 않음), J.P. Morgan dataquery-sdk(Apache-2.0), edgartools(MIT), Numerai example-scripts(MIT), SEC 서식·규칙(미국 연방 정부 저작물), 금융감독원 보도자료(취지만 인용). 패키지 안에 스킬을 두는 구성은 Goldman Sachs gs-quant(Apache-2.0)를 참고했다.
- **화면** `web/THIRD_PARTY_NOTICES.md`, `web/assets/vendor/LICENSES.txt`: 디자인 토큰 값은 Salt Design System(J.P. Morgan), Coinbase Design System, Visa Nova(모두 Apache-2.0)에서 가져왔고 코드는 복제하지 않았다. 글꼴 Pretendard(SIL OFL 1.1), 화면 라이브러리 Preact(MIT)·htm(Apache-2.0).
- **데이터**: SEC EDGAR·IAPD 공개 자료(EDGAR 공정 접근 정책 준수). OpenFIGI 이용 약관 확인 내용은 `diligent/sectors.py` 머리말에 적었다.
- 위 기관들과 이 프로젝트는 관계가 없으며, 그 기관들의 검토나 보증을 받지 않았다.

## 저장소 구성

| 경로 | 내용 |
|---|---|
| `diligent/run.py`, `agents.py`, `llm.py` | 실행기(명령줄, 해시 체인, 확정 가정, 펀드 모드 입력), 4단계 하네스와 프롬프트, LLM 실행 계층 |
| `diligent/tools.py`, `evidence.py`, `grounding.py` | 에이전트 도구와 제출 검증, 근거 저장소, 수치 대조 |
| `diligent/skills/` | 역할 지시문과 참고 자료(Agent Skills 형식), 스킬마다 `NOTICE.md` |
| `diligent/sec_client.py`, `sources.py` | SEC 요청(User-Agent, 요청 간격, 원문 캐시, 오프라인), 데이터 소스(SEC 실데이터·가상 데이터) |
| `diligent/edgar.py`, `analytics.py` | 13F 수집·파싱·정정 반영·제출 기한, 정량 분석(주가·매매 효과, 분할, 회전율, 보유 기간, 신호 선별) |
| `diligent/iapd.py`, `adv.py`, `brochure.py` | IAPD, Form ADV Part 1, 브로셔(Part 2A/2B) |
| `diligent/nport.py`, `performance.py`, `sectors.py` | N-PORT(펀드 찾기·자금 흐름·수익률·보유 종목·투자설명서 문구), 보유 종목 기준 성과·기여도, 업종 분류 |
| `diligent/fund_review.py`, `fund_source.py` | 펀드 모드의 조사 도구와 데이터 소스(N-PORT, N-CEN) |
| `diligent/server.py`, `serve.py` | 웹 API(FastAPI), 두 포트 실행기 |
| `diligent/search.py`, `portfolio.py`, `batch.py` | 운용사 찾기, 운용사 현황, 일괄 다시 점검 대기열 |
| `diligent/report.py`, `labels.py` | Word·Excel 내보내기, 사람이 읽는 말(화면의 `labels.js`와 같은 표) |
| `web/` | 화면(Preact + htm, 빌드 없음) |
| `deploy/` | systemd 서비스와 드롭인 예시, Vercel 설정 템플릿. `deploy/release/`(운영 배포 폴더)와 `deploy/vercel_site/`는 만들어 쓰는 폴더라 저장소에 올리지 않는다 |
| `scripts/` | 평가(`run_cases.py`, `baseline_single_llm.py`, `eval_grounding.py`), 배포(`make_release.py`, `deploy_vercel.sh`), 기획서(`build_proposal.py`, `pptx_to_pdf.py`, `deck/`), 가상 데이터 생성(`make_dev_fixture.py`), 화면 캡처(`screenshot.py`) |
| `examples/` | 시연용 가상 선정 논리(실제 기관의 선정 사유 아님) |
| `docs/eval/`, `docs/governance/` | 평가 케이스와 결과, FINOS 대응표와 공개 자료 사용 목록 |
| `docs/design.md`, `docs/proposal/` | 초기 설계 문서(2026-11-10 기준, 현재 동작은 이 README와 코드가 기준), 예선 기획서 |
| `demo_runs/` | 저장소에 넣어 고정한 실행 결과(평가에 쓴 여섯 운용사·Akre 과거 시점 실행 등). 화면의 실행 목록과 지난 점검 조회에도 쓰인다 |
| `tests/` | 단위 테스트. `tests/fixtures/dev_manager`, `dev_fund`는 **개발용 가상 데이터**(실존 기업·운용사 아님, 화면에 항상 표시) |
| `runs/`, `data/` | 실행 결과(`runs/eval/` 반복 실험, `runs/archive/` 대체된 옛 실행), 원문 캐시와 에이전트 작업 폴더(저장소에 올리지 않음) |

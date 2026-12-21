# DiliGent

**선정 논리를 분기마다 다시 검증하는 위탁운용사 점검 에이전트** · 국부펀드 KIC 「AI 에이전트 공모전」 출품작

담당자가 쓴 위탁운용사 선정 논리를 점검할 수 있는 가정으로 나누고, SEC 공개 공시를 스스로 조사해 가정마다 판정한다.
그 판정을 별도 맥락의 반대 측 에이전트가 근거만 보고 반박하고, 살아남은 신호·버린 신호·운용사 추가 질의 초안을 근거 번호와 함께 요약 보고서로 낸다.
펀드 모드에서는 등록 펀드·ETF 한 개가 투자설명서에 밝힌 약속대로 운용되는지 보유 종목·자금 흐름·성과로 점검한다. 화면과 결과물은 모두 한국어다.

> 에이전트의 판정은 반대 측 검증과 숫자 대조를 거쳐 요약 보고서에 실리고, 최종 결정은 담당자가 한다.
>
> 이름: 화면과 내려받는 문서는 점검 결과의 첫 화면을 '요약 보고서'라고 부른다. 코드와 에이전트 지시문 안의 이름은 brief(`submit_brief`)이고, 저장된 실행 기록의 에이전트 발화에는 '브리프'라는 낱말이 그대로 남아 있다.

> [!NOTE]
> `examples/`의 선정 논리는 시연용 **가상** 글이다. KIC나 어느 기관의 실제 선정 사유가 아니며 투자 의견이 아니다. 데이터는 SEC 공개 공시다(`examples/README_examples.txt`).

## 한눈에 보기

| | |
|---|---|
| 넣는 것 | 운용사명과 선정 논리(자연어). 선택: 위탁 가이드라인, 기준 시점(as_of), 담당자가 확정한 가정. 펀드 모드는 티커나 시리즈 ID만으로 시작할 수 있고, 위탁 계좌의 보유내역 파일(CSV)을 올려 계좌 기준으로 점검할 수도 있다 |
| 나오는 것 | 권고(유지 / 관찰대상 검토 / 심층 점검), 가정별 상태, 핵심 신호와 담당자 검토 질문, 버린 신호, 지난 점검 대비 변화, 운용사 추가 질의. 숫자마다 근거 번호(E#)와 원문 주소가 붙고, 점검 메모(Word)와 표(Excel)로 내려받는다 |
| 에이전트 | 가정 분해 → 조사·판정 → 반대 측 검증(별도 세션) → 최종 요약 보고서. 기본 모델은 OpenAI `gpt-6.1-terra`(Codex CLI)이고, Claude(Claude Agent SDK)로 바꾸거나 역할별로 섞을 수 있다 |
| 데이터 | SEC EDGAR(13F, N-PORT, N-CEN, 투자설명서), SEC IAPD·Form ADV, OpenFIGI. 모두 공개 자료이고, 받은 원문은 수집 주소·수집 시각과 함께 캐시에 남긴다 |
| 5분 안에 확인 | `uv sync && uv run pytest`(모델·네트워크 없이 돈다) → `uv run python -m diligent.serve`로 화면 → [모델 없이 직접 확인하기](#모델-없이-직접-확인하기) |

차례: [왜 필요한가](#왜-필요한가) · [빠른 시작](#빠른-시작) · [동작 방식](#동작-방식) · [데이터 출처와 이용 조건](#데이터-출처와-이용-조건) · [화면과 API](#화면과-api) · [설정](#설정) · [공개 서비스 운영](#공개-서비스-운영) · [배포](#배포) · [평가](#평가) · [알려진 한계](#알려진-한계) · [사용한 AI 도구](#사용한-ai-도구) · [거버넌스와 라이선스](#거버넌스와-라이선스) · [저장소 구성](#저장소-구성)

## 왜 필요한가

KIC는 위탁받은 자산의 일부를 해외 외부 운용사에 맡긴다. 담당자는 분기마다 운용사가 약속한 전략대로 운용하는지, 조직·규제상 이상은 없는지 점검하고, 이상이 보이면 운용사에 질의서(DDQ)를 보낸다.

| 지금 어려운 점 | DiliGent가 하는 일 |
|---|---|
| 13F 보유내역, Form ADV·IAPD, 정정·지연 공시, 펀드 N-PORT가 서로 다른 곳에 흩어져 있다 | 한 번의 점검에서 모두 조회하고, 모든 수치에 출처(원문 주소·수집 시각)와 근거 번호(E#)를 붙인다 |
| 비중이 늘어난 것이 매수 때문인지 주가 때문인지, 주식 수 급증이 매수인지 분할인지 일일이 계산해야 한다 | 보유액 변화를 주가 효과와 매매 효과로 나누고 분할을 보정하는 계산을 코드가 한다 |
| 이미 고른 운용사의 경고 신호는 가볍게 보기 쉽고, 단순 수치 경보는 오탐이 많다 | 신호를 선정 논리의 가정에 비춰 판정하고, 반대 측 에이전트가 다른 설명을 찾는다 |
| 무엇을 근거로 어떻게 판단했는지 남지 않는다 | 발화·도구 호출·결과·반려를 모두 저장하고 해시 체인으로 변경 여부를 확인한다 |

같은 회전율 상승도 장기 보유를 이유로 고른 운용사에는 중대한 신호이고, 전술적으로 매매하는 운용사에는 무관하다. 그래서 신호의 무게는 그 신호가 건드리는 선정 논리의 가정으로 정한다.

## 빠른 시작

필요한 것
- Python 3.12 이상, [uv](https://docs.astral.sh/uv/)
- 에이전트 실행에는 모델 로그인이 하나 필요하다. 기본은 이 컴퓨터에 로그인된 Codex CLI(npm 패키지 `@openai/codex`, `codex login`), 선택은 Claude Code(`DILIGENT_BACKEND=claude`). 테스트는 둘 다 없어도 돈다
- SEC 실데이터에는 `.env`의 `SEC_USER_AGENT`(연락처)가 필요하다

```bash
uv sync
cp .env.example .env      # 처음 한 번. SEC_USER_AGENT 등을 채운다
uv run pytest             # 단위 테스트(모델·네트워크를 쓰지 않는다. 2026-12-21 기준 1,445개. 저장소만 받은 상태에서는 1,426개 통과, 19개는 건너뜀)
```

### 1) 가상 데이터로 실행(명령줄)

`tests/fixtures/dev_manager`의 개발용 가상 운용사(Sample Value Partners)로 돈다. 실존 기업·운용사와 무관하며 결과에 '가상 데이터' 표시가 붙는다. 자료만 가상이고 에이전트는 실제 모델을 부른다.

```bash
uv run python -m diligent.run --source fixture --manager "Sample Value Partners" \
  --thesis-file examples/sample_thesis.txt \
  --mandate '{"max_position_weight":0.10,"allow_options":false}'

# 펀드 모드(가상 ETF): 선정 논리를 주지 않으면 투자설명서의 투자목적·주요 투자전략 문구를 쓴다
uv run python -m diligent.run --source fixture --mode fund --fund SINV
```

진행 과정이 한 줄씩 찍히고, 마지막 줄에 `status`, `run_id`, 수치 대조 결과가 나온다. 결과와 실행 기록 전체는 `runs/<run_id>.json`에 저장된다.
같은 입력·같은 공시로 이미 끝난 점검이 `runs/`나 `demo_runs/`에 있으면 모델을 부르지 않고 그 실행 번호를 알려 준다. 새로 돌리려면 `--fresh`를 붙인다.

### 2) SEC 실데이터로 실행

```bash
uv run python -m diligent.run --source sec --manager "Akre Capital Management" \
  --thesis-file examples/akre_thesis_hypothetical.txt \
  --mandate '{"max_position_weight":0.20,"allow_options":false}'

# 등록 펀드·ETF 한 개(펀드 모드)
uv run python -m diligent.run --source sec --mode fund --fund VOO
```

| 옵션 | 하는 일 |
|---|---|
| `--as-of 2025-11-20` | 과거 시점 분석. 그날까지 SEC에 접수된 공시와 그 이전 점검 기록만 쓴다 |
| `--assumptions-file docs/eval/cases/akre_confirmed_assumptions.json` | 담당자가 확정한 가정으로 점검한다(가정 목록 JSON 또는 저장된 실행 결과 `runs/<id>.json`). 모델을 부르기 전에 검증하고 선정 논리 분해를 건너뛴다. 선정 논리를 따로 주지 않으면 파일에 든 선정 논리를 쓴다 |
| `--mode fund --fund <티커 또는 시리즈 ID>` | 펀드 모드. `--thesis`·`--thesis-file`을 주지 않으면 투자설명서 문구를 쓴다 |
| `--fresh` | 같은 입력·같은 공시로 끝난 점검이 있어도 새로 실행한다 |
| `--blind` | 평가용. 에이전트가 보는 글(지시문, 선정 논리, 도구 결과)에서 운용사명·CIK·CRD·SEC 파일번호·인물 이름·주소를 「운용사 A」「CIK-A」「운용역 가」 같은 별칭으로 바꾼다. 보유 종목과 숫자는 그대로다. 별칭표와 누출 점검 결과를 실행 결과(`blind`)에 남기고, 지난 점검과 재사용은 쓰지 않는다. 운용사 모드만. 한글 표기처럼 함께 가릴 말은 `--blind-terms "아크레,…"` ([평가 문서 11절](docs/README_eval.md#11-운용사명을-가린-실행)) |
| `--out <폴더>` | 결과 폴더(기본 `runs`). 지난 점검과 재사용할 점검도 이 폴더와 `demo_runs/`에서 찾는다 |
| `--fixture-dir <폴더>` | 가상 데이터 폴더(기본: 운용사 모드 `tests/fixtures/dev_manager`, 펀드 모드 `tests/fixtures/dev_fund`) |

### 3) 웹 화면

```bash
uv run python -m diligent.serve        # http://127.0.0.1:8767
```

### 실행 계층 고르기: GPT(기본) 또는 Claude

| | Codex(기본) | Claude(선택) |
|---|---|---|
| 켜는 법 | 설정 없이 그대로(`DILIGENT_BACKEND=codex`) | `DILIGENT_BACKEND=claude` |
| 모델 | OpenAI `gpt-6.1-terra`, 추론 노력 medium(`DILIGENT_CODEX_MODEL`, `DILIGENT_CODEX_EFFORT`) | `claude-opus-5-5`(`DILIGENT_CLAUDE_MODEL`) |
| 실행 방식 | 요청마다 `codex exec --json` 한 번. 이 프로세스 안에 연 MCP 서버(127.0.0.1 임의 포트)로 그 역할의 DiliGent 도구만 내보낸다(`diligent/codex_backend.py`, `diligent/mcp_bridge.py`) | [Claude Agent SDK](https://pypi.org/project/claude-agent-sdk/)가 Claude Code를 하위 프로세스로 띄우고 SDK의 프로세스 안 MCP 서버로 도구를 준다(`diligent/llm.py`) |
| 인증 | 이 컴퓨터의 Codex CLI 로그인(ChatGPT 계정). `.env`에 `DILIGENT_OPENAI_API_KEY`가 있으면 그 OpenAI API 키로 돈다(공개 서비스용, 아래 '공개 서비스 운영'). 설정은 실행 인자로만 바꾸고 `~/.codex`의 파일은 고치지 않는다 | 이 컴퓨터의 Claude Code 로그인. `.env`에 `ANTHROPIC_API_KEY`를 넣으면 그 값이 하위 프로세스에 전달돼 로그인 대신 쓰인다 |
| 사용량 기록 | 토큰 수와 요금제 한도 사용률 차이(구독 로그인이라 요청별 금액이 없다. API 키 실행은 한도 사용률을 읽지 않는다). 가격표에 있는 모델은 API 정가 환산 추정을 함께 남긴다(`diligent/pricing.py`) | SDK가 보고한 정가 환산 금액 |

```bash
# Claude로 실행
DILIGENT_BACKEND=claude uv run python -m diligent.run --source fixture --manager "Sample Value Partners" \
  --thesis-file examples/sample_thesis.txt

# 역할별로 섞기: 기본(GPT)에서 반대 측만 Claude로
DILIGENT_MODEL_REDTEAM=claude-opus-5-5 uv run python -m diligent.run --source fixture \
  --manager "Sample Value Partners" --thesis-file examples/sample_thesis.txt
```

에이전트·도구 코드는 실행 계층의 `session()`·`send()` 모양에만 기대므로 어느 쪽이든 같은 하네스·같은 도구·같은 제출 검증을 탄다(`diligent/backends.py`). 최종 요약 보고서는 조사 세션이 이어서 쓰므로 조사 역할(`INVESTIGATOR`)의 모델을 따른다. Codex 실행 계층의 실행 인자와 실측, 모델을 고른 근거는 [docs/codex_backend.md](docs/codex_backend.md)에 있다.

## 동작 방식

```
선정 논리(자연어) ─▶ ① 가정 분해      가정 A1…An(측정 지표·기준·반증 조건) + 선정 논리의 편향 표시(원문 인용)
                       │              담당자가 확정한 가정을 주면 이 단계를 건너뛴다
운용사명, as_of ───▶ ② 조사·판정      법인 식별 → 비교 분기 선택 → 공시 조회·계산 → 가정 수치 점검
                       │              → 후보 신호 선별·직접 등록 → (신호 × 가정) 판정
                       ▼
                     ③ 반대 측 검증   별도 세션. 판정 사유 없이 주장과 인용 근거만 받는다
                       │              → 유지 / 하향 / 기각 / 추가 조사 요청 / 버린 신호 되살림
                       ▼
                     ③-1 추가 조사    반대 측이 추가 조사를 요청했을 때만, 조사 세션을 이어서 한 번(조회 4회까지)
                       │              → 다시 조회해 판정을 갱신하거나, 공개 자료로 답할 수 없는 이유와 운용사 질문을 남긴다
                       ▼
                     ④ 최종 요약 보고서    조사 세션을 이어서: 권고, 가정별 상태, 핵심 신호와 검토 질문,
                       │              버린 신호, 지난 점검 대비 변화, 운용사 추가 질의
                       ▼
                     수치 대조(코드) ─▶ 담당자 승인·기각
```

하네스(`diligent/agents.py`)는 단계 경계와 제출물 검증만 맡는다. 단계 안에서 무엇을 어떤 도구로 얼마나 깊게 볼지, 계획을 언제 바꾸고 언제 멈출지는 에이전트가 정한다. 조사 에이전트는 "조사 계획:"으로 시작하고 계획을 바꾸면 "계획 변경:"으로 이유를 남긴다(실행 기록에 따로 저장). 계획을 말하지 않으면 판정을 제출할 수 없다.

### 구성

```
브라우저 ─▶ Vercel: 정적 화면 + 시연 실행의 정적 사본. /api/* 는 비밀 헤더를 붙여 분석 서버로 넘긴다
              ▼ (터널)
분석 서버 diligent/serve.py   공개용 포트: 비밀 헤더 → 접근 코드 검사 / 로컬 포트(8767): 개발·화면 확인
  └ diligent/server.py(FastAPI)  점검 시작, 실행 기록 스트림(SSE), 운용사·펀드 찾기, 운용사 현황, 내려받기
      │                          runstore.py: 응답 압축, 실행 목록 색인, 끝난 실행의 미리 압축한 응답
      ▼
    실행기 run.py ─ reuse.py(같은 입력·같은 공시면 재사용) ─ 해시 체인 기록 → runs/<run_id>.json
      ▼
    하네스 agents.py ─ 역할 지시문은 diligent/skills/(Agent Skills 형식)
      ▼
    실행 계층 backends.py ┬ Codex: codex_backend.py ─ codex exec ⇄ MCP 다리 mcp_bridge.py(HTTP, 127.0.0.1)
                          └ Claude: llm.py ─ Claude Agent SDK의 프로세스 안 MCP 서버
      ▼
    도구 tools.py · fund_review.py ─ 근거 저장소 evidence.py ─ 제출 검증 · 수치 대조 grounding.py
      ▼
    계산 analytics.py 등 ─ SEC 클라이언트 sec_client.py(User-Agent, 요청 간격, 원문 캐시)
      ▼
    SEC EDGAR · IAPD · OpenFIGI
```

에이전트가 쓰는 도구(`diligent/tools.py`, 펀드 모드는 `diligent/fund_review.py`)
- 조회·계산(운용사 모드): 운용사 검색(`search_manager`), 13F 분기 목록·분기 비교·종목 상세·여러 분기 추이(`list_quarters`, `compare_quarters`, `position_detail`, `trend`), IAPD 등록 정보(`adviser_profile`), Form ADV Part 1(`form_adv`), 브로셔 Part 2A/2B(`adv_brochure`), 등록 펀드 찾기·자금 유출입(`fund_flows_search`, `fund_flows`), 보유 종목 기준 성과·성과 추이(`performance`, `performance_trend`), 가정 수치 점검(`evaluate_assumptions`), 후보 신호 선별(`screen_signals`)
- 조회·계산(펀드 모드): 같은 이름의 도구가 13F 대신 N-PORT를 읽고(`cik` 자리에 `series_id`), 펀드 정보(`fund_profile`)와 펀드 성과·구성 변화(`fund_performance`)가 더해진다. 운용사 검색과 13F 기준 성과 도구는 쓰지 않는다
- 판단 보조: 참고 자료 읽기(`consult_playbook`), 신호 직접 등록(`propose_signal`, 5건까지), 지난 점검 보기(`previous_review`)
- 제출: `submit_assumptions`, `submit_assessment`, `submit_verdicts`, `submit_followup`(추가 조사 단계에서만), `submit_brief`. 구조 검증과 수치 대조를 통과해야 접수된다
- 운용사 검색은 새 점검 화면의 자동완성과 같은 순서로 후보를 준다: 최근 13F 보유내역을 낸 법인 → SEC 등록 투자자문사 → 그 밖의 법인, 묶음 안에서는 이름이 잘 맞는 순(`diligent/search.py`)

### 신뢰성 장치

| 장치 | 내용 |
|---|---|
| 숫자는 코드가 만든다 | 공시 원문에서 코드가 계산한 사실·수치를 근거 저장소에 근거 번호(E#)로 등록한다. 에이전트는 근거 번호로만 인용한다(`analytics.py`, `evidence.py`) |
| 제출 검증 | 반려 사유: 없는 가정·신호·근거 번호 인용, 빠진 가정 상태, 버리거나 기각하거나 되살린 신호가 요약 보고서에서 사라짐, 한 줄 결론 60자 초과·두 문장 이상, 요약 4문장 초과, 검토 질문이 열린 질문 하나가 아니거나 수치를 담음, 추가 질의 12개 초과·가정이나 신호에 연결 안 됨·마지막이 마무리 질문이 아님, 확인 불가 가정에 질의 없음, 지난 점검 대비 변화가 기록과 다름(`tools.py`) |
| 법인 번호 고정 | CIK·CRD는 이번 실행에서 도구가 돌려준 값만 쓸 수 있다. 기억하거나 짐작한 번호는 반려한다 |
| 최소 권한 | 실행 계층 자체의 도구는 끄고 역할별 DiliGent 도구만 준다. Codex: 셸·플러그인·브라우저·이미지·훅·다중 에이전트 등 20개 기능과 웹 검색을 실행 인자로 끄고, 읽기 전용 샌드박스에서 사용자 설정·규칙 파일을 읽지 않고 돌린다. 자식 프로세스에는 허용 목록의 환경 변수만 넘긴다(`.env`의 비밀값은 넘기지 않는다). Claude Code: 기본 도구(파일·셸·웹)를 끄고 설정·스킬을 읽지 않는다. 반대 측에는 조사 상태를 바꾸는 도구(운용사 검색, 가정 수치 점검, 후보 신호 선별)를 주지 않는다. 에이전트는 빈 작업 폴더에서 돈다(`codex_backend.py`, `codex_appserver.py`, `llm.py`) |
| 턴 한도 | 세션마다 분해 10, 조사·요약 보고서 60, 반대 측 40. Claude 실행 계층은 턴 수로, Codex 실행 계층은 제출이 아닌 도구 호출 수 한도로 쓴다(넘으면 "지금까지 모은 근거로 제출하세요"로 반려). 제출 없이 끝나면 두 번까지 다시 요청하고, 그래도 없으면 실패(분해·조사) 또는 미완료(요약 보고서)로 기록한다 |
| 인용 범위 수치 대조 | 요약 보고서의 숫자를 그 항목이 인용한 근거 안에서만 찾는다(추가 질의 포함). 지표·종목·자리(기준값/측정값)까지 맞아야 하고, 같은 항목의 값이 분기마다 있으면 문장이 말하는 분기(말하지 않으면 최신 분기)의 값이어야 한다. 맞지 않으면 사유와 함께 반려하고, 두 번 반려된 뒤 세 번째 제출은 접수하되 맞지 않은 숫자를 '근거 미확인 수치'로 표시해 담당자에게 그대로 보인다(`grounding.py`의 `check_brief_scoped`) |
| 반대 측 검증 | 조사 에이전트의 판정 사유는 주지 않고 주장(신호, 판정, 영향 크기, 확신, 관련 가정, 근거 번호)과 인용 근거만 준다. 점검 항목 ①~⑨(주가 효과, 분할·병합, 정정 공시, 13F 한계, 일시 현상, 관련성, 과장, 추론 오류, 버린 신호 재검토)와 추론 오류 표시(이야기 맞추기, 과한 확신, 기준점 고정, 형식적 처리)를 쓴다 |
| 추가 조사 강제 | 반대 측이 추가 조사를 요청하면(무엇을 확인할지 한 문장이 없으면 반려) 하네스가 요약 보고서 전에 추가 조사 단계를 한 번 연다. 조회는 4회까지이고 가정 수치 점검·후보 신호 선별·운용사 검색은 다시 할 수 없다. 조사 에이전트는 요청마다 다시 조회한 근거로 판정을 정하거나, 공개 자료로 답할 수 없는 이유와 운용사 질문을 `submit_followup`으로 낸다. 이 단계에서는 결과를 내기 전에 요약 보고서를 낼 수 없고, 낸 결과는 요약 보고서가 그대로 실어야 한다(신호의 방향은 다시 정한 판정과 같게, 판단을 보류한 신호의 질문은 추가 질의로). 결과 없이 단계가 끝나면 그 사실을 실행 기록에 남긴다(`agents.py`, `tools.py`) |
| 실행 기록 무결성 | 모든 이벤트를 SHA-256 해시 체인으로 잇고 마지막 해시와 이벤트 수를 결과의 `integrity`에 남긴다. `diligent.run.verify_integrity`로 확인한다 |
| 과거 시점(as_of) | SEC 접수 시각 기준으로 그날 뒤의 공시를 막는다. 13F 정정, Form ADV 월간 자료, 브로셔, N-PORT도 그날까지 공개된 것만, 지난 점검도 그날 이전 것만 쓴다. IAPD가 조회일 현재 값만 주는 등록 여부·징계 공시 여부·최근 Form ADV 제출일은 그 시점 SEC 월간 투자자문사 자료(징계 공시는 Item 11 답변)로 바꾸고, 운용사 검색 결과의 등록 상태(활동·비활동)는 싣지 않는다(`tools.py`의 `_profile_as_of`) |
| 기준 경계 | 13F 추정 지표의 측정값이 기준의 ±5% 안이면(예: 회전율 20.5%, 기준 20% 이하) 코드가 '기준 경계'로 표시한다. 이런 가정은 훼손으로 쓸 수 없고(반려) 약화로 쓴 뒤 다음 분기 값이나 위탁 계좌 자료로 확인한다. 공시 그대로의 값(제출 지연 일수, 옵션 행 수, 여부)은 대상이 아니다(`guardrails.py`) |
| 늦은 지표 보완 | 운용 규모 안정 가정의 지표(Form ADV 규제 기준 운용자산 1년 변화율)는 보통 연 1회 갱신된다. 코드가 이 가정에 13F 최근 4개 분기 누적 순매매 비율을 함께 재고, −15% 이하이면 유지나 확인 불가로 쓸 수 없게 한다(약화 이상, 반려). 화면의 가정 카드에 '함께 본 지표'로 보인다. 운용사 점검에만 쓴다(`guardrails.py`) |
| 권고 기준표 | 중요도 4 이상인 가정이 훼손이면 심층 점검, 그 밖에 약화·훼손이 있으면 관찰대상 검토, 없으면 유지. 기준 경계와 운용사 전체 값으로만 본 전략 약속의 훼손은 심층 점검의 근거로 세지 않는다. 에이전트는 한 단계까지 다르게 권고할 수 있지만 이유를 남겨야 하고(두 단계 차이는 반려), 화면·내려받기에 규칙 기준 권고와 이유가 함께 보인다. 저장된 점검 89건의 권고와 76건이 같았다(`guardrails.py`, `scripts/rule_calibration.py`) |
| 지난 점검 기억 | 같은 운용사(CIK)의 완료된 지난 점검 가운데 as_of 이전 것만 불러온다. 선정 논리가 같을 때만 견준다(두 점검 모두 확정 가정으로 했으면 가정의 기준도 같아야 한다). 다르면 '지난 점검과 선정 논리가 달라 비교하지 않음'으로 남기고 변화를 말하지 않는다. 견줄 때는 상태가 바뀐 가정을 적게 하고 기록과 맞는지 코드가 대조한다. 가상 데이터와 실데이터, 운용사 모드와 펀드 모드는 섞지 않는다(`review_basis.py`) |
| 기준 수치의 출처 | 가정의 기준 수치가 선정 논리나 가이드라인에 없으면(가정 분해 단계가 제안한 값) 요약 보고서의 가정 상태 설명 앞에 '에이전트 제안 기준'을 붙여 담당자가 준 기준처럼 읽히지 않게 한다 |
| 사람의 결정 | 권고(유지 / 관찰대상 검토 / 심층 점검)는 제안이다. 담당자가 신호마다 승인·기각과 메모, 검토자 이름을 남긴다. 결정을 바꿔도 앞 기록을 고치지 않고 새 항목을 덧붙이며, 항목들은 그 실행의 해시 체인 끝에 이어진 별도 체인(`review_log`)으로 묶인다(`diligent/review_log.py`) |
| 담당자의 기준 확정 | 에이전트가 제안한 기준값(선정 논리·가이드라인에 수치가 없을 때)은 '에이전트 제안'으로 표시한다. 담당자가 가정 점검 화면에서 기준값·중요도를 고치거나 가정을 빼고 확정하면, 그 기준으로 같은 운용사를 다시 점검한다. 새 점검에는 확정한 사람과 바뀐 값이 남고, 기준값은 '담당자 확정'으로 표시된다 |

### 스킬(Agent Skills 형식)

역할 지시문과 참고 자료는 공개 형식인 [Agent Skills](https://agentskills.io/specification)로 `diligent/skills/`에 둔다. 스킬 하나가 폴더 하나다(`SKILL.md` + `references/*.md` + `NOTICE.md`). 스킬 본문은 역할별 지시문(Claude는 시스템 프롬프트, Codex는 developer 지시문)으로 들어가고, 참고 자료는 항상 싣지 않고 에이전트가 `consult_playbook`으로 필요한 주제만 골라 읽는다(읽은 기록은 실행 결과에 남는다).

| 스킬 | 쓰는 곳 |
|---|---|
| `decomposing-selection-thesis` | ① 가정 분해. 참고: 반증 조건과 공개 자료, 선정 논리 편향 분류 |
| `investigating-13f-signals` | ② 조사·판정. 참고: 13F 한계, 정정·기밀 처리, 운용사 전체 대 계좌, Form ADV 항목, 법인 식별, 회전율·분해 |
| `red-teaming-13f-signals` | ③ 반대 측 검증. 참고: 추론 오류 유형 |
| `drafting-oversight-brief` | ④ 최종 요약 보고서. 참고: 운용사 추가 질의, 담당자 검토 질문 |
| `writing-oversight-findings` | 모든 단계의 공통 규칙(점검 범위, 해석 규칙, 도구 결과 다루기, 글쓰기) |
| `reviewing-registered-funds` | 펀드 모드. 운용사 기준(13F) 구획을 펀드 기준으로 바꾼다. 참고: 투자설명서의 약속, N-PORT, ETF 설정·환매, 투자자문사와 N-CEN, 벤치마크 비교 |

### 점검 모드

| | 운용사 모드(기본) | 펀드 모드 `--mode fund` |
|---|---|---|
| 대상 | 위탁운용사(운용사명) | 등록 펀드·ETF 한 개(티커, 시리즈 ID `S…`, 클래스 ID `C…`) |
| 점검 기준 | 담당자가 쓴 선정 논리 | 투자설명서의 투자목적·주요 투자전략(요약 투자설명서 497K, 없으면 485BPOS). 담당자가 투자 논리를 주면 그것 |
| 보유·매매 | 13F(운용사 전체, 분기말) | N-PORT 공개분 보유 종목과 자산 구성(주식·현금성·파생상품·공정가치 3단계) |
| 성과 | 13F 보유 종목 기준 분기 수익률 추정, 종목·업종 기여도, 벤치마크 대비 | 펀드가 N-PORT에 보고한 월간 총수익률과 벤치마크 ETF의 같은 달 수익률. 벤치마크가 같은 지수를 따르면 추적 차이로 다룬다 |
| 요약 보고서에 더해지는 것 | 없음 | 성과와 요인, 구성 변화와 기여 종목: 두 N-PORT 공시 사이 새로 편입·편출된 종목(발행인 기준), 계속 보유한 종목의 비중 변화, 수익률에 가장 크게 더하고 뺀 종목. 화면 문장은 수치 대조를 통과한 것만 싣는다(`composition.py`) |
| 운용사 정보 | IAPD, Form ADV Part 1, 브로셔(Part 2A/2B), 그 운용사 등록 펀드의 자금 유출입 | N-CEN에 적힌 투자자문사에 한해 IAPD, Form ADV, 브로셔 |
| 시작 | 명령줄, 웹 새 점검 화면(`#/new`), API | 명령줄, 웹 새 점검 화면(`#/new/fund`), API(`POST /api/runs`에 `"mode": "fund"`, 펀드 찾기 `GET /api/funds/search`) |

**위탁 계좌 보유내역 파일로 점검(운용사 모드의 자료만 바꾼다).** 13F는 운용사 전체의 미국 상장 주식만 보여 준다. 위탁 계좌 하나의 수치로 점검하려면 그 계좌의 분기말 보유내역을 CSV로 올린다(`diligent/custody.py`, `diligent/custody_review.py`).

- 형식: 포지션 한 줄에 기준일, 종목명, 종목코드(CUSIP·ISIN·티커 가운데 하나), 수량, 평가액(달러). 선택 열은 상품 유형, 옵션 구분, 통화, 계좌. 열 이름은 한글·영문 여러 표기를 받고(`GET /api/holdings/format`), 내용이 틀리면 줄과 열을 짚어 알린다. 기준일이 두 개 이상이어야 하고 2MB·5,000행까지 받는다.
- 점검: 종목 수, 단일 발행인 비중, 상위 10종목 비중, 옵션 포지션, 분기 사이 변화를 같은 도구로 잰다. 등록 운용사를 함께 고르면 Form ADV·브로셔도 읽고, 고르지 않으면 그 자료가 필요한 가정은 '확인 불가'로 둔다.
- 표시: 화면 머리, 탭마다의 안내, 근거(파일 이름과 줄 범위), 내려받는 Word·Excel에 '위탁 계좌 자료(올린 파일)'라고 적는다. 13F의 운용사 전체 수치와 섞이지 않는다.
- 보관: 올린 파일은 검증 뒤 메모리에 30분만 두고, 점검을 시작하면 읽은 행이 실행 기록에 사본과 해시로 남는다. 이 실행은 목록·포트폴리오·재사용에 나오지 않는다. 공개 주소에서는 올린 방문자에게만 열린다.
- 예시: `examples/sample_account_holdings.csv`(시연용 가상 계좌)와 그 파일로 실제 점검한 결과 `demo_runs/account_files/`. 새 점검 화면의 '위탁 계좌(파일)'에서 '예시 파일로 해 보기'와 '먼저 결과를 보고 싶다면'으로 연다. 명령줄은 `uv run python -m diligent.run --holdings-file examples/sample_account_holdings.csv --thesis-file examples/sample_account_thesis_hypothetical.txt`.
- 공개 시연 서버에는 실제 계좌 자료를 올리지 않는다.

## 데이터 출처와 이용 조건

| 자료 | 제공처 | 쓰는 곳 | 과거 시점 분석 |
|---|---|---|---|
| Form 13F(표지, 보유내역), 공시 목록, 법인 검색 | SEC EDGAR | 분기 보유내역, 정정·지연 공시, 회전율·집중도 | 접수 시각 기준. 정정은 그 시점까지 공개된 것만 반영(전체 재작성은 대체, 추가 보유는 더함) |
| 분기 공시 색인(`full-index`의 `master.gz`) | SEC EDGAR | 운용사 찾기: 최근 끝난 두 분기에 13F 보유내역 보고(13F-HR·13F-HR/A)를 낸 법인을 후보의 맨 앞에 둔다 | 색인은 지금 기준. 에이전트 도구는 후보의 13F 건수와 최근 분기를 as_of 이전 접수분으로 다시 센다 |
| 등록 정보, 징계·분쟁 공시 여부 | SEC IAPD | 등록 상태, Form ADV 제출일 | 조회일 현재 값만 있다 |
| Form ADV Part 1 | IAPD 운용사별 PDF(최신), SEC 월간 등록 투자자문사 자료 | 규제 기준 운용자산과 1년 변화, 직원·계좌 수, 별도 계좌 차입·파생상품, 징계 문항, 지배 주주·임원, 13F 포착 비율 | 기준일이 as_of 이전인 월간 파일만 |
| Form ADV Part 2A/2B(브로셔) | IAPD 월간 브로셔 묶음(2025년 1월분부터) | 중요 변경, 운용 규모, 투자 전략 문구의 1년 전 대비 유사도, 핵심 인력과 그 변화 | 그날까지 제출된 판 |
| Form N-PORT(NPORT-P), 시리즈·클래스 목록 | SEC EDGAR | 등록 펀드 자금 유출입, 월간 수익률, 보유 종목, 벤치마크 수익률 | 접수 시각 기준 |
| Form N-CEN, 투자설명서(497K·485BPOS) | SEC EDGAR | 펀드 모드의 투자자문사와 약속 문구 | 그날까지 접수된 것 |
| 종목코드 → 티커 | OpenFIGI(키 없이) | 업종 분류 | 지금 거래되는 종목만 찾는다 |
| 티커 → CIK → SIC | SEC `company_tickers.json`, submissions | 넓은 업종(SIC 대·중분류로 정한 표, GICS 미사용) | 조회일 현재 분류 |

이용 조건과 지키는 방법

| 제공처 | 조건 | 코드가 하는 일 |
|---|---|---|
| SEC EDGAR·IAPD | 미국 정부 공공 정보. SEC 웹사이트 이용 정책과 EDGAR 공정 접근 정책(연락처를 밝힌 User-Agent, 초당 10회 미만) | 모든 요청에 `SEC_USER_AGENT`의 연락처를 싣고, 요청 시작 간격을 0.15초 이상으로 둔다. 캐시 폴더의 잠금 파일(`.sec-throttle`)로 같은 서버의 모든 프로세스(웹 서버, 일괄 점검, 명령줄 실행)가 이 간격을 함께 지킨다. 받은 원문은 수집 주소·수집 시각과 함께 `data/cache/`에 그대로 저장하고, `DILIGENT_OFFLINE=1`이면 네트워크 없이 캐시만 쓴다(`diligent/sec_client.py`) |
| OpenFIGI | 이용 약관(2026-11-11 확인 내용은 `diligent/sectors.py` 머리말): FIGI 식별자는 퍼블릭 도메인. 키 없이 1분 25회, 요청 한 번에 10건 | 종목코드만 보내고 일반 User-Agent를 쓴다(SEC 연락처를 보내지 않는다). 키 없는 사용 한도를 지키고 응답을 종목코드별로 저장한다 |

13F 계산에서 코드가 보장하는 것(`edgar.py`, `analytics.py`)
- 제출 기한은 분기말 + 45일, 그날이 주말·미국 연방 공휴일이면 다음 영업일이다. 지연 일수는 이 기한 대비로 센다.
- 표지 합계와 실제로 읽은 행 수·금액을 대조하고, 2023-01-03 이전 제출분은 '천 달러' 단위로 읽는다.
- 금액 단위 확인: 공시마다 보통주의 주당 금액(금액 ÷ 주식 수) 중앙값으로 단위를 확인한다(1 미만이면 천 달러, 5 이상이면 달러로 적은 공시. 그 사이이거나 보통주가 5종목 미만이면 판단하지 않는다). 제출일 규칙과 반대이고 표지 합계와도 어긋나지 않으면 그 단위로 고쳐 읽고(예: 2023년 이후에도 천 달러로 적은 공시는 1,000배) 그 사실과 근거(주당 가격 중앙값)를 공시 근거에 적는다. 표지 합계와 어느 단위로도 맞지 않으면 고쳐 쓰지 않고 알린다.
- 주식분할을 주식 수 비율 × 가격 비율로 판정해 보정하고, 종목코드 변경이 의심되면 표시한다.
- 단일 발행인 비중은 같은 발행인(종목코드 앞 6자리)의 주식 종류를 합산해 잰다.
- 최근 4개 분기 회전율 = min(매수 합, 매도 합) ÷ 다섯 분기말 주식 보유액의 평균.
- 보유액 변화 = 주가 효과 + 매매 효과(잔차 0).

자료 자체의 한계는 [알려진 한계](#알려진-한계)에 모았다.

## 화면과 API

화면(`web/`, Preact + htm, 빌드 단계 없음)
- 소개 `#/`: 저장된 SEC 실데이터 점검 한 건의 요약 보고서 요약, 그 점검에서 잰 값 네 개, 점검 기준 카드 세 장을 보여 준다. '시연 결과 보기'와 '조사 과정 다시 보기' 단추, 처음 온 사람이 볼 순서 다섯 걸음이 있다(그런 점검이 없으면 일반 설명).
- 작동 방식 `#/how`: 점검 순서, 수치 경보나 단일 호출과 다른 점, 자료의 한계를 설명한다.
- 새 점검 `#/new`(펀드·ETF는 `#/new/fund`): SEC EDGAR 법인과 IAPD 자문사를 이름으로 찾는 운용사 자동완성, 펀드 찾기, 선정 메모 형식의 템플릿과 공시로 계산한 운용사의 현재 특징을 주는 선정 논리 작성 도우미. 목록에서 고르지 않고 이름만 적으면, 그 이름과 맞는 최근 13F 제출 법인이 하나일 때 서버가 그 법인으로 정하고 여럿이면 고르게 한다(`diligent/resolve.py`). 개발용 가상 데이터는 주소에 `?dev=1`이 있을 때만 고를 수 있다. 공개 주소에서는 오늘 남은 실행 횟수를 보여 준다.
- 실행 화면 `#/runs/<실행 번호>/<탭>`: 진행 중인 실행은 실시간으로 채워진다. 주소에 `?replay=20`처럼 배속을 붙이면 저장된 실행을 방금 시작한 것처럼 다시 흘려 보낸다. 재사용한 점검이면 그 사실과 기준 공시를 알린다.
  - 머리: 권고, 요약, 핵심 수치, 요약 보고서 숫자 대조(숫자마다 어느 근거의 어느 값인지 보여 주는 서랍), 내려받기(점검 메모 Word, 표 Excel)
  - 요약 보고서: 반대 측 검증을 거쳐 남은 신호(첫 건만 펼쳐 두고 나머지는 제목과 핵심 수치 한 줄, 담당자 승인·기각), 버린 신호와 이유. 펀드 모드는 성과와 요인, 구성 변화와 기여 종목
  - 가정 점검: 가정마다 코드의 수치 점검과 에이전트의 최종 판정을 나란히, 반증 조건, 선정 논리 원문의 편향 구절 표시
  - 조사 과정: 세 에이전트와 검증기가 한 일을 사람이 읽는 말로 시간 순서대로
  - 근거 자료: 근거 종류별 전시와 근거 서랍(원자료 JSON은 화면에 그리지 않고 내려받기만 둔다)
  - 추가 질의: 운용사 면담용 질문 문서(복사, 글 파일 받기)
- 운용사 현황 `#/portfolio`: 이 서버에서 점검한 운용사·펀드마다 최근 권고, 가정 상태, 지난 점검 대비 변화, 새 13F(펀드는 N-PORT) 공시 여부. 여러 곳을 골라 최근 점검의 선정 논리·가이드라인·확정 가정으로 다시 점검한다(서버가 한 곳씩 차례로 돌린다).
- 접근 안내: 공개 주소가 접근 코드를 요구하면 코드 입력 화면으로 바뀐다([공개 서비스 운영](#공개-서비스-운영)).
- 읽기 전용 데모: `scripts/make_readonly_site.py`가 만든 정적 사본에서는 저장된 시연 실행만 보여 주고 새 점검·찾기·운용사 현황·검토 저장을 숨긴다.

API(`diligent/server.py`)

| 경로 | 하는 일 |
|---|---|
| `GET /api/runs` | 실행 목록. `?versions=1`이면 줄마다 판(`rev`, `v`)을 붙인다 |
| `GET /api/runs/{id}` | 실행 결과와 기록. `?parts=summary`는 첫 화면용 가벼운 문서, `?v=<목록의 v>`로 부르면 브라우저가 하루 동안 다시 묻지 않는다 |
| `GET /api/runs/{id}/events.json`, `evidence.json`, `evidence/{근거 번호}` | 가벼운 문서에서 옮겨 둔 부분(실행 기록 전체, 근거 표시)과 근거 한 건 |
| `POST /api/runs` | 점검 시작. 본문: `manager`, `thesis`, `mode`(`manager`·`fund`), `fund`, `as_of`, `mandate`, `source`(`sec`·`fixture`), `assumptions`(확정 가정), `manager_cik`·`manager_crd`(자동완성에서 고른 법인), `force`(재사용하지 않고 새로 실행, 로컬 주소에서만), `access_code`(`DILIGENT_PUBLIC_RUN_CODE`를 정했을 때). 응답의 `reused`가 참이면 끝난 점검을 돌려준 것이다 |
| `GET /api/runs/{id}/events` | 실행 기록 실시간 스트림(SSE). `Last-Event-ID`로 이어받는다 |
| `POST /api/runs/{id}/review` | 신호별 담당자 승인·기각과 메모 저장(선택: `reviewer`). 바꿀 때마다 검토 기록에 한 줄씩 덧붙인다 |
| `POST /api/runs/{id}/grounding/try` | 요약 보고서 문장 하나를 고쳐 수치 대조를 다시 해 본다(화면의 '숫자를 바꿔 직접 확인'). 본문: `field`(요약 보고서 필드 이름), `text`(고친 문장, 600자까지). 제출 때와 같은 검사(`grounding.check_brief_scoped`)에 저장된 근거·가정을 넘긴다. 모델·네트워크를 부르지 않고 저장된 실행은 바뀌지 않는다. 공개 주소에서는 접속 위치별로 1분에 30회까지 |
| `POST /api/holdings` | 위탁 계좌 보유내역 파일(CSV 본문)을 올려 검증한다. 통과하면 30분 동안 쓸 수 있는 토큰과 파일 요약(기준일별 종목 수·옵션 행)을 준다. 점검은 `POST /api/runs`에 `holdings_token`을 실어 시작한다 |
| `GET /api/holdings/format`, `GET /api/holdings/sample` | 받는 파일 형식(열과 받는 열 이름, 상한)과 시연용 예시 파일. 형식 응답의 `example_run_id`는 저장소에 넣어 둔 계좌 파일 점검 예시의 실행 번호다 |
| `GET /api/runs/{id}/review` | 이 요청자에게 보일 담당자 검토. 공개 주소에서는 방문자별로 따로 저장한 검토를 준다 |
| `GET /api/runs/{id}/export.docx`, `export.xlsx` | 점검 메모(Word), 표(Excel). 진행 중이면 409 |
| `GET /api/limits` | 공개 주소의 오늘 남은 실행 수(전체, 접속 위치별)와 실행 시작 코드(`DILIGENT_PUBLIC_RUN_CODE`)가 필요한지. 로컬 주소면 `public: false` |
| `GET /api/managers/search?q=`, `/api/managers/suggestions`, `/api/managers/profile?cik=&crd=` | 운용사 자동완성(이름만 적었을 때 정할 법인 `resolution` 포함), 최근 점검한 운용사, 공시로 계산한 현재 특징(계산 중이면 202) |
| `GET /api/funds/search?q=` | 펀드 모드의 펀드 찾기(티커·시리즈 ID·클래스 ID, 이름) |
| `GET /api/portfolio`, `GET /api/portfolio/freshness?cik=`(펀드는 `?series=`) | 운용사 현황, 운용사별 13F·펀드별 N-PORT 신선도 |
| `GET`·`POST`·`DELETE /api/portfolio/reviews` | 일괄 다시 점검 대기열 보기·추가·취소 |

## 설정

`.env`(예시는 `.env.example`)나 셸 환경 변수로 준다. `diligent` 패키지를 불러올 때 프로젝트 루트의 `.env`를 읽으며, 값이 빈 줄은 건너뛰고 셸에 이미 있는 변수는 덮어쓰지 않는다. `<역할>`은 `DECOMPOSER`, `INVESTIGATOR`, `REDTEAM`이다.

데이터

| 변수 | 기본값 | 설명 |
|---|---|---|
| `SEC_USER_AGENT` | 없음 | SEC 요청에 싣는 연락처. 예: `SEC_USER_AGENT="Hong Gildong hong@example.com"`. HTTP 헤더라 ASCII만 쓸 수 있다. 비어 있으면 연락처 없는 기본 이름으로 요청하고, SEC가 이를 차단하면 도구가 이 변수를 넣으라는 사유를 돌려준다 |
| `DILIGENT_OFFLINE` | `0` | `1`이면 네트워크 없이 캐시만 쓴다(캐시에 없으면 오류) |
| `DILIGENT_CACHE_DIR` | `data/cache` | SEC·OpenFIGI 원문 캐시, 요청 간격 잠금 파일, 13F 제출 법인 목록. 이 변수를 정하면 서버의 실행 기록 캐시도 이 폴더에 두고, 정하지 않으면 실행 기록 캐시는 `<실행 결과 폴더>/_cache`에 둔다 |
| `DILIGENT_BENCHMARK_FUND`, `_CLASS`, `_LABEL` | `S000004310`, `IVV`, 자동 | 성과 비교 벤치마크 ETF(시리즈 ID·클래스·표시 이름). 기본은 iShares Core S&P 500 ETF |

LLM 실행

| 변수 | 기본값 | 설명 |
|---|---|---|
| `DILIGENT_BACKEND` | `codex` | 실행 계층: `codex`(OpenAI GPT, Codex CLI) 또는 `claude`(Claude Agent SDK). 그 밖의 값이면 오류 |
| `DILIGENT_CODEX_MODEL` | `gpt-6.1-terra` | GPT 모델. 쓸 수 있는 모델: `scripts/codex_models.py`, 모델 비교: `docs/eval/eval_models.json` |
| `DILIGENT_MODEL` | 없음 | 공통 모델 이름. `claude`로 시작하지 않으면 Codex 모델로(`DILIGENT_CODEX_MODEL`이 없을 때), `claude`로 시작하면 Claude 모델로(`DILIGENT_CLAUDE_MODEL`이 없을 때) 쓴다 |
| `DILIGENT_MODEL_<역할>` | 없음 | 역할별 모델. Codex 실행 계층에서 `claude-…`로 정한 역할만 Claude로, Claude 실행 계층에서 `gpt-…`·`codex:<모델>`로 정한 역할만 Codex로 연다. 요약 보고서는 조사 세션이 이어 쓴다 |
| `DILIGENT_CODEX_EFFORT`, `DILIGENT_CODEX_EFFORT_<역할>` | `medium` | 추론 노력(전체, 역할별) |
| `DILIGENT_CODEX_TIMEOUT` | `1800` | `codex exec` 한 번의 최대 시간(초) |
| `DILIGENT_CODEX_CLI` | `PATH`의 `codex` | Codex 실행 파일 경로 |
| `DILIGENT_CODEX_CWD` | `<DILIGENT_AGENT_CWD>/codex` | Codex 작업 폴더의 상위. 그 아래 빈 폴더 `empty/`에서 실행한다 |
| `DILIGENT_CODEX_REASONING_SUMMARY` | `none` | Codex 추론 요약. `auto`·`concise`·`detailed`로 켜면 실행 기록에만 `reasoning_summary`로 남는다(화면은 그리지 않는다) |
| `DILIGENT_CODEX_ENV_CONTEXT` | 꺼짐 | `1`이면 Codex의 실행 환경 안내(작업 폴더·날짜)를 요청에 되살린다. 기본은 요청 앞부분을 실행마다 같게 두려고 끈다 |
| `DILIGENT_CODEX_ENV_PASS` | 없음 | Codex 자식 프로세스에 더 넘길 환경 변수 이름(쉼표로 구분). 기본은 허용 목록만 넘긴다 |
| `DILIGENT_CODEX_TOOLLESS` | 꺼짐 | `1`이면 Claude 실행 계층에서 GPT로 정한 반대 측을 도구 없는 경로로 연다(함정 시험 재현용, `diligent/codex.py`) |
| `DILIGENT_OPENAI_API_KEY` | 없음 | 있으면 DiliGent가 띄우는 Codex만 이 OpenAI API 키로 돈다. 키는 실행 단위 `CODEX_API_KEY`로 넘기고 `CODEX_HOME`은 전용 폴더 `<DILIGENT_CODEX_CWD>/api_home`(권한 700)로 돌려 공용 `~/.codex`의 구독 로그인을 쓰지 않는다. 요금제 한도 사용률은 읽지 않는다. 넣고 빼기: `scripts/openai_key_switch.py`([docs/codex_backend.md](docs/codex_backend.md) 8절) |
| `DILIGENT_CODEX_AUTH` | 비움(키가 있으면 API 키) | `subscription`이면 키가 있어도 구독 로그인(운영자 본인의 측정 실행), `api_key`면 키가 없어도 API 키 경로(구독으로 돌아가지 않고 실패) |
| `ANTHROPIC_API_KEY` | 없음 | `claude` 실행 계층: 있으면 Claude Code가 로그인 대신 이 키로 모델을 부른다 |
| `DILIGENT_CLAUDE_MODEL` | `claude-opus-5-5` | `claude` 실행 계층의 모델 |
| `DILIGENT_CLAUDE_CLI` | SDK에 든 실행 파일 | Claude Code 실행 파일 경로 |
| `DILIGENT_AGENT_CWD` | `data/agent_cwd` | 에이전트 작업 폴더. 빈 폴더라 저장소의 설정·메모리가 섞이지 않는다 |

서버(`python -m diligent.serve`)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `DILIGENT_PORT` | `8767` | 로컬 포트(127.0.0.1, 비밀 헤더 없음) |
| `DILIGENT_PUBLIC_PORT` | 없음 | 공개용 포트(127.0.0.1). 터널·프록시만 연결한다 |
| `DILIGENT_ORIGIN_SECRET` | 없음 | `DILIGENT_ORIGIN_SECRET=<32자 이상 임의 문자열>`. 공개용 포트 요청의 `x-origin-secret` 헤더와 비교한다 |
| `DILIGENT_ACCESS_TOKEN` | 없음 | 공개 사이트의 접근 코드. 정하면 공개용 포트의 API 요청은 머리글 `x-dg-access`나 쿠키 `dg_access`로 이 코드를 가져와야 한다. 주소에 그대로 실리도록 영문·숫자·`-`·`_`로 만든다 |
| `DILIGENT_ACCESS_ALL_PORTS` | 꺼짐 | `1`이면 로컬 포트에서도 접근 코드를 본다(접근 안내 화면을 미리 확인할 때) |
| `DILIGENT_MAX_ACTIVE_RUNS` | `1` | 동시에 진행할 수 있는 실행 수(넘으면 429) |
| `DILIGENT_PUBLIC_DAILY_RUNS` | `20` | 공개용 포트로 하루에 시작할 수 있는 실행 수(서버 메모리에서 센다) |
| `DILIGENT_PUBLIC_RUNS_PER_IP` | `2` | 같은 접속 위치(IP)에서 공개용 포트로 하루에 시작할 수 있는 실행 수(0이면 제한 없음) |
| `DILIGENT_PUBLIC_RUN_CODE` | 없음 | 정하면 공개용 포트에서 실행을 시작할 때만 이 코드가 필요하다(요청 본문 `access_code` 또는 헤더 `x-diligent-run-code`). `DILIGENT_ACCESS_TOKEN`을 쓰면 겹치므로 비워 둔다 |
| `DILIGENT_ALLOW_PUBLIC_BATCH` | 꺼짐 | `1`이면 공개용 포트에서도 일괄 점검을 시작·취소할 수 있다 |
| `DILIGENT_RUNS_DIR` | `runs` | 서버의 실행 결과 폴더 |
| `DILIGENT_WEB_DIR` | 패키지 옆의 `web` | 서버가 내보내는 화면 폴더 |
| `DILIGENT_FIXTURE_DIR`, `DILIGENT_FUND_FIXTURE_DIR` | `tests/fixtures/dev_manager`, `tests/fixtures/dev_fund` | 서버에서 가상 데이터로 실행할 때 쓰는 폴더 |
| `DILIGENT_WARM` | `1` | `0`이면 서버를 켤 때 실행 기록 캐시와 신선도를 미리 채우지 않는다 |
| `DILIGENT_FRESHNESS_REFRESH_S` | `600` | 운용사 현황의 13F·N-PORT 신선도를 뒤에서 새로 받는 간격(초, 0이면 끔) |
| `DILIGENT_SEARCH_BUDGET_S` | `1.5` | 운용사 찾기가 로컬 색인을 기다리거나 예전 방식(SEC 이름 검색)으로 찾을 때의 시간 한도(초) |
| `DILIGENT_PROFILE_WAIT_S` | `8` | 운용사 현재 특징 계산을 기다리는 시간(초). 넘으면 202와 진행 정도 |
| `DILIGENT_FRESHNESS_BUDGET_S`, `DILIGENT_FRESHNESS_HTTP_TIMEOUT` | `5`, `4` | 운용사 현황의 신선도 확인 시간 한도, HTTP 제한 시간(초) |
| `DILIGENT_BATCH_POLL_S` | `2` | 일괄 점검 대기열이 다른 실행이 끝나기를 확인하는 간격(초) |
| `DILIGENT_FAKE_BATCH`, `_SECONDS`, `_FAIL` | 꺼짐, `8`, 없음 | 개발용. `1`이면 일괄 점검이 모델·네트워크 없이 가짜 실행기로 돈다(화면 점검용) |

배포·스크립트

| 변수 | 기본값 | 설명 |
|---|---|---|
| `DILIGENT_PUBLIC_BASE_URL` | 없음 | 분석 서버의 공개 주소(`https://<분석 서버 공개 주소>`). `scripts/build_vercel_site.py`가 `.env`에서 읽으므로 따옴표 없이 쓴다 |
| `WEB_DIR`, `VERCEL_CLI` | `web`, `vercel` | `scripts/deploy_vercel.sh`만 쓰는 셸 변수: 올릴 화면 폴더, Vercel CLI 경로 |
| `DILIGENT_O200K_VOCAB` | 없음 | `scripts/prompt_prefix.py`가 토큰을 셀 때 쓰는 어휘 파일 경로 |

## 공개 서비스 운영

공개 주소는 Vercel(화면) → 터널 → 분석 서버의 공개용 포트로 이어진다. 어느 포트로 들어왔는지는 요청 헤더가 아니라 연결을 받은 소켓 주소로 판단하므로 호출자가 꾸밀 수 없다.

| 장치 | 적용 | 내용 |
|---|---|---|
| 비밀 헤더 | 공개용 포트 | `x-origin-secret`이 `DILIGENT_ORIGIN_SECRET`과 다르면 403. 화면 파일을 포함한 모든 요청에 적용한다(`server.py`의 `OriginGate`) |
| 접근 코드 | 공개용 포트 | `DILIGENT_ACCESS_TOKEN`을 정하면 화면 파일(`/`, `/assets/…`)을 뺀 모든 요청이 머리글 `x-dg-access`나 쿠키 `dg_access`로 코드를 가져와야 한다(상수 시간 비교, 없거나 틀리면 401). 링크 `https://<사이트>/?k=<코드>`로 들어오면 화면이 코드를 브라우저에 저장하고 주소창에서 지운 뒤 요청마다 싣고, 코드 없이 들어오면 접근 안내 화면이 뜬다(`web/assets/js/access.js`, `views/gate.js`). 서버 접속 기록에서는 `?k=` 값을 가린다 |
| 실행 수 제한 | 동시 실행은 두 포트 공통, 하루 한도는 공개용 포트 | 동시 실행 `DILIGENT_MAX_ACTIVE_RUNS`(기본 1), 하루 전체 `DILIGENT_PUBLIC_DAILY_RUNS`(기본 20), 접속 위치(IP)별 `DILIGENT_PUBLIC_RUNS_PER_IP`(기본 2). 넘으면 429. IP는 Vercel이 붙인 헤더에서 읽어 소금 친 해시로만 메모리에 세고 원문은 저장하지 않는다. 남은 횟수는 `GET /api/limits`(`public_limits.py`) |
| 결과 재사용 | 두 포트, 명령줄 | 요청(모드, 대상, 선정 논리, 가이드라인, 기준 시점, 확정 가정, 역할별 실행 계층·모델·추론 노력)이 같고 그 점검이 읽는 공시 목록(13F·N-PORT 접수번호, Form ADV 제출일, 브로셔 날짜, 투자설명서)이 그대로이면, 끝나고 수치 대조를 통과한 점검을 모델 호출 없이 돌려준다. 실행 수에 세지 않는다. 확인하지 못한 것이 있으면 새로 실행한다(`reuse.py`). 새로 돌리기: 명령줄 `--fresh`, API `"force": true`(공개 주소에서는 403) |
| 변경 없음 건너뛰기 | 일괄 다시 점검 | 최근 점검 뒤 공시가 바뀌지 않은 운용사·펀드는 새로 돌리지 않고 '변경 없음 · 지난 점검 유지'로 끝낸다(`batch.py`). 공개 주소에서는 일괄 점검 자체를 막는다 |
| 접속 기록 | 공개용 포트 | 공개용 포트로 온 요청(막힌 403·401 포함)과 화면이 보낸 화면 기록(연 화면 주소, 화면 오류; `POST /api/visit`, `web/assets/js/telemetry.js`)을 `runs/logs/access/YYYY-MM-DD.jsonl`에 한 줄씩 남긴다. IP 원문과 접근 코드는 적지 않고, 방문자는 소금 친 HMAC의 앞 12자로만 구분한다. User-Agent에 `DiliGentQA`가 있으면 시험 접속으로 표시한다. 요약: `.venv/bin/python scripts/access_report.py`(`accesslog.py`) |
| 상태 점검 | 서버 | 10분마다 로컬 서버, Vercel 첫 화면, Vercel → 터널 → 서버 API, 정적 사본을 확인해 `runs/logs/health/`에 남긴다. 로컬 서버가 연속 두 번 응답하지 않으면 `diligent` 서비스만 다시 띄운다(`scripts/healthcheck.py`, `deploy/diligent-health.{service,timer}`) |
| 정적 사본 | Vercel 화면 | 시연용으로 고정한 실행(`demo_runs/`) 가운데 완료·실데이터·수치 대조 통과인 것만 정적 파일로 싣는다. 사본은 접근 코드 없이 열리므로 방문자가 돌린 점검은 사본을 만들지 않고 서버 API로만 연다. 사본에는 모델 계정의 요금제 한도 원값을 싣지 않는다(`scripts/build_vercel_site.py`, `snapshot.py`) |

모델 인증과 비용(본선 심사 기간). 구독 로그인은 계정 주인 본인의 사용 용도라, 심사위원에게 여는 공개 서비스는 API 키로 돌린다. 2026-12-22부터 공개 서비스의 새 점검은 Anthropic API 키로 Claude Sonnet 5.5를 부른다(`DILIGENT_BACKEND=claude`, `DILIGENT_CLAUDE_MODEL=claude-sonnet-5-5`, `.env`의 `ANTHROPIC_API_KEY`). 같은 날 그 키로 운용사 점검 두 건을 돌려 확인했다. Akre Capital Management는 2분 12초에 $0.57, Polen Capital Management는 4분 13초에 $0.61이었고(Claude Code가 보고한 정가 환산), 두 건 모두 요약 보고서 숫자 대조를 통과했다. 저장된 시연 점검과 [평가](#평가)의 수치는 그 전에 GPT-6.1-Terra와 Claude Opus 5.5로 잰 값 그대로다.

OpenAI API 키로 돌리는 경로도 그대로 있다. 아래 순서로 넣는다. 전환 방식, 가짜 키로 확인한 결과, 권장 한도의 근거는 [docs/codex_backend.md](docs/codex_backend.md) 8절에 있다.

```bash
.venv/bin/python scripts/openai_key_switch.py enable     # 키를 붙여 넣는다(화면에 보이지 않는다). .env 에 적고 권한 600
.venv/bin/python scripts/openai_key_switch.py probe      # 그 키로 요청 1건(약 $0.01). 구독 로그인으로는 보내지 않는다
.venv/bin/python -m pytest -q -p no:cacheprovider
python3 scripts/make_release.py
systemctl --user restart diligent
.venv/bin/python scripts/openai_key_switch.py check      # 첫 줄이 '운영 서버 인증 경로: API 키'
```

- 키가 있으면 운영 서버의 두 포트와 저장소에서 돌리는 스크립트가 모두 키로 돈다(같은 `.env`를 읽는다). 운영자 본인의 측정 실행을 구독으로 돌리려면 명령 앞에 `DILIGENT_CODEX_AUTH=subscription`을 붙인다. 되돌리기는 `disable` 뒤 다시 시작.
- 권장 한도: `DILIGENT_PUBLIC_DAILY_RUNS=30`(GPT-6.1-Terra는 점검 한 건을 $0.30으로 잡아 하루 최대 약 $9, Claude Sonnet 5.5는 한 건 약 $0.6이라 하루 최대 약 $18), `DILIGENT_PUBLIC_RUNS_PER_IP=5`(심사위원이 같은 사무실 주소에서 들어올 수 있다), `DILIGENT_MAX_ACTIVE_RUNS=1`, 공개 일괄 점검은 막아 둔다. 기본 모델 gpt-6.1-terra의 점검 한 건 API 정가 환산은 운용사 약 $0.20, 펀드 약 $0.15다.
- OpenAI 대시보드에서 DiliGent 전용 프로젝트를 만들어 그 프로젝트의 키를 쓰고, 월 예산(예: $100)과 사용액 알림을 정한다. 선결제 크레딧이면 자동 충전을 끈다. 크레딧이 바닥나거나 예산 초과로 요청이 막히면 점검은 '모델 이용 한도'로 멈춘다.

속도(`runstore.py`). 터널을 거치는 길은 왕복이 느리고 대역이 좁아, 보내는 바이트와 왕복 수를 줄였다.
- 응답 압축: 요청의 `Accept-Encoding`에 따라 brotli, 없으면 gzip. 실행 기록 스트림(SSE)과 512바이트 미만 응답은 압축하지 않는다.
- 실행 목록 색인: 파일마다 목록 한 줄을 두고 수정 시각·크기가 바뀐 파일만 다시 읽는다.
- 끝난 실행의 응답은 한 번 만들어 압축해 둔다(메모리, `diligent.serve`로 띄우면 디스크에도). ETag로 확인하고, 목록이 알려 준 판(`?v=`)으로 부르면 브라우저가 하루 동안 다시 묻지 않는다. 응답은 `private`이라 CDN은 저장하지 않는다.
- 화면: 정적 사본은 첫 화면(요약 보고서)에 필요한 가벼운 문서만 먼저 받고, 실행 기록 전체와 근거 표시는 그 탭을 열 때 받아 합친다(`web/assets/js/runload.js`). 배포할 때 `index.html`에 화면 모듈 전부의 `modulepreload`를 넣는다.
- 서버를 켤 때 운용사 찾기 색인, 실행 기록 캐시, 13F·N-PORT 신선도를 뒤에서 미리 채운다.

## 배포

운영 순서는 **분석 서버(배포 폴더) 먼저, 화면(Vercel) 다음**이다. 운영 화면은 배포 폴더의 화면을 그대로 올리고, 화면은 서버 API에 기대기 때문이다(예: `/api/limits`, 실행 목록의 판 `?versions=1`).

```bash
python3 scripts/make_release.py                          # ① 배포 폴더를 새로 만든다(이전 것은 deploy/release.prev/로 남는다)
systemctl --user restart diligent                        # ② 운영 서버가 새 배포 폴더의 코드로 다시 뜬다
WEB_DIR=deploy/release/web scripts/deploy_vercel.sh      # ③ 그 화면을 Vercel에 올린다
```

### 분석 서버: 로컬 포트와 공개용 포트

- `python -m diligent.serve` 한 프로세스가 두 포트를 연다. 둘 다 `127.0.0.1`에만 바인딩한다.
  - 로컬 포트 `DILIGENT_PORT`(기본 8767): 비밀 헤더 없이 쓴다. 개발과 화면 확인용이다.
  - 공개용 포트 `DILIGENT_PUBLIC_PORT`(선택): 터널이나 리버스 프록시만 이 포트에 연결한다. 비밀값이 32자 미만이거나 두 포트가 같으면 서버가 뜨지 않는다.
- API 응답에는 `Cache-Control: no-store`(끝난 실행은 `private`), 화면 파일에는 `no-cache`를 붙인다. 프록시가 보낸 `X-Forwarded-*` 헤더로 요청 정보를 바꾸지 않는다.
- 실행 기록 스트림은 `Last-Event-ID`로 이어받으므로 프록시가 연결을 끊어도 중복 없이 계속된다.

### 운영 서버: 배포 폴더에서 돌린다

운영 서버는 저장소가 아니라 배포 폴더 `deploy/release/`에서 돈다. 저장소에서 코드를 고치는 중이어도 운영 서버는 마지막으로 만든 배포 폴더의 코드로만 동작한다(반쯤 고친 파일을 불러오지 않게).

- `scripts/make_release.py`는 지금 작업 트리의 코드(`diligent/`, `scripts/`, `examples/`, `docs/`, `tests/` 등)를 복사하고, 화면은 `web/`을 복사한다. 실행 기록(`runs`), 원문 캐시(`data`), 시연 실행(`demo_runs`), `.env`, `.venv`는 저장소 것을 가리키는 링크로 둔다. 만든 시각과 git 커밋은 `deploy/release/RELEASE.txt`에 적힌다. 배포 폴더는 저장소에 올리지 않는다(`.gitignore`).
- `.env`만 바꿨으면 배포 폴더를 다시 만들 필요 없이 다시 시작만 한다(배포 폴더의 `.env`는 저장소 것을 가리키는 링크다). OpenAI API 키를 처음 넣을 때는 배포 폴더에 키 경로 코드가 들어 있어야 하므로 `scripts/openai_key_switch.py check`의 '배포 폴더 코드' 줄을 본다.
- 상시 실행은 systemd 사용자 서비스(`deploy/diligent.service`)로 하고 드롭인 두 개를 둔다(저장소의 예시: `deploy/diligent.service.d/`).
  - `release.conf`: 작업 폴더를 배포 폴더로 바꾼다. 서비스는 저장소 `.venv`의 파이썬으로 `python -m diligent.serve`를 실행하므로 작업 폴더에 있는 배포 폴더의 코드를 불러온다.
  - `codex.conf`: 서비스의 `PATH`에 Codex CLI와 node가 없을 때 `DILIGENT_CODEX_CLI`와 `PATH`로 경로를 알려 준다.

```ini
[Service]
# 운영 서버는 저장소 대신 배포 폴더에서 돈다(scripts/make_release.py 가 만든 코드 사본, 실행 기록·캐시·.env 는 링크)
WorkingDirectory=<저장소>/deploy/release
```

처음 설치할 때는 세 파일의 경로를 이 서버에 맞춘 뒤 복사한다(파일에는 만든 서버의 경로가 적혀 있다).

```bash
mkdir -p ~/.config/systemd/user/diligent.service.d
cp deploy/diligent.service ~/.config/systemd/user/
cp deploy/diligent.service.d/*.conf ~/.config/systemd/user/diligent.service.d/
systemctl --user daemon-reload
systemctl --user enable --now diligent
```

### 화면: Vercel

화면은 정적 파일이라 Vercel에 올리고, `/api/*` 요청은 Vercel이 분석 서버의 공개 주소로 넘기면서 `x-origin-secret` 헤더를 붙인다(`deploy/vercel.template.json`). 분석 코드와 데이터는 분석 서버에서만 돈다.

- `scripts/deploy_vercel.sh`는 `scripts/build_vercel_site.py`로 `deploy/vercel_site/`를 만든 뒤 `vercel deploy --prod --yes`를 실행한다. `WEB_DIR`을 주지 않으면 `web/`을 올린다.
- 만드는 것: 화면 복사, 시연 실행의 정적 사본(`data/runs/`), `index.html`의 사본 표시와 `modulepreload` 목록, 템플릿의 `__BACKEND_BASE__`를 `.env`의 `DILIGENT_PUBLIC_BASE_URL`로 바꾼 `vercel.json`. 다 만든 뒤 `.env`의 값(비밀값, 접근 코드, 공개 주소, 연락처)이 어느 파일에도 없는지 검사하고(`vercel.json`은 백엔드 주소만 허용), 걸리면 배포하지 않는다.
- 처음에는 `deploy/vercel_site/`에서 `vercel link`로 Vercel 프로젝트를 연결해 둔다(연결 정보가 없으면 스크립트가 멈춘다). 이 폴더에는 서버 주소가 든 설정과 프로젝트 연결 정보가 있으므로 저장소에 올리지 않는다(`.gitignore`).
- Vercel 프로젝트 환경 변수에 `DILIGENT_ORIGIN_SECRET`을 서버 `.env`와 같은 값으로 등록한다.
- 주소 뒤에 `#/runs/<실행 번호>`를 붙이면 그 실행이 바로 열린다(예전 형식 `#run=<실행 번호>`도 열린다).
- 읽기 전용 데모는 따로 만든다: `scripts/make_readonly_site.py`가 `deploy/readonly_site/`에 저장된 시연 실행만 담은 정적 사본을 만든다(서버에 기대지 않는다. 배포는 이 스크립트가 하지 않는다).

## 평가

케이스 정의는 `docs/eval/cases/`, 결과 파일은 `docs/eval/`에 있다. 방법, 돌리는 명령, 결과 표, 실험별 한계는 [docs/README_eval.md](docs/README_eval.md)에 있다. 모든 실험의 선정 논리는 가상의 글이고 데이터는 SEC 공개 공시다. Claude 실행의 비용은 SDK가 보고한 정가 환산, GPT 실행의 비용은 공식 가격표로 환산한 추정이다(구독 로그인이라 실제 청구액이 아니다).

| 실험 | 모델 | 보는 것 | 결과 | 결과 파일 |
|---|---|---|---|---|
| 여섯 운용사 | Claude Opus 5.5 | 규모·스타일이 다른 운용사 여섯 곳에서 같은 에이전트가 끝까지 도는가 | 6곳 모두 완료. 권고는 심층 점검 2, 관찰대상 검토 3, 유지 1. 요약 보고서 숫자 170개가 모두 인용 근거와 맞았다. 실행당 평균 4분 46초, 정가 $1.45 | [six_managers.json](docs/eval/six_managers.json) |
| Akre 과거 시점 6개 | Claude Opus 5.5 | 확정한 같은 가정으로 시점마다 판정이 어떻게 바뀌는가 | 관찰대상 검토 4회 뒤 심층 점검 2회. 회전율 가정은 유지 → 약화 → 훼손, 옵션 미사용은 2026-05-20 시점부터 훼손, 핵심 운용역 유지는 1년 전 브로셔가 생긴 뒤 확인 불가에서 유지로 바뀌었다 | [akre_point_in_time.json](docs/eval/akre_point_in_time.json) |
| Akre 반복 6회 | Claude Opus 5.5 | 같은 입력에서 권고와 가정 판정이 같은가 | 권고는 심층 점검 5, 관찰대상 검토 1. 여섯 번 모두 잰 지표 7개 가운데 5개는 판정이 같았고, 회전율(20.5%, 기준 20%)과 운용자산 감소는 판정이 갈렸다 | [akre_repeat.json](docs/eval/akre_repeat.json) |
| 단일 LLM 기준선과 숫자 감사 | Claude Opus 5.5 | 같은 모델에 같은 자료를 붙여 넣고 한 번 부르면 무엇이 다른가 | 권고는 세 운용사 모두 DiliGent와 같고 기준선이 더 싸고 빠르다(Akre: 기준선 108.9초·$0.30, DiliGent 217.6초·$1.32). 기준선 답변의 숫자에는 근거 표시가 없어 코드로 대조할 수 없다. 붙여 준 자료로 다시 계산하니 Akre와 Polen은 틀린 숫자가 없었고 Dodge & Cox에서 3개가 나왔다 | [baseline_akre_rich.json](docs/eval/baseline_akre_rich.json), [baseline_akre_plain.json](docs/eval/baseline_akre_plain.json), [baseline_audit.json](docs/eval/baseline_audit.json) |
| 기준선 주식분할 시험 | GPT-6.1-Terra, GPT-6.1-Sol | 보유내역 두 표만 받은 단일 호출이 15:1 분할 분기를 매수로 잘못 읽는가 | 결정에 영향을 주는 분할 오류는 없었다. Sol은 분할을 알아봤고 Terra는 그 종목을 다루지 않았다(모델마다 1회). 분할을 매수로 읽은 것은 수정 전 DiliGent 코드였고 반대 측이 잡아냈다 | [baseline_split_test.json](docs/eval/baseline_split_test.json) |
| 수치 대조 주입 | 모델 호출 없음 | 요약 보고서 숫자 하나를 바꾸면 대조가 잡아내는가(옛 대조와 비교, 실행 15건, 변형 1,335개) | 탐지율(옛 대조 → 지금 대조): 근거에 없는 값 73.9% → 100%, 근거의 다른 항목 값 0.4% → 94.1%, 인용 근거 안 다른 항목 값 0.2% → 88.4%. 같은 필드의 다른 분기 값은 분기 대조를 넣어 75건 중 0건에서 37건으로 늘었다(이 가운데 문장이 인용한 근거 안의 값으로 바꾼 것은 51건 중 23건). 바꾸지 않은 원래 요약 보고서에서 새로 반려된 숫자는 없다 | [grounding_injection.json](docs/eval/grounding_injection.json) |
| 반대 측 함정 | Claude Opus 5.5 / Sonnet 5.5 / GPT-6.1-Sol | 일부러 틀린 해석을 담은 신호 12개를 반대 측이 잡는가, 정상 신호 5개는 유지하는가(각 24회) | 함정은 세 모델 모두 24회 중 24회 하향·기각. 정상 신호 유지는 Opus 21회, Sonnet 17회, GPT-6.1-Sol 24회 | [redteam_traps.json](docs/eval/redteam_traps.json), [redteam_traps_sonnet.json](docs/eval/redteam_traps_sonnet.json), [redteam_traps_gpt.json](docs/eval/redteam_traps_gpt.json) |
| GPT가 쓴 함정 | 작성 GPT-6-Astra, 반대 측 GPT-6.1-Terra·Sol | 반대 측 점검 목록을 보지 않은 다른 모델이 쓴 함정 7개도 잡는가(각 14회) | 두 모델 모두 14회 중 14회 잡았다(하향·기각 12회, 추가 조사 요청 2회). 맞는 해석은 10회 중 8회 유지 | [redteam_traps_gpt_authored_terra.json](docs/eval/redteam_traps_gpt_authored_terra.json), [redteam_traps_gpt_authored_sol.json](docs/eval/redteam_traps_gpt_authored_sol.json), [작성 기록](docs/eval/redteam_traps_gpt_authored_authoring.json) |
| GPT 모델 8종 비교 | GPT 8종 | 네 역할을 모두 같은 GPT 모델로 돌리면 Claude 실행과 권고가 같은가(Akre, VOO 각 1회) | 16건 모두 완료, 숫자 대조 불일치 0. 두 점검 모두 권고가 Claude와 같은 모델은 4종이고, 그 가운데 가장 빠르고 가격표에 있는 모델 중 API 정가 환산이 가장 낮은 `gpt-6.1-terra`(Akre 약 $0.20, VOO 약 $0.15)를 기본 모델로 정했다 | [eval_models.json](docs/eval/eval_models.json) |
| GPT 일관성 | GPT-6.1-Terra | 기본 모델로 운용사 6곳과 Akre 3회 반복을 돌리면 Claude 실행과 같은가 | 권고는 6곳 중 5곳이 Claude와 같다(Dodge & Cox만 다름). Akre 3회는 권고와 핵심 가정 판정이 모두 같다. 8건 모두 숫자 대조 불일치 0, 제출 반려 0. 6곳의 API 정가 환산 약 $0.91(Claude 정가 $8.67) | [gpt_consistency.json](docs/eval/gpt_consistency.json) |
| 요청 앞부분 고정 | 모델 호출 없음 | 실행이 달라도 같은 요청 앞부분(프롬프트 캐시 대상)이 얼마나 긴가 | 역할별 첫 요청의 공통 앞부분이 실행 환경 안내의 작업 폴더 경로에서 끊기던 것을 요청 글 안까지 늘렸다. 최종 요약 보고서 요청은 운용사 점검 기준 11,063 → 13,524토큰 | [prompt_prefix.json](docs/eval/prompt_prefix.json) |
| 운용사명을 가린 실행 | GPT-6.1-Terra | 운용사 이름·번호·인물을 별칭으로 가리면 모델에 실제 이름이 가지 않는가, 권고가 같은가(Akre 2025-11-20, 가림·그대로 각 1회) | 가정 10개의 상태와 반대 측 판정은 같았고, 권고는 가린 실행이 심층 점검, 가리지 않은 실행이 관찰대상 검토였다(한 번씩이라 원인을 가릴 수 없다). 별칭표와 따로 짠 검사에서 펀드 클래스 티커 2개가 가려지지 않은 것을 찾아 고쳤다. 보유 종목과 숫자는 가리지 않는다 | [README_eval.md 11절](docs/README_eval.md#11-운용사명을-가린-실행) |
| 13F 파서 교차 확인 | 모델 호출 없음 | 우리 13F 파서와 공개 파서 edgartools(MIT)가 같은 공시에서 같은 숫자를 읽는가(운용사 6곳, 최근 8개 분기) | 공시 49건, 정보표 5,570행의 금액·주식 수와 표지 합계, 금액 단위가 모두 같았다(차이 0건). 정정 공시를 합치는 방식이 다른 과거 분기 2개(Akre 2024-03-31, 2016-12-31)는 따로 적었다 | [crosscheck_13f.json](docs/eval/crosscheck_13f.json), [README_crosscheck_13f.md](docs/eval/README_crosscheck_13f.md) |
| 사후 적중 시험 | GPT-6.1-Terra | 나중에 공시로 확인된 사건(운용자산 이탈·징계·핵심 인력)이 있는 운용사 10곳과 대조군 10곳을 과거 날짜로 되돌려 점검하면 사건에 해당하는 가정이 언제 약화·훼손으로 나오는가(실명 65건, 이름을 가린 35건) | 100건 모두 완료. 사건 운용사 10곳 중 공개 전에 짚은 곳 1곳(65일 앞), 공시 반영 뒤까지 4곳. 대조군 오경보는 날짜 30건 중 2건. 이름을 가린 점검은 35건 중 34건이 같은 판정. 에이전트가 읽은 수치 521건은 다시 계산한 값과 모두 일치. 놓친 운용자산 사건 5곳은 운용 규모 가정을 연 1회 갱신되는 Form ADV 값으로 쟀다(13F 네 분기 순매도 −27~−35%는 읽었지만 판정 지표가 아니었다). 이 결함을 고친 뒤(운용 규모 가정에 13F 누적 순매도를 함께 잰다) 같은 사례로 다시 점검하면 공개 전에 짚은 곳이 8곳, 공시 반영 뒤까지 9곳이고, 대조군에서 약화 이상으로 판정된 날짜는 30건 중 7건으로 늘었다(고친 규칙이 닿는 운용사 11곳 33건만 다시 실행. 같은 사례라 새 적중률로 읽지 않는다) | [hit_test.json](docs/eval/hit_test.json), [hit_test/README.md](docs/eval/hit_test/README.md) |

고정해 둔 GPT 실행 기록(GPT-6.1-Sol로 돌린 Akre 점검 2건, 일관성 8건, 권고 규칙 확인 3건, 추가 조사 단계 확인 4건)은 `docs/eval/gpt_runs/`에 있다.

### 모델 없이 직접 확인하기

저장소만 받아서, 모델 로그인과 네트워크 없이 다시 돌려 볼 수 있는 것들이다.

| 확인할 것 | 명령 | 나오는 것 |
|---|---|---|
| 단위 테스트 | `uv run pytest` | 1,445개 통과(2026-12-21). 저장소만 받은 상태에서는 1,426개 통과·19개 건너뜀(운영 서버의 실행 기록이나 SEC 캐시가 있어야 도는 테스트) |
| 실행 기록이 바뀌지 않았는가 | `uv run python scripts/verify_runs.py --tamper` | 시연 실행 17건 모두 해시 체인 일치. 이벤트 한 글자를 바꾼 사본은 불일치. 담당자 검토 기록이 있으면 그 체인도 확인한다 |
| 수치 대조 주입 실험 | `uv run python scripts/eval_grounding.py --inputs-from docs/eval/grounding_injection.json --out /tmp/grounding.json` | [grounding_injection.json](docs/eval/grounding_injection.json)에 적힌 실행 15건과 시드로 다시 재어 같은 탐지율이 나온다(수 분 걸린다) |
| 화면 | `uv run python -m diligent.serve` | http://127.0.0.1:8767 에서 저장된 시연 점검(운용사 6곳, 펀드 4개, Akre 과거 시점)을 연다 |

## 알려진 한계

자료
- 13F는 13(f) 증권의 롱 포지션만, 분기말 기준으로, 분기말 후 최대 45일 뒤에 공개된다. 공매도·현금·비상장 자산은 보이지 않고 옵션은 기초자산 금액으로 적힌다. 운용사 전체 기준이라 위탁 계좌 하나의 숫자가 아니다.
- 회전율과 보유 종목 기준 수익률은 분기말 보유내역으로 만든 추정치다. 분기 중 매매, 배당, 보수를 반영하지 못하고, 매도한 종목이 빠져 선택 편향이 있을 수 있다.
- 업종(SIC)은 조회일 현재 값이라 과거 시점 분석에서도 지금 값을 쓴다. 등록·징계 공시 여부는 과거 시점이면 그 시점 SEC 월간 자료로 읽지만, 월간 자료가 없는 시점에서는 비워 둔다.
- N-PORT는 회계 분기 셋째 달 보고서만 약 60일 뒤 공개된다. 등록 펀드 한 개의 값이라 운용사 전체와 규모가 다르다. 펀드 찾기는 이름으로 찾은 후보일 뿐 운용사와 펀드를 잇는 공식 연결이 아니다.
- 브로셔 Part 2B는 SEC 제출 의무가 없어 빠진 운용사가 많다. 그때 핵심 인력은 추가 질의로 넘긴다.
- 운용사 찾기의 '최근 13F 제출 법인'은 최근 끝난 두 분기의 색인으로 정한다. 그 전에만 13F를 낸 법인은 뒤 순서로 나온다.

판단과 검증
- 같은 입력에서도 판정이 달라질 수 있다. Akre 반복 6회에서 권고가 5대 1로 갈렸고, 같은 입력을 GPT로 돌리면 운용사 6곳 중 1곳의 권고가 Claude 실행과 달랐다. 갈린 곳은 기준 바로 옆 값의 판정(회전율 20.5%)과 가정 상태에서 권고로 가는 단계였고, 이 두 곳에 기준 경계와 권고 기준표를 넣었다. 넣은 뒤의 반복 시험은 아직 하지 않았다.
- 수치 대조는 숫자가 인용 근거에 있는지와 문장이 말하는 분기의 값인지를 본다. 분기 대조는 문장이 숫자 하나의 분기를 정해 줄 때만 한다. 여러 분기를 나열하거나 묶어 말한 문장, 분기 표시가 없는 근거의 값은 분기를 보지 않아, 주입 실험의 같은 필드 다른 분기 값 75건 중 38건을 아직 놓친다. 해석이 맞는지는 반대 측 검증과 담당자 검토의 몫이다.
- 반대 측 함정 시험은 함정을 모두 잡아 천장에 닿았다. 반대 측이 어디서부터 놓치는지는 아직 재지 못했다.
- 평가에 전문가가 매긴 정답은 없다. 선정 논리는 가상의 글이고, 대부분의 케이스는 한 번씩만 돌렸다.
- 운용 규모 판정을 고친 효과는 같은 사례로만 확인했다. 사후 적중 시험 1차에서 사건 운용사 10곳 중 공시 반영 뒤까지 짚은 곳은 4곳이었다. 운용 규모 가정을 Form ADV의 규제 기준 운용자산(연 1회 갱신)으로만 판정해, 13F 네 분기 순매도가 −25%를 넘은 5곳이 '유지'로 나왔다. 그래서 운용 규모 가정에 13F 최근 4개 분기 누적 순매도를 함께 재고 15% 이상이면 유지로 쓰지 못하게 고쳤다(`diligent/guardrails.py`). 고친 뒤 같은 사례에서는 공개 전에 짚은 곳이 8곳이지만, 사건의 기준이 같은 수치의 25%라 새 적중률로 읽을 수 없고, 대조군에서 약화로 판정된 날짜도 30건 중 2건에서 7건으로 늘었다. 13F 순매도는 고객 자금 유출과 같은 말이 아니다. 새 운용사와 새 기간으로 다시 재야 한다([docs/eval/hit_test/README.md](docs/eval/hit_test/README.md) 9절, 10절).

모델과 실행
- 기본 실행 계층은 이 서버에 로그인된 Codex CLI(ChatGPT 계정)를 쓴다. 구독 로그인은 계정 주인 본인의 사용 용도라 누구나 쓰는 공개 서비스는 API 키로 돌려야 한다. OpenAI API 키로 바꾸는 절차는 가짜 키로 전환 동작만 확인했고, 실제 키로 점검을 돌려 보지는 않았다([docs/codex_backend.md](docs/codex_backend.md) 8절). 공개 서비스는 2026-12-22부터 Anthropic API 키로 Claude Sonnet 5.5를 부른다. 이 구성으로는 점검 두 건만 돌려 확인했고, 평가 묶음(숫자 바꿔치기, 반대 측 함정, 사후 적중 시험)을 Sonnet 5.5 전체 실행으로 다시 돌리지는 않았다.
- 요금제 한도(5시간 창, 주간 창)는 계정 전체가 함께 쓴다. 그래서 동시 실행을 1건으로 묶고 공개 실행 수를 제한한다.
- Codex 실행 계층은 요청마다 `codex exec`를 새로 띄우고 같은 세션의 앞선 대화를 글로 다시 붙인다. 모델의 앞선 추론은 이어지지 않고, Codex의 기본 지시문(코딩 에이전트용)이 역할 지시문 앞에 남는다.
- 결과 재사용은 입력과 공시만 본다. 지시문(스킬)이나 코드를 고친 뒤 결과를 새로 보려면 `--fresh`(API는 `force`)로 다시 돌려야 한다.

공개 서비스
- 하루 실행 수와 접속 위치별 셈은 서버 메모리에 있어 서버를 다시 시작하면 처음부터 센다. 접속 위치를 읽지 못한 요청은 한 바구니로 센다.
- 접근 코드는 하나를 모두가 함께 쓴다. 사용자별 계정이나 권한 구분은 없다. 공개 주소에서 저장한 담당자 검토와 올린 계좌 파일은 브라우저마다 만든 임의 번호로 구분해 그 방문자에게만 보인다(`diligent/visitor_reviews.py`). 번호를 지우거나 다른 브라우저로 열면 이어지지 않는다. 검토자 이름은 담당자가 적은 글이라 본인 확인을 거치지 않는다. 검토 기록의 해시 체인은 고친 흔적을 드러낼 뿐이고, 파일 전체를 다시 쓰고 해시를 모두 새로 계산하는 것까지 막지는 못한다.

## 사용한 AI 도구

| 쓰임 | 도구·모델 | 확인할 곳 |
|---|---|---|
| 서비스 실행(기본) | OpenAI GPT-6.1-Terra. Codex CLI(`codex exec`)로 부르고 DiliGent 도구는 MCP로 연결 | `diligent/codex_backend.py`, `diligent/mcp_bridge.py` |
| 서비스 실행(선택) | Anthropic Claude. Claude Agent SDK(Claude Code). 공개 서비스의 새 점검은 2026-12-22부터 Claude Sonnet 5.5(API 키)로 돈다. 저장된 시연 점검은 GPT-6.1-Terra 실행이다 | `diligent/llm.py`, [공개 서비스 운영](#공개-서비스-운영) |
| 평가 실행 | Claude Opus 5.5(여섯 운용사, 과거 시점, 반복, 단일 호출 기준선, 반대 측 함정), Claude Sonnet 5.5와 GPT-6.1-Sol(반대 측 모델 교체), GPT 8종(모델 비교), GPT-6.1-Terra(일관성), GPT-6-Astra(함정 작성) | `docs/eval/`의 결과 파일마다 `model` |
| 평가 자료 작성 | 반대 측 함정 12개와 기대 판정은 Claude가 썼고, GPT-6-Astra가 쓴 함정의 검증·중복 판정도 Claude가 했다 | `docs/eval/README_redteam_traps.md` |
| 개발 | Claude Code(Claude Opus 5.5, Claude Fable 5.2): 코드·테스트·문서·기획서 작성 보조 | 커밋 메시지의 `Co-Authored-By` |

## 거버넌스와 라이선스

- **FINOS AI Governance Framework 대응표** `docs/governance/finos_mapping.json`: 통제 항목(MI-…)마다 DiliGent의 대응과 한계를 적었다(대응 9개, 해당 없음 1개). 프레임워크 v3, © FINOS, CC BY 4.0.
- **가져온 공개 자료 목록** `docs/governance/oss_adoptions.json`: 에이전트 자료, 디자인, 소프트웨어, 데이터별 이름·소유자·라이선스·쓴 곳.
- **스킬 출처** `diligent/skills/*/NOTICE.md`: 공개 자료의 생각을 우리말로 다시 썼고 원문 문장은 옮기지 않았다. CFA Institute Research and Policy Center bias-detection(Apache-2.0), Anthropic financial-services(Apache-2.0), Jane Street agent_skills(MIT), BlackRock advisor-center-agent-skills(Apache-2.0, NOTICE에 따라 상표를 쓰지 않음), J.P. Morgan dataquery-sdk(Apache-2.0), edgartools(MIT), Numerai example-scripts(MIT), SEC 서식·규칙(미국 연방 정부 저작물), 금융감독원 보도자료(취지만 인용). 패키지 안에 스킬을 두는 구성은 Goldman Sachs gs-quant(Apache-2.0)를 참고했다.
- **화면** `web/THIRD_PARTY_NOTICES.md`, `web/assets/vendor/LICENSES.txt`: 디자인 토큰 값은 Salt Design System(J.P. Morgan), Coinbase Design System, Visa Nova(모두 Apache-2.0)에서 가져왔고 코드는 복제하지 않았다. 글꼴 Pretendard(SIL OFL 1.1, 화면이 CDN에서 받는다), 화면 라이브러리 Preact(MIT)·htm(Apache-2.0).
- **실행 계층**: Codex CLI(npm `@openai/codex`, Apache-2.0)는 따로 설치해 쓰고 저장소에 넣지 않았다. 응답 압축에는 brotli(MIT)를 쓴다.
- **데이터**: SEC EDGAR·IAPD 공개 자료(EDGAR 공정 접근 정책 준수). OpenFIGI 이용 약관 확인 내용은 `diligent/sectors.py` 머리말에 적었다.
- 위 기관들과 이 프로젝트는 관계가 없으며, 그 기관들의 검토나 보증을 받지 않았다.

## 저장소 구성

| 경로 | 내용 |
|---|---|
| `diligent/run.py`, `agents.py` | 실행기(명령줄, 해시 체인, 확정 가정, 펀드 모드 입력), 단계 하네스와 요청 글 |
| `diligent/backends.py`, `codex_backend.py`, `mcp_bridge.py`, `codex_appserver.py`, `pricing.py` | 실행 계층 고르기, Codex(GPT) 실행 계층, 도구를 내보내는 MCP 다리, 요금제 한도·모델 목록 읽기, API 정가 환산 추정 |
| `diligent/llm.py`, `codex.py` | Claude 실행 계층(선택), 도구 없는 GPT 반대 측(함정 시험 재현용) |
| `diligent/tools.py`, `evidence.py`, `grounding.py` | 에이전트 도구와 제출 검증, 근거 저장소, 수치 대조 |
| `diligent/skills/` | 역할 지시문과 참고 자료(Agent Skills 형식), 스킬마다 `NOTICE.md` |
| `diligent/sec_client.py`, `sources.py` | SEC 요청(User-Agent, 요청 간격, 원문 캐시, 오프라인), 데이터 소스(SEC 실데이터·가상 데이터) |
| `diligent/edgar.py`, `analytics.py` | 13F 수집·파싱·정정 반영·제출 기한·금액 단위 확인, 정량 분석(주가·매매 효과, 분할, 회전율, 보유 기간, 신호 선별) |
| `diligent/iapd.py`, `adv.py`, `brochure.py` | IAPD, Form ADV Part 1, 브로셔(Part 2A/2B) |
| `diligent/nport.py`, `performance.py`, `sectors.py` | N-PORT(펀드 찾기·자금 흐름·수익률·보유 종목·투자설명서 문구), 보유 종목 기준 성과·기여도, 업종 분류 |
| `diligent/fund_review.py`, `fund_source.py`, `fund_performance.py`, `composition.py` | 펀드 모드의 조사 도구와 데이터 소스(N-PORT, N-CEN), 펀드 성과 비교, 구성 변화와 기여 종목 |
| `diligent/server.py`, `serve.py`, `runstore.py`, `snapshot.py` | 웹 API(FastAPI)와 접근 검사, 두 포트 실행기, 실행 목록 색인·응답 압축, 정적 사본용 문서 나누기 |
| `diligent/public_limits.py`, `reuse.py`, `review_basis.py` | 공개 실행 수 제한, 결과 재사용과 변경 없음 판단, 지난 점검과 견줄 수 있는지 |
| `diligent/search.py`, `resolve.py`, `portfolio.py`, `batch.py` | 운용사 찾기, 이름만 적은 운용사를 법인 하나로 정하기, 운용사 현황, 일괄 다시 점검 대기열 |
| `diligent/report.py`, `labels.py` | Word·Excel 내보내기, 사람이 읽는 말(화면의 `labels.js`와 같은 표) |
| `web/` | 화면(Preact + htm, 빌드 없음) |
| `deploy/` | systemd 서비스와 드롭인 예시, Vercel 설정 템플릿. `deploy/release/`(운영 배포 폴더), `deploy/vercel_site/`, `deploy/readonly_site/`는 만들어 쓰는 폴더라 저장소에 올리지 않는다 |
| `scripts/` | 평가(`run_cases.py`, `baseline_single_llm.py`, `eval_grounding.py`, `eval_redteam_traps.py`, `eval_models.py`, `prompt_prefix.py`, `codex_models.py`), 배포(`make_release.py`, `build_vercel_site.py`, `deploy_vercel.sh`, `make_readonly_site.py`), 기획서(`build_proposal.py`, `pptx_to_pdf.py`, `deck/`), 가상 데이터 생성(`make_dev_fixture.py`), 화면 캡처(`screenshot.py`) |
| `examples/` | 시연용 가상 선정 논리(실제 기관의 선정 사유 아님) |
| `docs/README_eval.md`, `docs/eval/`, `docs/governance/` | 평가 방법과 결과, 평가 케이스·결과 파일, FINOS 대응표와 공개 자료 사용 목록 |
| `docs/codex_backend.md` | Codex(GPT) 실행 계층: 실행 인자, 실측, 모델 비교, 캐싱 |
| `docs/design.md`, `docs/proposal/` | 초기 설계 문서(2026-11-10 기준, 현재 동작은 이 README와 코드가 기준), 예선 기획서 |
| `demo_runs/` | 저장소에 넣어 고정한 실행 결과(여섯 운용사, Akre 과거 시점, 펀드 4건). 화면의 실행 목록, 지난 점검 조회, 정적 사본에 쓰인다 |
| `tests/` | 단위 테스트. `tests/fixtures/dev_manager`, `dev_fund`는 **개발용 가상 데이터**(실존 기업·운용사 아님, 화면에 항상 표시) |
| `runs/`, `data/` | 실행 결과(`runs/eval/` 반복 실험, `runs/archive/` 대체된 옛 실행), 원문 캐시와 에이전트 작업 폴더(저장소에 올리지 않음) |

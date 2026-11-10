# DiliGent

**반대 측 검증을 거친 위탁운용사 실사(Manager Due Diligence) 에이전트**
국부펀드 KIC 「AI 에이전트 공모전」 출품작

국부펀드·연기금은 자산 일부를 외부 운용사에 맡깁니다. 담당자는 분기마다 "이 운용사를 고른 이유가 여전히 유효한가"를 점검해야 합니다.
DiliGent는 담당자가 쓴 **선정 논리를 점검 가능한 가정으로 분해**하고, SEC 공시(13F 보유내역, Form ADV/IAPD)에서 나온 신호가
**어떤 가정을 건드리는지 판정**합니다. 그 판정은 **반대 측 에이전트가 반박**하고, 살아남은 신호만 근거와 함께 브리프로 올립니다.

> 숫자는 코드가 만들고, 판단은 에이전트가 하고, 그 판단은 반대 측 에이전트가 반박한다.

## 동작 방식

```
선정 논리(자연어) ─▶ ① Decomposer: 점검 가능한 가정 A1…An 으로 분해
                       │
운용사명, as_of ───▶ ② Investigator: 운용사 식별 → 비교 분기 선택 → 13F 비교(주가·매매 효과 분해, 분할 보정)
                       │            → 가정 수치 점검 → 후보 신호 → 확대 조사 → (신호 × 가정) 판정
                       ▼
                     ③ Red Team (별도 컨텍스트): 주가 효과? 분할? 정정 공시? 13F 한계? 일시 현상? → 유지/하향/기각/추가조사
                       ▼
                     ④ Investigator: 반박 반영 → 최종 브리프(가정별 상태, 핵심 신호, 버린 신호, 운용사 질의서)
                       ▼
                     Grounding Checker(코드): 브리프 문장 속 숫자를 근거 데이터와 대조, 불일치 시 반려
                       ▼
                     담당자 승인/기각
```

에이전트가 스스로 판단하는 지점: 운용사 법인 식별, 비교 분기와 조사 범위 확대, 어떤 신호를 어떤 도구로 더 파고들지,
측정 불가 가정을 질의서로 전환, 반박 결과 반영, 종료 시점.

신뢰성 장치
- 모든 수치는 공시 원문에서 코드가 계산하고 근거 ID(E#)로 저장합니다. 에이전트는 근거 ID로만 인용합니다.
- 제출 시 구조 검증: 존재하지 않는 신호·가정·근거 ID를 인용하거나 신호를 빠뜨리면 반려됩니다.
- 수치 대조: 브리프의 숫자가 근거 데이터에 없으면 반려하고 에이전트가 고칩니다.
- 과거 시점(as_of) 모드: SEC 접수 시각 기준으로 미래 공시를 차단합니다.
- 실행 기록: 모든 단계(발화, 도구 호출, 결과, 반려)를 저장하고 화면에서 다시 볼 수 있습니다.

## 실행

```bash
uv sync
cp .env.example .env          # SEC_USER_AGENT 설정(실데이터 13F 원문 수집 시 필수)
uv run pytest                 # 단위 테스트

# 웹 화면
uv run uvicorn diligent.server:app --host 0.0.0.0 --port 8000

# 명령줄 실행 (개발용 가상 데이터)
uv run python -m diligent.run --source fixture --manager "Sample Value Partners" \
  --thesis-file examples/sample_thesis.txt --mandate '{"max_position_weight":0.10,"allow_options":false}'

# 명령줄 실행 (SEC 실데이터, .env 의 SEC_USER_AGENT 필요). 선정 논리는 시연용 가상
uv run python -m diligent.run --source sec --manager "Akre Capital Management" \
  --thesis-file examples/akre_thesis_hypothetical.txt --mandate '{"max_position_weight":0.20,"allow_options":false}'
```

시연용 실행 결과는 `demo_runs/`에 있습니다. `20261110-111535-5208ab`는 SEC 실데이터 실행
(Akre Capital Management, 2026-03-31→2026-06-30, 2분 8초, 브리프 숫자 38/38 근거 일치)입니다.

단일 LLM 기준선: `scripts/baseline_single_llm.py`는 같은 모델에 선정 논리와 두 분기 13F 원자료만 붙여 넣어 한 번 호출합니다(도구·반대 측 검증·수치 대조 없음). Akre 사례 결과는 `docs/eval/baseline_akre_single_llm.json`에 있고, 기획서 5쪽 비교표의 근거입니다.

예선 기획서: `docs/proposal/` (공식 양식 기반). 다시 만들려면
`scripts/build_proposal.py`(양식 채우기) → `scripts/pptx_to_pdf.py`(PDF 변환, LibreOffice)를 차례로 실행합니다.

## 서버 실행과 공개 연결

```bash
uv run python -m diligent.serve     # 로컬 8767 (+ .env 에 DILIGENT_PUBLIC_PORT 가 있으면 공개용 포트)
```

- 두 포트 모두 `127.0.0.1` 에만 열린다. 로컬 포트(8767)는 개발·화면 확인용이다.
- 동시에 진행되는 실행은 `DILIGENT_MAX_ACTIVE_RUNS`(기본 1)개로 제한한다. 넘으면 429 를 돌려준다.
- 공개용 포트(`DILIGENT_PUBLIC_PORT`)에는 터널이나 프록시만 연결한다. 이 포트로 온 요청은
  `x-origin-secret` 헤더가 `.env` 의 `DILIGENT_ORIGIN_SECRET` 과 같아야 하고, 아니면 403 이다
  (`diligent/server.py` 의 `OriginGate`). 프런트(Vercel)의 rewrite 가 이 헤더를 붙여 넘긴다.
- 상시 실행은 systemd 사용자 서비스로 한다: `deploy/diligent.service` 를 `~/.config/systemd/user/` 에 두고
  `systemctl --user enable --now diligent`.
- 실행 기록 스트림은 `Last-Event-ID` 로 이어받을 수 있어, 프록시가 연결을 끊어도 중복 없이 계속된다.
- 공개 주소로 시작하는 실행은 하루 `DILIGENT_PUBLIC_DAILY_RUNS`(기본 20)건까지다. API 응답에는 `Cache-Control: no-store` 를 붙인다.

## Vercel 배포 (화면만)

화면(`web/index.html`)만 Vercel에 올리고, `/api/*` 는 Vercel이 분석 서버로 넘기면서 비밀 헤더를 붙인다
(`deploy/vercel.template.json`). 분석 코드는 서버에서 그대로 돈다.

```bash
scripts/deploy_vercel.sh    # .env 의 DILIGENT_PUBLIC_BASE_URL 로 설정을 만들고 운영 배포
```

- Vercel 프로젝트에 환경변수 `DILIGENT_ORIGIN_SECRET` 을 서버 `.env` 와 같은 값으로 등록해 둔다.
- 배포 폴더 `deploy/vercel_site/` 는 저장소에 올리지 않는다(서버 주소가 든 설정과 프로젝트 연결 정보).
- 주소 뒤에 `#run=<실행 번호>` 를 붙이면 그 실행이 바로 열린다.

LLM 실행: 현재는 서버에 설치된 Claude Code를 [Claude Agent SDK](https://pypi.org/project/claude-agent-sdk/)로 구동합니다(`diligent/llm.py`).
공개 데모 배포 전 API 키 기반 백엔드로 교체합니다. 에이전트·도구 코드는 이 계층에만 의존합니다.

## 구성

| 경로 | 내용 |
|---|---|
| `diligent/sec_client.py` | SEC 요청(선언된 User-Agent, 요청 간격 제한), 원문 캐시(수집 URL·시각), 오프라인 모드 |
| `diligent/edgar.py`, `iapd.py` | 운용사 검색, 13F 공시 목록·보유내역 파싱, IAPD 등록 정보 |
| `diligent/analytics.py` | 13F 정량 분석(주가·매매 효과 분해, 분할 보정, 집중도, 회전율, 후보 신호) |
| `diligent/tools.py` | 에이전트 도구, 가정 수치 점검, 제출 검증 |
| `diligent/evidence.py`, `grounding.py` | 근거 저장소, 수치 대조 |
| `diligent/agents.py`, `llm.py`, `run.py` | 에이전트 프롬프트·4단계 하네스, LLM 실행 계층, 실행기 |
| `diligent/server.py`, `web/index.html` | 웹 API(실시간 실행 기록 스트리밍), 화면 |
| `tests/fixtures/dev_manager` | **개발용 가상 운용사 데이터**(실존 기업·운용사 아님, 화면에 항상 표시) |
| `docs/design.md` | 설계 문서 |

## 데이터와 한계

| 데이터 | 제공처 | 용도 |
|---|---|---|
| Form 13F 보유내역, 공시 목록, 법인 검색 | SEC EDGAR | 분기 보유내역 분석 |
| 투자자문사 등록·징계 공시 여부 | SEC IAPD | 등록 상태, ADV 제출일 |

- SEC 웹사이트 이용 정책과 EDGAR 공정 접근 정책(User-Agent 선언, 초당 10회 미만)을 따릅니다.
- 13F는 미국 상장주식 등 13(f) 증권의 롱 포지션만, 분기말 후 45일 안에 공개됩니다. 공매도·현금·비상장 자산은 보이지 않으며, 옵션 금액은 기초자산 기준입니다.
- IAPD는 현재 시점 정보만 제공하므로 과거 시점 분석에서는 시점 정합성이 보장되지 않습니다.

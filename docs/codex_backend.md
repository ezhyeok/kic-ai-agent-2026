# Codex(OpenAI GPT) 실행 계층

DiliGent의 네 역할(가정 분해, 조사·판정, 반대 측, 최종 요약 보고서)을 서버에 로그인된 Codex CLI(ChatGPT 계정)로 돌리는 실행 계층이다. `.env`에 `DILIGENT_OPENAI_API_KEY`를 넣으면 같은 경로가 OpenAI API 키로 돈다(8절). Claude 구독이 끝나도 서비스가 돌게 하는 것이 목적이다. 에이전트·도구·하네스 코드(`agents.py`, `tools.py`)는 바꾸지 않고, `llm.ClaudeCodeBackend`와 같은 `session()` 모양을 새 모듈로 만들었다.

**2026-11-11 통합, 2026-11-12 운영 반영.** 기본 실행 계층이 Codex다(`DILIGENT_BACKEND` 기본값 `codex`, 모델 기본값 `gpt-6.1-terra`, 추론 노력 medium. 모델은 7절 비교로 정했다). 명령줄(`run.py`), 웹 서버(`server.py`), 일괄 점검(`batch.py`), 측정 스크립트가 모두 `backends.make_backend()`로 실행 계층을 만든다. Claude 경로는 `DILIGENT_BACKEND=claude`로 고를 수 있고, 기본 경로는 `claude_agent_sdk`를 불러오지 않는다. 2026-11-12에 만든 운영 배포 폴더(`deploy/release/`, 저장소에 올리지 않음, 커밋 7f64d9b)에 이 실행 계층이 들어 있다.

이 문서의 실측(4절, 7절, 10절)은 2026-11-11의 기록이다. 그 뒤 코드에서 바뀐 것은 본문에 반영했다: 추론 요약을 요청하지 않음(`model_reasoning_summary="none"`, 2절), 반대 측 추가 조사 단계(1절), 권고 규칙(10절), 공개 사이트 접근 코드(6절). 실행 인자와 기본값은 `diligent/codex_backend.py`의 `codex_argv`, `DEFAULT_MODEL`, `DEFAULT_EFFORT`가 기준이다.

| 파일 | 하는 일 |
|---|---|
| `diligent/mcp_bridge.py` | DiliGent 도구(ToolSpec)를 MCP 서버로 연다. 이 파이썬 프로세스 안, 127.0.0.1 임의 포트, streamable HTTP |
| `diligent/codex_backend.py` | `CodexBackend.session()`과 세션(`send`): `codex exec --json` 실행, 이벤트 변환, 재촉, 앞선 대화 다시 붙이기, 사용량 기록 |
| `diligent/codex_appserver.py` | Codex app-server에 읽기 전용 질문: 요금제 한도 사용률(`account/rateLimits/read`), 모델 목록(`model/list`). Codex 자식 프로세스의 환경 허용 목록과 인증 경로(구독 로그인 / API 키, 8절) |
| `diligent/backends.py` | 실행 계층 고르기 `make_backend()`: `DILIGENT_BACKEND=codex`(기본) / `claude`, 역할별 섞기. 실행 결과의 사용량 구획(`usage_section`) |
| `diligent/codex.py` | 호환 이름(`parse_spec`, `is_codex`)과 도구 없는 반대 측(`DILIGENT_CODEX_TOOLLESS=1`일 때만, 함정 시험 재현용). 실행 인자·프로세스 실행은 `codex_backend`의 것을 쓴다 |
| `diligent/public_limits.py` | 공개 주소의 실행 수 제한(하루 전체, 접속 위치별, 접근 코드) |
| `diligent/pricing.py` | OpenAI API 공식 가격표(2026-11-11 확인)로 Codex 실행 토큰을 금액으로 환산한 추정. 표에 없는 모델은 '공식 가격 없음' |
| `diligent/llm.py` | Claude 경로(선택). 역할 모델이 `codex`·`codex:<모델>`·`gpt-…`이면 그 역할은 Codex 도구 경로로 연다. Claude 기본 모델은 `DILIGENT_CLAUDE_MODEL` |
| `diligent/run.py`, `diligent/server.py`, `diligent/batch.py` | `make_backend()`로 실행. `result["usage"]`(토큰·요금제 한도 사용률), `result["backend_detail"]`. 서버: `GET /api/limits`, 접속 위치별 하루 한도, 접근 코드 |
| `web/assets/js/model.js`, `views/activity.js` | 금액이 없으면 토큰 수. "구독 사용(비용 없음)"과 요금제 한도 사용(5시간·주간 %p)은 로컬 주소에서만 보인다 |
| `scripts/codex_models.py` | 이 로그인으로 쓸 수 있는 모델과 추론 노력 단계 확인 → `docs/eval/codex_models.json` |
| `scripts/eval_models.py` | 모델별 운용사(Akre)·펀드(VOO) 전 단계 점검 비교 → `docs/eval/eval_models.json` |
| `scripts/openai_key_switch.py` | API 키 전환: `check`, `enable`, `probe`, `disable`(8절) |
| `tests/test_codex_backend.py`, `tests/fake_codex.py` | 가짜 Codex CLI(진짜처럼 MCP로 도구를 부르고 JSONL을 낸다)로 다리·세션·실행 인자를 시험 |
| `tests/test_openai_key.py` | API 키 경로의 인증 고르기·자식 환경·사용량 구획과 전환 스크립트(임시 `.env`만 쓴다) |
| `tests/test_backends.py`, `tests/test_public_limits.py`, `tests/test_server_limits.py`, `tests/test_eval_models.py`, `tests/test_pricing.py` | 실행 계층 고르기, 실행 수 제한(모듈·서버), 비교 집계. `tests/test_role_models.py`는 하나로 합친 Codex 경로에 맞게 고쳤다 |

## 1. 동작 방식

```
run_pipeline(agents.py) ──session(agent, system, tools, emit)──▶ CodexBackend
                                                                  │ ① MCP 다리를 연다: 127.0.0.1:<임의 포트>/mcp, 실행마다 새 토큰
                                                                  │ ② send(prompt) = codex exec --json 한 번(프롬프트는 표준 입력)
   codex exec ──MCP(HTTP, Bearer 토큰)──▶ McpBridge.call() ──asyncio.to_thread──▶ ToolSpec.handler (같은 Investigation)
        │                                      └─ emit(tool_call), emit(tool_result)  ← Claude 경로와 같은 기록
        └─ JSONL: agent_message → emit(text), turn.completed → emit(usage)   (추론 요약은 요청하지 않는다)
```

- **도구가 같은 조사 상태를 보는 방법.** Codex가 따로 띄우는 stdio MCP 서버는 다른 프로세스라 근거 저장소를 볼 수 없다. 그래서 MCP 서버를 이 프로세스 안에 HTTP로 열고 Codex에는 주소만 준다(`-c mcp_servers.diligent.url=…`). Codex 0.160은 streamable HTTP MCP를 지원한다(`codex mcp add --url`과 같은 설정 키. 2026-11-12 현재 이 서버의 CLI는 0.167.1이다). 도구는 이벤트 루프에서 받아 `asyncio.to_thread`로 실행하고, 한 번에 하나씩 돈다(조사 상태는 스레드 안전하지 않다. Codex는 실제로 도구를 병렬로 부르기도 했다). 여러 호출이 한꺼번에 오면 줄을 세우고, 도구가 걸린 시간에는 줄 선 시간을 넣지 않는다(줄 선 시간이 눈에 띄면 `wait_ms`로 따로 남긴다).
- **그 역할의 도구만.** 다리는 `inv.specs(role)`이 준 도구만 `tools/list`로 내보낸다. Codex 자체 도구(셸, 파일 편집, 웹 검색, 브라우저, 플러그인 등)는 실행 인자로 끈다.
- **입력 검사.** Claude Code는 도구에 넘기기 전에 스키마를 검사하지만 Codex는 MCP 서버에 그대로 넘긴다. 그래서 다리가 도구 스키마(type, required, additionalProperties, enum, items, minimum, maximum)로 먼저 검사하고, `llm.schema_rejection`과 같은 문구("입력 형식 오류로 접수되지 않았습니다: 필수 항목이 빠졌습니다(…)")로 반려한다.
- **제출 반려와 재시도.** 제출 도구가 `ToolInputError`를 내면 다리는 `isError: true`와 사유("입력 오류: …")를 돌려준다. 모델은 같은 턴 안에서 사유를 읽고 고쳐 다시 부른다(Claude 경로와 같다). 턴이 제출 없이 끝나면 하네스의 `done()`/`nudge`대로 다시 돈다(최대 2번).
- **같은 세션의 다음 요청.** 조사 세션은 ② 판정 뒤 ④ 최종 요약 보고서를 이어서 쓴다. 반대 측이 추가 조사를 요청했으면 그 사이에 ③-1 추가 조사 요청(`agents.prompt_followup`, 재촉은 한 번까지)이 같은 세션으로 한 번 더 간다. `codex exec`는 한 번에 한 턴이고, 세션 파일을 남기지 않으므로(`--ephemeral`) `exec resume`을 쓰지 않는다. 대신 다음 요청 앞에 앞선 대화(요청, 발화, 도구 호출과 결과·반려)를 글로 다시 붙인다(`render_history`, 도구 결과 하나 최대 2만 자). 재촉도 같은 방식이다.
- **조회 한도.** 하네스의 `max_turns`(분해 10, 조사 60, 반대 측 40)를 조회 도구 호출 수 한도로 쓴다. 넘으면 "지금까지 모은 근거로 제출하세요"라고 반려하고, 제출 도구는 한도와 무관하게 받는다.
- **기록.** 실행 기록 이벤트는 Claude 경로와 같은 모양이다(`text`, `plan`, `tool_call`, `tool_result`, `nudge`, `usage`, `session_end`). 화면의 "조사 과정"이 그대로 재생된다. Claude 경로의 `thinking`에 해당하는 기록은 기본으로 남지 않는다: 추론 요약을 요청하지 않고, `DILIGENT_CODEX_REASONING_SUMMARY`로 켜면 `reasoning_summary`라는 이름으로 실행 기록에만 남는다(화면은 그리지 않는다). 끈 기능의 Codex 자체 도구 항목이 나오면 `notice`로 남긴다. 사용량(`usage`)은 `cost_basis: "subscription"`, 금액은 `None`이고 토큰 수(`input_tokens`(캐시분 포함), `cached_input_tokens`, `output_tokens`, `reasoning_output_tokens`)를 남긴다. 화면(`web/assets/js/model.js`, `views/activity.js`)은 금액이 없으면 토큰 수를 보여 준다.

## 2. Codex 실행 인자

세션의 `send()` 한 번이 아래 명령 한 번이다. 설정은 실행 인자로만 바꾼다. `~/.codex`의 파일은 읽거나 고치거나 복사하지 않는다. 구독 로그인 경로에서는 `CODEX_HOME`을 설정하지 않고(자식 프로세스 환경에서 지운다) 인증을 CLI가 기본 위치에서 스스로 읽는다. API 키 경로에서는 `CODEX_HOME`을 DiliGent 전용 폴더로 돌리고 `-c forced_login_method="api"`를 더한다(8절).

```
codex exec --json --ephemeral --skip-git-repo-check --ignore-user-config --ignore-rules
  --sandbox read-only --cd <빈 작업 폴더> --color never   # 늘 같은 빈 폴더(<DILIGENT_CODEX_CWD>/empty, 9절)
  --model <모델>
  -c model_reasoning_effort="<노력>"            # 기본 medium
  -c model_reasoning_summary="none"             # 추론 요약을 요청하지 않는다(늘 명시한다. 켜려면 DILIGENT_CODEX_REASONING_SUMMARY=auto|concise|detailed)
  -c web_search="disabled"
  -c include_permissions_instructions=false -c include_apps_instructions=false
  -c include_collaboration_mode_instructions=false
  -c include_environment_context=false          # 실행 환경 안내(작업 폴더 경로·셸·날짜)를 뺀다(9절, 되살리기 DILIGENT_CODEX_ENV_CONTEXT=1)
  -c tool_output_token_limit=40000              # 모델 기본값(1만 토큰)에서 큰 도구 결과가 잘리지 않게
  -c developer_instructions="<실행 환경 안내 + 역할 지시문>"
  --disable shell_tool --disable unified_exec --disable shell_snapshot --disable apps --disable plugins --disable multi_agent
  --disable browser_use --disable browser_use_external --disable computer_use --disable image_generation
  --disable view_image --disable hooks --disable tool_suggest --disable skill_search
  --disable skill_mcp_dependency_install --disable sleep_tool --disable goals --disable in_app_browser
  --disable workspace_dependencies --disable realtime_conversation
  -c mcp_servers.diligent.url="http://127.0.0.1:<임의 포트>/mcp"
  -c mcp_servers.diligent.bearer_token_env_var="DILIGENT_MCP_TOKEN"   # 토큰 값은 환경 변수로만(명령줄에 없음)
  -c mcp_servers.diligent.startup_timeout_sec=30
  -c mcp_servers.diligent.tool_timeout_sec=900
  -c mcp_servers.diligent.supports_parallel_tool_calls=false
  -c mcp_servers.diligent.default_tools_approval_mode="approve"      # 비대화형: 도구마다 승인을 묻지 않는다
  -c mcp_servers.diligent.required=true                              # 다리에 못 붙으면 바로 실패(도구 없이 지어내지 않게)
  -                                                                  # 프롬프트는 표준 입력
```

- `--ignore-user-config`: 공용 `~/.codex/config.toml`의 다른 프로젝트 MCP 서버·플러그인이 섞이지 않는다(인증은 그대로 CLI가 읽는다). `--ignore-rules`는 실행 규칙 파일을 읽지 않는다.
- **자식 프로세스 환경은 허용 목록만.** `PATH`, `HOME`, `USER`, `LANG`·`LC_*`, `TERM`, `TMPDIR`, `XDG_*`, 프록시·인증서 변수와 MCP 토큰만 넘긴다. `.env`에서 올라온 `DILIGENT_ORIGIN_SECRET`, `SEC_USER_AGENT` 같은 값은 넘기지 않는다. 인증 변수(`CODEX_HOME`, `CODEX_API_KEY`)는 셸 값을 넘기지 않고 API 키 경로에서만 DiliGent가 정해 넘긴다(8절). 더 넘길 것은 `DILIGENT_CODEX_ENV_PASS=이름1,이름2`(인증 변수는 적어도 뺀다).
- **`--disable shell_snapshot`.** 셸 도구를 끈 채로도 Codex는 실행 환경 전체를 `~/.codex/shell_snapshots/<세션>.sh`(권한 0644)에 적었다. 2026-11-11 측정 중에 그 파일에 `DILIGENT_ORIGIN_SECRET`, `SEC_USER_AGENT`, MCP 토큰 이름과 값이 들어 있는 것을 확인했다(이름의 개수만 셌고 값은 읽지 않았다). Codex가 세션이 끝날 때 파일을 지워 지금은 남아 있지 않고, Codex의 로그·상태 DB와 history.jsonl에도 그 이름이 없다(`~/.codex` 폴더 자체는 권한 0700이라 다른 사용자는 읽을 수 없었다). 이 기능을 끄고 환경을 허용 목록으로 줄인 뒤 시험 호출에서는 스냅숏 파일이 생기지 않았다. 도구 없는 반대 측(`codex.py`)도 같은 함수를 써서 함께 고쳐졌다.
- **Codex가 스스로 고치는 파일.** `--ephemeral`이어도 Codex CLI는 자기 상태 파일(`~/.codex`의 SQLite 상태·로그 DB, 모델 목록 캐시 `models_cache.json` 새로 고침)을 쓴다. CLI의 정상 동작이며 이 코드가 고치거나 복사하는 것은 없다. 세션 기록 파일(`sessions/`)은 남기지 않는다.
- `code_mode_host`는 끄지 않는다. 이 로그인의 모델은 도구 방식이 `code_mode_only`로 나오고, 끄면 CLI가 "Code mode will fail closed" 경고를 낸다. 켠 채로 MCP 도구가 정상 호출됐다.
- **추론 요약은 끈다.** 이 모델들의 요약은 "**Clarifying 13F count scope**" 같은 영어 소제목이라 담당자 화면에 보일 말이 아니고, 앞선 대화를 다시 붙일 때도 쓰지 않는다. 인자를 빼면 CLI가 모델 기본값(auto)으로 요약을 만들기 때문에 `none`을 늘 명시한다. 받는 값은 `auto`·`concise`·`detailed`·`none`이고(Codex CLI 0.167 기준), 그 밖의 값은 `none`으로 본다.
- 기능을 끈 상태에서 "OK" 한 단어를 받는 시험 호출의 입력은 모델에 따라 6,693~9,125토큰이다(gpt-6.1-terra 9,063. `docs/eval/codex_models.json`의 `trials`).
- 실행 결과에는 `shown_argv()`로 줄인 인자(지시문·임시 경로·포트 생략)를 남긴다. 비밀 값은 인자에 없다.

환경 변수: `DILIGENT_BACKEND`(codex|claude, 기본 codex), `DILIGENT_CODEX_MODEL`(또는 claude-* 가 아닌 `DILIGENT_MODEL`, 기본 `gpt-6.1-terra`), `DILIGENT_MODEL_<역할>`(DECOMPOSER, INVESTIGATOR, REDTEAM. `codex:모델` 표기도 받는다), `DILIGENT_CODEX_EFFORT`(기본 medium), `DILIGENT_CODEX_EFFORT_<역할>`, `DILIGENT_CODEX_TIMEOUT`(초, 기본 1800), `DILIGENT_CODEX_CWD`(빈 작업 폴더의 상위, 기본 `data/agent_cwd/codex`), `DILIGENT_CODEX_CLI`(기본 `PATH`의 `codex`), `DILIGENT_CODEX_REASONING_SUMMARY`(기본 none), `DILIGENT_CODEX_ENV_CONTEXT`(1 이면 Codex 실행 환경 안내를 되살림), `DILIGENT_CODEX_ENV_PASS`(자식 프로세스에 더 넘길 환경 변수 이름), `DILIGENT_CODEX_TOOLLESS`(1 이면 Claude 실행 계층에서 GPT로 정한 반대 측을 도구 없는 경로로, 6절), `DILIGENT_OPENAI_API_KEY`(있으면 API 키 경로, 8절), `DILIGENT_CODEX_AUTH`(`subscription`|`api_key`, 비우면 키가 있는지로 정한다).

## 3. Claude 경로와 다른 점

| | Claude 경로(`llm.py`) | Codex 경로(`codex_backend.py`) |
|---|---|---|
| 도구 연결 | Agent SDK의 프로세스 안 MCP 서버(`create_sdk_mcp_server`) | 프로세스 안 HTTP MCP 서버(`McpBridge`), Codex가 HTTP로 붙음 |
| 입력 스키마 검사 | Claude Code가 함 | 다리가 함(같은 반려 문구) |
| 세션 | 한 프로세스에서 여러 요청이 이어짐 | 요청마다 `codex exec` 한 번. 다음 요청에 앞선 대화를 글로 다시 붙임 |
| 지시문 | 시스템 프롬프트를 통째로 바꿈 | `developer_instructions`. Codex 기본 지시문(코딩 에이전트)이 앞에 남는다(ChatGPT 로그인으로는 못 바꿈). 그래서 "코딩 작업이 아니다, 셸·파일·웹을 쓰지 않는다" 안내를 앞에 붙인다 |
| 최대 턴 | `max_turns` | 조회 도구 호출 수 한도(같은 값) + 실행 시간 한도 |
| 추론 기록 | ThinkingBlock(`thinking` 기록) | 기본은 남기지 않는다(`model_reasoning_summary="none"`). 켜면 짧은 영어 제목 수준의 요약이 `reasoning_summary`로 실행 기록에만 남는다 |
| 사용량 | 요청별 정가 환산 금액(`cost_basis: delta`) | 토큰 수만(`cost_basis: subscription`, API 키면 `api_key`, 금액 없음) + 실행 앞뒤 요금제 한도 사용률(구독 로그인만) + 실행 단위 API 정가 환산 추정 |
| 실패 | SDK 예외 | `CodexError`(요금제 한도·로그인·모델 이름은 알기 쉬운 문장으로) |

## 4. 실측

### 4.1 조사·판정 세션(시제품 검증)

- 입력: `demo_runs/20261111-101456-2d5ed2.json`과 같은 운용사(Akre Capital Management)·선정 논리·가이드라인, 그 실행에서 확정된 가정 9개(분해 단계는 건너뜀). SEC 캐시만 읽음(`DILIGENT_OFFLINE=1`). 실제 조사 지시문·도구 등록부·제출 검증을 그대로 썼다.
- 모델 `gpt-6.1-sol`, 추론 노력 `medium`. 115초. 제출 반려·재촉 없음.
- Codex가 DiliGent 도구를 17번 불렀다(서로 다른 도구 14개): `search_manager`, `list_quarters`, `previous_review`, `consult_playbook`(4번), `compare_quarters`, `adv_brochure`, `form_adv`, `evaluate_assumptions`, `screen_signals`, `trend`, `position_detail`, `fund_flows_search`, `propose_signal`, `submit_assessment`. 직접 등록한 신호(`propose_signal`, 숫자 대조 통과) 1건, 판정 6건이 접수됐다.
- "조사 계획:"과 "계획 변경:" 발화가 계획 기록(`inv.plans`)에 잡혔다(판정 제출의 조사 계획 검사를 통과).
- 토큰: 입력 344,366(캐시 305,152), 출력 3,488(추론 535). 요금제 한도 사용률: 5시간 창 48% → 51%(+3%p), 주간 창 84% → 85%(+1%p).
- 기록: 세션 스크래치 폴더 `codex_proto/investigator_events.jsonl`(이벤트 전체), `investigator_summary.json`, `investigator_assessment.json`. 저장소에는 넣지 않은 시제품 기록이다(같은 입력의 전 단계 실행은 4.2절의 고정 파일로 확인할 수 있다).

### 4.2 전 단계 점검 1건(네 역할 모두 Codex)

- `scripts/eval_models.py run --models gpt-6.1-sol --cases manager`: 데모 실행(`demo_runs/20261111-101456-2d5ed2.json`)과 같은 운용사·선정 논리·가이드라인으로 가정 분해부터 최종 요약 보고서까지 네 역할을 모두 `gpt-6.1-sol`(추론 노력 medium)로 돌렸다. SEC 캐시만 읽었고 지난 점검은 찾지 않았다.
- 결과: 완료, 권고 심층 점검(데모 실행과 같음), 한 줄 결론 "옵션 보유와 별도 계좌 차입이 확인되어 심층 점검 상정을 권고한다.", 숫자 대조 25개 모두 일치, 제출 반려 0, 재촉 0, 도구 호출 32번, 반대 측 판정 유지 5·하향 2(데모 실행과 같은 분포), 5분 46초(데모 3분 37초).
- 토큰: 입력 683,792(캐시 542,720), 출력 12,571(추론 1,557). 역할별 입력: 분해 7.8만, 조사·요약 보고서 42.8만(요청 2번), 반대 측 17.7만. 요금제 한도: 5시간 창 53% → 58%(+5%p), 주간 창 85% → 86%(+1%p).
- 조사 세션의 두 번째 요청(최종 요약 보고서)은 앞선 대화를 다시 붙이는 방식으로 이어졌고, 실행 기록의 해시 체인 검사도 통과했다(107개 이벤트).
- 실측 뒤 고친 것: 분해 에이전트가 "조사 계획:" 발화를 쓰고, 요약 보고서 단계에서 조사 계획을 한 번 더 말해 계획 목록에 같은 성격의 항목이 하나 더 남았다. 실행 환경 안내와 앞선 대화 머리말 문구를 고쳤다(그 뒤 실행은 아래 비교 절).
- 실행 파일: `docs/eval/gpt_runs/20261111-184437-32b145.json`에 고정해 두었다(`runs/eval_models/gpt-6.1-sol/`의 같은 파일). 이 실행은 추론 요약을 끄기 전이라 `thinking` 기록이 들어 있다.

### 4.3 쓸 수 있는 모델

`scripts/codex_models.py --try --include-hidden`(app-server `model/list`, 그리고 모델마다 "OK" 한 단어 시험 호출). 2026-11-11 기준, 목록에 보이는 8개 모두 이 로그인으로 호출됐다. 결과 파일: `docs/eval/codex_models.json`.

| 모델 | 기본 추론 노력 | 고를 수 있는 추론 노력 | 시험 호출 |
|---|---|---|---|
| gpt-6.1-sol (CLI 기본) | low | low, medium, high, xhigh, max, ultra | 됨 |
| gpt-6-astra | low | low, medium, high, xhigh, max, ultra | 됨 |
| gpt-6.1-terra | low | low, medium, high, xhigh, max, ultra | 됨 |
| gpt-6-sol | medium | low, medium, high, xhigh, max, ultra | 됨 |
| gpt-6-luna | medium | low, medium, high, xhigh, max | 됨 |
| gpt-5.6-sol | low | low, medium, high, xhigh, max, ultra | 됨 |
| gpt-5.6-terra | medium | low, medium, high, xhigh, max, ultra | 됨 |
| gpt-5.6-luna | medium | low, medium, high, xhigh, max | 됨 |
| gpt-reserve, codex-auto-review | medium | (숨김 모델, 시험하지 않음) | — |

DiliGent의 기본 모델은 CLI 기본(gpt-6.1-sol)이 아니라 `gpt-6.1-terra`다(7절). 추론 노력은 `-c model_reasoning_effort=<값>`으로 정한다. `ultra`는 "자동 작업 위임(다중 에이전트)"을 뜻하는데 이 실행 계층은 다중 에이전트 기능을 끄므로 쓰지 않는다.

### 4.4 요금제 사용량 재는 법

- `codex exec --json`의 이벤트에는 토큰 수(`turn.completed.usage`: input, cached_input, cache_write_input, output, reasoning_output)만 있다. 한도 사용률(rate_limits)은 0.160의 exec 이벤트에 나오지 않는다.
- 그래서 실행 앞뒤에 app-server의 `account/rateLimits/read`(읽기 전용, 모델을 부르지 않음, 약 1초)를 불러 5시간 창(primary, 300분)과 주간 창(secondary, 10080분)의 `usedPercent`를 읽고 차이를 남긴다(`codex_backend.run_usage`, `backends.usage_section`). 통합 뒤에는 실행 결과의 `result["usage"]`에 들어간다.
- 한계: 사용률은 정수 %라 1%p 미만은 0으로 나온다. 계정 전체 값이라 같은 시간에 다른 Codex 작업(다른 에이전트, 다른 서비스)이 돌면 섞인다. 실행 중에 창이 새로 시작되면 그 창의 차이는 잴 수 없다고 적는다(추정하지 않는다).
- 2026-11-11 확인 시점: 요금제 Plus, 주간 창 85% 사용(재설정 2026-11-14 03:51 UTC).

## 5. 알려진 한계

1. **요금제 한도가 가장 큰 제약이다.** Plus 요금제이고 측정을 시작할 때 주간 창이 이미 84%였다. gpt-6.1-sol 전 단계 점검 한 건이 5시간 창 약 5%p, 주간 창 약 1%p를 썼다(정수 % 기준). 기본 모델 gpt-6.1-terra는 운용사 점검 8건을 도는 동안 5시간 창 0% → 47%, 주간 창 0% → 7%였다(`docs/eval/gpt_consistency.json`의 `totals`, 계정 전체 값). `scripts/eval_models.py`는 실행마다 사용률을 먼저 읽고 주간 창이 95% 이상이면 남은 실행을 건너뛰고(서비스가 쓸 몫을 남김), 5시간 창이 90% 이상이면 그 창이 새로 시작될 때까지 기다린다.
2. **같은 세션의 다음 요청은 글로 다시 붙인다.** 모델의 앞선 추론(암호화된 추론 항목)은 이어지지 않고, 앞선 도구 결과가 다시 입력 토큰으로 들어간다. 더 충실한 방법은 app-server의 휘발성 스레드(`thread/start`의 `ephemeral`)로 한 프로세스에서 여러 턴을 잇는 것이다(0.160 app-server에 있음, 실험 단계). 세션 파일을 남기는 `exec resume`은 `~/.codex`에 세션 파일을 쓰므로 쓰지 않았다.
3. **Codex 기본 지시문이 남는다.** ChatGPT 로그인으로는 기본 지시문을 바꿀 수 없어 역할 지시문은 developer 메시지로 들어간다. 이번 실측에서는 셸·파일 도구를 쓰려는 시도가 없었다(끈 기능이 나오면 `notice` 이벤트와 `usage.outside_items`에 남는다). 고정해 둔 GPT 실행 17건(`docs/eval/gpt_runs/`)에도 그런 기록은 없다.
4. **도구 결과 잘림.** 모델 정보의 기본 도구 출력 한도가 1만 토큰이라 4만으로 올렸다. 더 큰 결과(펀드 모드의 큰 보유 목록 등)는 잘릴 수 있다. 고정해 둔 GPT 실행 17건에서 가장 큰 도구 결과는 13,234자(펀드 모드의 `fund_performance`)였다.
5. **사용량의 금액.** 구독 로그인이라 요청별 금액이 없다. 화면의 "모델 비용(정가 환산)"은 Codex 실행에서 토큰 수로 바뀌고, "구독 사용(비용 없음)"과 요금제 한도 사용(%p)은 로컬 주소에서만 보인다. 요약 보고서 문서(docx)에는 비용이 없다. API 키 경로에서도 요청별 금액은 기록하지 않는다(실제 청구액은 OpenAI 대시보드가 기준이다). 화면에는 토큰 수, '금액 기록 없음', API 정가 환산 추정이 보인다.
6. **추론 기록이 없다.** Codex의 추론 요약은 "**Keeping turns concise**" 같은 영어 제목 수준이라 기본으로 요청하지 않는다(2절). 그래서 GPT 실행의 조사 과정에는 Claude 실행의 `thinking`에 해당하는 기록이 없고, 발화·계획·도구 호출과 결과만 남는다.
7. **다리의 HTTP 서버.** uvicorn을 같은 이벤트 루프에서 돌린다(신호 처리기는 건드리지 않게 막았다). 외부에서 붙을 수 없게 127.0.0.1과 실행마다 바뀌는 토큰, Host 헤더 검사를 쓴다.
8. **펀드 모드 가정 분해.** 비교 실행에서 GPT 모델 대부분이 VOO의 약속을 측정 지표 없는 가정(qualitative)으로만 나눴다(7절). 분해 지시문을 보강하고 다시 쟀다(10절).
9. **요금제 한도의 모델별 차이.** 같은 토큰 수라도 gpt-6-astra는 gpt-6.1-sol보다 한도를 3~4배 쓴다(7절).

## 6. 통합한 내용(2026-11-11)과 남은 결정

통합한 것(전체 시험 통과. 운영 배포 폴더에는 2026-11-12에 반영):

1. **Codex 경로는 하나다.** 모든 Codex 호출이 `codex_backend.codex_argv`·`run_codex`·`child_env`를 쓴다. `codex.py`의 도구 없는 반대 측은 그 위에 출력 양식(`--output-schema`)과 최종 답 파일(`--output-last-message`)만 더하고, `DILIGENT_CODEX_TOOLLESS=1`일 때만 쓰인다(2026-11-11 교차 모델 함정 시험의 GPT 조건을 같은 조건으로 다시 재려고 남김). 그 밖에는 반대 측도 다른 역할과 같은 도구 경로로 연다. 실행 인자는 그대로 지켰다: `--ignore-user-config --ignore-rules --ephemeral --sandbox read-only --skip-git-repo-check`, `--disable shell_tool` 등.
2. **기본 실행 계층 = Codex.** `backends.make_backend()`: `DILIGENT_BACKEND`(기본 `codex`), 모델은 `DILIGENT_CODEX_MODEL` → claude-* 가 아닌 `DILIGENT_MODEL` → 기본 `gpt-6.1-terra`(`codex_backend.DEFAULT_MODEL`. CLI 자체의 기본 모델 `gpt-6.1-sol`과 다르다). 역할별 `DILIGENT_MODEL_<역할>`(요약 보고서는 조사 세션이 이어 쓰므로 `INVESTIGATOR`를 따른다). Claude 경로는 `DILIGENT_BACKEND=claude`, Codex 실행 계층에서 claude-* 로 정한 역할만 Claude로 섞을 수도 있다. Claude 실행 계층의 기본 모델은 `DILIGENT_CLAUDE_MODEL`(GPT 이름이 든 `DILIGENT_MODEL`을 Claude에 넘기지 않는다).
3. **바꾼 곳.** `run.py`(`main()`과 `execute()`: `result["usage"]`, `result["backend_detail"]`, 콘솔 줄은 금액이 없으면 토큰 수), `server.py`(`start_run`, `GET /api/limits`, 접속 위치별 한도, 접근 코드), `batch.py`(두 곳), `llm.py`(위 2), `scripts/baseline_single_llm.py`, `scripts/eval_redteam_traps.py`(`make_backend()`, 측정 기록의 Codex 설명을 도구 경로/도구 없는 경로로 나눔. Claude 조건을 다시 재려면 `DILIGENT_BACKEND=claude`, `docs/eval/README_redteam_traps.md`에 적음), `.env.example`, 화면(`model.js`, `views/activity.js`).
4. **사용량.** 실행마다 `result["usage"]` = 토큰 합계(입력·캐시 입력·출력·추론, 역할별) + Codex면 실행 앞뒤 요금제 한도 사용률(5시간 창·주간 창)과 차이, 그리고 `api_estimate`(API 키로 돌렸다면의 정가 환산 추정, `diligent/pricing.py`의 공식 가격표에 있는 모델만). 화면의 조사 과정 요약은 금액 대신 "모델 사용량(토큰)"과, 서버가 가격표로 계산해 둔 값이 있을 때만 "API 정가 환산 약 $X(추정)"를 보여 준다. "구독 사용(비용 없음)" 표시와 "요금제 한도 사용 5시간 한도 +n%p · 주간 한도 +n%p"는 운영 정보라 로컬 주소에서만 보인다(`web/assets/js/views/activity.js`. 실제 청구처럼 보이는 금액은 나오지 않는다).
5. **공개 실행 제한.** 하루 전체 한도(`DILIGENT_PUBLIC_DAILY_RUNS`, 기본 20) + 접속 위치별 하루 한도(`DILIGENT_PUBLIC_RUNS_PER_IP`, 기본 2) + 선택적 접근 코드(`DILIGENT_PUBLIC_RUN_CODE`, 기본 없음, 요청 본문 `access_code` 또는 헤더 `x-diligent-run-code`). 무거운 준비 전에 미리 보고(`check`), 시작 직전에 확인과 셈을 한 잠금 안에서 한다(`take`). 반려된 요청은 세지 않는다. `GET /api/limits` → `{public, global_left, global_limit, per_ip_left, per_ip_limit, ip_source, code_required}`(IP 값은 돌려주지 않는다). IP는 `x-vercel-forwarded-for` → `x-real-ip` → `x-forwarded-for` 첫 값 순서로 읽고, 프로세스마다 다른 소금으로 HMAC한 앞 24자만 날짜별로 메모리에 센다. IP 원문은 저장·기록하지 않는다. 그 뒤 사이트 전체의 접근 코드(`DILIGENT_ACCESS_TOKEN`: 공개용 포트의 API 요청마다 머리글 `x-dg-access`나 쿠키 `dg_access`로 확인, `diligent/server.py`)를 더했다. 이 코드를 쓰면 실행 시작 코드(`DILIGENT_PUBLIC_RUN_CODE`)는 겹치므로 비워 두고, 하루 한도와 접속 위치별 한도는 그대로 적용한다.

남은 결정과 할 일:

- **배포(했음).** 운영 반영은 `scripts/make_release.py` 후 `systemctl --user restart diligent`다. 서비스의 `PATH`에 Codex CLI와 node가 없으면 드롭인 예시 `deploy/diligent.service.d/codex.conf`처럼 `DILIGENT_CODEX_CLI`와 `PATH`를 준다. 모델과 추론 노력은 따로 정하지 않으면 코드 기본값(`gpt-6.1-terra`, medium)이고, `DILIGENT_MAX_ACTIVE_RUNS=1`을 유지한다.
- **공개 경로의 IP 헤더 확인.** 공개 주소로 `GET /api/limits`를 불러 `ip_source`가 `x-vercel-forwarded-for`인지 본다. 이 문서에는 확인한 기록이 없다. `ip_source`가 `null`이면 모든 공개 요청이 한 바구니로 세어진다(접속 위치별 한도 2회가 전체에 걸린다).
- **화면(했음).** 공개 주소의 새 점검 화면이 "오늘 남은 실행 n회"(`/api/limits`)를 보여 주고, 서버가 실행 시작 코드를 요구하면 코드 칸을 둔다. 사이트 전체의 접근 코드는 접근 안내 화면이 받는다(`web/assets/js/views/newrun.js`, `views/gate.js`).
- **요금제.** 2026-11-11 측정 당시 Plus 요금제 주간 창이 93%였다(10:15 UTC, 재설정 예정 2026-11-14 03:51 UTC). 구독 로그인으로 공개 서비스를 계속 돌릴 수는 없으므로(8절) 기획서 부록에는 '본선 전 API 키 전환'으로 적었다(`docs/proposal/deck/facts.json`). 전환 경로는 만들어 두었고(2026-12-05), 키를 넣는 날의 순서는 8.3절이다.
- **기본 모델과 펀드 모드 가정 분해(정함).** 기본 모델을 `gpt-6.1-terra`로 바꿨고(7절), 펀드 모드 분해 지시문을 모델에 매이지 않게 보강해 다시 쟀다(10절).

## 7. 모델 비교(전 단계 점검, Akre·VOO)

`scripts/eval_models.py`(요약: `docs/eval/eval_models.json`, 실행 전체: `runs/eval_models/<모델>/`, 저장소에 올리지 않음). 네 역할을 모두 같은 GPT 모델로, 추론 노력 medium, SEC 캐시만, 지난 점검은 찾지 않고 한 번에 하나씩 돌렸다. 입력은 데모 실행과 같다(운용사: Akre, 같은 선정 논리·가이드라인 / 펀드: VOO, 투자설명서 약속 문구, 데모와 같은 글인지 확인함). 기준 행은 데모 실행(Claude Opus 5.5) 그대로다.

| 모델 | 점검 | 상태 | 권고(Claude 대비) | 숫자 대조 확인/불일치 | 제출 반려 | 반대 측 판정 | 시간 | 토큰 입력/출력 | API 정가 환산(추정) | 5시간/주간 한도 |
|---|---|---|---|---|---|---|---|---|---|---|
| (기준) claude-opus-5-5 | 운용사 Akre | completed | 심층 점검 | 35/0 | 1 | 유지 5 하향 2 | 3분 37초 | 55.5만/2.4만 | $1.32(정가) | — |
| (기준) claude-opus-5-5 | 펀드 VOO | completed | 유지 | 51/0 | 1 | 유지 3 하향 1 | 5분 5초 | 60.9만/3.2만 | $1.59(정가) | — |
| gpt-6.1-sol | 운용사 Akre | completed | 심층 점검 (같음) | 25/0 | 0 | 유지 5 하향 2 | 5분 46초 | 68.4만/1.3만 | 약 $0.46 | +5%p / +1%p |
| gpt-6.1-sol | 펀드 VOO | completed | 관찰 (다름) | 14/0 | 0 | 유지 1 | 3분 57초 | 60.7만/0.7만 | 약 $0.39 | +5%p / +1%p |
| gpt-6-astra | 운용사 Akre | completed | 심층 점검 (같음) | 15/0 | 0 | 유지 6 하향 1 | 5분 52초 | 67.5만/1.1만 | 약 $2.48(상한 $3.18) | +20%p / +3%p |
| gpt-6-astra | 펀드 VOO | completed | 유지 (같음) | 17/0 | 0 | 유지 1 | 4분 8초 | 55.4만/0.6만 | 약 $2.06 | +17%p / +3%p |

**비용 추정(API 키로 돌렸다면, 정가 환산).** 가격표는 사용자가 2026-11-11에 developers.openai.com/api/docs/pricing 에서 확인한 Standard tier 값이다(1M 토큰당, 요청 입력 272K 이하: gpt-6.1-sol $2.00·캐시 $0.10·출력 $10.00, gpt-6-astra $10.00·$1.00·$50.00 등. 전체 표와 긴 문맥 가격은 `diligent/pricing.py`와 요약 파일의 `api_prices`). 셈: (입력 − 캐시 입력) × 입력 단가 + 캐시 입력 × 캐시 단가 + 출력 × 출력 단가. 출력 토큰에는 추론 토큰이 들어 있다고 보았다(OpenAI API 기준. 따로라고 보면 각 실행에 $0.01~0.04가 더해진다: `usd_if_reasoning_separate`). Codex는 사용량을 턴(요청 여러 개) 합계로만 알려 요청 하나의 크기를 볼 수 없어 모두 짧은 문맥 가격으로 셈했다. 턴 합계가 272K를 넘은 턴은 요청 하나가 272K를 넘었을 수 있어 표시하고 그 턴 전체를 긴 문맥 가격으로 센 상한을 적었다(gpt-6-astra 운용사 점검의 조사 턴 27.6만 토큰 → 상한 $3.18). 이 로그인으로 쓸 수 있는 gpt-5.6-sol·terra·luna는 가격표에 없어 '공식 가격 없음'이다(이 문단을 쓸 때는 돌리지 못했고, 아래 8종 표의 실행에도 금액을 내지 않았다). 가격표의 gpt-5.3-codex는 이 로그인의 모델 목록에 없다.

| 모델 | 운용사 1건 API 추정 | 펀드 1건 API 추정 | 5시간 창당 점검 수 | 주간 창당 점검 수 | 위탁운용사 204곳 분기 점검 API 추정 | 204곳 시간(한 번에 하나씩) | 204곳에 드는 주간 창(Plus) |
|---|---|---|---|---|---|---|---|
| (기준) claude-opus-5-5 | $1.32(정가) | $1.59(정가) | — | — | $268(정가) | 12.3시간 | — |
| gpt-6.1-sol | 약 $0.46 | 약 $0.39 | 약 20건 | 약 100건 | 약 $94 | 19.6시간 | 약 2.0개(2주 분량) |
| gpt-6-astra | 약 $2.48 | 약 $2.06 | 약 5건 | 약 33건 | 약 $506 | 20.0시간 | 약 6.1개(6주 분량) |

- 204곳 추정은 운용사 점검(Akre) 1건의 측정값 × 204다(운용사마다 공시 양이 달라 실제와 다를 수 있다). 창당 점검 수는 100 ÷ (1건의 사용률 차이)이고, 사용률이 정수 %라 거칠다.

- **1회 점검의 요금제 사용량(Plus).** gpt-6.1-sol: 5시간 한도의 5%p, 주간 한도의 1%p(운용사·펀드 같음). gpt-6-astra: 5시간 한도의 약 18.5%p(운용사 20, 펀드 17), 주간 한도의 3%p. 토큰 수는 비슷한데 astra가 한도를 3~4배 쓴다. astra 펀드 점검의 +17%p는 5시간 창이 100%에 닿아 실제보다 작게 나왔을 수 있다. 사용률은 계정 전체 값이고 정수 %다.
- **운용사 점검(Akre).** 두 모델 모두 권고가 Claude와 같고(심층 점검), 한 줄 결론도 같은 사실(옵션 보유, 별도 계좌 차입)을 짚었다. 숫자 대조는 모두 일치(불일치 0), 제출 반려·재촉 0. 반대 측 판정 분포는 gpt-6.1-sol이 Claude와 같았다(유지 5·하향 2).
- **펀드 점검(VOO).** 두 GPT 모델 모두 가정 분해에서 측정할 수 있는 펀드 지표를 고르지 않았다. 가정 3개가 모두 qualitative(측정 불가)라 상태가 모두 "공개 자료로 확인 불가"다. Claude는 가정 7개 가운데 5개에 측정 지표(12개월 초과 수익률, 주식 비중, 종목 수, 현금 비중, 회전율)를 붙였다. 그래서 gpt-6.1-sol은 "대조 자료가 없어 관찰"을, astra는 "훼손 근거가 부족해 유지"를 권고했다. astra의 권고가 Claude와 같은 것은 더 잘 재서가 아니다. 숫자 대조 항목 수도 Claude(51개)보다 적다(14·17개).
- **나머지 6개 모델.** 처음에는 요금제 한도로 멈췄던 gpt-6.1-terra, gpt-6-sol, gpt-6-luna, gpt-5.6-sol, gpt-5.6-terra, gpt-5.6-luna를 같은 날 사용자 승인으로 이어서 돌렸다(주간 한도 100% 뒤에는 구매 크레딧). 8종 전체 요약(`docs/eval/eval_models.json`, VOO 가정 수는 `runs/eval_models/`의 실행 파일에서 셈):

| 모델 | 운용사 Akre 권고 | 펀드 VOO 권고 | 시간(운용사/펀드) | API 정가 환산(운용사/펀드) | VOO 가정(측정/측정 불가) |
|---|---|---|---|---|---|
| (기준) claude-opus-5-5 | 심층 점검 | 유지 | 3분 37초 / 5분 5초 | $1.32 / $1.59(정가) | 5/2 |
| gpt-6.1-sol | 심층 점검(같음) | 관찰(다름) | 5분 46초 / 3분 57초 | $0.46 / $0.39 | 0/3 |
| gpt-6-astra | 심층 점검(같음) | 유지(같음) | 5분 52초 / 4분 8초 | $2.48 / $2.06 | 0/3 |
| gpt-6.1-terra | 심층 점검(같음) | 유지(같음) | 3분 31초 / 2분 11초 | $0.20 / $0.15 | 0/2 |
| gpt-6-sol | 심층 점검(같음) | 유지(같음) | 6분 38초 / 5분 9초 | $0.56 / $0.54 | 2/2 |
| gpt-6-luna | 심층 점검(같음) | 관찰(다름) | 3분 27초 / 3분 44초 | $0.02 / $0.03 | 0/4 |
| gpt-5.6-sol | 심층 점검(같음) | 관찰(다름) | 9분 26초 / 6분 28초 | 공식 가격 없음 | 2/1 |
| gpt-5.6-terra | 심층 점검(같음) | 유지(같음) | 8분 12초 / 7분 42초 | 공식 가격 없음 | 0/5 |
| gpt-5.6-luna | 관찰(다름) | 관찰(다름) | 5분 31초 / 4분 15초 | 공식 가격 없음 | 1/4 |

**기본 모델: gpt-6.1-terra, 추론 노력 medium(`codex_backend.DEFAULT_MODEL`).** 8종 가운데 두 점검 모두 권고가 Claude와 같은 모델은 gpt-6.1-terra, gpt-6-astra, gpt-6-sol, gpt-5.6-terra이고, 그 가운데 gpt-6.1-terra가 가장 빠르고(운용사 3분 31초, 펀드 2분 11초) API 정가 환산이 가장 낮다(운용사 약 $0.20, 펀드 약 $0.15. Claude Opus 5.5 정가의 약 15%·10%). 더 싼 gpt-6-luna는 펀드 점검 권고가 Claude와 달랐다. 다만 비교 당시의 펀드 권고 일치는 대부분 가정이 측정 불가인 채로 나온 것이라(표의 마지막 열), 펀드 모드 분해 지시문을 보강한 뒤 gpt-6.1-terra와 gpt-6.1-sol로 다시 쟀다(10절). 이전 추천(gpt-6.1-sol)은 앞의 두 모델만 비교했을 때의 판단이다. 다른 모델은 `DILIGENT_CODEX_MODEL`로 고른다.

## 8. 약관 메모와 API 키 전환

- ChatGPT 구독(Plus) 로그인으로 Codex를 쓰는 것은 계정 주인 본인의 사용을 위한 것이다. 이 시제품의 실측과 개발 중 실행은 사용자 본인의 실행이다.
- 누구나 누를 수 있는 공개 서비스나 심사위원에게 여는 서비스는 OpenAI API 키로 돌려야 한다. 키는 본선 제출 직전에 만든다. 그날 할 일은 키를 넣고 확인하는 것뿐이도록 전환 경로를 미리 만들고 가짜 키로 시험했다(2026-12-05, Codex CLI 0.174.0).
- 비용을 계산할 때는 출처를 적은 요금표(`diligent/pricing.py`)만 쓴다. 금액을 짐작해 넣지 않는다.

### 8.1 전환 방식

`.env`에 `DILIGENT_OPENAI_API_KEY`가 있으면 DiliGent가 띄우는 Codex만 그 키로 돈다(`diligent/codex_appserver.py`의 `auth_mode`·`auth_env`). 공용 `~/.codex`는 읽지도 고치지도 않고 `codex login`도 하지 않는다. 운영자의 다른 Codex 사용은 그대로 구독 로그인이다.

| | 구독 로그인(키 없음, 지금까지와 같음) | API 키(`DILIGENT_OPENAI_API_KEY`) |
|---|---|---|
| Codex에 넘기는 인증 | 없음. CLI가 `~/.codex`의 로그인을 읽는다 | 실행 단위 환경 변수 `CODEX_API_KEY`. `codex exec`는 이 변수를 로그인 파일보다 먼저 쓴다 |
| `CODEX_HOME` | 넘기지 않는다 | DiliGent 전용 폴더 `<DILIGENT_CODEX_CWD>/api_home`(기본 `data/agent_cwd/codex/api_home`, 권한 700, 저장소에 올리지 않음). 로그인 파일이 없으므로 키가 틀려도 구독 로그인으로 넘어가지 않는다. Codex의 상태·로그 DB도 이 폴더에 쌓인다 |
| 실행 인자 | 2절 그대로 | 2절 + `-c forced_login_method="api"`(전용 폴더에 ChatGPT 로그인이 생겨도 쓰지 않는다) |
| 요금제 한도 사용률 | 실행 앞뒤에 읽는다(4.4절) | 읽지 않는다(구독 요금제의 값이다). 실행 결과 `usage`에 `plan` 구획이 없다 |
| 사용량 기록 | `cost_basis: "subscription"` | `cost_basis: "api_key"`. 금액은 둘 다 `None`이고 실행 단위 `api_estimate`(정가 환산 추정)는 그대로 남는다. 화면은 토큰 수, "금액 기록 없음", "API 정가 환산 약 $X(추정)"를 보여 준다(화면 코드는 바꾸지 않았다) |
| 실패 문구 | "Codex CLI 로그인이 필요하거나 만료됐습니다" 등 | 키가 틀리면 "OpenAI API 키가 올바르지 않습니다(401)…", 예산·크레딧이 바닥나면 "OpenAI API 사용 한도(예산·크레딧)에 걸렸습니다…". 화면에는 각각 '모델 로그인 만료', '모델 이용 한도'로 보인다 |

- `DILIGENT_CODEX_AUTH`로 경로를 고정할 수 있다. 비우면 키가 있는지로 정한다. `subscription`이면 키가 있어도 구독 로그인이고(운영자 본인의 측정 실행: `DILIGENT_CODEX_AUTH=subscription .venv/bin/python scripts/eval_models.py …`), `api_key`면 키가 없어도 API 키 경로라 구독으로 돌아가지 않고 실패한다.
- 셸에 있는 `CODEX_API_KEY`, `OPENAI_API_KEY`, `CODEX_HOME`은 어느 경로에서도 Codex에 넘기지 않는다(`DILIGENT_CODEX_ENV_PASS`에 적어도 뺀다). 예전에는 `CODEX_API_KEY`를 허용 목록에 두었는데, 그 상태로 키를 넣으면 Codex가 공용 `~/.codex`에 API 키 실행의 상태를 적게 되어 뺐다.
- `codex login --with-api-key`는 쓰지 않았다. 이 명령은 `CODEX_HOME`의 `auth.json`에 키를 적는다. 공용 `~/.codex`에 하면 운영자의 구독 로그인을 덮어쓰고, 전용 폴더에 하면 `.env` 밖에 키가 한 벌 더 생긴다.
- 전환 스크립트 `scripts/openai_key_switch.py`(키 값은 어느 명령도 출력하지 않는다):
  - `check`: 운영 서버가 쓸 인증 경로(서비스 환경 + `.env`), `.env` 권한, 전용 폴더, Codex CLI 판, 배포 폴더 코드에 API 키 경로가 들었는지, `.env`를 운영 서버 시작 뒤에 고쳤는지, 공개 실행 한도.
  - `enable`: 키를 표준 입력으로 받아(터미널이면 화면에 보이지 않는다) `.env`에 한 줄로 적고 권한을 600으로 둔다. `sk-`로 시작하지 않는 값은 받지 않는다. 배포 폴더의 `.env` 링크를 넘겨도 원래 파일을 고친다.
  - `probe`: API 키 경로일 때만 "OK" 한 단어를 받는 요청 1건(입력 약 9천 토큰, gpt-6.1-terra 약 $0.01)을 운영 서버와 같은 실행 인자·환경으로 보낸다. 구독 로그인으로는 보내지 않는다.
  - `disable`: 키 줄을 지운다. 다음 순서(시험 → `python3 scripts/make_release.py` → `systemctl --user restart diligent`)는 `enable`·`disable`이 출력한다.

### 8.2 가짜 키로 확인한 것(2026-12-05, Codex CLI 0.174.0)

모델이 답하지 않는 확인이다. 진짜 키는 쓰지 않았고, 구독 로그인으로 모델을 부르지 않았고, `~/.codex`는 고치지 않았다.

| 조건 | 결과 |
|---|---|
| 전용 폴더 + 가짜 키 `sk-test-invalid`. `HOME`은 그대로라 `~/.codex`에 구독 로그인 파일이 있다 | 19초 만에 실패. `api.openai.com/v1/responses`가 "Incorrect API key provided: sk-test-***alid … auth error code: invalid_api_key"(401)로 거절했다. Codex가 보낸 인증이 이 키였다 |
| 같은 실행의 파일 접근 기록(`strace -f -e trace=%file`, 6,301줄) | `~/.codex` 아래 경로에 접근한 줄 0건. 로그인 파일은 전용 폴더의 `auth.json`만 찾았고 없었다 |
| 대조: 전용 폴더, 키 없음(`HOME`도 빈 임시 폴더) | "Missing bearer or basic authentication in header"(401). 전용 폴더만으로는 쓸 인증이 없다 |
| `openai_key_switch.py probe`(임시 `.env`에 가짜 키, DiliGent의 `codex_argv`·`child_env`·`run_codex` 그대로) | 16초 만에 "OpenAI API 키가 올바르지 않습니다(401)…". 출력에 키 원문 없음(Codex도 가려 적는다). 파일 접근 기록에서 `~/.codex` 0건. 전용 폴더는 권한 700으로 생겼고 그 안의 파일에 키 원문이 없다 |

- 틀린 키는 Codex가 웹소켓과 HTTPS로 각각 다섯 번까지 다시 시도한 뒤 실패하므로 16~19초 걸린다. 점검 한 건은 첫 단계(가정 분해)에서 멈춘다.
- 가짜 키 실행에서 Codex는 모델 목록(`chatgpt.com/backend-api/codex/models`)을 키로 새로 받으려다 401을 받았고, 그래도 본 요청으로 넘어갔다. 0.174.0 실행 파일 안에 `gpt-6.1-terra` 모델 정보가 들어 있다.
- 시험(`tests/test_openai_key.py`, `tests/test_codex_backend.py`의 'API 키 경로' 절): 가짜 Codex CLI로 키·전용 폴더·`forced_login_method`가 Codex에 가는지, 구독 경로에는 아무것도 가지 않는지, 한도 사용률을 묻지 않는지, 실패 문구, 사용량 구획, 스크립트의 `enable`·`check`·`disable`·`probe`(임시 `.env`만 쓴다)를 본다. `tests/conftest.py`가 시험마다 `DILIGENT_OPENAI_API_KEY`·`DILIGENT_CODEX_AUTH`를 지우므로 `.env`에 키를 넣은 뒤에도 시험은 구독 경로 기준으로 돈다.
- 확인하지 못한 것: 진짜 키로 `gpt-6.1-terra`를 부르는 것과 그 조직·프로젝트의 모델 접근 권한(그날 `probe`로 본다), 진짜 키로 모델 목록을 받지 못할 때의 경고, API 키 실행의 프롬프트 캐시 비율(구독 실행은 입력의 79%가 캐시였다, 9.1절).

### 8.3 전환하는 날

저장소 루트에서, 이 변경이 들어간 코드로:

1. OpenAI 대시보드에서 DiliGent 전용 프로젝트를 만들고 그 프로젝트의 API 키를 만든다. 월 예산과 알림을 정한다(8.4).
2. `.venv/bin/python scripts/openai_key_switch.py enable` — 키를 붙여 넣는다.
3. `.venv/bin/python scripts/openai_key_switch.py probe` — "확인됨: API 키로 답을 받았습니다"가 나와야 한다. 모델을 쓸 수 없다고 나오면 프로젝트의 모델 권한을 본다.
4. (선택) `.env`의 공개 실행 한도를 8.4의 권장값으로 고친다.
5. `.venv/bin/python -m pytest -q -p no:cacheprovider`
6. `python3 scripts/make_release.py`
7. `systemctl --user restart diligent`
8. `.venv/bin/python scripts/openai_key_switch.py check` — 첫 줄 "운영 서버 인증 경로: API 키", "배포 폴더 코드: API 키 경로 있음", "운영 서버: 실행 중 … 지금 .env 가 반영돼 있다". 공개 주소에서 새 점검 한 건을 돌리고, 그 실행의 `usage.cost_basis`가 `api_key`인지, OpenAI 대시보드 사용량에 요청이 잡히는지 본다.

되돌리기: `disable` → `systemctl --user restart diligent`. `.env`만 바뀌므로 배포 폴더는 다시 만들지 않아도 된다.

### 8.4 심사 기간 비용 한도(권장)

기본 모델 gpt-6.1-terra(추론 노력 medium)의 점검 한 건 API 정가 환산은 운용사 약 $0.20, 펀드 약 $0.15다(7절). 운용사 점검 8건의 합계는 $1.24, 긴 문맥 가격으로 센 상한은 $1.35였다(`docs/eval/gpt_consistency.json`). 아래는 한 건을 $0.30으로 넉넉히 잡은 값이다.

| 설정 | 권장 | 까닭 |
|---|---|---|
| `DILIGENT_PUBLIC_DAILY_RUNS` | 30 | 하루 최대 약 $9. 서버를 다시 시작하면 그날 셈이 처음부터다 |
| `DILIGENT_PUBLIC_RUNS_PER_IP` | 5 | 심사위원이 같은 사무실 주소에서 들어오면 2회로는 모자랄 수 있다. 사이트 접근 코드(`DILIGENT_ACCESS_TOKEN`)가 있어 아무나 닿지 못한다 |
| `DILIGENT_MAX_ACTIVE_RUNS` | 1(그대로) | 동시에 한 건 |
| `DILIGENT_ALLOW_PUBLIC_BATCH` | 비움(그대로) | 공개 주소의 일괄 점검을 막는다 |

- OpenAI 대시보드에서 프로젝트 월 예산을 $100 안팎(하루 30건 × $0.30 × 열흘 = $90)으로 정하고 사용액 알림을 켠다. 선결제 크레딧 계정이면 자동 충전을 끄고 필요한 만큼만 넣는다. 크레딧이 바닥나거나 예산 초과로 요청이 막히면 점검은 '모델 이용 한도'로 멈춘다. 예산이 알림만 보내는지 요청까지 막는지, 메뉴 이름이 무엇인지는 그날 대시보드에서 확인한다.
- 같은 입력·같은 공시의 점검은 모델을 부르지 않고 지난 결과를 돌려준다(`reuse.py`). 실행 수에 세지 않고 비용도 없다. 공개 주소에서는 새로 돌리기(`force`)를 막는다.
- 로컬 포트의 실행은 공개 한도에 세지 않는다. 키를 넣은 뒤에는 로컬 포트 실행과 저장소에서 돌리는 측정 스크립트도 키로 돈다(같은 `.env`를 읽는다). 구독으로 돌리려면 명령 앞에 `DILIGENT_CODEX_AUTH=subscription`을 붙인다.
- 운영 `.env`의 지금 한도 값은 이번 작업에서 바꾸지 않았다. `check`가 지금 값을 보여 준다.

## 9. 캐싱으로 비용 줄이기

### 9.1 원래 되던 것(제공사 쪽 프롬프트 캐시)

- OpenAI·Anthropic 모두 요청의 앞부분이 앞선 요청과 같으면 그 부분을 캐시에서 읽는다(OpenAI는 같은 앞부분 1024토큰 이상, 캐시 입력 단가는 gpt-6.1-sol 기준 일반 입력의 1/20). 한 세션 안에서 도구를 부를 때마다 앞선 대화 전체가 다시 들어가므로, 이 몫이 가장 크다.
- 저장된 실행 기준: Claude Akre 실행은 입력 토큰의 83%, GPT(gpt-6.1-sol) Akre 실행(`runs/eval_models/gpt-6.1-sol/20261111-184437-32b145.json`)은 79%(683,792 중 542,720)가 캐시에서 나왔다. API 정가로 환산하면 이 GPT 실행 비용의 약 60%가 캐시되지 않은 입력이다.
- 캐시되지 않는 몫은 주로 (1) 세션마다 첫 요청, (2) 조사 세션의 두 번째 요청(최종 요약 보고서)이다. `codex exec`는 앞선 대화를 글로 다시 붙이므로(1절) 그 글은 처음 보는 입력이 된다.

### 9.2 더한 것

| 파일 | 하는 일 |
|---|---|
| `diligent/reuse.py` | 요청 열쇠, 공시 지문, 재사용 판단(`find_reusable`), 일괄 점검의 변경 없음 판단(`unchanged_since`) |
| `diligent/server.py`, `diligent/run.py`, `diligent/batch.py` | 서버 `POST /api/runs`, 명령줄(`--fresh`), 일괄 다시 점검(`force`)에 연결. 새 실행 결과에 `reuse_key`, `data_fingerprint` 기록 |
| `diligent/agents.py`, `diligent/codex_backend.py` | 요청 글의 고정 지시문을 따로 들고(`agents.Prompt`), Codex 경로는 그것을 맨 앞에 보낸다. 실행 환경 안내 끔, 작업 폴더 고정 |
| `web/assets/js/app.js`, `views/run.js`, `views/portfolio.js` | 재사용 안내와 '다시 점검'(로컬만), 일괄 점검의 '변경 없음 · 지난 점검 유지' |
| `scripts/prompt_prefix.py` → `docs/eval/prompt_prefix.json` | 역할별 첫 요청의 공통 앞부분 오프라인 점검(모델을 부르지 않는다) |
| `tests/test_reuse.py` | 위 기능 전체(가짜 실행·가상 데이터, 모델·네트워크 없음) |

**1) 같은 입력·같은 공시면 끝난 점검을 다시 쓴다.** 서버(`POST /api/runs`)와 명령줄(`python -m diligent.run`)이 실행을 시작하기 전에 찾는다.

- 요청 열쇠: 점검 모드, 대상(운용사 CIK·CRD 또는 펀드 시리즈·클래스), 선정 논리(공백·호환 문자 정규화), 위탁 가이드라인, 기준 시점(as_of), 확정 가정과 편향 표시, 데이터 종류(SEC/가상), 이번에 열 역할의 실행 계층·모델·추론 노력. 운용사를 자동완성으로 고르지 않았으면 같은 운용사명으로 점검한 기록이 정한 CIK·CRD를 대상으로 본다.
- 공시 지문: 운용사는 최근 16개 분기의 13F(분기마다 원본·정정 접수번호, 13F-NT 여부. `list_quarters`가 보여 주는 것)와 IAPD의 Form ADV 제출일·최근 브로셔 날짜. 펀드는 최근 16개 공시 분기의 N-PORT, 투자자문사를 알면 그 Form ADV 제출일, 약속 문구를 투자설명서에서 읽었으면 그 접수번호. 저장된 점검의 지문은 그 점검의 근거(13F·N-PORT 제출 이력, 투자자문사 등록 정보)에서 계산하므로 예전 점검에도 쓸 수 있다. 지금의 지문은 점검이 읽을 소스·캐시를 같은 방법으로 읽는다. 공시 목록은 운용사 현황의 신선도 확인(`portfolio.freshness`, `fund_freshness`)과 같은 규칙으로, 한 시간 안에 확인하지 않았을 때만 EDGAR에서 새로 받는다.
- 다시 쓰는 조건: 열쇠가 같고, 지문이 같고, 완료·요약 보고서 있음·숫자 대조 통과(`grounding.pass`). 확인하지 못한 것(캐시 없음, 근거 없음, 오류)이 하나라도 있으면 새로 실행한다.
- 응답: `{"run_id": …, "reused": true, "reason": "같은 입력·같은 공시로 이미 끝난 점검", "created_at": …, "basis": {"form", "latest_period", "latest_accession", "adv_filing_date"}}`. 새 실행은 `"reused": false`.
- 실행 수에 세지 않는다: 동시 실행 한도(`DILIGENT_MAX_ACTIVE_RUNS`)와 공개 주소의 하루·접속 위치별 한도보다 먼저 확인하므로, 한도를 다 쓴 접속 위치나 다른 실행이 진행 중일 때도 끝난 점검은 돌려준다.
- 화면: 결과(요약 보고서)를 바로 열고 머리 아래에 "같은 입력·같은 공시로 이미 끝난 점검입니다. 모델을 다시 부르지 않고 … 끝난 결과를 열었습니다. 기준 공시: 13F 2026년 2분기 · Form ADV 2026-06-04 제출"을 보여 준다.
- 판단 기준이 같아도 지시문(스킬)·코드를 고친 뒤의 점검은 아니다. 지시문을 고친 뒤 결과를 새로 보려면 아래 '다시 점검'을 쓴다.

**2) 공시가 바뀌지 않은 운용사·펀드는 다시 점검하지 않는다.** 일괄 다시 점검(운용사 현황)에서 대기열이 차례가 된 곳마다 최근 점검의 지문과 지금의 지문을 견준다. 같으면 새로 돌리지 않고 상태를 `unchanged`("변경 없음 · 지난 점검 유지")로 끝낸다(`run_id`는 지난 점검, `note`는 "지난 점검과 같은 공시: 13F 2026-06-30 분기 · Form ADV … 제출"). 일괄 점검은 같은 입력으로 다시 돌리는 것이므로 여기서는 공시만 본다(실행 계층·모델이 바뀌었어도 공시가 같으면 건너뛴다). 13F 목록은 운용사 현황의 신선도 확인 로직을 그대로 써서 새로 받는다.

**3) 요청의 앞부분을 실행마다 같게.** Codex 경로에서 바꾼 것:

- 실행 환경 안내를 끈다(`-c include_environment_context=false`). 이 안내는 developer 지시문과 요청 글 사이에 들어가는데, 실행마다 새로 만든 임시 작업 폴더 경로(`diligent-codex-…`)가 들어 있어 그 뒤가 모두 캐시에서 빠졌다. 작업 폴더도 늘 같은 빈 폴더(`<DILIGENT_CODEX_CWD>/empty`)를 쓴다(누가 그 폴더에 파일을 남기면 예전처럼 임시 폴더).
- 요청 글의 고정 지시문을 맨 앞에 둔다. `agents.prompt_*`는 `agents.Prompt`(값은 지금까지와 같은 글)를 돌려주고, 끝의 고정 지시문(`head`)과 실행 자료(`body`)를 따로 든다. Codex 경로(`compose`)는 지시문 → 실행 자료 순서로 보내고, 앞선 대화를 붙이는 요청(최종 요약 보고서)은 `[이번 요청의 지침]`(요약 보고서 작성 지침 전체) → 앞선 대화 → `[이번 요청]`(반대 측 검증 결과) → 지침 위치 알림 순서로 보낸다. Claude 경로는 글을 그대로 보낸다(저장된 점검 6건의 네 요청, 24개가 이전 코드와 글자까지 같음을 확인. 다만 펀드 요약 보고서의 '이 펀드의 참고 사항' 머리 문구는 위치를 가리키지 않게 '아래 지침보다'를 '요약 보고서 지침보다'로 바꿨다).
- developer 지시문 앞의 실행 환경 안내를 역할 이름까지 모든 역할에 같은 글로 했다(역할 이름은 안내 끝).
- 도구 정의는 그대로다. 역할마다 도구 목록이 다르고(가정 분해·조사·반대 측), 공통 도구인 `consult_playbook`도 역할마다 읽을 수 있는 참고 자료가 달라 설명이 다르다.

공통 앞부분 점검(`.venv/bin/python scripts/prompt_prefix.py --baseline 93cd7a2`, 결과 `docs/eval/prompt_prefix.json`): 저장소의 시연 점검 두 건씩(운용사 Akre↔Polen, 펀드 VOO↔ARKK)으로 역할마다 첫 요청을 만들어(Codex는 실행하지 않고 보낼 인자와 글만 잡는다) 처음부터 같은 길이를 잰다. 요청은 도구 정의 → developer 지시문 → 실행 환경 안내 → 요청 글 순서로 이어 붙였다(OpenAI가 요청을 펼치는 순서를 짐작한 것). Codex 기본 지시문과 Codex 자체 도구는 모든 요청에 같으므로 세지 않았다(실제 공통 앞부분은 그만큼 더 길다). 토큰은 o200k_base 어휘로 센 근사다.

| 요청 | 운용사: 이전 → 지금 | 펀드: 이전 → 지금 |
|---|---|---|
| 가정 분해 첫 요청 | 7,846 → 7,937토큰 (15,094 → 15,222자) | 8,174 → 8,307토큰 (15,414 → 15,597자) |
| 조사·판정 첫 요청 | 11,063 → 11,157토큰 (23,278 → 23,418자) | 12,294 → 12,388토큰 (25,260 → 25,399자) |
| 반대 측 첫 요청 | 8,426 → 8,520토큰 (16,435 → 16,578자) | 8,773 → 8,867토큰 (16,850 → 16,991자) |
| 조사 세션 둘째 요청(최종 요약 보고서) | 11,063 → 13,524토큰 (23,278 → 27,862자) | 12,294 → 15,565토큰 (25,260 → 31,131자) |

- 이전에는 모든 요청의 공통 앞부분이 실행 환경 안내의 작업 폴더 경로에서 끊겼다. 지금은 요청 글 안, 대상 이름이 처음 나오는 곳에서 끊긴다.
- 역할별 첫 요청의 공통 앞부분은 이전에도 1024토큰을 훨씬 넘었다(도구 정의와 developer 지시문이 실행마다 같았다). 늘어난 것은 첫 요청 약 90~130토큰, 최종 요약 보고서 요청 2,461(운용사)·3,271(펀드)토큰이다.
- 역할끼리(같은 점검 안)는 도구 정의에서 끊긴다: 가정 분해↔조사 11토큰, 조사↔반대 측 1,198(운용사)·985(펀드)토큰으로 이전과 같다. developer 지시문끼리의 공통 앞부분은 34자 → 272자다(developer 메시지가 도구 정의보다 앞에 놓일 때만 의미가 있다).

### 9.3 새로 점검하게 하는 법

- 화면: 재사용 안내의 '다시 점검' 단추(로컬 주소에서만 보인다. 화면은 `GET /api/limits`의 `public`으로 판단). 일괄 다시 점검 확인 창의 '공시가 바뀌지 않았어도 다시 점검'(로컬 주소에서만).
- API: `POST /api/runs`에 `"force": true`, `POST /api/portfolio/reviews`에 `"force": true`. 공개 주소에서는 둘 다 403("공개 주소에서는 '다시 점검'을 쓸 수 없습니다…").
- 명령줄: `python -m diligent.run … --fresh`.
- 측정 스크립트(`scripts/eval_models.py` 등)는 `run.execute`를 바로 부르므로 재사용하지 않는다.

### 9.4 실행으로 확인한 것과 남은 것

9.2절을 넣을 때는 모델을 부르지 않고는 확인할 수 없던 것들이다. 그 뒤 고정해 둔 GPT 실행(`docs/eval/gpt_runs/`)으로 본 내용을 적는다.

1. **`-c include_environment_context=false`로 끝까지 돈다(확인).** 고정한 실행 17건 가운데 16건이 이 인자로 돌았고(`result.backend_detail.argv`), 모두 완료해 숫자 대조를 통과했다. 나머지 1건(4.2절)은 이 변경 전의 실행이다.
2. **지시문을 맨 앞에 둔 요청 순서에서도 제출이 접수된다(확인).** 일관성 점검 8건(`docs/eval/gpt_runs/consistency/`)은 제출 반려 0, 재촉 0, 숫자 대조 불일치 0이었다. 8건 모두 조사 세션은 도구를 부르기 전에 "조사 계획:"으로, 반대 측 세션은 "검증 계획:"으로 시작했다.
3. **실행이 바뀌어도 첫 요청이 캐시에 맞는가(일부만).** 같은 8건에서 가정 분해 턴(요청 한 번의 세션)의 캐시 안 된 입력(입력 − 캐시 입력)은 4건이 1,608~2,659토큰, 4건이 10,647~10,823토큰이었다. 가정 분해 첫 요청의 공통 앞부분이 약 7.9천 토큰이므로(9.2절 표), 앞의 4건은 첫 요청까지 캐시에서 읽혔고 뒤의 4건은 그렇지 않았다고 읽을 수 있다. 사용량은 턴 합계로만 보여 요청별로는 확인할 수 없다. Codex는 요청마다 스레드별 `prompt_cache_key`를 보내는 것으로 보이며(실행 파일에 그 필드가 있다), 이 값을 정하는 Codex 설정은 찾지 못했다. 그래서 앞부분이 같아도 다른 `codex exec` 사이의 캐시 적중은 보장되지 않는다.
4. **운영 서버에서의 확인(남음).** 공개 주소의 재사용 응답과 '다시 점검' 403, 일괄 점검의 `unchanged` 표시는 단위 테스트(`tests/test_reuse.py`)로 확인한다. 운영 주소에서 확인한 기록은 이 문서에 없다.

## 10. 펀드 모드 가정 분해 보강(2026-11-11)

**무엇이 문제였나.** 7절 비교의 VOO 점검에서 GPT 8종 가운데 5종이 측정 지표를 하나도 고르지 않았다(표의 마지막 열). Claude는 같은 지시문으로 7개 가운데 5개에 지표를 붙였다. 분해 단계 기록(`runs/eval_models/<모델>/`의 펀드 실행)을 보면 원인은 모델이 아니라 지시문의 빈칸이었다.

1. "약속이 말하는 것과 같은 것을 재는 지표를 고른다"를 글자 그대로 읽었다. VOO의 비율 정책은 '지수 구성 주식 ÷ (순자산 + 투자 목적 차입금) ≥ 80%'이고 지표는 '전체 주식 ÷ 순자산'이라 같은 것이 아니라며 측정 불가로 두었다(gpt-6.1-sol의 evidence_needed: "전체 주식 비중(순자산 대비)만으로 대신하지 않는다"). 주식 비중이 기준 아래면 정책도 깨진다는 필요조건 관계를 쓰라는 말이 없었다. Claude는 "주식 비중(순자산 대비)으로 하한을 잰다"고 썼다.
2. "벤치마크 대비 성과 가정은 담당자 기대가 있을 때만" 규칙과 지표 정의의 "투자설명서가 정한 비교 지수가 아닐 수 있다" 때문에 지수 추종 약속을 추적 차이로 재지 않았다. 분해 에이전트는 벤치마크가 같은 지수를 따르는지 알 길이 없었다(VOO는 같은 지수, VUG는 다른 지수다).
3. 운용사 모드의 "일부라도 공개 자료로 잴 수 있는 부분은 측정 지표 가정으로 따로 둔다"가 펀드 모드 규칙에는 운용 인력에만 있었다. 그래서 '지수 구성 주식에 거의 전부를, 지수 비중대로' 같은 문장을 통째로 측정 불가 가정 하나로 묶었다.

**바꾼 것.** 펀드 이름·티커 없이 모델에 매이지 않는 일반 규칙으로 고쳤다(Claude도 같은 지시문을 쓴다). 운용사 모드 지시문은 그대로다.

| 파일 | 바꾼 것 |
|---|---|
| `diligent/skills/reviewing-registered-funds/SKILL.md`(분해 — 가정 분해 규칙) | 약속을 그대로 재는 지표가 없어도 필요조건을 재는 지표가 있으면 쓴다. 측정 불가는 지표 목록의 어느 지표로도 못 잴 때만. 한 문장 안의 잴 수 있는 부분은 나눈다. 지수 추종은 이기겠다는 약속이 아니다. 지수 비중 일치처럼 비교 자료가 있어야 깨짐을 보는 약속은 'manager_answer'. 새 소절 '약속 문구와 지표': 비율 정책 → 주식 비중(대상이 주식의 일부여도. 지수 구성 종목·상장 주식이면 공정가치 3단계 비중도), 전부·거의 전부 투자 → 주식 비중·현금성 비중, 지수 추종 → 같은 지수를 따르는 벤치마크일 때만 12개월 차이를 0 가까운 범위로(아니면 추가 질의), 분산·집중 → 종목 수·상위 10종목·단일 발행인, 파생상품, 현금, 공정가치 3단계, 자금 흐름, 회전율·보유 기간, 투자자문사 |
| `diligent/fund_review.py`(`benchmark_note`), `diligent/agents.py`(`prompt_decompose`) | 펀드 분해 요청의 실행 자료에 `[벤치마크]` 한 줄: 코드가 고른 벤치마크와, 그것이 이 펀드와 같은 지수를 따르는지(추적 차이)·다른 지수인지(시장 비교)·이 펀드 자신인지. 정하지 못하면 줄을 뺀다. 고정 지시문(요청의 앞부분)은 그대로라 프롬프트 캐시에 영향이 없다 |
| `diligent/analytics.py` | 지표 '최근 12개월 벤치마크 대비 차이'의 정의: 벤치마크를 고르는 법, 같은 지수면 추적 차이 |
| `references/prospectus-promises.md`, `references/benchmark-comparison.md` | 같은 내용(필요조건, 추적 차이, 측정 불가를 쓰는 때) |
| `tests/test_fund_mode.py` | 대응표가 지표 목록의 이름만 쓰고 측정 지표마다 문구가 있는지, 모델·펀드 이름이 없는지, 운용사 모드가 그대로인지, `[벤치마크]` 줄(같은 지수·다른 지수·자기 자신·실패) |

**다시 잰 결과(전 단계, 네 역할 모두 같은 GPT 모델, 추론 노력 medium).** 입력은 Claude 데모 실행과 같고(VOO `demo_runs/20261111-134602-c8d215.json`, VUG `demo_runs/20261111-110520-81340f.json`, Akre `demo_runs/20261111-101456-2d5ed2.json`. 약속 문구는 투자설명서에서 다시 읽어 같은 글인지 확인했다), SEC 캐시만 읽고 지난 점검은 찾지 않았으며 이쪽 실행은 한 번에 하나씩 돌렸다. 실행 파일은 `runs/fund_fix/<모델>/`(저장소에 올리지 않음), 요약은 `runs/fund_fix/summary.json`. '이전'은 7절 비교 실행이고, VUG는 이전 전 단계 실행이 없어 옛 지시문으로 분해만 한 번 돌린 값이다. '측정/불가'는 측정 지표 가정 수/측정 불가 가정 수다.

| 점검 | 모델 | 권고: Claude / 이전 / 이후 | 측정/불가: Claude · 이전 → 이후 | 이후 가정 상태 | 숫자 대조(확인/불일치) | 제출 반려 | 시간 | 토큰 입력/출력 | API 정가 환산(추정) |
|---|---|---|---|---|---|---|---|---|---|
| 펀드 VOO | gpt-6.1-terra | 유지 / 유지 / **관찰**(다름) | 5/2 · 0/2 → **4/2** | 유지 4·확인 불가 2 | 23/0 | 0 | 2분 49초 | 60.8만/0.6만 | 약 $0.16 |
| 펀드 VUG | gpt-6.1-terra | 유지 / — / **관찰**(다름) | 4/3 · 1/2(분해만) → **3/3** | 유지 3·확인 불가 3 | 30/0 | 1 | 3분 41초 | 64.6만/0.9만 | 약 $0.18 |
| 펀드 VOO | gpt-6.1-sol | 유지 / 관찰 / **유지**(같음) | 5/2 · 0/3 → **4/2** | 유지 4·확인 불가 2 | 25/0 | 1 | 4분 46초 | 60.7만/1.0만 | 약 $0.41 |
| 운용사 Akre | gpt-6.1-terra | 심층 점검 / 심층 점검 / **심층 점검**(같음) | 8/1 · 8/2 → **8/2** | 유지 4·약화 1·훼손 3·확인 불가 2 | 12/0 | 0 | 3분 37초 | 59.6만/0.9만 | 약 $0.17 |
| 펀드 VOO (첫 보강) | gpt-6.1-terra | 유지 / 유지 / **유지**(같음) | 5/2 · 0/2 → **3/2** | 유지 3·확인 불가 2 | 22/0 | 0 | 2분 44초 | 59.8만/0.7만 | 약 $0.17 |
| 펀드 VUG (첫 보강) | gpt-6.1-terra | 유지 / — / **관찰**(다름) | 4/3 · 1/2(분해만) → **2/3** | 유지 2·확인 불가 3 | 26/0 | 0 | 3분 11초 | 67.7만/0.8만 | 약 $0.19 |

- **분해는 고쳐졌다.** VOO의 측정 지표 가정이 gpt-6.1-sol 0개 → 4개, gpt-6.1-terra 0개 → 4개(첫 보강 3개)로 Claude(5개)와 비슷해졌다. 고른 지표는 추적 차이(같은 지수를 따르는 IVV와의 12개월 차이 ±0.5%p), 주식 비중 80%(필요조건), 현금성 비중 5% 이하, 공정가치 3단계 1% 이하이고, 측정 불가로 남은 것은 지수 구성 종목인지와 지수 비중대로인지(지수 구성 자료가 없다) 둘뿐이다. VUG는 벤치마크가 다른 지수라 추적 가정을 지시대로 추가 질의로 넘겼다. 펀드 실행의 측정 지표 가정은 모두 기준을 충족했고, 숫자 대조 불일치는 모든 실행에서 0이다.
- **운용사 모드는 그대로다.** Akre(gpt-6.1-terra)는 심층 점검으로 Claude·이전 실행과 같고, 가정 구성(측정 8·불가 2)도 이전과 같다. 헤드라인 "별도 계좌 차입과 옵션 공시가 확인되어 심층 점검 상정을 권고한다."
- **권고는 흔들렸다.** VOO는 gpt-6.1-sol이 관찰 → 유지로 Claude와 같아졌다. gpt-6.1-terra는 VOO에서 유지(첫 보강)와 관찰(최종)이 한 번씩 나왔고 VUG는 두 번 모두 관찰이었다. 관찰이 나온 실행도 분해 구조는 Claude와 같다(측정 지표 가정은 모두 유지, 지수 관련 약속 2~3개는 공개 자료로 확인 불가). 요약 보고서가 중요도 5인 약속을 확인할 수 없다는 것을 관찰의 이유로 삼았고(VOO 최종 실행에서는 반대 측이 투자설명서에 약속이 없는 선물 포지션 12건 신호를 되살린 것도 겹쳤다), Claude는 같은 구조에서 유지와 추가 질의를 권고했다. 이때의 요약 보고서 지시문에는 확인 불가 가정이 권고에 어떻게 작용하는지 정한 규칙이 없었다.
- **그래서 권고 규칙을 넣었다(커밋 f103016, 위 표의 실행 뒤).** "권고를 올리는 근거는 약화·훼손으로 판정된 가정과 반대 측 검증 뒤에도 유지된 신호다. 공개 자료로 확인할 수 없는 가정(확인 불가)만으로는 관찰·심층 점검을 권고하지 않는다. 확인 불가는 추가 질의로 넘기고, 권고 문장이나 요약에서 그 사실을 밝힌다."(`diligent/skills/drafting-oversight-brief/SKILL.md`의 '종합 판단', 펀드 모드는 `reviewing-registered-funds/SKILL.md`의 '요약 보고서 — 종합 판단'). 모델과 모드를 가리지 않는 규칙이다.
- **규칙을 넣은 뒤 다시 잰 3건(gpt-6.1-terra, 위와 같은 조건).** VOO 유지(측정 3·불가 2, 숫자 대조 24/0, 2분 40초, 약 $0.15), VUG 유지(측정 3·불가 3, 31/0, 2분 56초, 약 $0.15), Akre 심층 점검(측정 8·불가 2, 14/0, 3분 45초, 약 $0.18). 세 건 모두 Claude 데모 실행과 권고가 같다. 실행 파일은 `docs/eval/gpt_runs/rule_check/`에 고정했다. 케이스마다 한 번씩만 돌렸다.
- 첫 보강 뒤 VUG 실행에서는 조사 에이전트가 지수 비중 일치 가정(그때는 공개 자료로 볼 수 있다고 표시됨)에 대해 'Applied Materials 비중 상승', 'SpaceX 신규 편입'을 판단 보류 신호로 직접 등록했다. Claude는 공정가치 3단계 비중 가정으로 SpaceX가 3단계 자산이 아님을 확인했다. 그래서 '지수 구성 종목·상장 주식이면 3단계 비중도 잰다'와 '비교 자료가 있어야 깨짐을 보는 약속은 manager_answer'를 더했다(최종). 최종 VUG 실행에서는 그런 신호가 없어졌지만 권고는 그대로였다.
- 케이스마다 한 번씩만 돌렸다(gpt-6.1-terra VOO는 지시문 판이 다른 두 번). 요금제 한도 사용률(실행마다 5시간 창 +2~8%p, 주간 창 +0~1%p)은 같은 시간에 다른 Codex 작업(일관성 시험, 함정 시험)이 돌아 실행 하나의 몫으로 볼 수 없다.
- 지시문을 고치는 동안 분해 단계만 따로 돌린 점검(옛 지시문 VUG 1건, 새 지시문 VOO·VUG 4건, 1건 약 30~55초·API 추정 약 $0.02~0.08)은 세션 스크래치 폴더에만 있다.

"""DiliGent 의 Codex 호출을 OpenAI API 키로 바꾸거나 되돌린다. 키 값은 어느 명령도 화면에 내지 않는다.

  .venv/bin/python scripts/openai_key_switch.py check     # 운영 서버가 쓸 인증 경로, 전용 폴더, 배포 폴더·재시작 필요 여부, 공개 실행 한도
  .venv/bin/python scripts/openai_key_switch.py enable    # 키를 붙여 넣는다(화면에 보이지 않는다. 파이프로 넘겨도 된다)
  .venv/bin/python scripts/openai_key_switch.py probe     # 그 키로 "OK" 한 번(요청 1건, 입력 약 9천 토큰, gpt-6.1-terra 약 $0.01)
  .venv/bin/python scripts/openai_key_switch.py disable   # 키를 지워 구독 로그인으로 되돌린다
  공통 선택: --env-file <경로>(기본: 저장소 루트의 .env)

- 키는 .env(저장소에 올리지 않음)에 DILIGENT_OPENAI_API_KEY 로 적고, 파일 권한을 600 으로 둔다. 운영 서버는 배포 폴더의 .env 링크로
  같은 파일을 읽는다. 배포 폴더의 링크를 넘겨도 링크가 가리키는 원래 파일을 고친다.
- 키가 있으면 DiliGent 가 띄우는 Codex 만 그 키로 돈다: 키는 실행 단위 환경 변수 CODEX_API_KEY 로, CODEX_HOME 은 DiliGent 전용
  폴더로 준다(diligent/codex_appserver.py). 공용 ~/.codex 는 읽지도 고치지도 않는다. 운영자 본인의 측정 실행을 구독으로 돌리려면
  명령 앞에 DILIGENT_CODEX_AUTH=subscription 을 붙인다.
- probe 는 API 키 경로일 때만 요청을 보낸다(구독 로그인으로는 보내지 않는다).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from diligent import codex_appserver as ca  # noqa: E402
from diligent import parse_dotenv  # noqa: E402

KEY = ca.API_KEY_ENV
KEY_RE = re.compile(r"^sk-[A-Za-z0-9_\-]{16,}$")
SERVICE = "diligent"
STATES = {"active": "실행 중", "inactive": "멈춤", "failed": "실패", "activating": "시작하는 중"}
RELEASE_MARK = ROOT / "deploy" / "release" / "diligent" / "codex_appserver.py"  # 배포 폴더 코드에 API 키 경로가 들었는지 볼 파일
LIMITS = (("DILIGENT_PUBLIC_DAILY_RUNS", "20", "하루 전체", "회"), ("DILIGENT_PUBLIC_RUNS_PER_IP", "2", "접속 위치별 하루", "회"),
          ("DILIGENT_MAX_ACTIVE_RUNS", "1", "동시 실행", "개"))
# probe 가 운영 서버와 같은 값을 쓰도록 .env·서비스 환경에서 가져오는 이름(인증 두 이름은 없으면 지운다)
PROBE_KEYS = ("DILIGENT_CODEX_MODEL", "DILIGENT_MODEL", "DILIGENT_CODEX_CLI", "DILIGENT_CODEX_CWD", "DILIGENT_AGENT_CWD", "PATH")


def next_steps(enabled: bool) -> str:
    steps = ([".venv/bin/python scripts/openai_key_switch.py probe      # 키 확인: 요청 1건(약 $0.01)"] if enabled else []) + [
        ".venv/bin/python -m pytest -q -p no:cacheprovider        # 시험",
        "python3 scripts/make_release.py                          # 배포 폴더를 새로 만든다",
        "systemctl --user restart diligent                        # 운영 서버가 .env 를 다시 읽는다",
        ".venv/bin/python scripts/openai_key_switch.py check      # '운영 서버 인증 경로' 줄을 확인한다",
    ]
    return "다음 순서(저장소 루트에서):\n" + "\n".join(f"  {i}. {s}" for i, s in enumerate(steps, 1))


# ---------------------------------------------------------------- .env 읽기·쓰기
def write_key(path: Path, value: str | None) -> Path:
    """.env 에서 DILIGENT_OPENAI_API_KEY 줄을 바꾸거나(value) 지운다(None). 다른 줄은 그대로 둔다. 임시 파일(권한 600)에 쓰고 바꿔 넣는다."""
    path = path.resolve()  # 링크(배포 폴더의 .env)면 원래 파일
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        s = line.strip()
        if not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip() == KEY:
            if value is not None and not done:
                out.append(f"{KEY}={value}")
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        out.append(f"{KEY}={value}")
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + ("\n" if out else ""))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return path


def read_key() -> str:
    if sys.stdin.isatty():
        return getpass.getpass("OpenAI API 키(화면에 보이지 않습니다): ").strip()
    return sys.stdin.readline().strip()


# ---------------------------------------------------------------- 운영 서버 상태(읽기만)
def _systemctl(*args: str) -> str | None:
    try:
        r = subprocess.run(["systemctl", "--user", "show", SERVICE, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def service_env() -> dict[str, str]:
    """서비스 유닛·드롭인이 정한 환경 변수(Environment=). 이 값이 .env 보다 앞선다(.env 는 없는 이름만 채운다)."""
    raw = _systemctl("-p", "Environment", "--value")
    out = {}
    for tok in shlex.split(raw or ""):
        name, sep, val = tok.partition("=")
        if sep and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            out[name] = val
    return out


def service_started() -> tuple[str | None, float | None]:
    """(ActiveState, 시작 시각 unix). 읽지 못하면 (None, None)."""
    raw = _systemctl("-p", "ActiveState", "-p", "ActiveEnterTimestamp", "--timestamp=unix") or ""
    vals = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    ts = vals.get("ActiveEnterTimestamp", "").lstrip("@")
    return vals.get("ActiveState"), float(ts) if ts.replace(".", "", 1).isdigit() else None


def cli_version(cli: str, env: dict[str, str]) -> str:
    try:
        r = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=20,
                           env={**os.environ, **({"PATH": env["PATH"]} if env.get("PATH") else {})})
        return (r.stdout or r.stderr).strip().splitlines()[0] if r.returncode == 0 else "실행 실패"
    except (OSError, subprocess.SubprocessError, IndexError):
        return "찾지 못함"


def merged_env(env_file: Path, svc: dict[str, str]) -> dict[str, str]:
    """운영 서버가 보게 될 값: 서비스 환경 + (그 이름이 없을 때) .env."""
    return {**parse_dotenv(env_file), **svc}


# ---------------------------------------------------------------- 명령
def cmd_check(env_file: Path) -> int:
    svc = service_env()
    env = merged_env(env_file, svc)
    file_vals = parse_dotenv(env_file)
    mode = ca.auth_mode(env)
    print("운영 서버 인증 경로:", "API 키(DILIGENT_OPENAI_API_KEY)" if mode == ca.API_KEY else "구독 로그인(~/.codex, ChatGPT 계정)")
    if not env_file.exists():
        print(f"  .env: {env_file} 없음")
    else:
        perm = oct(env_file.resolve().stat().st_mode & 0o777)[2:]
        has = "있음" if file_vals.get(KEY) else "없음"
        shape = "" if not file_vals.get(KEY) else (" · 형식 맞음" if KEY_RE.match(file_vals[KEY]) else " · 형식이 API 키 같지 않음")
        print(f"  .env: {env_file} (권한 {perm}{'' if perm == '600' else ', 600 권장'}) · {KEY} {has}{shape}"
              f" · {ca.AUTH_ENV}={file_vals.get(ca.AUTH_ENV) or '없음'}")
    over = [n for n in (KEY, ca.AUTH_ENV) if n in svc]
    if over:
        print(f"  서비스 환경(systemd)이 정한 인증 변수: {', '.join(over)} (.env 보다 앞선다)"
              + (f" · {ca.AUTH_ENV}={svc[ca.AUTH_ENV]}" if ca.AUTH_ENV in svc else ""))
    home = ca.api_home(env)
    if mode == ca.API_KEY:
        if home.is_dir():
            perm = oct(home.stat().st_mode & 0o777)[2:]
            login = "있음(쓰지 않는다: forced_login_method=api)" if (home / "auth.json").exists() else "없음"
            print(f"  Codex 전용 폴더(CODEX_HOME): {home} (권한 {perm}, 로그인 파일 {login})")
        else:
            print(f"  Codex 전용 폴더(CODEX_HOME): {home} (첫 실행 때 권한 700으로 만든다)")
    cli = env.get("DILIGENT_CODEX_CLI") or shutil.which("codex") or "codex"
    print(f"  Codex CLI: {cli} ({cli_version(cli, env)})")
    if RELEASE_MARK.exists():
        ok = KEY in RELEASE_MARK.read_text(encoding="utf-8")
        print("  배포 폴더 코드:", "API 키 경로 있음" if ok else "API 키 경로 없음 → python3 scripts/make_release.py")
    else:
        print("  배포 폴더 코드: deploy/release 없음 → python3 scripts/make_release.py")
    state, started = service_started()
    if state is None:
        print("  운영 서버: 상태를 읽지 못함(systemctl --user show diligent)")
    else:
        when = datetime.fromtimestamp(started).strftime("%Y-%m-%d %H:%M") if started else "?"
        stale = env_file.exists() and started is not None and env_file.resolve().stat().st_mtime > started
        print(f"  운영 서버: {STATES.get(state, state)}(시작 {when})"
              + (" · .env 를 그 뒤에 고쳤다 → systemctl --user restart diligent" if stale else " · 지금 .env 가 반영돼 있다"))
    caps = " · ".join(f"{label} {env.get(name) or default}{unit}{'' if env.get(name) else '(기본)'}"
                      for name, default, label, unit in LIMITS)
    print("  공개 실행 한도:", caps, "(권장값: docs/codex_backend.md 8절)")
    return 0


def cmd_enable(env_file: Path) -> int:
    key = read_key()
    if not KEY_RE.match(key):
        print("API 키 형식이 아닙니다(sk- 로 시작하고 영문·숫자·-·_ 로 된 20자 이상). .env 는 바꾸지 않았습니다.", file=sys.stderr)
        return 2
    path = write_key(env_file, key)
    print(f"{KEY} 를 {path} 에 적었습니다(권한 600, 키 값은 출력하지 않음).")
    print(next_steps(True))
    return 0


def cmd_disable(env_file: Path) -> int:
    if not parse_dotenv(env_file).get(KEY):
        print(f"{env_file} 에 {KEY} 가 없습니다. 이미 구독 로그인 경로입니다.")
        return 0
    path = write_key(env_file, None)
    print(f"{KEY} 를 {path} 에서 지웠습니다. 다시 시작하면 구독 로그인(~/.codex)으로 돕니다.")
    print(next_steps(False))
    return 0


async def _probe(env_file: Path) -> int:
    env = merged_env(env_file, service_env())
    for name in (KEY, ca.AUTH_ENV):  # 인증은 고른 .env 와 서비스 환경 값만 쓴다(셸·저장소 .env 의 값이 섞이지 않게)
        if env.get(name):
            os.environ[name] = env[name]
        else:
            os.environ.pop(name, None)
    for name in PROBE_KEYS:
        if env.get(name):
            os.environ[name] = env[name]
    if ca.auth_mode() != ca.API_KEY:
        print("API 키 경로가 아니라서 요청을 보내지 않았습니다(구독 로그인으로는 확인하지 않습니다). 먼저 enable 하세요.")
        return 1
    from diligent import codex_backend as cb
    from diligent import pricing

    key = os.environ.get(KEY) or ""
    redact = (lambda t: t.replace(key, "<키>")) if key else (lambda t: t)
    model, cli = cb.default_model(), ca.codex_cli()
    child = cb.child_env()
    with cb.exec_dir(ca.api_home().parent) as work:
        argv = cb.codex_argv(cli, work, model=model, effort="low", developer="Reply with the single word OK.", mcp_args=[])
        run = await cb.run_codex(argv, "Reply with OK.\n", cwd=work, env=child, timeout=180, on_event=lambda e: None)
    print(f"모델 {model} · CODEX_HOME={child.get('CODEX_HOME')} (공용 ~/.codex 는 쓰지 않음) · {run.duration_ms / 1000:.1f}초")
    failed = next((e for e in run.events if e.get("type") == "turn.failed"), None)
    if run.timed_out or failed is not None or run.returncode not in (0, None):
        why = ("시간 초과" if run.timed_out else cb._error_message(failed.get("error")) if failed else "") or next(
            (cb._error_message(e) for e in reversed(run.events) if e.get("type") == "error"), "") or run.stderr.strip()[-300:]
        print("확인 실패:", redact(cb.explain_failure(why or "사유 없음")))
        return 1
    usage = next((e.get("usage") or {} for e in run.events if e.get("type") == "turn.completed"), {})
    answer = next((str((e.get("item") or {}).get("text") or "") for e in run.events if e.get("type") == "item.completed"
                   and (e.get("item") or {}).get("type") == "agent_message"), "")
    est = pricing.estimate([{"cost_basis": "api_key", "model": model, **usage}])
    cost = f", API 정가 환산 약 ${est['usd']:.4f}" if est.get("usd") is not None else ""
    print(f"확인됨: API 키로 답을 받았습니다(답 {answer[:20]!r}, 입력 {usage.get('input_tokens')}토큰, "
          f"출력 {usage.get('output_tokens')}토큰{cost}).")
    notes = [str((e.get("item") or {}).get("message") or "")[:200] for e in run.events
             if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "error"]
    for n in notes[:2]:
        print("  Codex 경고:", redact(n))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DiliGent 의 Codex 호출을 OpenAI API 키로 바꾸거나 되돌린다(키 값은 출력하지 않는다)")
    ap.add_argument("command", choices=("check", "enable", "disable", "probe"))
    ap.add_argument("--env-file", type=Path, default=ROOT / ".env", help="고칠 .env(기본: 저장소 루트의 .env)")
    a = ap.parse_args(argv)
    env_file = a.env_file.absolute()
    os.chdir(ROOT)  # 상대 경로 기본값(data/agent_cwd)을 저장소 기준으로. 운영 서버의 배포 폴더도 같은 data 를 링크로 쓴다
    if a.command == "check":
        return cmd_check(env_file)
    if a.command == "enable":
        return cmd_enable(env_file)
    if a.command == "disable":
        return cmd_disable(env_file)
    return asyncio.run(_probe(env_file))


if __name__ == "__main__":
    sys.exit(main())

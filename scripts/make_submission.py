"""본선 제출물 묶기: 저장소 코드 ZIP(git archive)과 제출 안내문을 만들고, .env 값이 어디에도 실리지 않았는지 검사한다.

- 코드 ZIP: 지정한 커밋(기본 HEAD)의 추적 파일만 묶는다(git archive). 실행 기록(runs/)·캐시·.env 는 추적하지 않으므로 들어가지 않는다.
  시연 실행(demo_runs/)과 평가 결과(docs/eval/)는 저장소에 있어 함께 들어간다.
- 검사: ZIP 안 모든 파일(Word·Excel 은 풀어서)에서 .env 의 값(비밀값, 접근 코드, 공개 주소의 호스트, 연락처 이메일·이름), 터널 주소,
  Tailscale 호스트 이름을 찾는다. 하나라도 나오면 ZIP 을 지우고 멈춘다. 검사 결과에는 값 대신 키 이름만 적는다.
- 제출 안내문: 데모 주소(접근 코드가 붙은 주소는 .env 에서 읽어 이 파일에만 적는다), GitHub 주소, 실행 확인 순서. 저장소에 올리지
  않는 deploy/preview/ 에 쓴다.

  .venv/bin/python scripts/make_submission.py                    # HEAD 로 deploy/preview/submission/ 에 만든다
  .venv/bin/python scripts/make_submission.py --ref finals --github https://github.com/<계정>/<저장소>
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import make_readonly_site as readonly  # noqa: E402 - .env 민감값 목록과 금지 낱말을 같은 규칙으로 쓴다

OUT = ROOT / "deploy" / "preview" / "submission"
SITE = "https://diligent-ai.vercel.app"
KST = timezone(timedelta(hours=9))
# 코드에는 설정 이름(DILIGENT_ORIGIN_SECRET 등)이 당연히 들어 있으므로 이름이 아니라 값만 찾는다: .env 의 값, 터널 주소, Tailscale 호스트
FORBIDDEN_WORDS = (b"trycloud" + b"flare.com",)  # 낱말을 둘로 나눠 적는다: 이 파일 자신이 검사에 걸리지 않게
TS_HOST = re.compile(rb"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def archive(ref: str) -> bytes:
    return subprocess.run(["git", "archive", "--format=zip", "--prefix=DiliGent/", ref], cwd=ROOT, check=True,
                          capture_output=True).stdout


def zip_leaks(blob: bytes, env_file: Path) -> list[str]:
    """ZIP 안에서 .env 값·금지 낱말이 나온 곳: "파일(키 이름)" 목록. 값 자체는 적지 않는다."""
    needles = {v.encode(): k for v, k in readonly.sensitive_values(env_file).items()}
    needles.update({w: w.decode() for w in FORBIDDEN_WORDS})
    out = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            data = z.read(info)
            parts = [(info.filename, data)]
            if info.filename.endswith((".docx", ".xlsx", ".pptx")) and zipfile.is_zipfile(io.BytesIO(data)):
                with zipfile.ZipFile(io.BytesIO(data)) as inner:
                    parts = [(f"{info.filename}/{n}", inner.read(n)) for n in inner.namelist()]
            for name, b in parts:
                for needle, key in needles.items():
                    if needle in b:
                        out.append(f"{name}({key})")
                if TS_HOST.search(b):
                    out.append(f"{name}(Tailscale 호스트)")
    return out


def env_value(env_file: Path, key: str) -> str | None:
    if not env_file.is_file():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def guide(sha: str, ref: str, github: str | None, demo_url: str, n_files: int) -> str:
    made = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    return f"""DiliGent 본선 제출 안내 ({made} 한국 시각 작성)

1. 데모 주소(필수)
   {demo_url}
   - 주소 끝의 접근 코드로 바로 열립니다. 코드 없이 열면 코드 입력 화면이 나옵니다.
   - 서버가 응답하지 않으면 저장된 시연 점검(운용사·펀드 점검 결과와 실행 기록)을 정적 사본으로 엽니다.

2. 실행 코드(필수)
   - GitHub: {github or '(제출할 저장소 주소를 적는다)'}
   - 코드 ZIP: DiliGent_code_{sha[:7]}.zip ({ref} 의 커밋 {sha[:7]}, 추적 파일 {n_files}개)
   - 실행 확인 순서(README 첫머리 '5분 안에 확인'과 같다):
       uv sync
       uv run pytest                      # 모델·네트워크 없이 도는 단위 테스트
       uv run python -m diligent.serve    # 화면: http://127.0.0.1:8767 (저장된 시연 점검이 열린다)
     에이전트를 실제로 돌리려면 Codex CLI 로그인(기본, GPT) 또는 Claude Code(DILIGENT_BACKEND=claude)와
     .env 의 SEC_USER_AGENT(연락처)가 필요합니다(README '빠른 시작').

3. 발표 자료(필수): PDF
4. 시연 영상(선택): 유튜브 링크

검사: 코드 ZIP 안에 .env 의 값(비밀값, 접근 코드, 서버 주소, 연락처)이 없음을 확인했습니다(scripts/make_submission.py).
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--github", default=None, help="제출할 GitHub 저장소 주소(안내문에만 적는다)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--env", type=Path, default=ROOT / ".env")
    args = ap.parse_args(argv)
    sha = git("rev-parse", args.ref)
    if git("status", "--porcelain", "--untracked-files=no"):
        print("참고: 커밋하지 않은 변경이 있습니다. ZIP 에는 커밋된 내용만 들어갑니다.", file=sys.stderr)
    blob = archive(sha)
    leaks = zip_leaks(blob, args.env)
    if leaks:
        print("코드 ZIP 에 실리면 안 되는 값이 있어 만들지 않았습니다: " + ", ".join(sorted(set(leaks))), file=sys.stderr)
        return 1
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        n_files = sum(1 for i in z.infolist() if not i.is_dir())
    args.out.mkdir(parents=True, exist_ok=True)
    zpath = args.out / f"DiliGent_code_{sha[:7]}.zip"
    zpath.write_bytes(blob)
    token = env_value(args.env, "DILIGENT_ACCESS_TOKEN")
    demo = f"{SITE}/?k={token}" if token else SITE
    (args.out / "본선_제출_안내.txt").write_text(guide(sha, args.ref, args.github, demo, n_files), encoding="utf-8")
    print(f"코드 ZIP: {zpath} ({len(blob) / 1e6:.1f}MB, 파일 {n_files}개), 안내문: {args.out / '본선_제출_안내.txt'}, 검사: 통과")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

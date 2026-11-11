"""읽기 전용 시연 사이트(정적 사본)를 만든다. 기획서 PDF에 넣을 시연 주소용이다(그 PDF는 다른 참가자도 받는다).

- 저장된 실행(demo_runs/)만 보여 준다. 새 실행, 모델 호출, SEC 조회가 없고 이 서버에도 기대지 않는다.
- web/ 를 그대로 복사하고 index.html 에만 window.DILIGENT_READONLY = true 를 넣는다. 화면은 그 표시를 보고 새 점검,
  운용사·펀드 찾기, 운용사 현황, 일괄 다시 점검, 담당자 검토 저장을 숨기고 안내 띠를 단다(web/assets/js/mode.js).
- 화면이 실행 기록을 둘러보며 부르는 API 응답을 서버 코드의 함수(diligent/server.py, diligent/report.py)로 미리 만들어
  data/ 아래 정적 파일로 둔다(서버를 띄우거나 부르지 않는다).
    GET /api/runs                        → data/runs.json             실행 목록(demo_runs 만)
    GET /api/runs/<id>                   → data/runs/<id>.json        실행 문서(조사 과정 다시 보기도 이 문서의 기록을 쓴다).
                                                                       지난 점검을 열 수 있는지(available)는 이 사본에 든 실행으로 정한다
    GET /api/runs/<id>/events            → data/runs/<id>/events.txt  실행 기록 스트림(text/event-stream, 끝에 end)
    GET /api/runs/<id>/export.docx|xlsx  → data/runs/<id>/export.*    점검 메모(Word)·표(Excel) 내려받기
- vercel.json 은 위 경로를 그 파일로 돌리고(rewrites) 스트림 형식과 내려받기 파일 이름을 머리글로 붙인다(headers).
  외부 서버 주소는 넣지 않는다. 다 만든 뒤 .env 의 값(비밀값, 공개 주소, 연락처)이 어느 파일에도 없는지 검사한다.

  .venv/bin/python scripts/make_readonly_site.py                # deploy/readonly_site/ 를 새로 만든다(저장소에 올리지 않는다)
  .venv/bin/python scripts/make_readonly_site.py --serve 8791   # 만든 폴더를 vercel.json 규칙 그대로 로컬에서 띄운다(확인용)

배포는 이 스크립트가 하지 않는다. 폴더 안의 .vercel(프로젝트 연결 정보)은 다시 만들 때도 지우지 않는다.
"""

from __future__ import annotations

import argparse
import copy
import json
import mimetypes
import re
import shutil
import sys
import tempfile
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DEMO_RUNS = ROOT / "demo_runs"
OUT = ROOT / "deploy" / "readonly_site"
ENV_FILE = ROOT / ".env"

FLAG = "<script>window.DILIGENT_READONLY = true;</script>"
EXPORT_KINDS = ("docx", "xlsx")
KEEP = {".vercel"}  # 다시 만들 때 남겨 두는 것(Vercel 프로젝트 연결 정보)
RUN_ID = re.compile(r"[A-Za-z0-9_-]+")  # 화면의 주소 규칙(web/assets/js/routes.js)과 같은 글자만
# 어느 파일에도 있으면 안 되는 낱말(.env 의 값과 함께 검사한다)
FORBIDDEN = (".ts.net", "x-origin-secret", "DILIGENT_ORIGIN_SECRET", "DILIGENT_PUBLIC_BASE_URL")

REWRITES = [
    {"source": "/api/runs", "destination": "/data/runs.json"},
    {"source": "/api/runs/:id", "destination": "/data/runs/:id.json"},
    {"source": "/api/runs/:id/events", "destination": "/data/runs/:id/events.txt"},
    *({"source": f"/api/runs/:id/export.{k}", "destination": f"/data/runs/:id/export.{k}"} for k in EXPORT_KINDS),
]


# ---------------------------------------------------------------- 만들기
def _dumps(obj) -> str:
    # 서버(FastAPI JSONResponse)처럼 NaN 을 허용하지 않는다: 브라우저가 읽지 못하는 JSON 을 내보내지 않게
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def event_stream(events: list) -> str:
    """GET /api/runs/<id>/events 가 끝난 실행에 보내는 본문과 같은 글(diligent/server.py 의 stream)."""
    lines = [f"id: {i}\ndata: {json.dumps(e, ensure_ascii=False, default=str)}\n\n" for i, e in enumerate(events)]
    return "".join(lines) + "event: end\ndata: {}\n\n"


def load_runs(demo_dir: Path) -> list[tuple[str, dict]]:
    """시연 실행을 서버의 실행 목록과 같은 순서(파일 이름 역순)로 읽는다. 읽지 못하는 파일이 있으면 멈춘다(깨진 사본을 내보내지 않게)."""
    out = []
    for p in sorted(demo_dir.glob("*.json"), reverse=True):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            run_id = doc["result"]["run_id"]
        except (ValueError, KeyError, TypeError) as e:
            raise SystemExit(f"{p.name}: 실행 결과로 읽지 못했습니다({e})") from None
        if run_id != p.stem or not RUN_ID.fullmatch(run_id):
            raise SystemExit(f"{p.name}: 파일 이름과 실행 번호({run_id})가 다르거나 주소에 쓸 수 없는 글자가 있습니다")
        out.append((run_id, doc))
    if not out:
        raise SystemExit(f"{demo_dir} 에 시연 실행이 없습니다")
    return out


def _check_out(out: Path) -> Path:
    """출력 폴더로 써도 되는 곳인지(저장소 자체·그 윗폴더·화면·시연 실행 폴더와 그 안은 안 된다)."""
    out = out.resolve()
    banned = (WEB.resolve(), DEMO_RUNS.resolve())
    if out == ROOT or ROOT.is_relative_to(out) or any(out == b or out.is_relative_to(b) for b in banned):
        raise SystemExit(f"출력 폴더로 쓸 수 없는 곳입니다: {out}")
    return out


def _replace(out: Path, new: Path) -> None:
    """다 만든 new 의 내용으로 out 을 바꾼다(.vercel 은 남긴다). out 이 이 스크립트가 만든 폴더가 아니면 손대지 않는다."""
    out.mkdir(parents=True, exist_ok=True)
    old = [p for p in out.iterdir() if p.name not in KEEP]
    if old and not ((out / "vercel.json").is_file() and (out / "data" / "runs.json").is_file()):
        raise SystemExit(f"{out} 가 비어 있지 않고 이 스크립트가 만든 폴더로 보이지 않습니다. 다른 폴더를 고르십시오.")
    for p in old:
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    for p in new.iterdir():
        shutil.move(str(p), str(out / p.name))


def _write_site(site: Path, runs: list[tuple[str, dict]], web_dir: Path) -> None:
    from diligent import report
    from diligent.server import _fill_legacy_fields, _list_item, _mark_previous_review

    published = {run_id for run_id, _doc in runs}  # 지난 점검 링크는 이 사본에 든 실행일 때만 연다(없으면 화면이 '보관됨'으로 적는다)

    index = (web_dir / "index.html").read_text(encoding="utf-8")
    anchor = '<script type="module"'
    if anchor not in index:
        raise SystemExit("web/index.html 에서 화면 스크립트 자리를 찾지 못했습니다")
    shutil.copytree(web_dir, site, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
    (site / "index.html").write_text(index.replace(anchor, FLAG + "\n" + anchor, 1), encoding="utf-8")

    data = site / "data" / "runs"
    data.mkdir(parents=True)
    listing, dispositions = [], {}
    for run_id, doc in runs:
        listing.append(_list_item(doc, True))  # 시연 실행이므로 demo=True(서버의 GET /api/runs 와 같은 항목)
        served = _mark_previous_review(_fill_legacy_fields(copy.deepcopy(doc)), published.__contains__)
        (data / f"{run_id}.json").write_text(_dumps(served), encoding="utf-8")
        own = data / run_id
        own.mkdir()
        (own / "events.txt").write_text(event_stream(doc.get("events") or []), encoding="utf-8")
        for kind in EXPORT_KINDS:  # 서버의 내려받기(_export)처럼 저장된 문서를 그대로 넘긴다
            body, name, fallback, _media = report.export(copy.deepcopy(doc), kind)
            (own / f"export.{kind}").write_bytes(body)
            dispositions[(run_id, kind)] = report.content_disposition(name, fallback)
    (site / "data" / "runs.json").write_text(_dumps(listing), encoding="utf-8")
    (site / "vercel.json").write_text(json.dumps(vercel_config(dispositions), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build(out: Path = OUT, demo_dir: Path = DEMO_RUNS, web_dir: Path = WEB, *, env_file: Path | None = ENV_FILE) -> dict:
    """사이트를 out 에 새로 만든다. 옆의 임시 폴더에 다 만들고 비밀값 검사를 통과한 뒤에만 out 을 바꾼다(실패하면 out 은 그대로).
    반환: {"runs": 실행 수, "files": 파일 수, "bytes": 전체 크기}."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    out = _check_out(out)
    runs = load_runs(demo_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        _write_site(tmp, runs, web_dir)
        leaks = find_leaks(tmp, env_file)
        if leaks:
            raise SystemExit("사이트에 실리면 안 되는 값이 들어 있어 만들지 않았습니다: " + ", ".join(leaks))
        _replace(out, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    files = [p for p in out.rglob("*") if p.is_file() and p.relative_to(out).parts[0] not in KEEP]
    return {"runs": len(runs), "files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def vercel_config(dispositions: dict[tuple[str, str], str]) -> dict:
    """정적 파일만으로 도는 설정. 외부 주소가 없다. dispositions: (실행 번호, 종류) → Content-Disposition 값."""
    headers = [{"source": "/api/runs/:id/events",
                "headers": [{"key": "Content-Type", "value": "text/event-stream; charset=utf-8"},
                            {"key": "Cache-Control", "value": "no-cache"}]}]
    headers += [{"source": f"/api/runs/{run_id}/export.{kind}", "headers": [{"key": "Content-Disposition", "value": value}]}
                for (run_id, kind), value in sorted(dispositions.items())]
    return {"framework": None, "rewrites": REWRITES, "headers": headers}


# ---------------------------------------------------------------- 비밀값 검사
def sensitive_values(env_file: Path | None) -> dict[str, str]:
    """.env 에서 사이트에 실리면 안 되는 값: 8자 이상인 값 전체, 그 안의 URL 호스트와 이메일, 이메일을 뺀 나머지(이름). 반환: 값 → 키."""
    found: dict[str, str] = {}
    if not env_file or not env_file.is_file():
        return found
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = (s.strip() for s in line.split("=", 1))
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        parts = [val, *re.findall(r"https?://([^/:\s]+)", val), *re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", val),
                 " ".join(w for w in val.split() if "@" not in w)]
        for p in parts:
            if len(p) >= 8:
                found.setdefault(p, key)
    return found


def _contents(path: Path):
    """파일의 바이트. Word·Excel 파일은 압축을 풀어 안의 문서마다 따로 낸다."""
    if path.suffix in (".docx", ".xlsx") and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                yield f"{path.name}:{name}", z.read(name)
    else:
        yield path.name, path.read_bytes()


def find_leaks(site: Path, env_file: Path | None = ENV_FILE) -> list[str]:
    """사이트 안에서 .env 의 값이나 금지 낱말이 나온 곳. 반환: "파일 경로(키 이름)" 목록(값 자체는 적지 않는다)."""
    needles = {v.encode(): k for v, k in sensitive_values(env_file).items()}
    needles.update({w.encode(): w for w in FORBIDDEN})
    leaks = []
    for path in sorted(p for p in site.rglob("*") if p.is_file()):
        rel = path.relative_to(site)
        if rel.parts[0] in KEEP:
            continue
        for label, blob in _contents(path):
            for needle, key in needles.items():
                if needle in blob:
                    leaks.append(f"{rel.parent / label}({key})")
    return leaks


# ---------------------------------------------------------------- 로컬 확인용 서버
_PARAM = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")


def compile_source(source: str) -> re.Pattern:
    """vercel.json 의 source(이 사이트가 쓰는 꼴: 글자 그대로 + :이름 한 마디)를 정규식으로. 다른 문법은 흉내 내지 않고 거절한다."""
    if any(c in source for c in "()*?+{}"):
        raise ValueError(f"이 로컬 서버가 흉내 내지 않는 경로 문법입니다: {source}")
    out, pos = [], 0
    for m in _PARAM.finditer(source):
        out.append(re.escape(source[pos:m.start()]))
        out.append(f"(?P<{m.group(1)}>[^/]+)")
        pos = m.end()
    out.append(re.escape(source[pos:]))
    return re.compile("".join(out))


def resolve(site: Path, config: dict, path: str) -> tuple[Path | None, list[tuple[str, str]]]:
    """Vercel 이 정적 사이트에서 하는 대로: 파일이 있으면 그 파일, 없으면 rewrites 를 차례로 본다. 머리글은 들어온 경로로 고른다.
    반환: (보낼 파일 또는 None, 붙일 머리글 목록)."""
    root = site.resolve()

    def file_for(p: str) -> Path | None:
        f = (root / p.lstrip("/")).resolve()
        if f != root and not f.is_relative_to(root):
            return None
        if f.is_dir():
            f = f / "index.html"
        return f if f.is_file() else None

    target = file_for(path)
    if target is None:
        for rule in config.get("rewrites", []):
            m = compile_source(rule["source"]).fullmatch(path)
            if m:
                target = file_for(_PARAM.sub(lambda g: m.group(g.group(1)), rule["destination"]))
                break
    extra = [(h["key"], h["value"]) for rule in config.get("headers", []) if compile_source(rule["source"]).fullmatch(path)
             for h in rule["headers"]]
    return target, extra


TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
         ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8",
         ".md": "text/markdown; charset=utf-8",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def serve(site: Path, port: int, host: str = "127.0.0.1") -> None:
    """만든 사이트를 vercel.json 의 rewrites·headers 를 적용해 띄운다. GET·HEAD 만 받고 나머지는 405(정적 사이트처럼)."""
    config = json.loads((site / "vercel.json").read_text(encoding="utf-8"))

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: bool) -> None:
            path = unquote(urlsplit(self.path).path)
            target, extra = resolve(site, config, path)
            if target is None:  # 없는 경로: Vercel 처럼 404(설정의 머리글은 붙이지 않는다)
                status, payload, headers = 404, b"404: NOT_FOUND\n", [("Content-Type", "text/plain; charset=utf-8")]
            else:
                ctype = TYPES.get(target.suffix) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                status, payload = 200, target.read_bytes()
                names = {k.lower() for k, _ in extra}
                headers = [("Content-Type", ctype)] if "content-type" not in names else []
                headers += extra
            self.send_response(status)
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if body:
                self.wfile.write(payload)

        def do_GET(self):  # noqa: N802
            self._send(True)

        def do_HEAD(self):  # noqa: N802
            self._send(False)

        def _refuse(self):
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_PUT = do_PATCH = do_DELETE = _refuse  # noqa: N815

    server = ThreadingHTTPServer((host, port), Handler)
    print(f"http://{host}:{port}/  ({site}, vercel.json 규칙 적용, Ctrl+C 로 끝)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="저장된 시연 실행만 보여 주는 읽기 전용 정적 사이트를 만든다(배포는 하지 않는다).")
    ap.add_argument("--out", type=Path, default=OUT, help=f"만들 폴더(기본 {OUT.relative_to(ROOT)})")
    ap.add_argument("--serve", type=int, metavar="PORT", help="만들지 않고, 만들어 둔 폴더를 vercel.json 규칙대로 이 포트에 띄운다")
    args = ap.parse_args(argv)
    if args.serve:
        if not (args.out / "vercel.json").is_file():
            raise SystemExit(f"{args.out} 에 사이트가 없습니다. 먼저 이 스크립트를 --serve 없이 실행하십시오.")
        serve(args.out, args.serve)
        return 0
    s = build(args.out)
    print(f"{args.out}: 시연 실행 {s['runs']}건, 파일 {s['files']}개, {s['bytes'] / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

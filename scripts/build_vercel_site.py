"""Vercel 에 올릴 화면 폴더(deploy/vercel_site/)를 만든다. 배포는 scripts/deploy_vercel.sh 가 이 스크립트를 부른 뒤에 한다.

- 화면 폴더(web/, 운영 배포는 deploy/release/web)를 복사한다.
- 끝난 실행(완료 · 실데이터 · 숫자 대조 통과)마다 정적 사본을 둔다. 화면은 실행을 열 때 사본을 먼저 읽고, 없으면(배포 뒤의 새 실행,
  진행 중인 실행, 가상 데이터 실행) 서버 API 로 간다(web/assets/js/runload.js). 사본은 첫 화면에 필요한 것만 담고 무거운 부분은
  나눠 둔다(diligent/snapshot.py):
    data/runs/<id>.json            첫 화면(브리프)용 가벼운 문서. 서버의 GET /api/runs/<id> 와 같은 문서에서 도구 입출력과 근거 표시를 옮겼다
    data/runs/<id>/events.json     실행 기록 전체(조사 과정 탭)
    data/runs/<id>/evidence.json   옮긴 근거 표시(근거 서랍, 근거 자료 탭)
    data/runs-list.json            내보낸 실행의 목록 줄(서버 GET /api/runs?versions=1 과 같은 모양). 서버·터널이 응답하지 않을 때
                                   화면이 이 목록으로 시연용 점검을 보여 준다(web/assets/js/api.js listRuns)
  실행 문서는 서버와 같은 순서(runs/ 다음 demo_runs/)로 찾고, 서버가 읽을 때 붙이는 값(예전 근거 종류, 지난 점검을 열 수 있는지)도
  같은 함수로 붙인다. 모델 계정의 요금제 한도 원값은 싣지 않는다(snapshot.public_copy).
  사본은 접근 코드 없이 받을 수 있는 정적 파일이다. 그래서 시연용으로 고정한 실행(demo_runs/)만 내보내고, index.html 에는 그 번호만
  싣는다(<meta name="dg-snapshot-ids">: 화면이 사본 없는 실행에서 404 를 내지 않게). 전체 실행 목록은 접근 코드를 보는 서버 API 로만.
- index.html 에 넣는 것: <meta name="dg-snapshots">(화면이 사본을 찾을지), <meta name="dg-showcase">(소개 화면이 실행 목록을
  기다리지 않고 먼저 읽을 시연용 실행 하나), 화면 모듈 전부의 <link rel="modulepreload">(app.js 에서 import 를 따라가 만든다.
  모듈을 추가·삭제해도 목록이 어긋나지 않는다).
- vercel.json: deploy/vercel.template.json 의 백엔드 주소 자리에 주소를 넣는다(--backend-from-env 면 .env 의 DILIGENT_PUBLIC_BASE_URL.
  값은 출력하지 않는다).
- 다 만든 뒤 .env 의 값(비밀값, 접근 코드, 공개 주소, 연락처)이 어느 파일에도 없는지 검사한다(vercel.json 은 백엔드 주소만 허용).
  옆의 임시 폴더에 다 만들고 검사를 통과한 뒤에만 출력 폴더를 바꾼다. 출력 폴더의 .vercel(프로젝트 연결)과 .gitignore 는 남긴다.

  .venv/bin/python scripts/build_vercel_site.py --backend-from-env                       # 배포용(deploy_vercel.sh 가 부른다)
  .venv/bin/python scripts/build_vercel_site.py --out /tmp/site --backend http://127.0.0.1:8770   # 확인용
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
OUT = ROOT / "deploy" / "vercel_site"
TEMPLATE = ROOT / "deploy" / "vercel.template.json"
ENV_FILE = ROOT / ".env"
RUN_DIRS = (ROOT / "runs", ROOT / "demo_runs")  # 서버(diligent/server.py 의 _path)가 찾는 순서
SNAP_BASE = "/data/runs/"
RUNS_LIST = "/data/runs-list.json"  # 서버에 닿지 못할 때 화면이 쓰는 시연용 실행 목록
ENTRY = "assets/js/app.js"  # index.html 의 <script type="module" src=…>
KEEP = {".vercel", ".gitignore"}  # 다시 만들 때 남겨 두는 것
VERCELIGNORE = ".env*\n.gitignore\n.vercel\n"
BACKEND_KEY = "DILIGENT_PUBLIC_BASE_URL"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import make_readonly_site as readonly  # noqa: E402  (비밀값 검사·JSON 쓰기를 같은 규칙으로)

from diligent import snapshot  # noqa: E402


# ---------------------------------------------------------------- 실행 사본
def eligible(doc) -> bool:
    """정적 사본으로 내보낼 수 있는 실행: 완료, 실데이터(가상 데이터 아님), 숫자 대조 통과. 여기에 더해 export_runs 는
    시연용 폴더(demo_runs/)에 있는 실행만 내보낸다."""
    r = doc.get("result") if isinstance(doc, dict) else None
    return (isinstance(r, dict) and r.get("status") == "completed" and not (r.get("source") or {}).get("synthetic")
            and (r.get("grounding") or {}).get("pass") is True)


def find_runs(dirs=RUN_DIRS) -> dict[str, Path]:
    """실행 번호 → 서버가 읽는 파일. 같은 번호가 여러 폴더에 있으면 앞의 폴더(runs/)의 것(서버의 _path 와 같다)."""
    out: dict[str, Path] = {}
    for d in dirs:
        for p in sorted(Path(d).glob("*.json")) if Path(d).is_dir() else []:
            if readonly.RUN_ID.fullmatch(p.stem):
                out.setdefault(p.stem, p)
    return out


RECOMMENDATIONS = {"MAINTAIN", "WATCH", "REVIEW"}  # web/assets/js/labels.js 의 RECOMMENDATION


def showcase_hint(items: list[dict]) -> str | None:
    """소개 화면이 보여 줄 실행(web/assets/js/views/home.js 의 pickShowcase 와 같은 규칙)을 시연용 실행 가운데서 미리 고른다.
    소개 화면은 실행 목록(서버 API)이 오기 전에 이 실행의 사본부터 읽고, 목록이 오면 목록으로 다시 고른다. 시연용 실행(demo_runs/)은
    배포할 때만 바뀌므로 목록으로 고른 것과 같다. 기준일은 실행 기록의 날짜(서버 시간대)로 센다. 고를 것이 없으면 None."""
    def ref_date(r):
        a = str(r.get("as_of") or "")
        return a[:10] if re.match(r"\d{4}-\d{2}-\d{2}", a) else str(r.get("created_at") or "")[:10]

    def run_time(r):
        try:
            return datetime.fromisoformat(str(r.get("created_at"))).timestamp()
        except ValueError:
            return 0.0

    ok = [r for r in items if r.get("demo") and not r.get("synthetic") and r.get("status") == "completed"
          and r.get("recommendation") in RECOMMENDATIONS]
    ordered = sorted(ok, key=lambda r: (ref_date(r), run_time(r)), reverse=True)
    pick = next((r for r in ordered if (r.get("mode") or "manager") == "manager"), ordered[0] if ordered else None)
    return pick["run_id"] if pick else None


def export_runs(site: Path, dirs=RUN_DIRS, demo_dir: Path | None = None) -> tuple[list[str], str | None]:
    """정적 사본을 site/data/runs/ 에 쓴다. 반환: (내보낸 실행 번호(파일 이름 순), 소개 화면이 먼저 읽을 실행).
    demo_dir: 시연용 실행 폴더(서버의 DEMO_RUNS. 기본은 dirs 의 마지막)."""
    from diligent.server import _fill_legacy_fields, _list_item, _mark_previous_review

    demo_dir = Path(demo_dir or list(dirs)[-1])
    paths = find_runs(dirs)
    exported, items = [], []
    for run_id, path in sorted(paths.items()):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # 쓰는 중이거나 깨진 파일: 서버도 열지 못한다
        if not eligible(doc) or doc["result"].get("run_id") != run_id:
            continue
        # 정적 사본은 접근 코드 없이도 열린다. 그래서 시연용으로 고정한 실행(demo_runs/)만 내보낸다. 방문자가 새로 돌린 점검
        # (선정 논리를 직접 적은 것 포함)은 사본을 만들지 않고 서버 API(접근 코드 필요)로만 연다.
        if not (demo_dir / f"{run_id}.json").exists():
            continue
        served = _mark_previous_review(_fill_legacy_fields(copy.deepcopy(doc)), paths.__contains__)
        light, bodies = snapshot.split(snapshot.public_copy(served), run_id=run_id, rev=snapshot.file_rev(path), base=SNAP_BASE)
        own = site / "data" / "runs"
        own.mkdir(parents=True, exist_ok=True)
        (own / f"{run_id}.json").write_text(readonly._dumps(light), encoding="utf-8")
        for name, body in bodies.items():
            (own / run_id).mkdir(exist_ok=True)
            (own / run_id / f"{name}.json").write_text(readonly._dumps(body), encoding="utf-8")
        exported.append(run_id)
        items.append({**_list_item(served, (demo_dir / f"{run_id}.json").exists()), "rev": snapshot.file_rev(path), "v": None})
    if items:  # 서버 목록과 같은 줄 모양에 판(rev)을 붙인다: 화면이 사본과 견줘 같으면 서버에 다시 묻지 않는다
        listed = sorted(items, key=lambda r: str(r.get("created_at") or ""), reverse=True)
        (site / RUNS_LIST.lstrip("/")).write_text(readonly._dumps(listed), encoding="utf-8")
    return exported, showcase_hint(items)


# ---------------------------------------------------------------- index.html
# 주소(#/runs/<id>, 예전 #run=<id>, 소개 화면이면 시연용 실행)의 정적 사본을 화면 모듈보다 먼저 받기 시작한다. 화면(runload.js)이 같은
# 주소를 fetch 하면 이 응답을 쓴다(as=fetch, crossorigin=anonymous 는 fetch() 의 기본 방식과 같다). 사본이 없으면 404 이고 화면은 API 로 간다.
EARLY_FETCH = ("<script>(function(){var h=location.hash,m=/^#(?:\\/runs\\/|run=)([\\w-]+)/.exec(h),"
               "id=m?m[1]:(!h||h==='#'||h==='#/')?SHOWCASE:null;if(!id||IDS.indexOf(id)<0)return;var l=document.createElement('link');"
               "l.rel='preload';l.as='fetch';l.crossOrigin='anonymous';l.href=BASE+id+'.json';document.head.appendChild(l);})();</script>")
_IMPORT =re.compile(r"""\b(?:import|export)\s*(?:[\w*{}\s,$]*?\bfrom\s*)?['"](\.{1,2}/[^'"]+)['"]""")


def module_graph(web_dir: Path, entry: str = ENTRY) -> list[str]:
    """entry 에서 정적 import·export … from 을 따라간 모듈 전부(entry 먼저, 너비 우선). 경로는 index.html 기준.
    가리키는 파일이 없으면 멈춘다(깨진 화면을 올리지 않게)."""
    root = web_dir.resolve()
    order, seen, queue = [], {entry}, [entry]
    while queue:
        rel = queue.pop(0)
        order.append(rel)
        src = (root / rel).read_text(encoding="utf-8")
        for spec in _IMPORT.findall(src):
            target = ((root / rel).parent / spec).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                raise SystemExit(f"{rel} 의 import {spec!r} 가 가리키는 파일이 없습니다")
            dep = target.relative_to(root).as_posix()
            if dep not in seen:
                seen.add(dep)
                queue.append(dep)
    return order


def prepare_index(html: str, modules: list[str], showcase: str | None = None, snapshot_ids: list[str] | None = None,
                  runs_list: str | None = None) -> str:
    """index.html 에 사본 표시(와 소개 화면이 먼저 읽을 실행), 사본을 먼저 받는 짧은 스크립트, modulepreload 목록을 넣는다(</head> 바로 앞).
    snapshot_ids: 사본이 있는 실행 번호(시연용으로 고정한 공개 실행뿐이다). 화면은 이 목록에 있는 실행만 사본을 찾는다.
    방문자가 돌린 점검을 열 때 없는 사본을 찾다가 404 를 내지 않게 한다.
    runs_list: 서버에 닿지 못할 때 화면이 쓸 시연용 실행 목록의 주소(<meta name="dg-runs-list">). 없으면 넣지 않는다."""
    ids = [i for i in (snapshot_ids or []) if readonly.RUN_ID.fullmatch(i)]
    if "</head>" not in html or f'src="{ENTRY}"' not in html:
        raise SystemExit("index.html 에서 </head> 나 화면 스크립트 자리를 찾지 못했습니다")
    showcase = showcase if showcase and readonly.RUN_ID.fullmatch(showcase) else None
    tags = [f'<meta name="dg-snapshots" content="{SNAP_BASE}">', f'<meta name="dg-snapshot-ids" content="{" ".join(ids)}">']
    if showcase:
        tags.append(f'<meta name="dg-showcase" content="{showcase}">')
    if runs_list:
        tags.append(f'<meta name="dg-runs-list" content="{runs_list}">')
    tags.append(EARLY_FETCH.replace("SHOWCASE", json.dumps(showcase)).replace("IDS", json.dumps(ids)).replace("BASE", json.dumps(SNAP_BASE)))
    tags += [f'<link rel="modulepreload" href="{m}">' for m in modules]
    return html.replace("</head>", "\n".join(tags) + "\n</head>", 1)


# ---------------------------------------------------------------- vercel.json · 비밀값 검사
def env_value(env_file: Path, key: str) -> str:
    for raw in env_file.read_text(encoding="utf-8").splitlines() if env_file.is_file() else []:
        line = raw.strip()
        if line.startswith(key + "="):
            val = line.split("=", 1)[1].strip()
            return val[1:-1] if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"" else val
    return ""


def vercel_config(backend: str) -> str:
    if not re.fullmatch(r"https?://[^\s\"'<>]+", backend):
        raise SystemExit("백엔드 주소가 http(s) 주소가 아닙니다")
    return TEMPLATE.read_text(encoding="utf-8").replace("__BACKEND_BASE__", backend.rstrip("/"))


def find_leaks(site: Path, env_file: Path | None, backend: str) -> list[str]:
    """사이트 안에서 .env 의 값이나 금지 낱말이 나온 곳(값은 적지 않는다). vercel.json 은 Vercel 이 쓰는 설정이라 백엔드 주소와
    비밀 헤더 이름은 들어 있어야 하고, 그 밖의 .env 값(비밀값, 접근 코드, 연락처)만 본다."""
    leaks = [x for x in readonly.find_leaks(site, env_file) if not x.startswith("vercel.json(")]
    config = (site / "vercel.json").read_bytes() if (site / "vercel.json").is_file() else b""
    allowed = {backend.rstrip("/"), *re.findall(r"https?://([^/:\s]+)", backend)}
    for value, key in readonly.sensitive_values(env_file).items():
        if key != BACKEND_KEY and value not in allowed and value.encode() in config:
            leaks.append(f"vercel.json({key})")
    return leaks


def _check_out(out: Path) -> Path:
    out = out.resolve()
    banned = [WEB.resolve(), *(d.resolve() for d in RUN_DIRS)]
    if out == ROOT or ROOT.is_relative_to(out) or any(out == b or out.is_relative_to(b) for b in banned):
        raise SystemExit(f"출력 폴더로 쓸 수 없는 곳입니다: {out}")
    return out


def _replace(out: Path, new: Path) -> None:
    """다 만든 new 의 내용으로 out 을 바꾼다(KEEP 은 남긴다). out 이 화면 폴더로 보이지 않으면 손대지 않는다."""
    out.mkdir(parents=True, exist_ok=True)
    old = [p for p in out.iterdir() if p.name not in KEEP]
    if old and not (out / "index.html").is_file():
        raise SystemExit(f"{out} 가 비어 있지 않고 화면 폴더로 보이지 않습니다. 다른 폴더를 고르십시오.")
    for p in old:
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    for p in new.iterdir():
        shutil.move(str(p), str(out / p.name))


def build(out: Path = OUT, *, web_dir: Path = WEB, backend: str, run_dirs=RUN_DIRS, env_file: Path | None = ENV_FILE) -> dict:
    """사이트를 out 에 새로 만든다. 반환: {"runs": 내보낸 실행 수, "modules": modulepreload 수, "files": 파일 수, "bytes": 전체 크기}."""
    out = _check_out(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        shutil.copytree(web_dir, tmp, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        if (tmp / "data").exists():
            raise SystemExit(f"{web_dir} 에 data/ 가 있습니다. 실행 사본 자리와 겹칩니다")
        modules = module_graph(tmp)
        exported, showcase = export_runs(tmp, run_dirs)
        index = tmp / "index.html"
        index.write_text(prepare_index(index.read_text(encoding="utf-8"), modules, showcase, exported,
                                       runs_list=RUNS_LIST if exported else None), encoding="utf-8")
        (tmp / "vercel.json").write_text(vercel_config(backend), encoding="utf-8")
        (tmp / ".vercelignore").write_text(VERCELIGNORE, encoding="utf-8")
        leaks = find_leaks(tmp, env_file, backend)
        if leaks:
            raise SystemExit("사이트에 실리면 안 되는 값이 들어 있어 만들지 않았습니다: " + ", ".join(leaks))
        _replace(out, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    files = [p for p in out.rglob("*") if p.is_file() and p.relative_to(out).parts[0] not in KEEP]
    return {"runs": len(exported), "modules": len(modules), "files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Vercel 에 올릴 화면 폴더를 만든다(배포는 하지 않는다).")
    ap.add_argument("--web", type=Path, default=WEB, help="화면 폴더(기본 web/, 운영 배포는 deploy/release/web)")
    ap.add_argument("--out", type=Path, default=OUT, help=f"만들 폴더(기본 {OUT.relative_to(ROOT)})")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--backend-from-env", action="store_true", help=f".env 의 {BACKEND_KEY} 를 /api 의 넘겨줄 곳으로 쓴다")
    src.add_argument("--backend", help="/api 를 넘겨줄 곳(확인용)")
    args = ap.parse_args(argv)
    backend = env_value(ENV_FILE, BACKEND_KEY) if args.backend_from_env else args.backend
    if not backend:
        raise SystemExit(f"{BACKEND_KEY} 이 .env 에 없습니다")
    s = build(args.out, web_dir=args.web, backend=backend)
    print(f"{args.out}: 실행 사본 {s['runs']}건, 모듈 미리 받기 {s['modules']}개, 파일 {s['files']}개, {s['bytes'] / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

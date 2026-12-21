"""여러 운용사 다시 점검(일괄 점검) 대기열.

- 담당자가 고른 운용사마다 최근 점검의 선정 논리·위탁 가이드라인·가정을 그대로 써서 최신 공시로 다시 점검한다.
  확정 가정으로 점검하는 기능(run.parse_confirmed·load_confirmed)이 없으면 선정 논리만 넘긴다(가정은 다시 분해).
- 최근 점검 이후 공시(13F·N-PORT 목록, Form ADV 제출일, 펀드의 투자설명서)가 바뀌지 않았으면 새로 돌리지 않고 '변경 없음 · 지난 점검
  유지'(상태 unchanged, run_id 는 지난 점검)로 끝낸다(diligent/reuse.py 의 공시 지문). 담당자가 '변경이 없어도 다시 점검'을 고르면
  (force, 로컬 주소에서만) 그대로 돌린다.
- 한 번에 한 곳씩 서버 안에서 차례로 돌린다. 다른 실행이 진행 중이면 끝날 때까지 기다린다(is_busy: DILIGENT_MAX_ACTIVE_RUNS).
- 상태는 실행 기록 폴더 아래 _batch/queue.json 에 저장한다. 서버가 다시 켜지면 대기 중인 점검은 이어서 돌리고,
  진행 중이던 점검은 '중단됨'으로 바꾼다. 같은 실행 기록 폴더를 쓰는 서버가 여럿이어도 파일 잠금으로 한 프로세스만 대기열을 돌리고,
  파일은 잠금 안에서 읽고-고치고-쓴다.
- DILIGENT_FAKE_BATCH=1 이면 모델·네트워크를 부르지 않는 가짜 실행기로 바꾼다(화면 점검용, 기본은 꺼짐).
"""

from __future__ import annotations

import asyncio
import copy
import fcntl
import json
import os
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

PUBLIC_REFUSAL = "공개 시연에서는 여러 운용사 일괄 점검을 막아 두었습니다."
INTERRUPTED = "서버가 다시 시작되면서 진행 중이던 점검이 중단됐습니다."
NOT_FOUND = "다시 점검할 최근 점검 기록을 찾지 못했습니다."
NO_THESIS = "최근 점검에 선정 논리가 없어 다시 점검할 수 없습니다."
NO_FUND = "최근 점검에 대상 펀드의 시리즈 ID가 없어 다시 점검할 수 없습니다."
FUND_PREP_FAILED = "펀드를 다시 점검할 준비를 하지 못했습니다"
START_FAILED = "점검을 시작하지 못했습니다."
RUN_FAILED = "점검이 중단됐습니다. 점검 기록에서 어디까지 진행됐는지 볼 수 있습니다."
RUN_INCOMPLETE = "요약 보고서를 내지 못하고 끝났습니다. 점검 기록에서 어디까지 진행됐는지 볼 수 있습니다."
ASSUMPTIONS_REJECTED = "지난 점검의 가정을 그대로 쓸 수 없어, 선정 논리에서 가정을 다시 나눠 점검합니다."
UNCHANGED = "변경 없음 · 지난 점검 유지"  # 최근 점검 이후 공시가 바뀌지 않아 새로 돌리지 않았다(reuse.UNCHANGED_NOTE 와 같은 말)
ACTIVE_STATES = ("queued", "running")
FINAL_STATES = ("done", "unchanged", "failed", "cancelled", "interrupted")
HISTORY = 200  # 파일에 남기는 끝난 점검 수


class BatchInputError(ValueError):
    """점검을 시작하기 전에 막힌 경우. 메시지는 담당자에게 그대로 보여 줄 수 있는 한국어 문장이다."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def public_job(job: dict) -> dict:
    """화면에 보낼 모양(내부 기록용 _detail 등은 뺀다)."""
    return {k: v for k, v in job.items() if not k.startswith("_")}


# ---------------------------------------------------------------- 저장(파일 잠금)
class QueueStore:
    """대기열 파일(JSON). 바꿀 때마다 잠금 안에서 읽고-고치고-쓴다(같은 폴더를 쓰는 서버가 둘이어도 서로 덮어쓰지 않게)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):  # 깨진 파일은 옆에 남겨 두고 빈 대기열로 시작한다
            try:
                self.path.replace(self.path.with_name(self.path.name + ".broken"))
            except OSError:
                pass
            return []
        jobs = data.get("jobs") if isinstance(data, dict) else None
        return [j for j in jobs or [] if isinstance(j, dict) and j.get("id")]

    def _write(self, jobs: list[dict]) -> None:
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"version": 1, "jobs": jobs}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self._locked():
            return self._read()

    def update(self, fn: Callable[[list[dict]], object]):
        with self._locked():
            jobs = self._read()
            out = fn(jobs)
            self._write(jobs)
            return out


class WorkerLock:
    """대기열을 돌리는 프로세스 하나만 쥐는 잠금. 프로세스가 끝나면 운영체제가 풀어 준다."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> bool:
        if self._fh is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None


# ---------------------------------------------------------------- 대기열
Runner = Callable[[dict, Callable[..., None]], "asyncio.Future[dict]"]


class BatchQueue:
    """일괄 점검 대기열. runner(job, on_start) 는 점검 하나를 끝까지 돌리고 {run_id, status, recommendation} 을 돌려준다.
    on_start(run_id, mode, note) 는 실행 번호가 정해지면 부른다(화면이 진행 중인 점검으로 바로 이동할 수 있게)."""

    def __init__(self, path: str | Path, runner: Runner, *, is_busy: Callable[[], bool] = lambda: False,
                 poll_s: float = 2.0, history: int = HISTORY):
        self.store = QueueStore(path)
        self.lock_path = Path(path).with_name("worker.lock")
        self.lock = WorkerLock(self.lock_path)
        self.runner = runner
        self.is_busy = is_busy
        self.poll_s = poll_s
        self.history = history
        self._task: asyncio.Task | None = None
        self.recover()

    def recover(self) -> int:
        """진행 중으로 남은 점검을 '중단됨'으로 바꾼다. 다른 프로세스가 대기열을 돌리는 중이면(잠금을 못 얻으면) 건드리지 않는다."""
        if not self.store.path.exists():
            return 0
        probe = WorkerLock(self.lock_path)
        if not probe.acquire():
            return 0
        try:
            def fix(jobs):
                n = 0
                for j in jobs:
                    if j.get("status") == "running":
                        j.update(status="interrupted", finished_at=_now(), error=INTERRUPTED)
                        n += 1
                return n
            return self.store.update(fix)
        finally:
            probe.release()

    def jobs(self) -> list[dict]:
        return self.store.read()

    def enqueue(self, seeds: list[dict]) -> tuple[list[dict], list[dict]]:
        """점검을 대기열 끝에 넣는다. 같은 운용사가 이미 대기·진행 중이면 넣지 않고 skipped 로 돌려준다."""
        batch_id = "b-" + uuid.uuid4().hex[:8]
        created: list[dict] = []
        skipped: list[dict] = []

        def add(jobs: list[dict]):
            busy = {j.get("key") for j in jobs if j.get("status") in ACTIVE_STATES}
            for s in seeds:
                if s["key"] in busy:
                    skipped.append({"key": s["key"], "manager": s.get("manager"), "reason": "이미 대기열에 있습니다."})
                    continue
                job = {"id": "j-" + uuid.uuid4().hex[:10], "batch_id": batch_id,
                       "key": s["key"], "manager": s.get("manager") or "", "synthetic": bool(s.get("synthetic")),
                       "from_run": s["from_run"], "assumptions": s.get("assumptions") or 0,
                       "mode": s.get("mode") or "thesis_only", "estimate_s": s.get("estimate_s"),
                       "target": s.get("target") or "manager",  # manager: 위탁운용사(13F), fund: 펀드·ETF(N-PORT)
                       "force": bool(s.get("force")),  # 공시가 바뀌지 않았어도 다시 점검(담당자가 고름)
                       "status": "queued", "run_id": None, "run_status": None, "recommendation": None,
                       "error": None, "note": None, "created_at": _now(), "started_at": None, "finished_at": None}
                jobs.append(job)
                created.append(job)
                busy.add(s["key"])
            final = [j for j in jobs if j.get("status") in FINAL_STATES]
            if len(final) > self.history:  # 끝난 점검은 최근 것만 남긴다
                drop = {id(j) for j in final[: len(final) - self.history]}
                jobs[:] = [j for j in jobs if id(j) not in drop]

        self.store.update(add)
        if created:
            self.ensure_worker()
        return created, skipped

    def cancel(self, job_id: str | None = None) -> int:
        """대기 중인 점검을 취소한다(job_id 가 없으면 전부). 진행 중인 점검은 취소하지 않는다. 취소한 수."""
        if not self.store.path.exists():
            return 0

        def fn(jobs):
            n = 0
            for j in jobs:
                if j.get("status") == "queued" and (job_id is None or j.get("id") == job_id):
                    j.update(status="cancelled", finished_at=_now())
                    n += 1
            return n
        return self.store.update(fn)

    def _set(self, job_id: str, *, expect: str | None = None, **patch) -> dict | None:
        def fn(jobs):
            for j in jobs:
                if j.get("id") == job_id:
                    if expect and j.get("status") != expect:
                        return None
                    j.update(patch)
                    return dict(j)
            return None
        return self.store.update(fn)

    def ensure_worker(self) -> None:
        """대기 중인 점검을 돌리는 작업을 (없으면) 띄운다. 이벤트 루프 안에서만 동작한다."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        t = self._task
        if t is None or t.done() or t.get_loop() is not loop:
            self._task = loop.create_task(self._work())

    async def drain(self) -> None:
        """대기 중인 점검이 없어질 때까지 돌린다(테스트·스크립트용)."""
        self.ensure_worker()
        if self._task is not None:
            await self._task

    async def _work(self) -> None:
        try:
            while True:
                job = next((j for j in self.store.read() if j.get("status") == "queued"), None)
                if job is None:
                    return
                # 다른 프로세스가 대기열을 돌리는 중이거나, 다른 실행이 진행 중이면 기다린다
                if not self.lock.acquire() or self.is_busy():
                    await asyncio.sleep(self.poll_s)
                    continue
                await self._run(job["id"])
        finally:
            self.lock.release()

    async def _run(self, job_id: str) -> None:
        job = self._set(job_id, expect="queued", status="running", started_at=_now())
        if job is None:
            return  # 그사이 취소됨

        def on_start(run_id: str, mode: str | None = None, note: str | None = None) -> None:
            patch: dict = {"run_id": run_id}
            if mode:
                patch["mode"] = mode
            if note:
                patch["note"] = note
            self._set(job_id, **patch)

        try:
            out = await self.runner(job, on_start)
        except asyncio.CancelledError:
            self._set(job_id, status="interrupted", finished_at=_now(), error=INTERRUPTED)
            raise
        except BatchInputError as e:
            self._set(job_id, status="failed", finished_at=_now(), error=str(e))
            return
        except Exception as e:  # 예상하지 못한 오류: 화면에는 일반 문장, 원문은 파일에만
            self._set(job_id, status="failed", finished_at=_now(), error=START_FAILED, _detail=f"{type(e).__name__}: {e}")
            return
        status = out.get("status")
        if status == "unchanged":  # 공시가 그대로라 새로 돌리지 않았다: 지난 점검(run_id)을 그대로 둔다
            self._set(job_id, status="unchanged", finished_at=_now(), run_id=out.get("run_id"), run_status="completed",
                      recommendation=out.get("recommendation"), note=out.get("note"), error=None)
            return
        error = None if status == "completed" else RUN_INCOMPLETE if status == "incomplete" else RUN_FAILED
        self._set(job_id, status="done" if status == "completed" else "failed", finished_at=_now(),
                  run_id=out.get("run_id"), run_status=status, recommendation=out.get("recommendation"), error=error)


# ---------------------------------------------------------------- 점검 입력과 실행기
def confirmed_supported() -> bool:
    """담당자가 확정한 가정으로 점검하는 기능이 있는지. 없으면 일괄 점검은 선정 논리만 넘긴다."""
    from . import run as run_mod
    from .tools import Investigation

    return (all(hasattr(run_mod, n) for n in ("parse_confirmed", "load_confirmed"))
            and hasattr(Investigation, "load_confirmed_assumptions"))


def job_seed(row: dict, *, force: bool = False) -> dict:
    """운용사 현황의 한 줄(portfolio.build_row) → 대기열에 넣을 점검. 그 운용사의 최근 점검이 입력의 기준이다.
    force 면 공시가 바뀌지 않았어도 다시 점검한다."""
    latest = row["latest"]
    n = latest.get("assumptions") or 0
    return {"key": row["key"], "manager": row["manager"], "synthetic": row["synthetic"], "from_run": latest["run_id"],
            "assumptions": n, "mode": "confirmed" if n and confirmed_supported() else "thesis_only",
            "estimate_s": row.get("estimate_s"), "target": "fund" if row.get("mode") == "fund" else "manager",
            "force": bool(force)}


def load_run(run_id: str, dirs) -> dict:
    for d in dirs:
        p = Path(d) / f"{run_id}.json"
        if p.is_file():
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(doc, dict) and isinstance(doc.get("result"), dict):
                return doc
    raise BatchInputError(NOT_FOUND)


def review_inputs(doc: dict) -> dict:
    """최근 점검에서 다시 쓸 입력: 운용사명, 선정 논리, 위탁 가이드라인, 데이터 종류, 가정 목록.

    펀드 모드 점검이면 대상 펀드(시리즈 ID)도 담는다. 약속 문구를 투자설명서에서 읽었던 점검(thesis_source.kind='prospectus')은
    다시 점검할 때 그때의 글을 쓰지 않고 지금의 투자설명서를 다시 읽는다(fund_thesis=None). 담당자가 적은 글이면 그대로 쓴다."""
    r = doc["result"]
    inp = r.get("input") or {}
    thesis = str(inp.get("thesis") or "").strip()
    fund_mode = inp.get("mode") == "fund"
    fund_id = ((inp.get("fund") or {}).get("series_id") or (r.get("focus") or {}).get("series_id")) if fund_mode else None
    if fund_mode and not fund_id:
        raise BatchInputError(NO_FUND)
    from_prospectus = fund_mode and (inp.get("thesis_source") or {}).get("kind") != "user"
    if not thesis and not from_prospectus:
        raise BatchInputError(NO_THESIS)
    focus = r.get("focus") or {}
    # 운용사 모드: 지난 점검이 판정에 쓴 13F 제출 법인(CIK·CRD)을 그대로 점검한다(이름만으로 다시 찾으면 같은 이름의 법인이 여럿일 때
    # 조사 에이전트가 고르지 않고 멈춘다)
    hint = {k: int(focus[k]) for k in ("cik", "crd") if str(focus.get(k) or "").isdigit()} if not fund_mode else {}
    return {"manager": inp.get("manager") or "", "thesis": thesis, "mandate": inp.get("mandate") or {},
            "manager_hint": hint,
            "synthetic": bool((r.get("source") or {}).get("synthetic")),
            "assumptions": [a for a in r.get("assumptions") or [] if isinstance(a, dict)], "from_run": r.get("run_id"),
            "review_mode": "fund" if fund_mode else "manager", "fund": fund_id,
            "fund_thesis": None if from_prospectus else (thesis or None)}


def _meta(inputs: dict) -> dict:
    """진행 중인 실행의 입력(server.start_run 이 Recorder.meta 에 두는 것과 같은 모양)."""
    return {"manager": inputs["manager"], "thesis": inputs["thesis"], "as_of": None, "mandate": inputs["mandate"],
            "synthetic": inputs["synthetic"], "mode": inputs.get("review_mode") or "manager",
            "created_at": datetime.now().astimezone().replace(microsecond=0).isoformat()}


def _outcome(run_id: str, result: dict) -> dict:
    brief = result.get("brief") or {}
    return {"run_id": run_id, "status": result.get("status"),
            "recommendation": (brief.get("overall") or {}).get("recommendation")}


async def real_fund_run(inputs: dict, doc: dict, on_start, *, active: dict, runs_dir: Path, demo_dir: Path,
                        fund_fixture_dir: str | Path, backend_factory=None) -> dict:
    """펀드 모드 점검 한 건(server.start_run 의 펀드 길과 같다). 펀드를 찾고 투자설명서를 읽는 데 SEC 요청이 들어가 이벤트 루프 밖에서
    만들되, 그 전에 실행을 active 에 올려 둔다(바쁜지 확인한 뒤 다른 실행이 끼어들지 않게)."""
    from . import run as run_mod
    from .nport import NportInputError
    from .run import Recorder, execute
    from .sec_client import SecAccessError
    from .tools import ToolInputError

    run_id = new_run_id()
    rec = Recorder(verbose=False)
    rec.meta = {**_meta(inputs), "mode": "fund"}
    active[run_id] = rec
    try:
        try:
            inv = await asyncio.to_thread(run_mod.build_fund_investigation, inputs["fund"], inputs.get("fund_thesis"),
                                          source="fixture" if inputs["synthetic"] else "sec", fixture_dir=fund_fixture_dir,
                                          mandate=inputs["mandate"], runs_dirs=(runs_dir, demo_dir))
        except (ToolInputError, NportInputError, SecAccessError) as e:
            raise BatchInputError(f"{FUND_PREP_FAILED}: {e}") from None
        rec.meta.update(manager=inv.manager_query, thesis=inv.thesis, synthetic=inv.source.synthetic,
                        fund=run_mod.fund_input(inv), thesis_source=getattr(inv, "thesis_source", None))
        mode, note = "thesis_only", None
        if inputs["assumptions"] and confirmed_supported():
            try:  # 모델을 부르기 전에 submit_assumptions 와 같은 검증을 거친다(펀드 지표 목록 기준)
                run_mod.load_confirmed(inv, run_mod.parse_confirmed(doc))
                mode = "confirmed"
            except ToolInputError:
                note = ASSUMPTIONS_REJECTED
        if backend_factory is None:
            from .backends import make_backend

            backend_factory = make_backend
        on_start(run_id, mode, note)
        result = await execute(inv, backend_factory(), rec, runs_dir, run_id=run_id)
    finally:
        active.pop(run_id, None)
    return _outcome(run_id, result)


async def real_run(inputs: dict, doc: dict, on_start, *, active: dict, runs_dir: Path, demo_dir: Path,
                   fixture_dir: str | Path, backend_factory=None, fund_fixture_dir: str | Path | None = None) -> dict:
    """실제 점검 한 건: 최근 점검의 입력으로 새 점검을 돌려 runs_dir 에 저장한다(server.start_run 과 같은 길).
    최근 점검이 펀드 모드였으면 펀드 모드로 다시 점검한다(real_fund_run)."""
    from . import run as run_mod
    from .run import Recorder, execute
    from .sources import FixtureSource, SecSource
    from .tools import Investigation, ToolInputError

    if inputs.get("review_mode") == "fund":
        return await real_fund_run(inputs, doc, on_start, active=active, runs_dir=runs_dir, demo_dir=demo_dir,
                                   fund_fixture_dir=fund_fixture_dir or run_mod.FUND_FIXTURE_DIR,
                                   backend_factory=backend_factory)
    source = FixtureSource(fixture_dir) if inputs["synthetic"] else SecSource()
    inv = Investigation(source=source, manager_query=inputs["manager"], thesis=inputs["thesis"], as_of=None,
                        mandate=inputs["mandate"], runs_dirs=(runs_dir, demo_dir),
                        manager_hint=dict(inputs.get("manager_hint") or {}) if not inputs["synthetic"] else {})
    mode, note = "thesis_only", None
    if inputs["assumptions"] and confirmed_supported():
        try:  # 모델을 부르기 전에 submit_assumptions 와 같은 검증을 거친다
            run_mod.load_confirmed(inv, run_mod.parse_confirmed(doc))
            mode = "confirmed"
        except ToolInputError:
            note = ASSUMPTIONS_REJECTED
    if backend_factory is None:
        from .backends import make_backend

        backend_factory = make_backend
    backend = backend_factory()
    run_id = new_run_id()
    rec = Recorder(verbose=False)
    rec.meta = {**_meta(inputs), "synthetic": source.synthetic}
    active[run_id] = rec  # 여기까지 await 가 없어, 바쁜지 확인한 뒤 다른 실행이 끼어들 틈이 없다
    try:
        on_start(run_id, mode, note)
        result = await execute(inv, backend, rec, runs_dir, run_id=run_id)
    finally:
        active.pop(run_id, None)
    return _outcome(run_id, result)


FAKE_PHASES = (("decompose", "① 확정된 가정 불러오기"), ("investigate", "② 조사·판정"),
               ("redteam", "③ 반대 측 검증"), ("brief", "④ 반박 반영 · 최종 브리프"))


async def fake_run(inputs: dict, doc: dict, on_start, *, active: dict, out_dir: Path) -> dict:
    """화면 점검용 가짜 실행기(DILIGENT_FAKE_BATCH=1). 모델·네트워크를 부르지 않는다: 단계 기록을 몇 초에 걸쳐 흘리고
    (DILIGENT_FAKE_BATCH_SECONDS, 기본 8초) 최근 점검 결과를 새 실행 번호로 복사해 저장한다(backend='fake-batch').
    DILIGENT_FAKE_BATCH_FAIL 에 운용사명 일부를 주면 그 운용사는 실패한 실행으로 끝난다."""
    from .run import Recorder

    seconds = float(os.environ.get("DILIGENT_FAKE_BATCH_SECONDS", "8"))
    fail = os.environ.get("DILIGENT_FAKE_BATCH_FAIL", "").strip().lower()
    run_id = new_run_id()
    rec = Recorder(verbose=False)
    rec.meta = _meta(inputs)
    active[run_id] = rec
    try:
        on_start(run_id, "confirmed" if inputs["assumptions"] else "thesis_only", None)
        for name, title in FAKE_PHASES:
            rec.emit("harness", "phase", name=name, title=title)
            await asyncio.sleep(seconds / len(FAKE_PHASES))
        r = copy.deepcopy(doc["result"])
        r.update(run_id=run_id, created_at=_now(), backend="fake-batch", model=None,
                 assumptions_source={"kind": "confirmed", "from_run": inputs["from_run"]})
        r["input"] = {**(r.get("input") or {}), "as_of": None}
        if fail and fail in inputs["manager"].lower():
            rec.emit("harness", "error", error="TimeoutError: 시험용 실패")
            r.update(status="failed", error="TimeoutError: 시험용 실패", brief=None, grounding=None)
        else:
            rec.emit("harness", "phase", name="done", title="완료")
        r["integrity"] = rec.integrity()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{run_id}.json").write_text(
            json.dumps({"result": r, "events": rec.events}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    finally:
        active.pop(run_id, None)
    return _outcome(run_id, r)


async def unchanged(doc: dict, *, fixture_dir, fund_fixture_dir, network: bool = True) -> dict | None:
    """최근 점검 이후 공시가 바뀌지 않았으면 실행기 결과 모양({run_id: 지난 점검, status: 'unchanged', ...}), 아니면 None.
    공시 목록은 운용사 현황의 신선도 확인과 같은 규칙(한 시간 저장)으로 먼저 새로 받는다. 확인하지 못하면 None(다시 점검한다)."""
    from . import reuse
    from .run import FUND_FIXTURE_DIR

    try:
        now = await reuse.unchanged_since(doc, fixture_dir=fixture_dir, fund_fixture_dir=fund_fixture_dir or FUND_FIXTURE_DIR,
                                          network=network)
    except Exception:  # noqa: BLE001 - 확인하지 못했으면 다시 점검한다
        return None
    if now is None:
        return None
    r = doc["result"]
    text = reuse.basis_text(now)
    return {"run_id": r.get("run_id"), "status": "unchanged", "recommendation": _outcome(r.get("run_id"), r)["recommendation"],
            "note": f"지난 점검과 같은 공시: {text}" if text else None}


def make_runner(*, active: dict, runs_dir: Callable[[], Path], demo_dir: Callable[[], Path],
                fixture_dir: str | Path, backend_factory=None, fund_fixture_dir: str | Path | None = None) -> Runner:
    """서버가 쓰는 실행기. 폴더는 부를 때마다 읽는다(테스트가 서버의 RUNS 를 바꿔도 맞는 곳에 쓴다).
    펀드 모드로 점검한 펀드는 펀드 모드로 다시 점검한다(가상 데이터면 fund_fixture_dir)."""

    async def runner(job: dict, on_start) -> dict:
        doc = load_run(job["from_run"], (runs_dir(), demo_dir()))
        inputs = review_inputs(doc)
        fake = os.environ.get("DILIGENT_FAKE_BATCH") == "1"
        if not job.get("force"):
            same = await unchanged(doc, fixture_dir=fixture_dir, fund_fixture_dir=fund_fixture_dir, network=not fake)
            if same is not None:
                return same
        if fake:
            return await fake_run(inputs, doc, on_start, active=active, out_dir=runs_dir())
        return await real_run(inputs, doc, on_start, active=active, runs_dir=runs_dir(), demo_dir=demo_dir(),
                              fixture_dir=fixture_dir, backend_factory=backend_factory, fund_fixture_dir=fund_fixture_dir)

    return runner

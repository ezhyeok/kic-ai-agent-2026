"""같은 입력·같은 공시로 이미 끝난 점검은 다시 돌리지 않는다(모델 호출과 요금제 한도를 아낀다).

두 가지를 쓴다.
- 요청 열쇠(input_parts + 대상): 점검 모드, 정규화한 선정 논리(약속 문구), 위탁 가이드라인, 기준 시점(as_of), 담당자가 확정한 가정과
  편향 표시, 데이터 종류(SEC/가상), 역할별 실행 계층·모델·추론 노력(이번에 열 역할만). 대상은 운용사면 CIK·CRD(자동완성으로 고른
  번호. 없으면 같은 운용사명으로 점검한 기록이 정한 번호), 펀드면 시리즈 ID·클래스 ID.
- 공시 지문(fingerprint): 그 점검이 읽는 공시 목록의 요약.
  운용사: 최근 16개 분기의 13F(분기마다 원본 접수번호, 정정 접수번호, 13F-NT 여부. list_quarters 도구가 보여 주는 것과 같다)와 IAPD 의
  Form ADV 제출일·최근 브로셔 날짜. 펀드: 최근 16개 공시 분기의 N-PORT(원본·정정 접수번호), 투자자문사를 알면 그 Form ADV 제출일,
  약속 문구를 투자설명서에서 읽었으면 그 투자설명서의 접수번호.
  저장된 점검의 지문은 그 점검의 근거(13F·N-PORT 제출 이력, 투자자문사 등록 정보)에서 계산한다(예전 점검도 같은 규칙. 새 점검은 결과에
  data_fingerprint 로도 남긴다). 지금의 지문은 점검이 읽을 소스·캐시를 같은 방법으로 읽어 계산한다. 공시 목록은 운용사 현황의 신선도
  확인(portfolio.freshness, fund_freshness: 한 시간 안에 확인했으면 네트워크를 쓰지 않는다)으로 먼저 새로 받는다.

재사용(find_reusable): 열쇠가 같고, 지문이 같고(필요한 구획이 양쪽에 다 있고 같음), 완료·브리프 있음·숫자 대조 통과(grounding.pass).
변경 없음(unchanged_since): 일괄 다시 점검에서 운용사·펀드의 지문이 최근 점검 때와 같으면 새로 돌리지 않고 지난 점검을 유지한다.
어느 쪽이든 확인하지 못한 것이 있으면(캐시 없음, 근거 없음, 오류) 새로 점검한다(재사용하지 않는 쪽으로 틀린다).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import unicodedata
from datetime import date
from pathlib import Path
from typing import Iterable

from . import edgar
from .portfolio import normalize_name

log = logging.getLogger(__name__)

KEY_VERSION = 1
FINGERPRINT_VERSION = 1
QUARTERS = 16  # tools.MAX_TREND_QUARTERS: list_quarters 가 보여 주는 분기 수
REUSE_REASON = "같은 입력·같은 공시로 이미 끝난 점검"
UNCHANGED_NOTE = "변경 없음 · 지난 점검 유지"
ROLES = ("decomposer", "investigator", "redteam")
CLAUDE_BACKEND = "claude-code"


# ---------------------------------------------------------------- 정규화
def normalize_text(text) -> str:
    """선정 논리 비교용: 유니코드 호환 정규화(NFKC)와 공백 하나로."""
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).split())


def canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest(obj, n: int = 24) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()[:n]


def _day(value) -> str | None:
    return str(value)[:10] if value else None


def _as_date(value) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------- 실행 계층(역할별 모델·추론 노력)
def role_signature(backend, role: str) -> dict | None:
    """이 실행 계층이 그 역할을 어떻게 돌릴지: {backend, model, effort}. 알 수 없는 실행 계층(시험용 가짜 등)이면 None."""
    from .codex_backend import BACKEND as CODEX, is_codex

    roles = getattr(backend, "claude_roles", None)
    if roles is not None and hasattr(backend, "codex") and hasattr(backend, "claude"):  # backends.RoutedBackend
        backend = backend.claude if role in roles else backend.codex
    model_for = getattr(backend, "model_for", None)
    if not callable(model_for):
        return None
    effort_for = getattr(backend, "effort_for", None)
    if callable(effort_for):  # codex_backend.CodexBackend
        return {"backend": CODEX, "model": model_for(role), "effort": effort_for(role)}
    if str(getattr(backend, "name", "")).startswith(CLAUDE_BACKEND):
        model = model_for(role)
        if is_codex(model):  # Claude 계층에서 이 역할만 GPT 로 여는 설정: 실행 기록과 견주기 어려워 재사용하지 않는다
            return None
        return {"backend": CLAUDE_BACKEND, "model": model, "effort": None}
    return None


def roles_to_run(inv) -> tuple[str, ...]:
    """이번 점검이 열 역할. 담당자가 확정한 가정으로 점검하면 가정 분해를 건너뛴다."""
    confirmed = (inv.assumptions_source or {}).get("kind") == "confirmed" and inv.assumptions
    return ROLES[1:] if confirmed else ROLES


def backend_signature(backend, roles: Iterable[str]) -> dict | None:
    out = {}
    for role in roles:
        sig = role_signature(backend, role)
        if sig is None:
            return None
        out[role] = sig
    return out


def signature_from_events(events: list[dict], *, default_model: str | None = None, backend_name: str | None = None) -> dict:
    """저장된 실행 기록의 역할별 {backend, model, effort}: 세션이 끝날 때 남긴 기록(session_end)에서 읽는다.

    역할별 모델을 기록하기 전의 Claude 실행은 session_end 에 모델이 없다. 그때는 모든 역할이 결과의 기본 모델(result.model)로
    돌았으므로 그것을 쓴다(실행 계층 이름이 claude-code 일 때만)."""
    out = {}
    fallback = default_model if str(backend_name or "").startswith(CLAUDE_BACKEND) else None
    for e in events:
        if e.get("kind") != "session_end" or not e.get("agent") or not (e.get("model") or fallback):
            continue
        if not e.get("model"):
            out[e["agent"]] = {"backend": CLAUDE_BACKEND, "model": fallback, "effort": None}
            continue
        effort = e.get("reasoning_effort")
        if effort is None:  # 예전 Codex 기록: 요청마다 남긴 usage 에 추론 노력이 있다
            effort = next((u.get("reasoning_effort") for u in events
                           if u.get("kind") == "usage" and u.get("agent") == e["agent"] and u.get("reasoning_effort")), None)
        out[e["agent"]] = {"backend": e.get("backend") or CLAUDE_BACKEND, "model": e["model"], "effort": effort}
    return out


# ---------------------------------------------------------------- 요청 열쇠
def input_parts(*, mode: str, synthetic: bool, thesis, mandate, as_of, confirmed: bool, assumptions, bias_flags,
                backend: dict | None) -> dict:
    """대상을 뺀 요청 열쇠. 같은 입력이면 같은 사전이 나온다(선정 논리는 공백·호환 문자를 정규화한다). 가정에 코드가 붙이는 표시
    (기준 수치의 출처, tools.ASSUMPTION_NOTES)는 입력이 아니라서 열쇠에 넣지 않는다."""
    from .tools import ASSUMPTION_NOTES

    items = [{k: v for k, v in a.items() if k not in ASSUMPTION_NOTES} if isinstance(a, dict) else a for a in assumptions or []]
    # 담당자가 확정한 기준(threshold_origin confirmed)은 열쇠에 넣는다: 같은 값이어도 담당자 확정 점검과 그렇지 않은 점검을 섞지 않는다
    # (확정한 기준이 없는 예전 점검의 열쇠는 그대로다)
    staff = sorted(str(a.get("id")) for a in assumptions or [] if isinstance(a, dict) and a.get("threshold_origin") == "confirmed")
    return {"v": KEY_VERSION, "mode": mode, "data": "fixture" if synthetic else "sec", "thesis": normalize_text(thesis),
            "mandate": mandate or {}, "as_of": _day(as_of),
            "assumptions": {"items": items, "bias_flags": bias_flags or [], **({"staff_confirmed": staff} if staff else {})}
            if confirmed else None,
            "backend": backend}


def request_parts(inv, backend_sig: dict | None) -> dict:
    from .agents import mode_of

    confirmed = (inv.assumptions_source or {}).get("kind") == "confirmed" and bool(inv.assumptions)
    return input_parts(mode=mode_of(inv), synthetic=inv.source.synthetic, thesis=inv.thesis, mandate=inv.mandate,
                       as_of=inv.as_of, confirmed=confirmed, assumptions=inv.assumptions, bias_flags=inv.thesis_bias_flags,
                       backend=backend_sig)


def stored_parts(doc: dict) -> dict:
    r = doc["result"]
    inp = r.get("input") or {}
    confirmed = (r.get("assumptions_source") or {}).get("kind") == "confirmed" and bool(r.get("assumptions"))
    return input_parts(mode=inp.get("mode") or "manager", synthetic=bool((r.get("source") or {}).get("synthetic")),
                       thesis=inp.get("thesis"), mandate=inp.get("mandate"), as_of=inp.get("as_of"), confirmed=confirmed,
                       assumptions=r.get("assumptions"), bias_flags=r.get("thesis_bias_flags"),
                       backend=signature_from_events(doc.get("events") or [], default_model=r.get("model"),
                                                     backend_name=r.get("backend")))


def request_target(inv) -> dict:
    """요청의 대상. 운용사는 자동완성으로 고른 번호(없으면 None, 이름으로 견준다), 펀드는 정해진 시리즈·클래스."""
    from .agents import mode_of

    if mode_of(inv) == "fund":
        s, c = inv.source.fund, inv.source.fund_class
        return {"series_id": s.series_id if s else None, "class_id": c.class_id if c else None}
    hint = getattr(inv, "manager_hint", None) or {}
    return {"cik": hint.get("cik"), "crd": hint.get("crd"), "name": normalize_name(inv.manager_query)}


def stored_target(result: dict) -> dict:
    """저장된 점검이 실제로 점검한 대상(운용사는 조사 에이전트가 판정에 쓴 CIK·CRD)."""
    inp = result.get("input") or {}
    focus = result.get("focus") or {}
    if (inp.get("mode") or "manager") == "fund":
        fund = inp.get("fund") or {}
        return {"series_id": fund.get("series_id") or focus.get("series_id"), "class_id": fund.get("class_id")}
    cik, crd = focus.get("cik"), focus.get("crd")
    return {"cik": int(cik) if str(cik or "").isdigit() else None, "crd": int(crd) if str(crd or "").isdigit() else None,
            "name": normalize_name(inp.get("manager"))}


def target_matches(mode: str, want: dict, have: dict) -> bool:
    if mode == "fund":
        return bool(want.get("series_id")) and want.get("series_id") == have.get("series_id") and \
            want.get("class_id") == have.get("class_id")
    if not have.get("cik"):
        return False
    if want.get("cik"):
        return want["cik"] == have["cik"] and (not want.get("crd") or want["crd"] == have.get("crd"))
    return bool(want.get("name")) and want["name"] == have.get("name")


def stored_key(doc: dict) -> dict:
    """새 점검 결과에 남기는 열쇠(사람이 보는 기록). 재사용 판단은 저장된 문서에서 매번 다시 계산한다."""
    parts = stored_parts(doc)
    target = stored_target(doc["result"])
    return {"version": KEY_VERSION, "hash": digest({**parts, "target": target}), "input_hash": digest(parts),
            "target": target, "backend": parts["backend"]}


# ---------------------------------------------------------------- 공시 지문
def rows_from_quarters(quarters: dict) -> list:
    """분기 묶음(edgar.select_quarter_filings / fund_review.group_nport_filings) → 지문의 줄(list_quarters 와 같은 내용)."""
    rows = []
    for period, info in list(quarters.items())[:QUARTERS]:
        o = info.get("original")
        rows.append([period, o.accession if o else None, sorted(f.accession for f in info.get("amendments") or []),
                     bool(info.get("notice"))])
    return rows


def rows_from_evidence(data: dict) -> list:
    """저장된 '13F 제출 이력'·'N-PORT 공개 공시 이력' 근거 → 지문의 줄."""
    return [[q.get("period"), q.get("accession"), sorted(q.get("amendments") or []), bool(q.get("notice_filing"))]
            for q in (data.get("quarters") or [])[:QUARTERS]]


def filings_part(rows: list, form: str) -> dict | None:
    if not rows:
        return None
    period, accession, amendments, _ = rows[0]
    return {"form": form, "latest_period": period, "latest_accession": accession or (amendments[-1] if amendments else None),
            "quarters": len(rows), "digest": digest(rows, 16)}


def _adviser(crd, adv_filing_date, latest_brochure_date) -> dict:
    return {"crd": crd, "adv_filing_date": adv_filing_date, "latest_brochure_date": latest_brochure_date}


def fingerprint_from_result(result: dict) -> dict | None:
    """저장된 점검의 공시 지문(그 점검의 근거에서). 13F·N-PORT 제출 이력 근거가 없으면 filings 가 None 이다(견줄 수 없음)."""
    if not isinstance(result, dict):
        return None
    inp = result.get("input") or {}
    mode = inp.get("mode") or "manager"
    target = stored_target(result)
    as_of = _day(inp.get("as_of"))
    evidence = [e for e in result.get("evidence") or [] if isinstance(e, dict) and isinstance(e.get("data"), dict)]
    if mode == "fund":
        want = ("series_id", target.get("series_id"))
        form = "N-PORT"
    else:
        want = ("cik", target.get("cik"))
        form = "13F"
    ql = next((e["data"] for e in evidence if e.get("type") == "quarter_list" and want[1]
               and e["data"].get(want[0]) == want[1] and _day(e["data"].get("as_of")) == as_of), None)
    crd = (result.get("focus") or {}).get("crd")
    adv = next((e["data"] for e in evidence if e.get("type") == "adviser" and crd and e["data"].get("crd") == crd), None)
    out = {"v": FINGERPRINT_VERSION, "mode": mode, "as_of": as_of, "target": target,
           "filings": filings_part(rows_from_evidence(ql), form) if ql else None,
           "adviser": _adviser(crd, adv.get("adv_filing_date"), adv.get("latest_brochure_date")) if adv else None}
    src = inp.get("thesis_source") or {}
    if mode == "fund" and src.get("kind") == "prospectus":
        out["prospectus"] = {"accession": src.get("accession"), "filing_date": src.get("filing_date")}
    return out


def fingerprint_of(doc: dict) -> dict | None:
    """결과에 적힌 지문(같은 판이면), 없으면 근거에서 계산."""
    r = doc.get("result") or {}
    saved = r.get("data_fingerprint")
    if isinstance(saved, dict) and saved.get("v") == FINGERPRINT_VERSION:
        return saved
    return fingerprint_from_result(r)


def current_fingerprint(source, *, mode: str, target: dict, as_of=None, crd: int | None = None,
                        prospectus: bool = False) -> dict | None:
    """점검이 읽을 소스로 계산한 지금의 지문(stored 와 같은 규칙). 공시를 읽지 못했거나 목록에서 빠진 공시가 있으면 None."""
    as_of = _as_date(as_of)
    notes_before = len(getattr(source, "notes", None) or [])
    try:
        if mode == "fund":
            from .fund_review import group_nport_filings
            from .fund_source import series_key

            if not target.get("series_id"):
                return None
            quarters = group_nport_filings(edgar.filter_as_of(source.list_13f_filings(series_key(target["series_id"])), as_of))
            form = "N-PORT"
        else:
            if not target.get("cik"):
                return None
            quarters = edgar.select_quarter_filings(edgar.filter_as_of(source.list_13f_filings(int(target["cik"])), as_of))
            form = "13F"
        filings = filings_part(rows_from_quarters(quarters), form)
        adviser = None
        if crd:
            p = source.get_firm_profile(int(crd), has_disclosures=False)
            adviser = _adviser(int(crd), p.adv_filing_date, p.latest_brochure_date)
        out = {"v": FINGERPRINT_VERSION, "mode": mode, "as_of": _day(as_of), "target": target, "filings": filings,
               "adviser": adviser}
        if prospectus:
            st = source.strategy() or {}
            out["prospectus"] = {"accession": st.get("accession"), "filing_date": st.get("filing_date")} if st else None
    except Exception as e:  # noqa: BLE001 - 캐시 없음·네트워크 실패·형식 오류: 확인하지 못했으니 재사용하지 않는다
        log.info("공시 지문을 계산하지 못함(%s): %s", type(e).__name__, e)
        return None
    if len(getattr(source, "notes", None) or []) > notes_before:  # 공시를 읽지 못해 목록에서 뺀 것이 있다(펀드 소스)
        return None
    return out


def same_data(stored: dict | None, now: dict | None) -> bool:
    """두 지문이 같은 공시를 가리키는지. 확인할 수 없는 구획이 있으면 False(새로 점검한다)."""
    if not stored or not now or not stored.get("filings") or not now.get("filings"):
        return False
    if stored["filings"].get("digest") != now["filings"].get("digest"):
        return False
    if stored.get("mode") == "manager" or stored.get("adviser"):
        a, b = stored.get("adviser"), now.get("adviser")
        if not a or not b or (a.get("adv_filing_date"), a.get("latest_brochure_date")) != (
                b.get("adv_filing_date"), b.get("latest_brochure_date")):
            return False
    if "prospectus" in stored:
        a, b = stored.get("prospectus") or {}, now.get("prospectus") or {}
        if not a.get("accession") or a.get("accession") != b.get("accession"):
            return False
    return True


def basis(fp: dict | None) -> dict | None:
    """화면에 보여 줄 기준 공시(지문의 요약)."""
    if not fp or not fp.get("filings"):
        return None
    f = fp["filings"]
    out = {"form": f["form"], "latest_period": f["latest_period"], "latest_accession": f["latest_accession"]}
    if fp.get("adviser"):
        out["adv_filing_date"] = fp["adviser"].get("adv_filing_date")
    return out


def basis_text(fp: dict | None) -> str:
    b = basis(fp)
    if not b:
        return ""
    text = f"{b['form']} {b['latest_period']} 분기" if b["form"] == "13F" else f"{b['form']} {b['latest_period']} 기준"
    if b.get("adv_filing_date"):
        text += f" · Form ADV {b['adv_filing_date']} 제출"
    return text


# ---------------------------------------------------------------- 저장된 점검 목록(바뀐 파일만 다시 읽는다)
_INDEX: dict[str, tuple[int, int, dict | None]] = {}


def summarize(doc: dict) -> dict | None:
    r = doc.get("result") if isinstance(doc, dict) else None
    if not isinstance(r, dict) or not r.get("run_id") or not isinstance(r.get("input"), dict):
        return None
    brief = r.get("brief") if isinstance(r.get("brief"), dict) else {}
    overall = brief.get("overall") if isinstance(brief.get("overall"), dict) else {}
    try:
        parts = stored_parts(doc)
    except (KeyError, TypeError, AttributeError):
        return None
    # 13F 가 아닌 자료(올린 위탁 계좌 파일, source.kind)로 한 점검은 다시 쓰지 않는다: 13F 점검과 섞이지 않고, 올린 자료가 다른
    # 요청에 딸려 나가지 않게 한다
    own_data = bool((r.get("source") or {}).get("kind"))
    return {"run_id": r["run_id"], "created_at": str(r.get("created_at") or ""), "mode": parts["mode"],
            "synthetic": parts["data"] == "fixture",
            "reusable": r.get("status") == "completed" and bool(brief) and (r.get("grounding") or {}).get("pass") is True
            and not (r.get("blind") or {}).get("enabled")  # 운용사명을 가린 평가용 실행은 다시 쓰지 않는다
            and not own_data,
            "input_hash": digest(parts), "target": stored_target(r), "fingerprint": fingerprint_of(doc),
            "recommendation": overall.get("recommendation"), "headline": overall.get("headline")}


def stored_runs(dirs: Iterable[Path]) -> list[dict]:
    """실행 기록 폴더들(앞: runs, 뒤: 시연용)의 점검 요약, 최신 실행이 먼저. 같은 실행 번호는 한 번만."""
    out: dict[str, dict] = {}
    for d in dirs:
        d = Path(d)
        for p in sorted(d.glob("*.json")) if d.is_dir() else []:
            try:
                st = p.stat()
            except OSError:
                continue
            hit = _INDEX.get(str(p))
            if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
                s = hit[2]
            else:
                try:
                    s = summarize(json.loads(p.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    s = None  # 쓰는 중이거나 깨진 파일: 크기·시각이 바뀌면 다시 읽는다
                _INDEX[str(p)] = (st.st_mtime_ns, st.st_size, s)
            if s is not None and s["run_id"] not in out:
                out[s["run_id"]] = s
    return sorted(out.values(), key=lambda s: s["created_at"], reverse=True)


# ---------------------------------------------------------------- 공시 목록 새로 받기(운용사 현황의 신선도 확인과 같은 규칙)
async def refresh_lists(mode: str, target: dict, synthetic: bool, *, fixture_dir, fund_fixture_dir) -> None:
    """13F(운용사)·N-PORT(펀드) 공시 목록을 한 시간 안에 확인하지 않았으면 EDGAR 에서 새로 받아 캐시에 둔다(portfolio 의 신선도
    확인: 짧은 시간 안에 답이 없으면 저장된 목록으로). 점검과 지문은 그 캐시를 읽는다. 실패해도 막지 않는다."""
    from . import portfolio

    try:
        if mode == "fund" and target.get("series_id"):
            await portfolio.fund_freshness(target["series_id"], synthetic, None, fixture_dir=fund_fixture_dir)
        elif mode != "fund" and target.get("cik"):
            await portfolio.freshness(int(target["cik"]), synthetic, None, fixture_dir=fixture_dir)
    except Exception as e:  # noqa: BLE001
        log.info("공시 목록을 새로 받지 못함(%s): %s", type(e).__name__, e)


# ---------------------------------------------------------------- 재사용
async def find_reusable(inv, backend, dirs: Iterable[Path], *, fixture_dir=None, fund_fixture_dir=None,
                        refresh: bool = True) -> dict | None:
    """같은 입력·같은 공시로 끝난 점검(완료·숫자 대조 통과)의 요약. 없거나 확인하지 못하면 None.

    반환: stored_runs 의 요약 + {"current": 지금 지문}. refresh 면 후보가 있을 때만 공시 목록을 먼저 새로 받는다."""
    from .agents import mode_of

    sig = backend_signature(backend, roles_to_run(inv))
    if sig is None:
        return None
    mode = mode_of(inv)
    want_hash = digest(request_parts(inv, sig))
    want = request_target(inv)
    runs = await asyncio.to_thread(stored_runs, list(dirs))
    found = [s for s in runs if s["reusable"] and s["input_hash"] == want_hash and target_matches(mode, want, s["target"])]
    checked: dict[str, dict | None] = {}
    for s in found:  # 최신 실행부터
        key = canonical(s["target"])
        if key not in checked:
            if refresh:
                await refresh_lists(mode, s["target"], inv.source.synthetic, fixture_dir=fixture_dir,
                                    fund_fixture_dir=fund_fixture_dir)
            fp = s.get("fingerprint") or {}
            checked[key] = await asyncio.to_thread(
                current_fingerprint, inv.source, mode=mode, target=s["target"], as_of=inv.as_of,
                crd=(fp.get("adviser") or {}).get("crd") or (s["target"].get("crd") if mode != "fund" else None),
                prospectus="prospectus" in fp)
        if same_data(s.get("fingerprint"), checked[key]):
            return {**s, "current": checked[key]}
    return None


def reused_response(hit: dict) -> dict:
    """POST /api/runs 가 재사용한 점검을 돌려줄 때의 본문."""
    return {"run_id": hit["run_id"], "reused": True, "reason": REUSE_REASON, "created_at": hit.get("created_at"),
            "basis": basis(hit.get("current") or hit.get("fingerprint"))}


# ---------------------------------------------------------------- 일괄 다시 점검: 변경 없음
def _source_for(fp: dict, synthetic: bool, *, fixture_dir, fund_fixture_dir, network: bool):
    """다시 점검이 읽을 것과 같은 데이터 소스(network=False 면 캐시만 읽는 SEC 클라이언트)."""
    from .sec_client import SecClient

    client = None if network else SecClient(offline=True)  # None: 소스가 기본 클라이언트(캐시 → 없으면 네트워크)를 만든다
    if fp["mode"] == "fund":
        from .fund_source import FundSource

        sid = fp["target"]["series_id"]
        return FundSource.fixture(fund_fixture_dir, sid) if synthetic else FundSource(sid, client=client)
    from .sources import FixtureSource, SecSource

    return FixtureSource(fixture_dir) if synthetic else SecSource(client)


async def unchanged_since(doc: dict, *, fixture_dir, fund_fixture_dir, network: bool = True) -> dict | None:
    """최근 점검 이후 공시가 바뀌지 않았으면 지금의 지문, 바뀌었거나 확인하지 못하면 None.

    다시 점검은 기준 시점 없이(최신 공시로) 돌리므로 지금의 지문도 기준 시점 없이 계산한다. network=False 면 캐시만 읽는다
    (모델·네트워크를 부르지 않는 가짜 실행기)."""
    stored = fingerprint_of(doc)
    if not stored or not stored.get("filings"):
        return None
    synthetic = bool((doc["result"].get("source") or {}).get("synthetic"))
    try:
        source = _source_for(stored, synthetic, fixture_dir=fixture_dir, fund_fixture_dir=fund_fixture_dir, network=network)
    except Exception as e:  # noqa: BLE001 - 가상 데이터에 그 펀드가 없는 등
        log.info("공시 지문용 소스를 만들지 못함(%s): %s", type(e).__name__, e)
        return None
    if network:
        await refresh_lists(stored["mode"], stored["target"], synthetic, fixture_dir=fixture_dir,
                            fund_fixture_dir=fund_fixture_dir)
    now = await asyncio.to_thread(current_fingerprint, source, mode=stored["mode"], target=stored["target"], as_of=None,
                                  crd=(stored.get("adviser") or {}).get("crd"), prospectus="prospectus" in stored)
    return now if same_data(stored, now) else None

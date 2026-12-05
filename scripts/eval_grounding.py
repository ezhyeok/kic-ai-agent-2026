"""수치 대조 주입 실험: 저장된 실행의 접수된 브리프에서 숫자를 하나씩 바꿔, 옛 대조(check_texts)와
인용 근거 범위 대조(check_brief_scoped)가 바뀐 숫자를 잡아내는지 잰다. 모델·제품을 실행하지 않는다(저장된 JSON만 읽는다).

  uv run python scripts/eval_grounding.py                  # docs/eval/grounding_injection.json 을 쓰고 표를 출력
  uv run python scripts/eval_grounding.py --seed 7 --out /tmp/x.json
  uv run python scripts/eval_grounding.py --previous docs/eval/grounding_injection.json   # 앞 결과를 previous 로 남긴다
  uv run python scripts/eval_grounding.py --inputs-from docs/eval/grounding_injection.json --out /tmp/g.json   # 같은 입력·시드로 다시 재 본다

입력(기본): 저장소에 커밋된 실행만 쓴다. demo_runs/*.json(고정한 실데이터 실행)과 tests/fixtures/old_runs/*.json(옛 형식 실행).
  runs/ 는 .gitignore 대상이라 이 서버에만 있으므로 기본 입력에 넣지 않는다. 출력의 inputs.runs 에 실행마다 run_id·git 경로·
  내용 해시(git blob)·커밋 여부를 적어, 같은 커밋에서 같은 시드로 다시 돌리면 같은 결과가 나오는지 확인할 수 있게 한다.
  커밋되지 않았거나 커밋 뒤 바뀐 입력은 inputs.not_committed 에 적고 경고를 낸다.

바꾸는 방식(숫자 하나당 변형 하나씩, 고정 시드)
  (a) absent           근거 어디에도 없는 값. 적힌 자릿수로 반올림했을 때 같은 값이 되는 근거 수치(그대로 또는 ×100),
                       가정 기준값, 가이드라인 값이 하나도 없는 값으로 바꾼다. 단위·자릿수·부호 표기는 원래대로 둔다.
  (b) misplaced        근거에 실제로 있는 다른 값(같은 종류: 비율·금액·주식 수·개수·일수). 그 실행의 근거 전체에서
                       서로 다른 표기값을 고르게 뽑는다. 원래 숫자와 같은 표기가 되는 값은 뺀다.
  (b') misplaced_cited (b) 가운데 가장 어려운 경우: 그 항목이 인용한 근거 안에 있는 다른 값에서만 뽑는다.
  (b)·(b')의 세부 분류(바뀐 값이 근거의 어디에 있는지, 적힌 자릿수 기준)
      b1 그 항목이 인용하지 않은 근거에만 있음
      b2 인용 근거에 있으나 원래 숫자와 다른 필드(지표) 또는 다른 종목의 값
      b3 인용 근거의 같은 필드·같은 종목, 다른 행(분기)의 값 — 지표·종목 대조로는 구별할 수 없고, 문장이 말하는 분기와
         근거 값의 분기를 견주는 분기 대조(reason wrong_period)로만 잡힌다
탐지
  새 대조: 바뀐 숫자 자리(span)가 unmatched 에 나오면 탐지. 옛 대조: 같은 필드의 unmatched 에 바뀐 값이 나오면 탐지.
  옛 대조는 submit_brief 와 같은 필드만 본다(추가 질의는 보지 않는다).
대상 숫자
  새 대조가 문장에서 뽑는 숫자 가운데 식별자(CIK·CRD·종목명 속 숫자), '3억 3,848만'처럼 이어 쓴 금액, 원래 브리프에서
  이미 확인되지 않은 숫자는 뺀다. 옛 대조가 아예 뽑지 않는 숫자(예: '51일', '2개 분기 연속')도 대상에 넣고 따로 센다.
"""

from __future__ import annotations

import argparse
import copy
import glob
import json
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from diligent.grounding import (_SCALE, _name_kind, check_brief_scoped, check_texts, cited_scope,  # noqa: E402
                                extract_numbers, quoted_strings, scan_numbers)

DEFAULT_SEED = 20261111
DEFAULT_OUT = ROOT / "docs" / "eval" / "grounding_injection.json"
REVIEWER_RUN = "tests/fixtures/old_runs/20261110-111535-5208ab.json"  # 심사자가 3-2절 실험에 쓴 실데이터 실행
# 같은 문장을 지금 형식의 Akre 실행(2026Q1→Q2)에 넣어 본다. 옛 형식 실행은 종목 상세 근거(E22)에 분기 표시가 없어 분기 대조를 하지 못한다.
CURRENT_FORMAT_RUN = "demo_runs/20261111-101456-2d5ed2.json"
DEFAULT_RUNS = ["demo_runs/*.json", "tests/fixtures/old_runs/*.json"]  # 커밋된 입력만(runs/ 는 .gitignore 대상)


class MissingInput(SystemExit):
    """입력 실행 파일이 없을 때: 빈 결과를 쓰지 않고 멈춘다."""
GENERIC = {"old", "new", "value", "threshold", "threshold_high", "before", "after", "limit", "actual"}
NUMERIC = re.compile(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[+-]?\d+(?:\.\d+)?")


# ---------------------------------------------------------------- 입력

def load_runs(patterns: list[str]) -> list[tuple[str, dict]]:
    """실행 결과 파일 → (파일, result). 같은 run_id 는 한 번만. 브리프가 접수된 실행만.
    패턴(또는 파일 경로)에 맞는 파일이 하나도 없거나 읽을 수 없는 파일이 있으면 멈춘다(빈 결과를 쓰지 않는다)."""
    seen, out = set(), []
    for pat in patterns:
        files = sorted(glob.glob(str(ROOT / pat)))
        if not files:
            raise MissingInput(f"입력 실행이 없습니다: {pat} (파일을 옮겼다면 --runs 또는 DEFAULT_RUNS 를 고치세요)")
        for p in files:
            try:
                r = json.load(open(p, encoding="utf-8")).get("result") or {}
            except (OSError, ValueError, AttributeError) as e:
                if Path(p).name.startswith("2026"):  # baseline_*.json 같은 실행 결과가 아닌 파일은 건너뛴다
                    raise MissingInput(f"실행 파일을 읽을 수 없습니다: {p}: {e}") from e
                continue
            if not r.get("brief") or r.get("run_id") in seen or r.get("status") != "completed":
                continue
            seen.add(r["run_id"])
            out.append((str(Path(p).relative_to(ROOT)), r))
    return out


def _git(*args: str) -> str | None:
    try:
        p = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def git_info(path: str) -> dict:
    """입력 파일의 git 경로·내용 해시(git blob)·커밋 여부. git 이 없으면 해시와 여부는 None."""
    blob = _git("hash-object", "--", path)
    committed = _git("rev-parse", "--verify", "-q", f"HEAD:{path}")
    return {"git_path": path, "git_blob": blob, "committed": committed is not None if blob else None,
            "unchanged_since_commit": (blob == committed) if blob and committed else (False if blob else None)}


def brief_fields(brief: dict) -> list[tuple[str, tuple]]:
    """(필드 이름, 브리프 안의 위치). 이름은 check_brief_scoped·submit_brief 의 필드 이름과 같다."""
    out = [("한 줄 결론", ("overall", "headline")), ("종합 요약", ("overall", "summary"))]
    for i, s in enumerate(brief.get("assumption_status") or []):
        out.append((f"가정 {s.get('assumption_id')} 상태 설명", ("assumption_status", i, "summary")))
    for i, t in enumerate(brief.get("top_signals") or []):
        for name, key in (("제목", "headline"), ("중요한 이유", "why_it_matters"), ("반대 측 검증 메모", "redteam_note")):
            out.append((f"신호 {t.get('signal_id')} {name}", ("top_signals", i, key)))
    for i, d in enumerate(brief.get("discarded") or []):
        out.append((f"버린 신호 {d.get('signal_id')} 사유", ("discarded", i, "reason")))
    for i, _ in enumerate(brief.get("ddq_questions") or []):
        for name, key in (("질문", "question"), ("사유", "reason")):
            out.append((f"추가 질의 {i + 1} {name}", ("ddq_questions", i, key)))
    return out


def get_at(brief, loc):
    cur = brief
    for k in loc:
        cur = cur.get(k) if isinstance(cur, dict) else (cur[k] if isinstance(cur, list) and k < len(cur) else None)
        if cur is None:
            return ""
    return cur if isinstance(cur, str) else ""


def set_at(brief, loc, value):
    cur = brief
    for k in loc[:-1]:
        cur = cur[k]
    cur[loc[-1]] = value


OLD_FIELD_PREFIXES = ("한 줄 결론", "종합 요약", "가정 ", "신호 ", "버린 신호 ")


def old_fields(brief: dict) -> dict[str, str]:
    """submit_brief 가 check_texts 에 넘기는 필드(추가 질의 제외)."""
    return {name: get_at(brief, loc) for name, loc in brief_fields(brief) if name.startswith(OLD_FIELD_PREFIXES)}


def walk_leaves(evidence: list[dict]):
    """근거 data 의 숫자 → (근거 ID, 경로, 값, 필드 이름, 종목).

    필드 이름: 행 번호·old/new 를 뺀 키(분기만 다른 값은 같은 이름). 가정 점검 행의 value 는 지표 이름,
    기준값은 '지표.threshold'. 경로 표기는 check_brief_scoped 의 path 와 같다."""
    out = []

    def walk(eid, v, path, key, anc, metric, issuer):
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, (int, float)):
            if key in ("threshold", "threshold_high"):
                name = f"{metric or anc}.threshold"
            elif key in GENERIC:
                name = metric or anc
            else:
                name = key
            out.append((eid, path, float(v), re.sub(r"_(?:old|new)(?=_|$)", "", name or ""), issuer))
        elif isinstance(v, dict):
            m = v["metric"] if isinstance(v.get("metric"), str) else metric
            iss = v["issuer"] if isinstance(v.get("issuer"), str) else issuer
            for k, x in v.items():
                walk(eid, x, f"{path}.{k}" if path else str(k), str(k), key if key not in GENERIC else anc, m, iss)
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(eid, x, f"{path}[{i}]", key, anc, metric, issuer)

    for e in evidence:
        walk(e["id"], e.get("data"), "", "", "", None, None)
    return out


def leaf_kind(name: str) -> str:
    """값의 종류: 새 대조와 같은 이름 규칙(grounding._name_kind)을 쓴다."""
    k = _name_kind((name or "").split(".")[0])
    return "other" if k == "unknown" else k


def string_values(evidence: list[dict]) -> list[float]:
    """근거 문자열 속 단위가 붙은 수치('50% 이상 75% 미만', '19개'). 새 대조도 이것을 근거 값으로 읽는다."""
    out = []

    def walk(v):
        if isinstance(v, str):
            for tok in scan_numbers(v):
                if tok.kind in ("pct", "usd", "amount", "count", "days", "shares", "quarters"):
                    out.append(tok.scaled / 100.0 if tok.kind == "pct" else tok.scaled)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    for e in evidence:
        walk(e.get("data"))
    return out


def strings_for_old(evidence: list[dict]) -> list[str]:
    """EvidenceStore.strings() 와 같다(data 와 제목의 숫자가 든 문자열)."""
    out = set()

    def walk(v):
        if isinstance(v, str):
            if len(v) >= 4 and any(ch.isdigit() for ch in v):
                out.add(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    for e in evidence:
        walk(e.get("data"))
        walk(e.get("title"))
    return sorted(out, key=len, reverse=True)


def numbers_for_old(evidence: list[dict]) -> list[float]:
    return [v for _, _, v, _, _ in walk_leaves(evidence)]


# ---------------------------------------------------------------- 숫자 표기

def numeric_parts(s: str):
    """'-1,009,936,876' → (부호, 소수 자릿수, 쉼표 사용, 절댓값)."""
    sign = s[0] if s[:1] in "+-" else ""
    body = s.lstrip("+-")
    decimals = len(body.split(".")[1]) if "." in body else 0
    return sign, decimals, "," in body, float(body.replace(",", ""))


def fmt(x: float, decimals: int, comma: bool, sign: str) -> str:
    body = f"{abs(x):,.{decimals}f}" if comma else f"{abs(x):.{decimals}f}"
    return f"{sign}{body}"


def unit_scale(tok) -> float:
    if tok.unit == "bp":
        return 0.01
    return _SCALE.get(tok.unit, 1.0) if tok.unit in _SCALE else 1.0


def rep_values(kind: str, leaf_value: float) -> list[float]:
    """근거 값이 문장에 적힐 수 있는 값(비율 → %)."""
    return [leaf_value * 100.0] if kind == "pct" else [leaf_value]


COMPAT = {"pct": ("ratio",), "usd": ("usd",), "amount": ("usd", "shares", "count"), "shares": ("shares",),
          "count": ("count", "flag"), "days": ("days",), "multiple": ("multiple",)}


def compat_kinds(tok) -> tuple:
    if tok.kind == "plain":
        if not float(tok.scaled).is_integer():
            return ("multiple",)
        return ("usd", "shares", "count", "days") if abs(tok.scaled) >= 1000 else ("count", "days")
    return COMPAT.get(tok.kind, ())


# ---------------------------------------------------------------- 실험

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--runs", nargs="*", default=DEFAULT_RUNS)
    ap.add_argument("--previous", help="앞서 만든 결과 파일: 그 숫자를 새 결과의 previous 에 남겨 바뀐 점을 보이게 한다")
    ap.add_argument("--inputs-from", help="앞서 만든 결과 파일의 입력(inputs.patterns)과 시드를 그대로 쓴다(같은 결과가 나오는지 확인할 때)")
    args = ap.parse_args()
    if args.inputs_from:
        prior = json.loads(Path(args.inputs_from).read_text(encoding="utf-8"))
        args.runs = list(prior["inputs"]["patterns"])
        args.seed = prior.get("seed", args.seed)
    previous = previous_summary(Path(args.previous)) if args.previous else None
    rng = random.Random(args.seed)

    runs = load_runs(args.runs)
    variants: list[dict] = []
    originals: list[dict] = []
    false_rejections: list[dict] = []
    inputs = []
    for path, r in runs:
        brief, evidence = r["brief"], r["evidence"]
        assumptions, mandate = r.get("assumptions") or [], (r.get("input") or {}).get("mandate")
        source = "synthetic" if (r.get("source") or {}).get("synthetic") else "real"
        old_nums, old_strs = numbers_for_old(evidence), strings_for_old(evidence)
        quoted = quoted_strings(evidence, assumptions)  # 새 대조가 가리는 문자열(이름·코드·지표 이름)과 똑같이
        embedded = string_values(evidence)
        leaves = walk_leaves(evidence)
        by_path = {(eid, p): (name, iss) for eid, p, _, name, iss in leaves}
        scope_of = cited_scope(brief, evidence, assumptions)
        structural = [float(a[k]) for a in assumptions for k in ("threshold", "threshold_high")
                      if isinstance(a.get(k), (int, float)) and not isinstance(a.get(k), bool)]
        structural += [float(v) for v in (mandate or {}).values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        counts = {len(brief.get(k) or []) for k in ("top_signals", "discarded", "ddq_questions", "assumption_status")}

        def run_old(b):
            return check_texts(old_fields(b), old_nums, old_strs)

        def run_new(b):
            return check_brief_scoped(b, evidence, assumptions, mandate)

        new0, old0 = run_new(brief), run_old(brief)
        originals.append({"run_id": r["run_id"], "file": path, "source": source,
                          "new_checked": new0["numbers_checked"], "new_unmatched": new0["numbers_unmatched"],
                          "old_checked": old0["numbers_checked"], "old_unmatched": old0["numbers_unmatched"]})
        for u in new0["unmatched"]:
            false_rejections.append({"run_id": r["run_id"], "file": path, "field": u["field"], "text": u["text"],
                                     "reason": u.get("reason"), "hint": u.get("hint"),
                                     "sentence": get_at(brief, dict(brief_fields(brief))[u["field"]])})
        match_at = {(m["field"], m["span"][0]): m for m in new0["matches"]}
        unmatched_at = {(u["field"], u["span"][0]) for u in new0["unmatched"]}

        def appears(x: float, step: float) -> bool:
            """x(문장에 적힌 값, 단위 반영)가 근거 수치(그대로·×100)·기준값과 그 자릿수에서 같아지는가."""
            for v in [lf[2] for lf in leaves] + embedded:
                for c in (v, v * 100.0):
                    if abs(abs(x) - abs(c)) <= step * (1 + 1e-6):
                        return True
            for v in structural:
                for c in (v, v * 100.0):
                    if abs(abs(x) - abs(c)) <= step * (1 + 1e-6):
                        return True
            return float(x).is_integer() and int(abs(x)) in counts and abs(x) < 20

        n_targets = 0
        for field, loc in brief_fields(brief):
            text = get_at(brief, loc)
            if not text:
                continue
            old_vals0 = [v for _, v, _ in extract_numbers(text, old_strs)] if field.startswith(OLD_FIELD_PREFIXES) else []
            scope = scope_of.get(field, [])
            for tok in scan_numbers(text, quoted):
                m0 = match_at.get((field, tok.start))
                if (field, tok.start) in unmatched_at or m0 is None or m0["rule"] == "identifier" or " " in tok.raw:
                    continue
                num_s = text[tok.nstart:tok.nend].replace("−", "-")
                if not NUMERIC.fullmatch(num_s):
                    continue
                sign, decimals, comma, v0 = numeric_parts(num_s)
                scale = unit_scale(tok)
                step = tok.step
                n_targets += 1
                old_extracts = any(abs(abs(x) - v0) < 1e-9 for x in old_vals0)
                orig_name, orig_issuer = by_path.get((m0.get("evidence_id"), m0.get("path")), (m0["rule"], None))
                base = {"run_id": r["run_id"], "source": source, "field": field, "original": tok.raw,
                        "token_kind": tok.kind, "orig_rule": m0["rule"],
                        "orig_where": f"{m0.get('evidence_id')}:{m0.get('path')}",
                        "in_questions": field.startswith("추가 질의"), "old_extracts": old_extracts}

                def evaluate(kind: str, new_num: str, extra: dict):
                    new_text = text[:tok.nstart] + new_num + text[tok.nend:]
                    b2 = copy.deepcopy(brief)
                    set_at(b2, loc, new_text)
                    gn, go = run_new(b2), run_old(b2)
                    hit_new = next((u for u in gn["unmatched"] if u["field"] == field and u["span"][0] == tok.start), None)
                    injected = float(new_num.replace(",", ""))
                    prev_old = sum(1 for u in old0["unmatched"] if u["field"] == field and abs(u["value"] - injected) < 1e-9)
                    now_old = sum(1 for u in go["unmatched"] if u["field"] == field and abs(u["value"] - injected) < 1e-9)
                    m_new = next((m for m in gn["matches"] if m["field"] == field and m["span"][0] == tok.start), None)
                    a, z = max(0, tok.start - 30), min(len(new_text), tok.start + len(new_num) + 25)
                    variants.append({**base, "kind": kind, "injected": new_num + text[tok.nend:tok.end],
                                     "snippet": new_text[a:z], "detected_old": now_old > prev_old,
                                     "detected_new": hit_new is not None,
                                     "new_reason": hit_new.get("reason") if hit_new else None,
                                     "new_accepted_by": (f"{m_new['rule']} {m_new.get('evidence_id')}:{m_new.get('path')}"
                                                         if m_new else None), **extra})

                # (a) 근거에 없는 값
                for _ in range(300):
                    if v0 == 0:
                        cand = rng.randint(1, 9) if decimals == 0 else round(rng.uniform(0.1, 9.9), decimals)
                    elif decimals == 0 and v0 < 20:
                        cand = v0 + rng.choice([-5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 6, 7, 8])
                    else:
                        cand = v0 * (rng.uniform(0.4, 0.92) if rng.random() < 0.5 else rng.uniform(1.08, 1.8))
                    cand = round(cand, decimals)
                    if cand <= 0 or abs(cand - v0) < 1e-12 or (tok.kind == "pct" and v0 < 100 and cand >= 100):
                        continue
                    if not appears(cand * scale, step):
                        evaluate("absent", fmt(cand, decimals, comma, sign), {})
                        break

                # (b) 근거에 있는 다른 값 / (b') 인용 근거 안의 다른 값
                kinds = compat_kinds(tok)
                pct = tok.kind == "pct"
                plus_before = text[max(0, tok.nstart - 1):tok.nstart] == "+"
                cands: dict[str, list] = defaultdict(list)
                for eid, p, v, name, iss in leaves:
                    if leaf_kind(name) not in kinds:
                        continue
                    for rv in rep_values("pct" if pct else "", v):
                        x = rv / scale
                        if (round(abs(x), decimals) == 0 and v0 != 0) or (plus_before and rv < 0):
                            continue
                        # 부호를 적던 자리면 근거 값의 부호를 그대로, 부호 없이 적던 자리면 절댓값을 쓴다(사람이 쓰는 방식)
                        s = fmt(x, decimals, comma, ("-" if rv < 0 else "") if sign else "")
                        if abs(abs(float(s.replace(",", ""))) - v0) < 1e-12:
                            continue
                        cands[s].append((eid, p, name, iss))

                def category(s: str) -> str:
                    x = abs(float(s.replace(",", ""))) * scale
                    hits = [(eid, p, name, iss) for eid, p, v, name, iss in leaves if leaf_kind(name) in kinds
                            and any(abs(x - abs(c)) <= step * (1 + 1e-6) for c in rep_values("pct" if pct else "", v))]
                    in_scope = [h for h in hits if h[0] in scope]
                    if any(h[2] == orig_name and h[3] == orig_issuer for h in in_scope):
                        return "b3_same_field_other_row"
                    return "b2_other_field_in_cited" if in_scope else "b1_uncited_only"

                if cands:
                    s = rng.choice(sorted(cands))
                    src = cands[s][0]
                    evaluate("misplaced", s, {"category": category(s), "source": f"{src[0]}:{src[1]}"})
                cited = sorted(s for s, srcs in cands.items() if any(e in scope for e, _, _, _ in srcs))
                if cited:
                    s = rng.choice(cited)
                    src = next(x for x in cands[s] if x[0] in scope)
                    evaluate("misplaced_cited", s, {"category": category(s), "source": f"{src[0]}:{src[1]}"})
        inputs.append({"run_id": r["run_id"], "file": path, "source": source, "manager": (r.get("input") or {}).get("manager"),
                       "numbers_new": new0["numbers_checked"], "targets": n_targets})

    for i in inputs:
        i.update(git_info(i["file"]))
    report = summarize(args, inputs, originals, false_rejections, variants)
    report["reviewer_random_percent"] = reviewer_random_percent(args.seed)
    report["reviewer_random_percent"].update(git_info(REVIEWER_RUN))
    report["inputs"]["patterns"] = list(args.runs)
    report["inputs"]["git_head"] = _git("rev-parse", "HEAD")
    report["inputs"]["not_committed"] = [i["git_path"] for i in inputs if i["unchanged_since_commit"] is False]
    if previous:
        report["previous"] = previous
    for path in report["inputs"]["not_committed"]:
        print(f"경고: 커밋되지 않았거나 커밋 뒤 바뀐 입력: {path} (이 상태로는 저장소에서 같은 결과를 재현할 수 없다)",
              file=sys.stderr)
    check_complete(report)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print_table(report)
    print(f"\n→ {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")


def previous_summary(path: Path) -> dict:
    """앞 결과 파일의 요약(탐지 수와 원래 브리프 반려 수). 같은 파일을 --out 으로 덮어써도 남도록 먼저 읽는다."""
    path = path.resolve()
    if not path.exists():
        raise MissingInput(f"앞 결과 파일이 없습니다: {path}")
    old = json.loads(path.read_text(encoding="utf-8"))
    o = old.get("original_briefs") or {}
    rv = old.get("reviewer_random_percent") or {}
    return {"file": str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path),
            "git_head": (old.get("inputs") or {}).get("git_head"), "seed": old.get("seed"), "n_cases": old.get("n_cases"),
            "kinds": old.get("kinds"),
            "breakdown": {k: {c: {x: blk[x] for x in ("n", "detected_new", "rate_new")} for c, blk in b.items()}
                          for k, b in (old.get("breakdown") or {}).items()},
            "original_briefs": {k: o.get(k) for k in ("numbers_checked_new", "rejected_new")},
            "reviewer_new_accepted_values": (rv.get("all_one_decimal_values") or {}).get("new_accepted_values")}


def check_complete(report: dict) -> None:
    """빈 절이 있는 보고서는 쓰지 않는다(입력 파일이 옮겨져 일부 절이 비는 일을 막는다)."""
    problems = []
    if not report["inputs"]["runs"]:
        problems.append("입력 실행 0건")
    kinds = {k["key"]: k for k in report.get("kinds") or []}
    for key in ("absent", "misplaced", "misplaced_cited"):
        if key not in kinds or not kinds[key]["after"]["n"]:
            problems.append(f"변형 {key} 0건")
    if not report["original_briefs"]["numbers_checked_new"]:
        problems.append("원래 브리프의 숫자 0개")
    rv = report.get("reviewer_random_percent") or {}
    if not (rv.get("random_sample", {}).get("n") and rv.get("all_one_decimal_values", {}).get("n")):
        problems.append("심사자 실험 결과 없음")
    if problems:
        raise MissingInput("보고서에 빈 절이 있어 쓰지 않습니다: " + ", ".join(problems))


def reviewer_random_percent(seed: int, n: int = 1000) -> dict | None:
    """심사자 실험(3-2절) 재현: 0.1~100.0% 임의 값을 'Mastercard 비중은 X%다'로 적어 가정 A2 상태 설명(인용 E7, E22)에 넣는다.

    옛 대조는 근거 저장소 전체와, 새 대조는 그 항목이 인용한 근거 안에서 대조한다."""
    p = ROOT / REVIEWER_RUN
    if not p.exists():
        raise MissingInput(f"심사자 실험의 실행 파일이 없습니다: {REVIEWER_RUN} (옮겼다면 REVIEWER_RUN 을 고치세요)")
    r = json.load(open(p, encoding="utf-8"))["result"]
    evidence, assumptions, mandate = r["evidence"], r["assumptions"], (r.get("input") or {}).get("mandate")
    old_nums, old_strs = numbers_for_old(evidence), strings_for_old(evidence)
    a2 = next(x for x in r["brief"]["assumption_status"] if x["assumption_id"] == "A2")

    def passes(x):
        sentence = f"Mastercard 비중은 {x}%다."
        b = {"overall": {"headline": "", "summary": ""}, "assumption_status": [{**a2, "summary": sentence}],
             "top_signals": [], "discarded": [], "ddq_questions": []}
        return (check_texts({"가정 A2 상태 설명": sentence}, old_nums, old_strs)["pass"],
                check_brief_scoped(b, evidence, assumptions, mandate)["pass"])

    rng = random.Random(seed + 1)  # 주입 실험의 난수 순서와 섞이지 않게
    sample = [passes(round(rng.uniform(0.1, 100.0), 1)) for _ in range(n)]
    grid = {i / 10: passes(i / 10) for i in range(1, 1001)}  # 0.1~100.0% 의 소수 첫째 자리 값 전부
    accepted = [x for x, (_, w) in grid.items() if w]
    note = ("새 대조가 받는 값은 인용 근거(E7, E22)에 있는 Mastercard 비중과 그 한도뿐이다. "
            + ("이 실행은 옛 형식이라 종목 상세 근거(E22)에 분기 표시가 없어, 직전 분기 값(18.6%)을 이번 분기 값이라고 쓴 "
               "경우는 구별하지 못한다. 지금 형식의 실행에서는 분기 대조가 반려한다(current_format_run)." if 18.6 in accepted
               else "분기를 말하지 않은 문장이라 최신 분기 값으로 읽으므로, 직전 분기 값(18.6%)은 분기 대조에서 반려된다."))
    cr = json.loads((ROOT / CURRENT_FORMAT_RUN).read_text(encoding="utf-8"))["result"]
    ca2 = next(x for x in cr["brief"]["assumption_status"] if x["assumption_id"] == "A2")

    def passes_current(x):
        b = {"overall": {"headline": "", "summary": ""}, "assumption_status": [{**ca2, "summary": f"Mastercard 비중은 {x}%다."}],
             "top_signals": [], "discarded": [], "ddq_questions": []}
        return check_brief_scoped(b, cr["evidence"], cr["assumptions"], (cr.get("input") or {}).get("mandate"))["pass"]

    current = {"run": CURRENT_FORMAT_RUN, "cited": ca2.get("evidence_ids"),
               "new_accepted_values": [i / 10 for i in range(1, 1001) if passes_current(i / 10)]}
    return {"run": REVIEWER_RUN, "sentence": "Mastercard 비중은 {x}%다.", "field": "가정 A2 상태 설명",
            "cited": a2.get("evidence_ids"),
            "random_sample": {"seed": seed + 1, "n": n, "old_pass": sum(o for o, _ in sample),
                              "new_pass": sum(w for _, w in sample),
                              "old_rate": rate(n, sum(o for o, _ in sample)), "new_rate": rate(n, sum(w for _, w in sample))},
            "all_one_decimal_values": {"n": len(grid), "old_pass": sum(o for o, _ in grid.values()),
                                       "new_pass": sum(w for _, w in grid.values()), "new_accepted_values": accepted},
            "current_format_run": current, "note": note}


FR_CLASS = {  # 원래 브리프에서 새 대조가 확인하지 못한 숫자: 직접 살펴본 판정
    "no_citation": "브리프 쪽 문제: 숫자는 근거에 있으나 이 항목이 근거를 하나도 인용하지 않음(버린 신호 사유에 (E#) 없음)",
    "absent": "브리프 쪽 문제: 근거 수치가 아님(에이전트 자신의 판정 점수 magnitude 가 문장에 들어감)",
    "uncited": "브리프 쪽 문제: 맞는 값이지만 그 값이 든 근거를 이 항목(과 같은 가정의 상태 설명)이 인용하지 않음",
    "wrong_period": "확인 필요: 분기 대조 반려(같은 항목의 다른 분기 값을 문장이 말하는 분기의 값처럼 씀)",
}


def rate(n, k):
    return round(k / n, 4) if n else None


def summarize(args, inputs, originals, false_rejections, variants) -> dict:
    def block(vs):
        n = len(vs)
        return {"n": n, "detected_old": sum(v["detected_old"] for v in vs), "detected_new": sum(v["detected_new"] for v in vs),
                "rate_old": rate(n, sum(v["detected_old"] for v in vs)), "rate_new": rate(n, sum(v["detected_new"] for v in vs))}

    by_kind = defaultdict(list)
    for v in variants:
        by_kind[v["kind"]].append(v)
    breakdown = {}
    for kind, vs in by_kind.items():
        b = {"all": block(vs),
             "real": block([v for v in vs if v["source"] == "real"]),
             "synthetic": block([v for v in vs if v["source"] == "synthetic"]),
             "both_checkers_extract": block([v for v in vs if v["old_extracts"]]),
             "old_does_not_extract": block([v for v in vs if not v["old_extracts"]]),
             "in_questions": block([v for v in vs if v["in_questions"]])}
        if kind != "absent":
            for cat in sorted({v["category"] for v in vs}):
                b[cat] = block([v for v in vs if v["category"] == cat])
                b[cat]["reasons_new"] = dict(sorted(Counter(v["new_reason"] for v in vs
                                                             if v["category"] == cat and v["detected_new"]).items()))
        breakdown[kind] = b
    n_numbers = sum(o["new_checked"] for o in originals)
    n_old_numbers = sum(o["old_checked"] for o in originals)
    for f in false_rejections:
        f["classification"] = FR_CLASS.get(f["reason"], "확인 필요")
    labels = {"absent": "(a) 근거에 없는 값", "misplaced": "(b) 근거의 다른 항목 값",
              "misplaced_cited": "(b') 인용 근거 안의 다른 항목 값"}
    kinds = [{"key": k, "label": labels[k],
              "before": {"n": breakdown[k]["all"]["n"], "detected": breakdown[k]["all"]["detected_old"]},
              "after": {"n": breakdown[k]["all"]["n"], "detected": breakdown[k]["all"]["detected_new"]}}
             for k in ("absent", "misplaced", "misplaced_cited") if k in breakdown]
    misses = defaultdict(list)
    for v in variants:
        if not v["detected_new"]:
            misses[f"{v['kind']}:{v.get('category', 'absent')}"].append(v)
    examples = {}
    for kind, vs in by_kind.items():
        caught = [v for v in vs if v["detected_new"] and not v["detected_old"]]
        missed = [v for v in vs if not v["detected_new"]]
        examples[kind] = {"caught_by_new_only": caught[:6], "missed_by_new": missed[:12]}
    return {
        "experiment": "수치 대조 주입 실험(브리프 숫자를 하나씩 바꿔 대조가 잡아내는지 측정)",
        "generated_by": "scripts/eval_grounding.py",
        "seed": args.seed,
        "checkers": {"before": "diligent.grounding.check_texts (근거 저장소 전체의 숫자와 대조, submit_brief 의 필드)",
                     "after": "diligent.grounding.check_brief_scoped (항목이 인용한 근거 안에서, 지표·종목·자릿수를 맞춰 대조, 추가 질의 포함)"},
        "inputs": {"runs": inputs, "n_runs": len(inputs),
                   "n_real": sum(1 for i in inputs if i["source"] == "real"),
                   "n_synthetic": sum(1 for i in inputs if i["source"] == "synthetic"),
                   "n_target_numbers": sum(i["targets"] for i in inputs)},
        "n_cases": len(variants),
        "kinds": kinds,
        "original_briefs": {"numbers_checked_new": n_numbers, "numbers_checked_old": n_old_numbers,
                            "rejected_new": len(false_rejections), "rejected_old": sum(o["old_unmatched"] for o in originals),
                            "per_run": originals, "rejections_new": false_rejections},
        "breakdown": breakdown,
        "missed_by_new": {cat: [{k: v[k] for k in ("run_id", "field", "original", "injected", "snippet", "source",
                                                   "new_accepted_by")} for v in vs] for cat, vs in misses.items()},
        "examples": examples,
        "misplaced_detected_by_old": [{k: v[k] for k in ("kind", "run_id", "field", "original", "injected", "snippet",
                                                         "category", "source")}
                                      for v in variants if v["kind"] != "absent" and v["detected_old"]],
        "note": ("(a)는 적힌 자릿수로 근거 어디에도 없는 값, (b)는 근거에 실제로 있는 다른 항목 값으로 숫자 하나를 바꾼 변형이다. "
                 "옛 대조는 추가 질의를 보지 않고 날짜처럼 보이는 'N일'·'N개 분기'를 대조하지 않는다. "
                 "b3(인용 근거의 같은 필드, 다른 분기·행의 값)는 분기 대조(reason wrong_period)가 문장이 말하는 분기를 정할 수 "
                 "있을 때만 잡는다. 여러 분기를 말하는 문장('동안', '연속', 나열한 숫자, 범위)은 분기를 정하지 않아 받는다."),
    }


def print_table(rep: dict):
    b = rep["breakdown"]
    o = rep["original_briefs"]

    prev = (rep.get("previous") or {}).get("breakdown") or {}

    def row(name, blk, kind=None, sub="all"):
        line = (f"{name:<40} {blk['n']:>5}  {blk['detected_old']:>5} ({_p(blk['rate_old'])})  {blk['detected_new']:>5} "
                f"({_p(blk['rate_new'])})")
        p = (prev.get(kind) or {}).get(sub)
        return line + (f"   previous new {p['detected_new']:>4}/{p['n']}" if p else "")

    print(f"seed={rep['seed']}  runs={rep['inputs']['n_runs']} (real {rep['inputs']['n_real']}, synthetic "
          f"{rep['inputs']['n_synthetic']})  target numbers={rep['inputs']['n_target_numbers']}  variants={rep['n_cases']}")
    nc = rep["inputs"].get("not_committed") or []
    print(f"inputs: {', '.join(rep['inputs'].get('patterns') or [])}  (git HEAD {str(rep['inputs'].get('git_head'))[:10]}, "
          f"not committed: {len(nc)}{' ' + str(nc) if nc else ''})")
    print(f"{'':<40} {'n':>5}  {'old detected':>14}  {'new detected':>14}")
    for kind, label in (("absent", "(a) value absent from evidence"), ("misplaced", "(b) real value, other item"),
                        ("misplaced_cited", "(b') real value from cited evidence")):
        if kind not in b:
            continue
        print(row(label, b[kind]["all"], kind))
        for sub in ("both_checkers_extract", "in_questions", "b1_uncited_only", "b2_other_field_in_cited",
                    "b3_same_field_other_row"):
            if sub in b[kind] and b[kind][sub]["n"]:
                print(row("    " + sub, b[kind][sub], kind, sub))
    print(f"{'false rejections on original briefs':<40} {o['numbers_checked_new']:>5}  {o['rejected_old']:>5}"
          f"{'':>9}  {o['rejected_new']:>5} ({_p(rate(o['numbers_checked_new'], o['rejected_new']))})")
    for f in o["rejections_new"]:
        print(f"    {f['run_id'][-6:]} {f['field']} '{f['text']}' [{f['reason']}] {f['classification']}")
    rv = rep.get("reviewer_random_percent")
    if rv:
        s, g = rv["random_sample"], rv["all_one_decimal_values"]
        print(f"reviewer replication '{rv['sentence']}' in {rv['field']}: {s['n']} random % → old pass {_p(s['old_rate'])}, "
              f"new pass {_p(s['new_rate'])}; all {g['n']} one-decimal values → old {g['old_pass']}, new {g['new_pass']} "
              f"{g['new_accepted_values']}")
        c = rv.get("current_format_run") or {}
        print(f"    same sentence on {c.get('run')} (cited {c.get('cited')}): new accepts {c.get('new_accepted_values')}")


def _p(x):
    return "  n/a" if x is None else f"{x * 100:5.1f}%"


if __name__ == "__main__":
    main()

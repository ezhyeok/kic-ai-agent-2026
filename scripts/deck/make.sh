#!/usr/bin/env bash
# DiliGent 예선 기획서를 한 번에 만든다.
#
#   scripts/deck/make.sh --team 닉네임 --leader 성명 [--out 경로.pdf] [--allow-placeholders]
#                        [--theme orange|cobalt] [--run 실행기록.json] [--baseline 기준선.json] [--work 폴더]
#                        [--runs auto|frozen|live]  (auto: 주 실행이 demo_runs/ 에 있으면 demo_runs/ 만 읽는다)
#
# 순서: 실행 기록 → data.json → 양식에서 frame.pptx → frame.pdf(LibreOffice) → deck.html 을 찍어 겹침 → 검수와 PNG
# 자리 표시(PLACEHOLDER)가 남아 있으면 --allow-placeholders 없이는 실패한다.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TEAM="(닉네임)"
LEADER="(성명)"
OUT="$ROOT/docs/proposal/deck/out/proposal.pdf"
WORK=""
THEME="orange"
ALLOW=()
COLLECT=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --team) TEAM="$2"; shift 2 ;;
    --leader) LEADER="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --work) WORK="$2"; shift 2 ;;
    --theme) THEME="$2"; shift 2 ;;
    --run) COLLECT+=(--run "$2"); shift 2 ;;
    --baseline) COLLECT+=(--baseline "$2"); shift 2 ;;
    --runs) COLLECT+=(--runs "$2"); shift 2 ;;
    --also) COLLECT+=(--also "$2"); shift 2 ;;
    --allow-placeholders) ALLOW=(--allow-placeholders); shift ;;
    -h|--help) sed -n '2,9p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "모르는 인자: $1" >&2; exit 2 ;;
  esac
done

# 표지 팀명·팀장이 기본 자리 표시 그대로면 제출용(엄격) 빌드는 멈춘다(자리 표시 검사는 이 두 값을 잡지 못한다).
if [[ ${#ALLOW[@]} -eq 0 && ( "$TEAM" == "(닉네임)" || "$LEADER" == "(성명)" || -z "$TEAM" || -z "$LEADER" ) ]]; then
  echo "표지 팀명(--team)과 팀장(--leader)을 넣어야 합니다. 작업본이면 --allow-placeholders 를 붙이십시오." >&2
  exit 2
fi

case "$OUT" in /*) ;; *) OUT="$PWD/$OUT" ;; esac
[[ -n "$WORK" ]] || WORK="$(dirname "$OUT")/work"
case "$WORK" in /*) ;; *) WORK="$PWD/$WORK" ;; esac
mkdir -p "$WORK" "$(dirname "$OUT")"
OTHER="cobalt"; [[ "$THEME" == "cobalt" ]] && OTHER="orange"

cd "$ROOT"
UVRUN=(uv run --no-project --with python-pptx --with lxml --with pypdf --with playwright python)

echo "== 1/4 data.json (데모 주소 QR 은 이 컴퓨터에서 생성)"
uv run --no-project --with segno python scripts/deck/make_qr.py
python3 scripts/deck/collect_data.py "${COLLECT[@]}"

echo "== 2/4 frame.pptx (공식 양식)"
"${UVRUN[@]}" scripts/deck/build_frame.py --out "$WORK/frame.pptx" --team "$TEAM" --leader "$LEADER"

echo "== 3/4 frame.pdf (LibreOffice)"
/usr/bin/python3 scripts/pptx_to_pdf.py "$WORK/frame.pptx" "$WORK/frame.pdf"

echo "== 4/4 내용 겹치기, 검수, PNG"
# PDF 메타데이터의 작성자: 표지 팀명을 받았으면 팀명, 작업본(자리 표시)이면 DiliGent
AUTHOR=()
[[ "$TEAM" != "(닉네임)" && -n "$TEAM" ]] && AUTHOR=(--author "$TEAM")
"${UVRUN[@]}" scripts/deck/render.py --frame "$WORK/frame.pdf" --out "$OUT" --png-dir "$WORK/png" \
  --theme "$THEME" --compare-theme "$OTHER" --compare-pages 1-4 "${ALLOW[@]}" "${AUTHOR[@]}"

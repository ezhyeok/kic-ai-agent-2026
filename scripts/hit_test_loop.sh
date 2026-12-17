#!/bin/bash
# 사후 적중 시험(docs/eval/hit_test/README.md 7절)을 요금제 한도 안에서 끝까지 돌린다. 한도에 걸리면 기다렸다가 이어 돈다.
#   nohup setsid scripts/hit_test_loop.sh >/dev/null 2>&1 &      # 떼어 놓고 돌린다(기록: runs/eval/hit_test/_loop.log)
#   pkill -f hit_test_loop.sh                                    # 멈춘다(돌고 있던 한 건은 끝까지 돈다)
# 순서: 실명 65건 → 시범 실행 실명 1건 다시(7.1절) → 가림 35건 → 시범 실행 가림 1건 다시(7.1절). 채점(score)은 하지 않는다.
# 한도: 주간 창 WEEKLY_LIMIT(기본 70%)·5시간 창 FIVE_HOUR_LIMIT(기본 75%)에 닿으면 WAIT_S(기본 900초)마다 다시 본다.
# 같은 ChatGPT 계정을 다른 일과 함께 쓰므로 hit_test.py 의 기본값(85%·90%)보다 낮게 둔다.
set -u
cd "$(dirname "$0")/.."
LOG=${LOG:-runs/eval/hit_test/_loop.log}
W=${WEEKLY_LIMIT:-70}
F=${FIVE_HOUR_LIMIT:-75}
WAIT=${WAIT_S:-900}
PASSES=${PASSES:-3}          # 실패한 케이스를 다시 돌리는 횟수
PY=.venv/bin/python
mkdir -p "$(dirname "$LOG")"
say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

# 한 번 끝까지(0)이 나올 때까지 돈다. 요금제 보호(2)면 기다렸다 다시, 실행 환경 문제(3) 등은 그대로 돌려준다.
until_done() {
  while true; do
    $PY scripts/hit_test.py run "$@" --weekly-limit "$W" --five-hour-limit "$F" >> "$LOG" 2>&1
    rc=$?
    [ $rc -eq 0 ] && return 0
    [ $rc -eq 2 ] || { say "멈춤(rc=$rc): run $*"; return $rc; }
    sleep "$WAIT"
  done
}

say "시작 · 주간 ${W}% · 5시간 ${F}% · 대기 ${WAIT}초"
for arm in named blind; do
  for pass in $(seq 1 "$PASSES"); do
    say "$arm ${pass}회차"
    until_done --arm "$arm" || exit $?
  done
  flag="runs/eval/hit_test/_rerun_${arm}.done"   # 시범 실행 다시 돌리기는 한 번만
  if [ ! -e "$flag" ]; then
    say "$arm 시범 실행 다시: brown-capital-2026-05-20"
    until_done --arm "$arm" --only brown-capital-2026-05-20 --rerun brown-capital-2026-05-20 || exit $?
    : > "$flag"
  fi
done
say "끝 · 채점: $PY scripts/hit_test.py score"

#!/bin/bash
# 화면(web/ 폴더: index.html, assets/)과 끝난 실행의 정적 사본(data/runs/)을 Vercel에 올린다. /api/* 요청은 Vercel이 분석 서버로
# 넘기면서 비밀 헤더를 붙인다.
#   scripts/deploy_vercel.sh                                  # 운영 배포
#   WEB_DIR=deploy/release/web scripts/deploy_vercel.sh       # 운영 서버(deploy/release)와 같은 화면으로
# 폴더는 scripts/build_vercel_site.py 가 만든다: 화면 복사, 실행 사본(완료·실데이터·숫자 대조 통과), index.html 의 modulepreload 목록,
# vercel.json(.env 의 DILIGENT_PUBLIC_BASE_URL), .env 값이 실리지 않았는지 검사. 검사에 걸리면 배포하지 않는다.
# 필요한 값(.env): DILIGENT_PUBLIC_BASE_URL(분석 서버의 공개 주소), DILIGENT_ORIGIN_SECRET
# Vercel 프로젝트에는 환경변수 DILIGENT_ORIGIN_SECRET 이 같은 값으로 등록돼 있어야 한다.
# 배포 폴더(deploy/vercel_site)는 저장소에 올리지 않는다. 그 안의 .vercel 이 프로젝트 연결 정보다.
set -euo pipefail
cd "$(dirname "$0")/.."
SITE=deploy/vercel_site
WEB_DIR=${WEB_DIR:-web}
[ -d "$SITE/.vercel" ] || { echo "$SITE 가 Vercel 프로젝트에 연결돼 있지 않습니다(vercel link 먼저)" >&2; exit 1; }
.venv/bin/python scripts/build_vercel_site.py --web "$WEB_DIR" --out "$SITE" --backend-from-env
cd "$SITE"
${VERCEL_CLI:-vercel} deploy --prod --yes

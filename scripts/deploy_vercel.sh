#!/bin/bash
# 화면(web/ 폴더: index.html, assets/)만 Vercel에 올린다. /api/* 요청은 Vercel이 분석 서버로 넘기면서 비밀 헤더를 붙인다.
#   scripts/deploy_vercel.sh            # 운영 배포
# 필요한 값(.env): DILIGENT_PUBLIC_BASE_URL(분석 서버의 공개 주소), DILIGENT_ORIGIN_SECRET
# Vercel 프로젝트에는 환경변수 DILIGENT_ORIGIN_SECRET 이 같은 값으로 등록돼 있어야 한다.
# 배포 폴더(deploy/vercel_site)는 저장소에 올리지 않는다. 그 안의 .vercel 이 프로젝트 연결 정보다.
set -euo pipefail
cd "$(dirname "$0")/.."
BASE=$(grep '^DILIGENT_PUBLIC_BASE_URL=' .env | cut -d= -f2-)
[ -n "$BASE" ] || { echo "DILIGENT_PUBLIC_BASE_URL 이 .env 에 없습니다" >&2; exit 1; }
SITE=deploy/vercel_site
WEB_DIR=${WEB_DIR:-web}
mkdir -p "$SITE"
# 화면 파일 전체(index.html, assets/)를 복사한다. 프로젝트 연결 정보(.vercel)와 설정은 남긴다.
find "$SITE" -mindepth 1 -maxdepth 1 ! -name .vercel ! -name vercel.json ! -name .gitignore -exec rm -rf {} +
cp -R "$WEB_DIR"/. "$SITE"/
sed "s|__BACKEND_BASE__|${BASE%/}|" deploy/vercel.template.json > "$SITE/vercel.json"
[ -d "$SITE/.vercel" ] || { echo "$SITE 가 Vercel 프로젝트에 연결돼 있지 않습니다(vercel link 먼저)" >&2; exit 1; }
cd "$SITE"
${VERCEL_CLI:-vercel} deploy --prod --yes

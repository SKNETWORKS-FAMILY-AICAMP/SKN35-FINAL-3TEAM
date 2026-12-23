#!/usr/bin/env bash
# EC2 에서 새 버전으로 바꾼다 (.github/workflows/deploy.yml 이 Systems Manager 로 실행). 실패하면 직전 버전으로 되돌린다.
#   deploy.sh <이미지 앞부분> <태그> <compose.yaml 의 base64>
# 서버의 /opt/argus 에는 .env 와 모델·Gmail 연결 정보가 미리 있어야 한다. .env 는 IMAGE_ 두 줄만 바꾼다.
set -euo pipefail
umask 077
prefix=$1 tag=$2 compose=$3
cd "${ARGUS_DIR:-/opt/argus}"
exec 9>.deploy.lock; flock -w 60 9

export DOCKER_CONFIG; DOCKER_CONFIG=$(mktemp -d); trap 'rm -rf -- "$DOCKER_CONFIG"' EXIT
registry=${prefix%%/*}
if [[ $registry == *.dkr.ecr.*.amazonaws.com ]]; then
  region=${registry#*.dkr.ecr.}; region=${region%%.*}
  /usr/local/bin/aws ecr get-login-password --region "$region" | docker login --username AWS --password-stdin "$registry" >/dev/null 2>&1
fi

cp .env .env.prev; cp compose.yaml compose.prev.yaml
restore() { cp .env.prev .env; cp compose.prev.yaml compose.yaml; }
fail() { echo "배포 중단: $1 (떠 있던 버전은 그대로입니다)" >&2; restore; exit 1; }

base64 -d <<<"$compose" > compose.yaml
{ grep -vE '^IMAGE_(PREFIX|TAG)=' .env.prev; printf 'IMAGE_PREFIX=%s\nIMAGE_TAG=%s\n' "$prefix" "$tag"; } > .env
docker compose config --quiet || fail "compose.yaml 또는 .env 가 잘못됐습니다"
docker compose pull --quiet || fail "이미지를 받지 못했습니다"

# DB 구조는 자동으로 바꾸지 않는다 (팀이 같이 쓰는 DB). 코드와 다르면 멈춘다
# (</dev/null: 이 스크립트는 표준 입력으로 들어오므로, 막지 않으면 docker 가 남은 줄을 읽어 버려 교체 없이 '성공'으로 끝난다)
db() { docker compose run --rm --no-deps -T backend alembic "$1" </dev/null 2>/dev/null | awk '{print $1}' | sort; }
current=$(db current) || fail "DB 구조를 확인하지 못했습니다 (DB 가 이 코드보다 새 것이거나 연결되지 않음)"
[[ -n $current && $current == "$(db heads)" ]] || fail "DB 구조가 코드와 다릅니다 (지금 ${current:-없음}). alembic upgrade head 를 먼저 하세요"

start() { docker compose up -d --no-build --pull never --remove-orphans --wait --wait-timeout 300; }
healthy() {
  local url; url="http://$(docker compose port web 80)"
  curl -fsS -o /dev/null --retry 20 --retry-delay 3 --retry-all-errors --max-time 5 "$url/api/health" && curl -fsS -o /dev/null --max-time 5 "$url/"
}
if ! { start && healthy; }; then
  docker compose logs --tail 30 backend >&2 || true
  echo "새 버전이 정상이 아니라 직전 버전으로 되돌립니다: $tag" >&2
  restore
  { start && healthy && echo "되돌렸습니다." >&2; } || echo "되돌리기도 실패했습니다. 서버에서 docker compose ps · logs 를 확인하세요." >&2
  exit 1
fi

# 서버를 껐다 켜도 정해진 순서대로 다시 띄운다 (compose.yaml 의 restart 설명)
cat > /etc/systemd/system/argus.service <<UNIT
[Unit]
Description=Agent Argus
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=$PWD
ExecStart=/usr/bin/docker compose up -d --no-build --pull never
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload; systemctl enable --quiet argus.service

# 지금 버전과 직전 버전만 남기고 이 저장소의 옛 이미지를 지운다
keep=$( { docker compose config --images; docker compose --env-file .env.prev -f compose.prev.yaml config --images; } | sort -u)
for target in web backend tools; do
  docker images --filter "reference=$prefix-$target:sha-*" --format '{{.Repository}}:{{.Tag}}'
done | while read -r image; do grep -Fxq -- "$image" <<<"$keep" || docker image rm "$image" >/dev/null || true; done
echo "배포했습니다: $tag"

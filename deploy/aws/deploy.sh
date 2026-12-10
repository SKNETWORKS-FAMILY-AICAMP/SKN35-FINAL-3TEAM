#!/usr/bin/env bash
set -euo pipefail
umask 077

registry=$1
region=$2
tag=$3
encoded_compose=$4
app_dir=/opt/agent-argus
deploy_dir=/var/lib/agent-argus-deploy
active="$deploy_dir/current"
services=(api web gmail market extra-mcp drive)

mkdir -p "$deploy_dir"
exec 9>"$deploy_dir/lock"
flock -w 60 9

release=$(mktemp -d "$deploy_dir/$tag.XXXXXX")
docker_config=$(mktemp -d)
export DOCKER_CONFIG="$docker_config"
trap 'rm -rf -- "$docker_config"' EXIT

compose=(docker compose --project-name agent-argus --project-directory "$app_dir" --env-file "$app_dir/.env")
candidate=("${compose[@]}" -f "$release/compose.yaml" -f "$release/images.yaml")
previous=("${compose[@]}" -f "$app_dir/compose.yaml")
if [[ -L "$active" ]]; then
  previous=("${compose[@]}" -f "$active/compose.yaml" -f "$active/images.yaml")
fi

printf '%s' "$encoded_compose" | base64 -d >"$release/compose.yaml"
{
  printf 'services:\n'
  for service in "${services[@]}"; do
    repository=$service
    [[ "$service" != extra-mcp ]] || repository=market
    printf '  %s:\n    image: %s/agent-argus-%s:%s\n' "$service" "$registry" "$repository" "$tag"
  done
} >"$release/images.yaml"

"${candidate[@]}" config --quiet
/usr/local/bin/aws ecr get-login-password --region "$region" |
  docker login --username AWS --password-stdin "$registry"
reclaim_old_api_images() {
  local repository="$registry/agent-argus-api"
  local rollback_images candidates ref containers
  local removed=0

  rollback_images=$("${previous[@]}" config --images) || return 1
  candidates=$(docker image ls --filter "reference=$repository:sha-*" --format '{{.Repository}}:{{.Tag}}') || return 1

  while IFS= read -r ref; do
    [[ "$ref" == "$repository:"* && "${ref##*:}" =~ ^sha-[0-9a-f]{40}$ && "$ref" != "$repository:$tag" ]] || continue
    if grep -Fxq -- "$ref" <<< "$rollback_images"; then
      continue
    fi
    containers=$(docker container ls --all --quiet --filter "ancestor=$ref") || return 1
    [[ -z "$containers" ]] || continue
    if docker image rm "$ref"; then
      removed=1
    fi
  done <<< "$candidates"

  (( removed ))
}

echo "Pulling images for $tag."
if pull_output=$("${candidate[@]}" pull --quiet "${services[@]}" 2>&1); then
  printf '%s\n' "$pull_output"
else
  printf '%s\n' "$pull_output" >&2
  [[ "$pull_output" == *"no space left on device"* ]] || exit 1
  echo "EC2 ran out of image storage. Removing unused older Agent Argus API images and retrying." >&2
  if ! reclaim_old_api_images; then
    echo "No API images could be safely removed. Check space on the Docker and containerd filesystems." >&2
    exit 1
  fi
  "${candidate[@]}" pull --quiet "${services[@]}"
fi
echo "Images pulled. Starting services for $tag."

healthy() {
  local curl_args=(--fail --silent --show-error --output /dev/null --noproxy '*' --max-time 5
    --retry 60 --retry-delay 2 --retry-all-errors --retry-max-time 120)
  curl "${curl_args[@]}" http://127.0.0.1:8000/health &&
    curl "${curl_args[@]}" http://127.0.0.1:8080/
}

start() {
  "$@" up -d --no-build --pull never --wait --wait-timeout 120 --remove-orphans
}

if start "${candidate[@]}" && healthy && ln -sfnT "$release" "$active"; then
  echo "Deployment $tag is healthy."
  exit 0
fi

echo "Deployment $tag failed. Restoring the previously running release." >&2
if start "${previous[@]}" && healthy; then
  echo 'Previous release restored.' >&2
else
  echo 'Rollback did not pass its health check. Inspect docker compose ps and logs on EC2.' >&2
fi
exit 1

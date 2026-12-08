#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
mode=${1:?Specify check or apply}
candidate=${2:?Specify the candidate gateway configuration}
[[ $mode == check || $mode == apply ]]
cd /opt/library/apps
old=sha-dded2e25e4aa
release=sha-d655be820eb7
revision=d655be820eb767f8b53d5e3c2bbc46642de85a62
compose=(docker compose -f compose.yml -f workers.yml)
services=(users catalog lending frontend outbox-publisher catalog-consumer lending-maintenance)
case $(hostname) in
    library-vm1) local_ip=192.168.56.11; peer_ip=192.168.56.12 ;;
    library-vm2) local_ip=192.168.56.12; peer_ip=192.168.56.11 ;;
    *) exit 1 ;;
esac

gateway() {
    curl --cacert certs/local-ca.crt --max-time 5 --fail --silent --show-error "https://$1:8080$2"
}
ready() {
    for port in 8001 8002 8003; do
        curl --max-time 5 --fail --silent --show-error "http://$1:$port/health/ready" >/dev/null || return 1
    done
    [[ $(gateway "$1" /_gateway/health) == gateway-ok ]] || return 1
    gateway "$1" '/catalog/books?page_size=1' >/dev/null
}
tag=$(grep '^IMAGE_TAG=' .env)
[[ $tag == "IMAGE_TAG=$old" || $tag == "IMAGE_TAG=$release" ]]
grep -Fx 'PRIMARY_HOST=192.168.56.12' .env >/dev/null
grep -Fx 'STANDBY_HOST=192.168.56.11' .env >/dev/null
ready "$peer_ip"
ready "$local_ip"
for app in users catalog lending frontend; do
    image="ghcr.io/tvink2283221337-sys/devops-$app"
    docker image inspect "$image:$old" >/dev/null
    [[ $(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image:$release") == "$revision" ]]
done
current=$("${compose[@]}" ps -q nginx)
nginx_image=$(docker inspect -f '{{.Image}}' "$current")
docker run --rm --pull never --network none \
    --mount "type=bind,src=$candidate,dst=/etc/nginx/conf.d/default.conf,readonly" \
    --mount "type=bind,src=$PWD/certs/server.crt,dst=/etc/nginx/certs/server.crt,readonly" \
    --mount "type=bind,src=$PWD/certs/server.key,dst=/etc/nginx/certs/server.key,readonly" \
    "$nginx_image" nginx -t
IMAGE_TAG=$release "${compose[@]}" config --quiet
verify_release() {
    for path in /users/ui.js /catalog/book.html /catalog/staff.html /assets/common.js /lending/views.js; do
        gateway "$local_ip" "$path" >/dev/null
    done
    for app in "${services[@]}"; do
        id=$("${compose[@]}" ps -q "$app")
        [[ $(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "$id") == 'running 0' ]]
        [[ $(docker inspect -f '{{.Config.Image}}' "$id") == *":$release" ]]
    done
}
if [[ $tag == "IMAGE_TAG=$release" ]]; then
    cmp -- gateway.conf "$candidate"
    verify_release
    echo "$local_ip: release already deployed and verified"
    exit
fi
if [[ $mode == check ]]; then
    echo "$local_ip: rollout preflight passed"
    exit
fi

exec 9>/run/lock/library-app-rollout.lock
flock -n 9
[[ $(grep '^IMAGE_TAG=' .env) == "IMAGE_TAG=$old" ]]
snapshot=$(mktemp -d /opt/library/apps/.rollout-XXXXXXXX)
cp -a -- .env gateway.conf "$snapshot/"
peer_log="$snapshot/peer-health.log"
(
    while :; do
        if ready "$peer_ip"; then state=ok; else state=failed; fi
        printf '%s %s %s\n' "$(date -u --iso-8601=seconds)" "$peer_ip" "$state"
        sleep 3
    done
) >"$peer_log" 2>&1 &
watcher=$!
trap 'kill "$watcher" 2>/dev/null || true; wait "$watcher" 2>/dev/null || true' EXIT

reconcile() {
    # Recreate the bind-mounted gateway first so it sees the replacement inode.
    "${compose[@]}" up -d --no-deps --pull never --force-recreate --wait --wait-timeout 120 nginx &&
    "${compose[@]}" up -d --no-deps --pull never --wait --wait-timeout 120 "${services[@]}"
}
rollback() {
    local rc=$?
    trap - ERR
    printf 'Rollout failed on %s. Restoring %s\n' "$local_ip" "$snapshot" >&2
    if cp -aT -- "$snapshot/.env" .env && cp -aT -- "$snapshot/gateway.conf" gateway.conf &&
       reconcile && ready "$local_ip"; then
        echo 'Rollback verified' >&2
    else
        echo 'Rollback needs operator attention' >&2
    fi
    exit "$rc"
}
trap rollback ERR
sed "s/^IMAGE_TAG=.*/IMAGE_TAG=$release/" .env >"$snapshot/staged.env"
cp -- "$snapshot/staged.env" .env
install -m "$(stat -c '%a' gateway.conf)" "$candidate" "$snapshot/staged-gateway.conf"
mv -T -- "$snapshot/staged-gateway.conf" gateway.conf
reconcile
ready "$local_ip"
ready "$peer_ip"
verify_release
grep -q ' ok$' "$peer_log"
if grep -q ' failed$' "$peer_log"; then false; fi
trap - ERR
printf '%s: rollout verified, snapshot=%s, peer checks=%s\n' "$local_ip" "$snapshot" "$(grep -c ' ok$' "$peer_log")"

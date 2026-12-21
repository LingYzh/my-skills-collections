#!/usr/bin/env bash
set -euo pipefail
die() { echo "$1" >&2; exit 1; }
mode=${1:?}
stack=${2:?}
[[ $mode == check || $mode == upload || $mode == publish ]] || die "Unknown operation"
[[ $stack =~ ^(web|java|php)$ ]] || die "Unexpected stack"
[[ ${BITBUCKET_BRANCH:-} == "${ALLOWED_BRANCH:?}" ]] || die "Branch not allowed"
repo=${BITBUCKET_REPO_FULL_NAME:?}
[[ $repo =~ ^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$ ]] || die "Invalid repository"
[[ ${SFTP_HOST:?} =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ && ${SFTP_USER:?} =~ ^[a-z_][a-z0-9_-]*$ ]] || die "Invalid endpoint"
port=${SFTP_PORT:-22}
[[ $port =~ ^[1-9][0-9]{0,4}$ && $port -le 65535 ]] || die "Invalid port"
umask 077
tmp=$(mktemp -d)
trap 'rm -f -- "$tmp/key" "$tmp/hosts" "$tmp/status" "$tmp/expected" "$tmp/upload.json" "$tmp/request" "$tmp/receipt"; rmdir "$tmp"' EXIT
printf '%s' "${SFTP_KEY_B64:?}" | base64 -d > "$tmp/key"
unset SFTP_KEY_B64
printf '%s\n' "${SFTP_KNOWN_HOSTS:?}" > "$tmp/hosts"
transfer() {
    sftp -q -F /dev/null -b - -P "$port" -i "$tmp/key" \
        -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=12 \
        -o StrictHostKeyChecking=yes -o GlobalKnownHostsFile=/dev/null \
        -o UserKnownHostsFile="$tmp/hosts" "$SFTP_USER@$SFTP_HOST"
}
transfer <<EOF
cd /incoming
get /status/preflight "$tmp/status"
EOF
mapfile -t lines < "$tmp/status"
(( ${#lines[@]} == 1 )) || die "Expected a single status line"
read -r state target env kind epoch extra <<< "${lines[0]}"
[[ $state == PASS && $target == "$repo" && $env == staging && $kind == "$stack" && -z $extra ]] || die "Environment mismatch or server check failed"
[[ $epoch =~ ^[1-9][0-9]{9}$ ]] || die "Bad timestamp"
age=$(( $(date +%s) - epoch ))
(( age >= 0 && age <= 300 )) || die "Expired status or clock drift"
echo "Preflight passed for $repo staging $stack"
if [[ $mode == check ]]; then exit 0; fi
cd bundle
commit=${BITBUCKET_COMMIT:?}
build=${BITBUCKET_BUILD_NUMBER:?}
[[ $commit =~ ^[a-f0-9]{40}$ && $build =~ ^[1-9][0-9]*$ ]] || die "Bad commit or build ID"
printf '%s %s %s %s\n' "$repo" "$commit" "$build" "$stack" > "$tmp/expected"
expected=$(sha256sum "$tmp/expected")
actual=$(sha256sum identity.txt)
[[ ${expected%% *} == ${actual%% *} ]] || die "Artifact identity mismatch"
test -s app.tar.gz
test -s app.sha256
digest=$(sha256sum app.tar.gz)
[[ $digest == "$(cat app.sha256)" ]] || die "Digest mismatch"
run_id=$BITBUCKET_PIPELINE_UUID
step_id=$BITBUCKET_STEP_UUID
uuid='^\{[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}$'
[[ $run_id =~ $uuid && $step_id =~ $uuid ]] || die "Bad pipeline or step UUID"
printf '{"pipeline_uuid":"%s","step_uuid":"%s"}\n' "$run_id" "$step_id" > "$tmp/upload.json"
id="b$build-$commit"
if [[ $mode == publish ]]; then
    # The receiver must independently authenticate the upload and write a read-only receipt.
    printf '%s\n' "$run_id" > "$tmp/request"
    transfer <<EOF
put "$tmp/request" /requests/$id.part
rename /requests/$id.part /requests/$id.request
EOF
    for attempt in {1..24}; do
        if transfer >/dev/null 2>&1 <<EOF
get /results/$id.txt "$tmp/receipt"
EOF
        then
            printf 'OK %s %s %s %s %s\n' "$env" "$build" "$commit" "$run_id" "${digest%% *}" > "$tmp/expected"
            cmp -s "$tmp/expected" "$tmp/receipt" || die "Release rejected or receipt mismatch"
            echo "Verified receipt for $id"
            exit 0
        fi
        sleep 5
    done
    die "Unknown outcome. Inspect release state before retrying."
fi
transfer <<EOF
mkdir /incoming/$id
cd /incoming/$id
put app.tar.gz app.tar.gz.part
rename app.tar.gz.part app.tar.gz
put app.sha256
put "$tmp/upload.json" upload.json
put identity.txt identity.part
rename identity.part identity.txt
EOF
echo "Staged $id only. No release requested."
printf 'ARTIFACT_UPLOAD_V1 %s %s %s %s\n' "$env" "$build" "$commit" "${digest%% *}"

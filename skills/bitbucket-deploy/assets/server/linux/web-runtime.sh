#!/usr/bin/env bash
# Static HTTPS origin only. Compare actual bytes and TLS identity, never an HTTP status alone.
set -euo pipefail
[[ ${1:-} == web && ${SITE_HOST:?} =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]+$ ]]
[[ $SITE_HOST != *.invalid && ${ORIGIN_IPV4:?} =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]
[[ ${SITE_ROOT:?} == /* && -d $SITE_ROOT && ${ASSET_PATH:?} =~ ^[a-zA-Z0-9_][a-zA-Z0-9_./-]*$ ]]
[[ $ASSET_PATH != *..* && $ASSET_PATH != index.html && $ASSET_PATH != REPLACE_* ]]
root=$(realpath -e -- "$SITE_ROOT")
[[ $root != / ]]
tmp=$(mktemp)
trap 'rm -f -- "$tmp"' EXIT
for file in index.html "$ASSET_PATH"; do
    local_file=$(realpath -e -- "$root/$file")
    [[ $local_file == "$root/"* && -f $local_file && -s $local_file ]]
    path=$file
    if [[ $file == index.html ]]; then path=''; fi
    code=$(curl --disable --noproxy '*' --silent --show-error --max-time 10 \
        --resolve "$SITE_HOST:443:$ORIGIN_IPV4" --max-filesize 16777216 \
        --output "$tmp" --write-out '%{response_code}' "https://$SITE_HOST/$path")
    [[ $code == 200 ]]
    cmp -s -- "$tmp" "$local_file"
done
[[ $(realpath -e -- "$SITE_ROOT") == "$root" ]]

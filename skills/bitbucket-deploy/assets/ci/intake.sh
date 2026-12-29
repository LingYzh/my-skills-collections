#!/usr/bin/env bash
set -euo pipefail
die() { echo "$1" >&2; exit 1; }
mode=${1:?}
stack=${2:?}
[[ $mode == check || $mode == upload || $mode == publish ]] || die "INVALID_MODE 仅允许预检、上传或发布。"
[[ $stack =~ ^(web|java|php)$ ]] || die "INVALID_STACK 核对项目类型和打包入口。"
[[ ${BITBUCKET_BRANCH:-} == "${ALLOWED_BRANCH:?}" ]] || die "WRONG_TARGET 当前分支不在此环境的允许范围。"
repo=${BITBUCKET_REPO_FULL_NAME:?}
[[ $repo =~ ^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$ ]] || die "WRONG_TARGET 仓库标识无效。"
[[ ${SFTP_HOST:?} =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ && ${SFTP_USER:?} =~ ^[a-z_][a-z0-9_-]*$ ]] || die "STATUS_UNAVAILABLE 检查目标环境的 SFTP 账号和地址。"
port=${SFTP_PORT:-22}
[[ $port =~ ^[1-9][0-9]{0,4}$ && $port -le 65535 ]] || die "STATUS_UNAVAILABLE 端口配置无效。"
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
(( ${#lines[@]} == 1 )) || die "STATUS_INVALID 预检报告格式异常。"
read -r state target env kind epoch extra <<< "${lines[0]}"
[[ $state == PASS && $target == "$repo" && $env == staging && $kind == "$stack" && -z $extra ]] || die "STATUS_INVALID 环境不匹配或服务器预检失败。请核对预检服务。"
[[ $epoch =~ ^[1-9][0-9]{9}$ ]] || die "STATUS_STALE 时间戳无效。"
age=$(( $(date +%s) - epoch ))
(( age >= 0 && age <= 300 )) || die "STATUS_STALE 预检已过期或时钟不同步。请检查预检服务。"
echo "预检通过 $repo staging $stack"
if [[ $mode == check ]]; then exit 0; fi
cd bundle
commit=${BITBUCKET_COMMIT:?}
build=${BITBUCKET_BUILD_NUMBER:?}
[[ $commit =~ ^[a-f0-9]{40}$ && $build =~ ^[1-9][0-9]*$ ]] || die "STALE_COMMIT 提交或构建编号无效。"
printf '%s %s %s %s\n' "$repo" "$commit" "$build" "$stack" > "$tmp/expected"
expected=$(sha256sum "$tmp/expected")
actual=$(sha256sum identity.txt)
[[ ${expected%% *} == ${actual%% *} ]] || die "ARTIFACT_MISMATCH 归档来源不匹配。"
test -s app.tar.gz
test -s app.sha256
digest=$(sha256sum app.tar.gz)
[[ $digest == "$(cat app.sha256)" ]] || die "ARTIFACT_MISMATCH 归档摘要不符。"
run_id=$BITBUCKET_PIPELINE_UUID
step_id=$BITBUCKET_STEP_UUID
uuid='^\{[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}$'
[[ $run_id =~ $uuid && $step_id =~ $uuid ]] || die "AUTH_REJECTED 运行或步骤标识无效。"
printf '{"pipeline_uuid":"%s","step_uuid":"%s"}\n' "$run_id" "$step_id" > "$tmp/upload.json"
id="b$build-$commit"
if [[ $mode == publish ]]; then
    # The receiver must independently authenticate the upload and write a read-only receipt.
    [[ $RELEASE_MARKER =~ ^(0|[1-9][0-9]{0,15})$ && $RELEASE_TREE =~ ^[0-9a-f]{64}$ ]] || die "无效验收标记"
    [[ $RELEASE_PLAN == smart || $RELEASE_PLAN == manual ]] || die "无效发布方式"
    if [[ $RELEASE_MARKER == 0 ]]; then
        [[ $RELEASE_BASE == bootstrap && $RELEASE_PLAN == manual ]] || die "无效首发标记"
    else
        [[ $RELEASE_BASE =~ ^[0-9a-f]{40}$ ]] || die "无效前序提交"
    fi
    printf '{"protocol":2,"run":"%s","marker":"%s","base":"%s","tree":"%s","plan":"%s","contract":"@CONTRACT@"}\n' \
        "$run_id" "$RELEASE_MARKER" "$RELEASE_BASE" "$RELEASE_TREE" "$RELEASE_PLAN" > "$tmp/request"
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
            if ! cmp -s "$tmp/expected" "$tmp/receipt"; then
                read -r kind who num sha run reason extra < "$tmp/receipt" || die "UNKNOWN_RESULT 回执不完整，核对实际版本。"
                [[ $kind == FAILED && $who == "$env" && $num == "$build" && $sha == "$commit" &&
                   $run == "$run_id" && -z $extra && $(wc -l < "$tmp/receipt") == 1 ]] ||
                    die "UNKNOWN_RESULT 回执身份不符，核对版本和服务日志，禁止盲重试。"
                case "$reason" in
                    STALE_COMMIT) die "STALE_COMMIT 分支已更新，未切换。请使用最新版本预演。" ;;
                    BASELINE_MISMATCH) die "BASELINE_MISMATCH 验收基准变化，未切换。请核对标签和站点。" ;;
                    ARTIFACT_MISMATCH) die "ARTIFACT_MISMATCH 产物校验失败，未切换。请检查构建和上传摘要。" ;;
                    AUTH_REJECTED) die "AUTH_REJECTED 来源或授权不符，未切换。请核对入口及环境策略。" ;;
                    PROTOCOL_MISMATCH) die "PROTOCOL_MISMATCH 两端协议不一致，未切换。请核对安装版本。" ;;
                    ROLLED_BACK) die "ROLLED_BACK 验收失败，已恢复旧版并复验。请检查应用和探针。" ;;
                    RECOVERY_PENDING) die "RECOVERY_PENDING 事务恢复中。先核对线上状态，不要重发。" ;;
                    ROLLBACK_FAILED) die "ROLLBACK_FAILED 未确认回滚成功。停止发布，请管理员核对现场。" ;;
                    *) die "UNKNOWN_RESULT 结果未确认。先核对运行、回执和线上版本。" ;;
                esac
            fi
            echo "已核对验收回执 $id"
            exit 0
        fi
        sleep 5
    done
    die "UNKNOWN_RESULT 回执超时，先核对线上版本与服务端记录，禁止盲重试。"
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
echo "已暂存 $id。此步骤未请求切换。"
printf 'ARTIFACT_UPLOAD_V1 %s %s %s %s\n' "$env" "$build" "$commit" "${digest%% *}"

#!/usr/bin/env bash
# Install outside the upload area. Run as the release service account.
set -euo pipefail
umask 022
status=${STATUS_DIR:?}
[[ -d $status && ! -L $status ]] || exit 1
out=$(mktemp "$status/.preflight.XXXXXXXX")
finish() {
    rc=$?
    trap - EXIT
    if (( rc != 0 )); then
        # Invalidate a recent PASS even when an unset variable aborted the probe.
        if ! (printf 'FAIL unavailable\n' > "$out" && chmod 0644 "$out" &&
              mv -Tf -- "$out" "$status/preflight"); then
            echo "Cannot invalidate preflight report" >&2
        fi
    fi
    rm -f -- "$out"
    exit "$rc"
}
trap finish EXIT
publish() {
    printf '%s %s staging %s %s\n' "$1" "$REPO" "$STACK" "$(date +%s)" > "$out"
    chmod 0644 "$out"
    mv -Tf -- "$out" "$status/preflight"
}
fail() { echo "$1" >&2; exit 1; }
[[ ${REPO:?} =~ ^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$ ]] || fail "Bad repository"
[[ ${STACK:?} =~ ^(web|java|php)$ ]] || fail "Bad stack"
[[ ${MIN_FREE_KIB:?} =~ ^[1-9][0-9]{0,12}$ ]] || fail "Set disk budget"
for dir in "${INCOMING_DIR:?}" "${RELEASE_DIR:?}"; do
    [[ -d $dir && ! -L $dir && -x $dir && -r $dir ]] || fail "Directory unavailable"
    available=$(df -Pk -- "$dir" | awk 'END {print $4}') || fail "Disk check error"
    [[ $available =~ ^[0-9]+$ && $available -ge $MIN_FREE_KIB ]] || fail "Insufficient space"
done
[[ -w $RELEASE_DIR ]] || fail "No release directory access"
[[ ${RUNTIME_CHECK:?} == /* && -x $RUNTIME_CHECK && ! -L $RUNTIME_CHECK ]] || fail "Missing runtime probe"
timeout 30 "$RUNTIME_CHECK" "$STACK" >&2 || fail "Runtime probe failed"
publish PASS

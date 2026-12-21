#!/bin/sh
set -eu
case "$1" in
    web) test -s payload/index.html ;;
    java) test -s payload/app.jar ;;
    php) test -s payload/public/index.php && test -s payload/vendor/autoload.php || exit 1 ;;
    *) exit 2 ;;
esac
test ! -L payload
bad=$(find payload \( ! -type f ! -type d \) -o -name '.env*' -o -name '*.key' -o -name '*.pem' -o -name '.git' -o -name 'auth.json' -o -name '.npmrc')
if [ -n "$bad" ]; then
    echo "Blocked file or symlink in payload" >&2
    exit 1
fi
mkdir bundle
tar -czf bundle/app.tar.gz -C payload .
cd bundle
sha256sum app.tar.gz > app.sha256
printf '%s %s %s %s\n' "${BITBUCKET_REPO_FULL_NAME:?}" "${BITBUCKET_COMMIT:?}" "${BITBUCKET_BUILD_NUMBER:?}" "$1" > identity.txt
cat identity.txt app.sha256

#!/bin/sh
# Keep this entry point stable. Deployment permissions belong to the receiving service.
set -eu
test "$#" -eq 2
test "$1" = staging
case "$2" in web|java|php) ;; *) exit 2 ;; esac
apt-get update -qq
apt-get install -y --no-install-recommends openssh-client
exec bash ci/intake.sh upload "$2"

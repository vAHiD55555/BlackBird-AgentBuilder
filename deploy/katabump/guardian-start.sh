#!/bin/sh
# Dedicated BlackBird Guardian launcher for a separate Katabump service.
# Does not start, stop, or modify BlackBird Core.
set -eu

: "${GUARDIAN_HOST:=0.0.0.0}"
: "${GUARDIAN_MODEL_PROVIDER:=mock}"
: "${GUARDIAN_PAPER_ONLY:=true}"
: "${GUARDIAN_DATA_DIR:=/home/container/guardian-data}"
export GUARDIAN_HOST GUARDIAN_MODEL_PROVIDER GUARDIAN_PAPER_ONLY GUARDIAN_DATA_DIR

if [ "$GUARDIAN_PAPER_ONLY" != "true" ] && [ "$GUARDIAN_PAPER_ONLY" != "1" ]; then
  echo "[guardian-boot] refusing startup: paper-only must remain enabled" >&2; exit 2
fi
if [ "$GUARDIAN_MODEL_PROVIDER" != "mock" ]; then
  echo "[guardian-boot] first deployment must use mock provider" >&2; exit 2
fi
if [ -z "${GUARDIAN_SECRET:-}" ] || [ "${#GUARDIAN_SECRET}" -lt 32 ]; then
  echo "[guardian-boot] GUARDIAN_SECRET missing or shorter than 32 characters" >&2; exit 2
fi
if [ -z "${GUARDIAN_USERS:-}" ]; then
  echo "[guardian-boot] GUARDIAN_USERS is required" >&2; exit 2
fi

mkdir -p "$GUARDIAN_DATA_DIR"
probe="$GUARDIAN_DATA_DIR/.guardian-write-check-$$"
(umask 077 && : > "$probe") || { echo "[guardian-boot] data directory is not writable" >&2; exit 2; }
rm -f "$probe"

# Initial isolated deployment must not inherit a Core connection.
unset BLACKBIRD_CORE_URL BLACKBIRD_ADMIN_TOKEN BLACKBIRD_OPERATOR_USERNAME BLACKBIRD_OPERATOR_PASSWORD
echo "[guardian-boot] starting isolated Guardian (mock, paper-only)"
exec python3 -m guardian

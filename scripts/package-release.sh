#!/bin/sh
# Builds the TraceCask release binary and packages a verified release archive.
#
# Outputs:
#   dist/tracecask-<version>-linux-x86_64.tar.gz
#   dist/SHA256SUMS.txt
set -eu

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT_DIR"

fail() {
    printf 'package-release: %s\n' "$*" >&2
    exit 1
}

VERSION="$(awk -F'"' '/version:/ { print $2; exit }' package.blood)"
[ -n "$VERSION" ] || fail "could not read version from package.blood"

if [ -n "${BLOOD:-}" ]; then
    BLOOD_BIN="$BLOOD"
elif command -v blood >/dev/null 2>&1; then
    BLOOD_BIN="$(command -v blood)"
elif [ -x /home/box/.blood/bin/blood ]; then
    BLOOD_BIN=/home/box/.blood/bin/blood
else
    fail "blood toolchain not found (set BLOOD=/path/to/blood)"
fi

OS_NAME="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH_NAME="$(uname -m)"
case "$ARCH_NAME" in
    x86_64|amd64) ARCH_NAME="x86_64" ;;
    arm64|aarch64) ARCH_NAME="aarch64" ;;
    *) fail "unsupported build architecture: $ARCH_NAME" ;;
esac
[ "$OS_NAME" = "linux" ] || fail "this packaging script builds linux release archives (host: $OS_NAME)"

say() {
    printf '%s\n' "$*"
}

say "Building tracecask ${VERSION} with Blood..."
"$BLOOD_BIN" build tracecask.main --opt 3 -o ./tracecask

mkdir -p dist
ARCHIVE_NAME="tracecask-${VERSION}-${OS_NAME}-${ARCH_NAME}.tar.gz"
ARCHIVE_PATH="dist/${ARCHIVE_NAME}"

say "Packaging ${ARCHIVE_PATH}..."
tar -czf "$ARCHIVE_PATH" tracecask

if command -v sha256sum >/dev/null 2>&1; then
    HASH="$(sha256sum "$ARCHIVE_PATH" | cut -d ' ' -f 1)"
elif command -v shasum >/dev/null 2>&1; then
    HASH="$(shasum -a 256 "$ARCHIVE_PATH" | cut -d ' ' -f 1)"
else
    fail "sha256sum or shasum is required"
fi

# Merge into any existing checksum list so multi-platform builds can accumulate entries.
SUMS_TMP="dist/SHA256SUMS.tmp"
: > "$SUMS_TMP"
if [ -f dist/SHA256SUMS.txt ]; then
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        entry_name="$(printf '%s\n' "$line" | awk '{ print $2 }')"
        if [ "$entry_name" != "$ARCHIVE_NAME" ]; then
            printf '%s\n' "$line" >> "$SUMS_TMP"
        fi
    done < dist/SHA256SUMS.txt
fi
printf '%s  %s\n' "$HASH" "$ARCHIVE_NAME" >> "$SUMS_TMP"
mv "$SUMS_TMP" dist/SHA256SUMS.txt

say "Verifying checksum..."
EXPECTED="$(awk -v f="$ARCHIVE_NAME" '$2 == f { print $1; exit }' dist/SHA256SUMS.txt)"
ACTUAL_HASH="$(if command -v sha256sum >/dev/null 2>&1; then sha256sum "$ARCHIVE_PATH" | cut -d ' ' -f 1; else shasum -a 256 "$ARCHIVE_PATH" | cut -d ' ' -f 1; fi)"
[ "$EXPECTED" = "$ACTUAL_HASH" ] || fail "checksum verification failed for ${ARCHIVE_NAME}"
say "  ${ARCHIVE_NAME}  sha256=${ACTUAL_HASH}"
say "Release archive ready: ${ARCHIVE_PATH}"

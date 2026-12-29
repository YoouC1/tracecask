#!/bin/sh
# TraceCask one-click installer (Linux and macOS).
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/YoouC1/tracecask/main/install.sh | sh
#
# Environment overrides:
#   TRACECASK_VERSION           Release version to install (default 0.4.0)
#   TRACECASK_RELEASE_BASE_URL  Base URL hosting the release assets
#   TRACECASK_INSTALL_DIR       Destination directory (default ~/.local/bin)
set -eu

VERSION="${TRACECASK_VERSION:-0.4.0}"
INSTALL_DIR="${TRACECASK_INSTALL_DIR:-$HOME/.local/bin}"
RELEASE_BASE_URL="${TRACECASK_RELEASE_BASE_URL:-https://github.com/YoouC1/tracecask/releases/download/v${VERSION}}"
while [ "${RELEASE_BASE_URL%/}" != "$RELEASE_BASE_URL" ]; do
    RELEASE_BASE_URL="${RELEASE_BASE_URL%/}"
done

say() {
    printf '%s\n' "$*"
}

fail() {
    printf 'tracecask install: %s\n' "$*" >&2
    exit 1
}

detect_os() {
    os_raw="$(uname -s)"
    case "$os_raw" in
        Linux) printf 'linux' ;;
        Darwin) printf 'darwin' ;;
        *) fail "unsupported operating system: $os_raw" ;;
    esac
}

detect_arch() {
    arch_raw="$(uname -m)"
    case "$arch_raw" in
        x86_64|amd64) printf 'x86_64' ;;
        arm64|aarch64) printf 'aarch64' ;;
        *) fail "unsupported architecture: $arch_raw" ;;
    esac
}

fetch() {
    url="$1"
    dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$url" -o "$dest"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$dest" "$url"
    else
        fail "curl or wget is required to download ${url}"
    fi
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d ' ' -f 1
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | cut -d ' ' -f 1
    else
        fail "sha256sum or shasum is required to verify the download"
    fi
}

OS="$(detect_os)"
ARCH="$(detect_arch)"
ARCHIVE_NAME="tracecask-${VERSION}-${OS}-${ARCH}.tar.gz"
ARCHIVE_URL="${RELEASE_BASE_URL}/${ARCHIVE_NAME}"
SUMS_URL="${RELEASE_BASE_URL}/SHA256SUMS.txt"

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tracecask-install.XXXXXX")"
cleanup() {
    rm -rf "$WORK_DIR"
}
trap cleanup EXIT INT TERM

say "TraceCask installer"
say "  version:   ${VERSION}"
say "  platform:  ${OS}-${ARCH}"
say "  source:    ${RELEASE_BASE_URL}"

fetch "$ARCHIVE_URL" "$WORK_DIR/$ARCHIVE_NAME" || fail "failed to download ${ARCHIVE_URL}"
fetch "$SUMS_URL" "$WORK_DIR/SHA256SUMS.txt" || fail "failed to download ${SUMS_URL}"

EXPECTED="$(awk -v f="$ARCHIVE_NAME" '$2 == f { print $1; exit }' "$WORK_DIR/SHA256SUMS.txt")"
[ -n "$EXPECTED" ] || fail "no SHA-256 entry for ${ARCHIVE_NAME} in SHA256SUMS.txt"

ACTUAL="$(sha256_of "$WORK_DIR/$ARCHIVE_NAME")"
if [ "$EXPECTED" != "$ACTUAL" ]; then
    fail "SHA-256 mismatch for ${ARCHIVE_NAME}: expected ${EXPECTED}, got ${ACTUAL}"
fi
say "  checksum:  verified (${ACTUAL})"

mkdir -p "$WORK_DIR/extract"
tar -xzf "$WORK_DIR/$ARCHIVE_NAME" -C "$WORK_DIR/extract" || fail "failed to extract ${ARCHIVE_NAME}"

BIN_PATH="$WORK_DIR/extract/tracecask"
if [ ! -f "$BIN_PATH" ]; then
    BIN_PATH="$(find "$WORK_DIR/extract" -type f -name tracecask | head -n 1 || true)"
fi
[ -n "$BIN_PATH" ] && [ -f "$BIN_PATH" ] || fail "archive did not contain a tracecask binary"

mkdir -p "$INSTALL_DIR"
if command -v install >/dev/null 2>&1; then
    install -m 0755 "$BIN_PATH" "${INSTALL_DIR}/tracecask"
else
    cp "$BIN_PATH" "${INSTALL_DIR}/tracecask"
    chmod 0755 "${INSTALL_DIR}/tracecask"
fi

INSTALLED="${INSTALL_DIR}/tracecask"
"$INSTALLED" version || fail "installed binary failed its version check"

case ":${PATH}:" in
    *":${INSTALL_DIR}:"*) ;;
    *)
        say ""
        say "Add ${INSTALL_DIR} to your PATH:"
        say "  export PATH=\"${INSTALL_DIR}:\$PATH\""
        ;;
esac
say ""
say "TraceCask installed to ${INSTALLED}"

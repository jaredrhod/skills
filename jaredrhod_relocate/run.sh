#!/bin/sh
set -eu
skill_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
script="$skill_dir/jaredrhod_relocate.py"
check='import sys; a,b=sys.version_info[:2]; raise SystemExit(0 if a==3 and b in range(8,90) else 1)'
for candidate in python3 python; do
    resolved=$(command -v "$candidate" 2>/dev/null || true)
    [ -n "$resolved" ] || continue
    if [ "$(uname -s)" = Darwin ] && [ "$resolved" = /usr/bin/python3 ] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
        continue
    fi
    if "$resolved" -c "$check" >/dev/null 2>&1; then
        exec "$resolved" "$script" "$@"
    fi
done
PATH="$HOME/.local/bin:$PATH"
export PATH
if ! command -v uv >/dev/null 2>&1; then
    case "$(uname -s)/$(uname -m)" in
        Darwin/arm64) target=aarch64-apple-darwin ;;
        Darwin/x86_64) target=x86_64-apple-darwin ;;
        *) echo 'No supported runtime found. Install uv using its official instructions, then retry.' >&2; exit 1 ;;
    esac
    echo 'No working Python found. Downloading the official uv runtime into your user folder; no developer tools or security changes.'
    temp=$(mktemp -d)
    trap 'rm -rf "$temp"' EXIT HUP INT TERM
    base="https://github.com/astral-sh/uv/releases/latest/download/uv-$target.tar.gz"
    curl --fail --location --proto '=https' --tlsv1.2 "$base" -o "$temp/uv.tar.gz"
    curl --fail --location --proto '=https' --tlsv1.2 "$base.sha256" -o "$temp/checksum"
    expected=$(awk '{print $1}' "$temp/checksum")
    actual=$(shasum -a 256 "$temp/uv.tar.gz" | awk '{print $1}')
    if [ "$actual" != "$expected" ]; then echo 'Runtime archive checksum mismatch.' >&2; exit 1; fi
    tar -xzf "$temp/uv.tar.gz" -C "$temp" "uv-$target/uv"
    mkdir -p "$HOME/.local/bin"
    cp "$temp/uv-$target/uv" "$HOME/.local/bin/uv"
    chmod 755 "$HOME/.local/bin/uv"
    rm -rf "$temp"
    trap - EXIT HUP INT TERM
fi
# These standard-library scripts do not need writes to a shared package cache.
if ! uv --no-cache --no-config python find --no-project >/dev/null 2>&1; then
    echo 'uv will download a managed Python runtime into your user profile.'
fi
# --no-config: a version file or a uv settings file in whatever folder this is run from must not
# send uv after a Python it does not have.
exec uv run --no-project --no-config --no-cache "$script" "$@"

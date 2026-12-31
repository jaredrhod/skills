#!/bin/sh
set -eu

package_sha='d17bbf9c17340ca3fa043ae3497d5a91e24b550a1436fef0bece36414b099831'
download_url=${CORE_MEMORY_DOWNLOAD_URL:-'https://github.com/jaredrhod/skills/releases/download/core-memory-eb1e287fc3c7/core-memory.zip'}
download_root=${CORE_MEMORY_DOWNLOAD_ROOT:-"${HOME:-}/.local/share/core-memory/downloads"}
work=''
lock=''
owns_lock=0

fail() { printf 'Core Memory: %s\n' "$*" >&2; exit 1; }
cleanup() {
    [ -z "$work" ] || rm -rf -- "$work"
    if [ "$owns_lock" = 1 ]; then rmdir -- "$lock" 2>/dev/null || :; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM

[ "$(uname -s)" = Darwin ] || fail 'This command is for a Mac. On a Windows PC, use the Windows command.'
[ -n "${HOME:-}" ] && [ -d "$HOME" ] || fail 'Your home folder could not be found.'
PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
export PATH
client=$(command -v claude 2>/dev/null || :)
harness=claude-code
label='Claude Code'
[ -n "$client" ] && [ -x "$client" ] || fail 'Install Claude Code and sign in, then run this command again. See https://code.claude.com/docs/en/setup'
case "$download_url" in
    https://*) transport=https ;;
    http://127.0.0.1:*/*)
        authority=${download_url#http://}
        authority=${authority%%/*}
        port=${authority#127.0.0.1:}
        case "$port" in ''|*[!0-9]*) fail 'The local test mirror must use a numeric loopback port.' ;; esac
        transport=loopback ;;
    *) fail 'The download must use HTTPS; only a local loopback test mirror may use HTTP.' ;;
esac
case "$download_root" in "$HOME"/*) ;; *) fail 'The download folder must be inside your home folder.' ;; esac
case "/$download_root/" in */../*|*/./*) fail 'The download folder must not contain dot or parent-directory segments.' ;; esac
relative=${download_root#"$HOME"/}
cursor=$HOME
old_ifs=$IFS
IFS=/
set -f
set -- $relative
IFS=$old_ifs
set +f
for component do
    cursor="$cursor/$component"
    [ ! -L "$cursor" ] || fail 'The download path contains a symbolic link. Choose a regular folder inside your home directory.'
    mkdir -p -- "$cursor"
done
lock="$download_root/.$package_sha.lock"
mkdir -- "$lock" 2>/dev/null || fail "Another download may be running. If an earlier download was forcibly stopped, confirm it has ended and remove this empty lock folder before retrying: $lock"
owns_lock=1
work=$(mktemp -d "$download_root/.incoming.XXXXXX")
archive="$work/core-memory.zip"
printf 'Downloading Core Memory for %s...\n' "$label"
if [ "$transport" = https ]; then
    curl --fail --location --proto '=https' --proto-redir '=https' --tlsv1.2 --connect-timeout 20 --max-time 180 "$download_url" -o "$archive" || fail 'The download failed. Nothing was installed.'
else
    curl --fail --proto '=http' --connect-timeout 20 --max-time 180 "$download_url" -o "$archive" || fail 'The local test download failed.'
fi
actual=$(shasum -a 256 "$archive" | awk '{print $1}')
[ "$actual" = "$package_sha" ] || fail 'The download checksum did not match. Nothing was extracted or installed.'
unzip -Z1 "$archive" > "$work/entries" || fail 'The download is not a readable ZIP.'
[ -s "$work/entries" ] || fail 'The package is empty.'
while IFS= read -r entry; do
    case "$entry" in core-memory/*) ;; *) fail 'The package contains a file outside its expected folder.' ;; esac
    case "$entry" in *[!A-Za-z0-9_./-]*|*/../*|*/./*|*//*|*/..|*/.) fail 'The package contains an unsafe path.' ;; esac
done < "$work/entries"
[ -z "$(LC_ALL=C sort "$work/entries" | uniq -d)" ] || fail 'The package contains duplicate paths.'
unzip -Z -l "$archive" > "$work/types" || fail 'The package file types could not be read.'
awk '/^[lcbps]/ {bad=1} END {exit bad}' "$work/types" || fail 'The package contains a link or special file.'
unzip -q "$archive" -d "$work/unpacked" || fail 'The package could not be extracted.'
incoming="$work/unpacked/core-memory"
for required in README.md jaredrhod_vault_setup/SKILL.md jaredrhod_vault_setup/PROGRAM.md; do
    [ -f "$incoming/$required" ] || fail 'The package is missing its setup instructions.'
done
destination="$download_root/$package_sha"
if [ -e "$destination" ] || [ -L "$destination" ]; then
    [ -d "$destination" ] && [ ! -L "$destination" ] && [ -f "$destination/package.sha256" ] && [ ! -L "$destination/package.sha256" ] || fail "An unrecognized folder already exists at $destination. It was preserved; move it aside before retrying."
    [ "$(cat "$destination/package.sha256")" = "$package_sha" ] || fail "The existing download could not be verified: $destination. It was preserved; move it aside before retrying."
    [ -d "$destination/core-memory" ] && [ ! -L "$destination/core-memory" ] || fail 'The existing package folder is incomplete or linked. It was preserved.'
    [ -z "$(find "$destination/core-memory" -type l -print)" ] || fail 'The existing download contains a symbolic link. It was preserved.'
    diff -qr -x __pycache__ -x .DS_Store -x .claude "$incoming" "$destination/core-memory" >/dev/null || fail "The existing download was changed. Keep your changes and move this download folder aside before retrying: $destination"
    printf 'Reusing the verified download so setup can resume.\n'
else
    mkdir -- "$work/staged"
    mv -- "$incoming" "$work/staged/core-memory"
    printf '%s\n' "$package_sha" > "$work/staged/package.sha256"
    mv -- "$work/staged" "$destination"
fi
rmdir -- "$lock"
owns_lock=0
rm -rf -- "$work"
work=''
cd -- "$destination/core-memory"
[ -t 0 ] && [ -t 1 ] || fail "The download is ready at $destination/core-memory. Open an interactive Terminal window and rerun this command to start $label."
printf 'Opening %s. Review its normal folder-trust prompt; your agent will guide setup.\n' "$label"
PYTHONDONTWRITEBYTECODE=1
export PYTHONDONTWRITEBYTECODE
"$client" "Set up my memory. Read jaredrhod_vault_setup/SKILL.md and its PROGRAM.md completely, then follow the setup driver for $harness."

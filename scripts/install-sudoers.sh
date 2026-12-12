#!/usr/bin/env bash
# Install (or remove) a narrowly scoped sudoers rule so hwassist can read RAM slot
# information without running as root.
#
# The rule allows exactly ONE command with exactly ONE argument list:
#     <user> ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory
#
# Usage:  sudo scripts/install-sudoers.sh [username]
#         sudo scripts/install-sudoers.sh --remove
set -euo pipefail

RULE_FILE="/etc/sudoers.d/hwassist"

if [[ $EUID -ne 0 ]]; then
  echo "This script must be run with sudo:  sudo $0 [username]" >&2
  exit 1
fi

if [[ "${1:-}" == "--remove" ]]; then
  rm -f "$RULE_FILE"
  echo "Removed $RULE_FILE"
  exit 0
fi

TARGET_USER="${1:-${SUDO_USER:-}}"
if [[ -z "$TARGET_USER" || "$TARGET_USER" == "root" ]]; then
  echo "Could not determine a non-root user. Pass one explicitly: sudo $0 <username>" >&2
  exit 1
fi
if [[ ! "$TARGET_USER" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
  echo "Refusing unusual username: $TARGET_USER" >&2
  exit 1
fi
id "$TARGET_USER" >/dev/null 2>&1 || { echo "No such user: $TARGET_USER" >&2; exit 1; }

DMIDECODE="$(command -v dmidecode || true)"
if [[ -z "$DMIDECODE" ]]; then
  echo "dmidecode is not installed. Install it first (e.g. 'sudo apt install dmidecode')." >&2
  exit 1
fi
DMIDECODE="$(readlink -f "$DMIDECODE")"

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
printf '# Managed by hwassist: read-only SMBIOS memory query for %s\n%s ALL=(root) NOPASSWD: %s -t memory\n' \
  "$TARGET_USER" "$TARGET_USER" "$DMIDECODE" > "$TMP"

# Never install a file sudo cannot parse: a broken sudoers can lock you out.
visudo -cf "$TMP" >/dev/null
install -m 0440 -o root -g root "$TMP" "$RULE_FILE"
echo "Installed $RULE_FILE:"
cat "$RULE_FILE"
echo "Verify with:  sudo -n $DMIDECODE -t memory | head"

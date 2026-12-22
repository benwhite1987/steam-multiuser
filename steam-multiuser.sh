#!/usr/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# The same entry point works in a checkout and in the Arch package.
set -eu
here=$(/usr/bin/realpath -- "$0")
case "$here" in
    /usr/bin/steam-multiuser.sh) base=/usr/lib/steam-multiuser ;;
    /usr/local/bin/steam-multiuser.sh|/usr/local/bin/steam-multiuser-v2)
        base=/usr/local/lib/steam-multiuser ;;
    *) base=${here%/*} ;;
esac
exec /usr/bin/python3 -IB "$base/steam_multiuser/cli.py" "$@"

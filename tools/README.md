# Temporary v1 isolation pilot

`legacy-pilot.py` is a separate administrator tool, not part of the v2
installation or normal diagnostics. It is for a supervised pilot on Arch with
Python 3.12+, the default `/steam-library`, and a single active v1 bind mount.
It only accepts the exact legacy line whose removal produces the installed
`pambase` SHA-256 digest. Other PAM customizations require manual review.

Follow [the device checklist](../TESTING.md) first. Keep a working administrator
session open. Exit Steam for every account and prevent autostart. Install the
side-by-side v2 command first. From a trusted checkout, run:

```sh
python3 -IB tools/legacy-pilot.py --preview
sudo /usr/bin/python3 -IB tools/legacy-pilot.py --apply
```

The privileged step inspects the covered directory in a private namespace,
backs up the login file, helpers and mount identity in a root-only directory,
then restores the packaged PAM content and normally unmounts the one verified
bind. A busy mount or failed cutover triggers recovery. It does not remove any
prefixes, delete shader caches, change stock desktop launchers or run Steam.
Keep the printed recovery command. Never run the v1 manager during the pilot.

All users must start Steam with `/usr/local/bin/steam-multiuser-v2 --launch`.
The global prefix target is locked when viewed outside the private launch.
The shared shader cache is retained under the private bind. Do not enable
autostart or use ordinary Steam shortcuts until desktop integration is tested.

To leave the pilot, close Steam on every account. Run the **saved root-owned**
copy using the exact path printed by `--apply`:

```sh
sudo /usr/bin/python3 -IB /var/lib/steam-multiuser/pilot-REPLACE/legacy-pilot.py --restore
```

This checks the original prefix identity, PAM and helper contents before
restoring the previous bind and hook. It does not undo separate ACL repairs
or uninstall v2. Check `findmnt -T /steam-library/steamapps/compatdata` and
verify a fresh login before ending the administrator session.

## KCD AutoCloud recovery

`recover-kcd.py` is for Kingdom Come: Deliverance (379430) only, when the
Windows `kingdomcome/saves/playline*` files were moved into Steam AutoCloud's
`ac/WinSavedGames` cache. It does not contact Steam. Use the source checkout
as the affected user with Steam and Wine fully closed.

```sh
python3 -IB tools/recover-kcd.py
```

Check the reported count against the expected saves. To restore, repeat with
`--expected COUNT --apply` using that number. The tool requires exactly one
local account index, matching paths, lengths and checksums, and no conflicting
active saves. It creates a separate verified backup of the save set and index
under `~/Backups/steam-multiuser/` before copying **only missing files** into
the private prefix. It does not remove the AutoCloud copy or change its index.
Copy the backup to another device for protection against disk failure.

Before opening Steam again, migrate older tool IDs with
`steam-multiuser-v2 --migrate-proton-ids` and follow the AutoCloud checks in
[the device checklist](../TESTING.md#autocloud-regression).

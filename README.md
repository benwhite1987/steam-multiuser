# steam-multiuser

Share native Steam game files between **trusted** Linux accounts without sharing a Steam login. This is the v2 development branch, targeting CachyOS / Arch, KDE and native Steam. It is not a release. Qualification across different Linux accounts is still in progress.

## Why this exists

I'm a father with more gamers in the family than computers.  My wife and kids each have their own Steam user accounts, but I didn't want my kids on mine or my wife's privileged user accounts for each of my Linux systems.  They're receiving notifications for emails, messages, and everything else that goes with access to work and personal accounts while playing their games.  Turns out Steam won't share a library cleanly across userspace and this is a gnarly problem to solve.  After much trial and error, I managed to solve it.  Now my kids have their own accounts on the computer and their own Steam accounts when they login without a bunch of wasted disk space.

## Start with a read-only check

From the checkout, as your gaming user:

```sh
./steam-multiuser.sh --version
./steam-multiuser.sh --status
./steam-multiuser.sh --check
./steam-multiuser.sh --check --deep
./steam-multiuser.sh --repair --dry-run
```

No arguments means `--check`. Help, version, diagnostics and previews never self-install, invoke sudo, create a group, or repair anything. Exit status 0 means success (warnings allowed), 1 means the diagnostic found problems, 2 means a usage or operation error. An incomplete deep scan is reported, not silently counted as healthy. A deep scan can visit hundreds of thousands of files.

**Upgrading from v1:** use an explicit checkout or package path. A leftover v1 `/usr/local/bin/steam-multiuser.sh` takes precedence over the package. After a v2 `--install` or `--upgrade`, that public command is the v2 launcher and the previous manager is preserved under `/usr/local/lib/steam-multiuser/legacy-steam-multiuser.sh`. v2 neither rewrites PAM nor removes the old helpers or mounts. Read [the device test checklist](TESTING.md) before transitioning. The v1 login hook changes a system-wide mount, so v2 refuses to launch or relocate with that hook active.

## Installation and configuration

Requires Bash, Python 3.11+, coreutils, acl, shadow, rsync, Bubblewrap and `pasta` (Arch package `passt`). Launches need unprivileged user namespaces, `/dev/net/tun` and a private desktop runtime directory. No Python packages are required. On Arch, build from the checkout with `makepkg -f` as a normal user. Review the build before installing with pacman. The packaged entry point is `/usr/bin/steam-multiuser.sh`. Remove that package with pacman, not the manual uninstaller.

Alternatively, from a reviewed, trusted checkout, `sudo ./steam-multiuser.sh --install` installs `/usr/local/bin/steam-multiuser.sh` and `/usr/local/bin/steam-multiuser-v2`. If a v1 manager already occupies the public command name, the installer preserves it first. `sudo ./steam-multiuser.sh --upgrade` checks the existing installation against its journal before updating only the manager code. It does not require stopping the already launched Steam client. Run `sudo /usr/local/bin/steam-multiuser.sh --uninstall` to undo the manual installation and restore a preserved v1 manager. It does not remove game data, private tools, user accounts, groups, journals or settings.

Defaults: `LIBRARY=/steam-library` and `GAMERS_GROUP=gamers`. The optional root-owned `/etc/steam-multiuser.conf` accepts only those two keys; see [the example](steam-multiuser.conf.example). Quote paths containing spaces. No shell commands or variable expansion. Choose a dedicated absolute directory on a filesystem with POSIX ACLs. Its parent must already exist, be root-owned and not writable by other users. Check the intended drive is actually mounted.

## Maintenance

**Back up saves and libraries and close Steam on every account.** Review a `--dry-run` before applying any action. Administrative changes require root and an interactive confirmation or explicit `--yes`. Cross-user and journal previews require root too. A host lock serializes maintenance; Steam itself does not take that lock. Keep it closed throughout. Do not start overlapping game installs or updates from different accounts.

| Operation | Scope |
| --- | --- |
| `--init` | Create a missing gaming group, directories and private mount targets. Set shared permissions. An empty group is allowed. |
| `--add USER` | Enroll a local user and update initialized Steam registrations as that user. Have them run Steam once first. Never rewrites manifest state. |
| `--remove USER` | Remove explicit group membership and the matching registration. No game or save deletion. |
| `--repair` | Repair setgid, group and effective ACLs on the shared roots and manifest permissions only. No blanket chmod of runtimes, no clearing downloads. |
| `--migrate` | Copy enrolled users' completed, manifested games and matching Workshop content. Detect conflicting builds and files, verify before retiring any local manifest. |
| `--move PATH` | Copy to a new, disjoint path, verify, publish, update enrolled users' matching registrations and config. Refuses legacy PAM and nested mounts. |
| `--rollback ID` | Preflight and restore journaled permissions, group membership, personal manifests and metadata. Preview with `--dry-run` first. |

After changing group membership, log out and in. Steam may rewrite permissions or metadata when updating. A default ACL cannot override an explicit restrictive file creation mode. Use `--check` after an update. Steam owns ACF StateFlags, download counters and game validation. A valid home library is not an error.

### Transfer and recovery semantics

- Transfers are **copy first**; plan for both source and destination disk usage. Verification uses a checksum-based rsync dry run, including detection of extra files. No real rsync deletion or recursive source removal is performed.
- Migration is opt-in for all enrolled personal libraries. It rejects unfinished installations, ambiguous builds, conflicting copies and unsupported files. Original game and Workshop directories remain. Source manifests are archived beside their originals as hidden, transaction-specific backups. Unmanaged folders and user-specific Workshop metadata are not merged. Relocation leaves the old library, including all prefix/cache data, untouched. Private targets at the new path start empty.
- Root-only records under `/var/lib/steam-multiuser/` contain metadata backups and recovery information. Save the printed ID. An interruption or error can leave a partial copy or partially applied edits; **do not start Steam**. Inspect the log and preview rollback. Rollback refuses changed metadata or replaced inodes. It intentionally retains new groups, directories, staged copies and copied games. No automatic cleanup. Verify every user before reclaiming any storage manually.
- Treat staging directories named `.steam-transfer-*` as recovery data, not installed games. A retry uses a fresh ID. Journal recovery is not a replacement for a backup.

## Per-user Steam sessions

Exit the old Steam client **on every account** before the first isolated launch. Then use `steam-multiuser-v2 --launch` (or `./steam-multiuser.sh --launch` in the checkout) in each gaming account. Stock KDE autostart, game shortcuts and `/usr/bin/steam` bypass the private mounts and IPC boundary. As each gaming user, preview and install desktop integration:

```sh
steam-multiuser-v2 --install-desktop --dry-run
steam-multiuser-v2 --install-desktop
```

This writes user-level `steam.desktop` and `steam-native.desktop` overrides and retargets an existing Steam autostart entry to `--launch`. It does not edit `/usr/share/applications`. `--remove-desktop` restores the previous user files. Run `steam-multiuser-v2 --status` from another desktop terminal once the client has started. It should report a private Steam IPC listener and a user relay. A host-side locked prefix target is normal.

Concurrent play is supported. Concurrent installs, updates or file verification are not: Steam does not take the maintenance lock, and two clients can rewrite the same shared manifests. `--check` and `--launch` warn when another enrolled account already has Steam open or a shared title still has download state.

Steam and the games it starts use the same local IPC listener. A second Linux user previously competed for that address even with separate mount namespaces; see [the upstream report](https://github.com/ValveSoftware/steam-for-linux/issues/13914). Each cold launch now creates its own loopback network with `pasta` and its own System V IPC, `/dev/shm` and `/tmp` with Bubblewrap. The client can use its normal loopback port inside that namespace. The launcher checks the UID, GID, namespaces and loopback availability before starting Steam. Failure does not fall back to the host network.

Bubblewrap also binds the user's own `steamapps/compatdata` and `steamapps/shadercache` over the two shared targets for that process tree. The normal filesystem, desktop bus, Wayland and X11 display remain available. This is **not a security sandbox**. No global mounts, PAM changes, firewall rules or persistent network services are required.

For links, use `steam-multiuser-v2 --launch -- steam://store`. While Steam is open, a private Unix socket under `$XDG_RUNTIME_DIR/steam-multiuser/` lets the same Linux account forward one `steam://` or `steamlink://` URI to the normal Steam CLI in its original namespace. The relay checks the caller's UID and exits with the client. A second launch with no arguments is a no-op. Other startup flags require a full restart.

**Networking tradeoffs:** Outbound networking uses a rootless helper. Loopback DNS stubs are forwarded privately without editing the host resolver. Automatic inbound TCP and UDP port forwarding is disabled. LAN discovery, hosting, Remote Play, local proxies, host-local servers and other integrations that require incoming connections or shared `localhost` may not work as before. Test the specific games you rely on. Do not enable automatic port forwarding to solve an IPC problem. LAN discovery, hosting, and Remote Play qualification is postponed to a later release.

Shared executable files are writable by members of the gaming group. Use this only where those accounts trust one another. Games may put saves in their installation directories; this tool does not isolate those files or guarantee Steam Cloud behavior. Test with disposable accounts first. Flatpak Steam is not supported.

## Steam Linux Runtime and hard links

At each cold `--launch`, v2 prepares or reuses a private platform and a private `var/` working directory for the installed Soldier (`1391110`), Sniper (`1628350`) and SteamRT 4 (`4183110`) runtimes. Scout uses Soldier's container. No game launch options are required. To check the size or prepare these ahead of time, run as the gaming user:

```sh
steam-multiuser-v2 --prepare-runtime all --dry-run
steam-multiuser-v2 --prepare-runtime all
steam-multiuser-v2 --check
```

Replace `all` with an individual runtime AppID to prepare only that platform. Fully exit Steam and restart with `steam-multiuser-v2 --launch` to activate new routing. Forwarding a URI to an already running client cannot change its environment.

Valve's pressure-vessel builds a temporary environment using hard links. Linux can deny links to read-only files owned by another account even on the same ext4 mount. The launcher uses `PRESSURE_VESSEL_PREFIX` to direct only recognized shared platforms and their scratch directories to `~/.local/share/Steam/.steam-multiuser/runtimes/<appid>/`. It still uses Valve's original launcher binary. The shared depot, appmanifests, kernel protection and other accounts' working directories are untouched. The Steam client runtime and unrelated runtimes pass through unchanged.

Only the active platform selected by the depot's `run` file is copied. The copy is checksum-verified and hard-link tested before publication. Budget roughly 2 GiB per account for all three current platforms, plus staging space. Changes to the build or platform metadata select a new revision on the next cold launch. Old revisions remain available; reclaim them only after all clients using them have stopped. Never remove the shared platform to clean up a private cache.

Custom `PRESSURE_VESSEL_PREFIX` or `PRESSURE_VESSEL_VARIABLE_DIR` settings take precedence. If preparation fails, the launcher warns and uses the stock runtime for that game; the copy fallback may recur. `--check` estimates link risks without making test files. `--check --deep` explicitly excludes legacy pressure-vessel `var/` scratch trees from the shared game scan.

## Proton on a shared library

Run `steam-multiuser-v2 --check` as each gaming user. Prefer an installed distribution tool in **Steam → Settings → Compatibility**. On CachyOS the Steam Linux Runtime build is registered as `proton-cachyos-slr`, not `proton-cachyos`. A missing default tool can make Steam treat the client as unable to run Windows depots and delete those files from the shared library. `--check` fails on that default, and `--launch` refuses to start until it is repaired.

Close Steam, then as the affected gaming user:

```sh
steam-multiuser-v2 --normalize-compat --dry-run
steam-multiuser-v2 --normalize-compat
```

This replaces only known missing aliases such as `proton-cachyos` with the installed `proton-cachyos-slr` in `CompatToolMapping` name tokens. Other `config.vdf` bytes stay intact. Previous mapping names are saved under `~/.local/share/Steam/.steam-multiuser/compat-*`. Preparation and launch still never invent a per-game compatibility choice.

If `--check` reports a title with 0 installed depots, do not delete the leftover directory by hand. After every account has a valid compatibility default, start one Steam client, leave the other accounts idle, and verify or reinstall that game.

### Upgrading private Proton from dev2 or dev3

**Close Steam before upgrading these registrations.** Steam AutoCloud uses the internal tool ID to recognize Windows save paths. The old `steam-multiuser-<tool-id>` key could leave saves in `userdata/<account>/<game>/ac/` instead of the game's prefix, even when the Steam UI reported a successful sync. See [the upstream issue](https://github.com/ValveSoftware/steam-for-linux/issues/14021).

Back up your saves first. If KCD's saves already disappeared, see [offline recovery](tools/README.md#kcd-autocloud-recovery) before relaunching. Run these as the affected gaming user, not root:

```sh
steam-multiuser-v2 --migrate-proton-ids --dry-run
steam-multiuser-v2 --migrate-proton-ids
steam-multiuser-v2 --check
```

This explicit migration changes only generated private tool keys and matching `CompatToolMapping` name tokens in `config/config.vdf`. It keeps the display name, registration directory, verified Proton files, prefixes and other settings intact. Previous descriptors and affected mapping names are saved under `~/.local/share/Steam/.steam-multiuser/cloud-ids-*`. The launcher blocks unsafe legacy IDs and missing private selections. Do not start Steam through another shortcut to bypass that check.

### Preparing a private Valve tool

Some Valve Proton builds run SteamPipe permission restoration on startup. Group write access is not enough to change the mode of another user's file. Do not recursively change ownership, run Proton as root, or delete the game's prefix. If a game needs a Valve build, use its **tool AppID**, not the game's AppID. For example:

```sh
steam-multiuser-v2 --prepare-proton 3658110 --dry-run
steam-multiuser-v2 --prepare-proton 3658110
```

1. Run without sudo. The shared source must be fully installed. Other common IDs are `1493710` (Experimental) and `2805730` (9.0).
2. Fully exit Steam, including the tray. Restart through `steam-multiuser-v2 --launch`. Desktop autostart can bypass the launcher.
3. Under **Game → Properties → Compatibility**, select **Proton 10.0 (private)**, not the built-in **Proton 10.0**. You can leave games already working with a system build alone.

Each account opts in separately. The launcher stages an independent copy under `~/.local/share/Steam/.steam-multiuser/<tool-id>/`, verifies its files against the original, and publishes a local `compatibilitytools.d` entry. The shared Steam depot stays visible for updates. The game, prefix, shader cache and Steam appmanifest are not copied or edited by preparation. Personal Steam-managed Proton installations are not migrated into the shared library.

On a fresh `--launch`, only opted-in tools are refreshed when their shared builds change. An interrupted copy leaves the previous registration intact. Budget space for old and new copies; old revisions are retained for recovery. To opt out, switch games to another installed tool, close Steam, and remove **only the generated symlink** `compatibilitytools.d/steam-multiuser-<tool-id>`. Reclaim unused builds in the matching `.steam-multiuser/<tool-id>/` directory only after checking the active registration. Never remove `steamapps/compatdata` as part of this cleanup.

## Development

Run `python3 -B -m unittest discover -s tests -b -v`, `bash -n steam-multiuser.sh` and `shellcheck steam-multiuser.sh`. CLI fixtures use a disposable Bubblewrap root and do not point at live Steam data. Use an unprivileged account with Bubblewrap enabled. After changing shipped files, regenerate `modules.sha256` with `sha256sum steam_multiuser/*.py > modules.sha256` and refresh the PKGBUILD checksums with `updpkgsums`. The development PKGBUILD uses local checkout files, not a published tarball.

GPL-2.0-or-later. See [LICENSE](LICENSE).

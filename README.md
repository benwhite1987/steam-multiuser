# steam-multiuser

`steam-multiuser` lets trusted Linux accounts share one native Steam game library while each person keeps a separate Steam login. It creates and maintains the shared library, enrolls gaming accounts, and starts Steam with private per-user mounts, IPC, and loopback networking so two accounts can play at the same time. It also prepares private Steam Linux Runtime and Valve Proton copies when a shared compatibility tool cannot be used safely across accounts. This is the v2 development branch for CachyOS and Arch with KDE and native Steam. It is not a release.

## Why this exists

I'm a father with more gamers in the family than computers.  My wife and kids each have their own Steam user accounts, but I didn't want my kids on mine or my wife's privileged user accounts for each of my Linux systems.  They're receiving notifications for emails, messages, and everything else that goes with access to work and personal accounts while playing their games.  Turns out Steam won't share a library cleanly across userspace and this is a gnarly problem to solve.  After much trial and error, I managed to solve it.  Now my kids have their own accounts on the computer and their own Steam accounts when they login without a bunch of wasted disk space.

## Installation

Requires Bash, Python 3.11+, coreutils, acl, shadow, rsync, Bubblewrap, and `pasta` from the Arch package `passt`. Launches need unprivileged user namespaces, `/dev/net/tun`, and a private desktop runtime directory. No extra Python packages are required. Flatpak Steam is not supported.

From a reviewed checkout, as a normal user:

```sh
makepkg -f
```

Review the build, then install the package with pacman. The packaged command is `/usr/bin/steam-multiuser.sh`. Remove a package install with pacman.

For a manual install from a trusted checkout:

```sh
sudo ./steam-multiuser.sh --install
sudo ./steam-multiuser.sh --upgrade
sudo /usr/local/bin/steam-multiuser.sh --uninstall
```

`--install` writes `/usr/local/bin/steam-multiuser.sh` and `/usr/local/bin/steam-multiuser-v2`. `--upgrade` updates only a verified manual installation and does not require stopping an already launched Steam client. `--uninstall` removes the manual manager and restores a preserved earlier command. Uninstall leaves game data, private tools, accounts, groups, journals, and settings in place.

A leftover v1 `/usr/local/bin/steam-multiuser.sh` takes precedence over the package. After a v2 install or upgrade, that public command is the v2 launcher, and the previous manager is kept at `/usr/local/lib/steam-multiuser/legacy-steam-multiuser.sh`. v2 refuses to launch or relocate while the v1 PAM login hook is active. Read [TESTING.md](TESTING.md) before transitioning an existing v1 system.

Defaults are `LIBRARY=/steam-library` and `GAMERS_GROUP=gamers`. Optional root-owned `/etc/steam-multiuser.conf` accepts only those two keys. See [the example](steam-multiuser.conf.example). Quote paths that contain spaces. Use a dedicated absolute directory on a filesystem with POSIX ACLs. Its parent must already exist, be root-owned, and not be writable by other users.

## Commands

With no arguments, the command runs `--check`. `--help` and `--version` are read-only. `--dry-run` previews a maintenance command. `--yes` approves it without a terminal prompt. Administrative changes require root and either an interactive confirmation or `--yes`.

| Command | Purpose |
| --- | --- |
| `--check` | Read-only diagnostic. `--deep` also inspects game and staging trees. |
| `--status` | Quick group, permission, mount, and IPC check. |
| `--launch` | Start Steam with private networking, IPC, and mounts. Pass Steam arguments after `--`. |
| `--install-desktop` | Route this user's Steam menu and autostart entries through `--launch`. |
| `--remove-desktop` | Restore this user's previous Steam desktop and autostart entries. |
| `--init` | Create the gaming group, library directories, and shared permissions. |
| `--add USER` | Enroll a local user and register the library. |
| `--remove USER` | Unenroll a user. Game and save data stay in place. |
| `--repair` | Repair shared directory and manifest permissions. |
| `--migrate` | Copy enrolled users' completed games and matching Workshop content into the shared library. |
| `--move PATH` | Copy the shared library to a new path and update registrations. The original stays in place. |
| `--rollback ID` | Restore journaled permissions, membership, manifests, and metadata. |
| `--prepare-runtime APPID\|all` | Prepare this user's private Linux runtime platforms. |
| `--prepare-proton APPID` | Register a private copy of a shared Valve Proton tool. Use the tool AppID. |
| `--normalize-compat` | Replace known missing compatibility aliases with installed tools. |
| `--migrate-proton-ids` | Repair legacy private Proton IDs and matching AutoCloud selections. |
| `--install` | Install the manual v2 commands. |
| `--upgrade` | Update a verified manual v2 installation. |
| `--uninstall` | Remove only the manual v2 installation. |

Exit status 0 means success, including warnings. Status 1 means a diagnostic found problems. Status 2 means a usage or operation error. Help, version, diagnostics, and previews do not install, invoke sudo, create a group, or repair anything.

## Usage

Start with a read-only check from the checkout or the installed command:

```sh
steam-multiuser.sh --version
steam-multiuser.sh --status
steam-multiuser.sh --check
steam-multiuser.sh --repair --dry-run
```

Initialize the library, then enroll each gaming account. Have that user run Steam once before `--add`. After group membership changes, log out and back in.

```sh
sudo steam-multiuser.sh --init
sudo steam-multiuser.sh --add alice
```

Exit Steam on every account before the first isolated launch. Stock KDE autostart, game shortcuts, and `/usr/bin/steam` bypass the private mounts and IPC boundary. Gale and other tools that call `steam` through `PATH` need a user wrapper, or those launches start an unisolated client and Steam Cloud cannot write Proton saves. As each gaming user:

```sh
steam-multiuser.sh --install-desktop --dry-run
steam-multiuser.sh --install-desktop
steam-multiuser.sh --launch
```

`--launch -- steam://store` opens a link in the isolated client. While that client is running, the same Linux account can forward one `steam://` or `steamlink://` URI, or one `-applaunch APPID` request with its game arguments. Other startup flags need a full restart. `--status` should then report a private Steam IPC listener. A failed launch does not fall back to the host network.

Concurrent play is supported. Concurrent installs, updates, or file verification are not. Close Steam on every account before maintenance, and review `--dry-run` before applying a change.

```sh
sudo steam-multiuser.sh --repair --dry-run
sudo steam-multiuser.sh --migrate --dry-run
sudo steam-multiuser.sh --move '/mnt/Game Drive' --dry-run
sudo steam-multiuser.sh --rollback ID --dry-run
```

Transfers copy first, so plan for both source and destination disk usage. Migration keeps the original game and Workshop directories. Relocation leaves the old library untouched. Save the printed journal ID. If a transfer is interrupted, do not start Steam. Inspect the log and preview rollback. Rollback refuses changed metadata or replaced inodes, and it keeps copied games and new directories. Journal recovery is not a substitute for a backup.

On a cold `--launch`, the client uses private copies of the Soldier, Sniper, and SteamRT 4 platforms. To prepare them ahead of time:

```sh
steam-multiuser.sh --prepare-runtime all --dry-run
steam-multiuser.sh --prepare-runtime all
```

Fully exit Steam and start it again with `--launch` to activate new runtime or Proton routing.

Prefer an installed distribution compatibility tool. On CachyOS the Steam Linux Runtime build is registered as `proton-cachyos-slr`. A missing default tool can make Steam delete Windows game files from the shared library. `--check` fails on that default, and `--launch` refuses to start until it is repaired. With Steam closed, as the affected user:

```sh
steam-multiuser.sh --normalize-compat --dry-run
steam-multiuser.sh --normalize-compat
```

If a game needs a Valve Proton build, prepare that tool AppID as the gaming user, restart through `--launch`, and select the private tool in the game's compatibility settings. Common tool AppIDs are `3658110` (Proton 10.0), `1493710` (Experimental), and `2805730` (Proton 9.0).

```sh
steam-multiuser.sh --prepare-proton 3658110 --dry-run
steam-multiuser.sh --prepare-proton 3658110
```

Accounts that used private Proton from dev2 or dev3 should back up saves, close Steam, and run `--migrate-proton-ids` before launching again. The older tool IDs could leave Windows saves outside the game prefix. If Kingdom Come: Deliverance saves are already missing, use [offline recovery](tools/README.md#kcd-autocloud-recovery) before relaunching.

## Warnings

Use this only where the gaming accounts trust one another. Shared executable files are writable by the gaming group. This is not a security sandbox. Games may store saves in their installation directories, and those files are not isolated.

Back up saves and libraries before maintenance, migration, relocation, or Proton ID changes. Keep Steam closed on every account for the whole operation. A host lock serializes maintenance, and Steam does not take that lock.

Do not recursively change ownership of shared Proton or game files, run Proton as root, or delete `steamapps/compatdata` to clean up a private tool. Do not remove a shared runtime platform to reclaim a private cache. If `--check` reports a title with 0 installed depots, leave the leftover directory in place, repair compatibility defaults, and verify or reinstall that game from one Steam client.

Outbound networking uses a rootless helper. Automatic inbound TCP and UDP forwarding is disabled. LAN discovery, hosting, Remote Play, and other services that need incoming connections or a shared `localhost` may not work. That qualification is postponed to a later release. Do not enable automatic port forwarding to solve an IPC problem.

## Development

Run `python3 -B -m unittest discover -s tests -b -v`, `bash -n steam-multiuser.sh`, and `shellcheck steam-multiuser.sh`. CLI fixtures use a disposable Bubblewrap root. After changing shipped Python files, regenerate `modules.sha256` with `sha256sum steam_multiuser/*.py > modules.sha256` and refresh the PKGBUILD checksums with `updpkgsums`.

GPL-2.0-or-later. See [LICENSE](LICENSE).

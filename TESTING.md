# Device qualification and release gates

Use a normal gaming account for checks. Keep the checkout path explicit. Never
test by invoking the old command through `PATH`. Checkpoints below are distinct:
passing fixture tests does not qualify real Steam.

## 1. Baseline (no writes)

1. Record `./steam-multiuser.sh --version`, `--status`, `--check`, and
   `--check --deep`. Inaccessible runtime files should be reported, not repaired.
2. Record `./steam-multiuser.sh --repair --dry-run` and compare the scope to
   the affected manifests and top-level directories. Review any unexpected path.
3. Record the mount source and propagation using `findmnt -T` on the library and
   the two private targets. Record whether the legacy hook is present.
4. Run `python3 -B -m unittest discover -s tests -b -v`. Require the namespace
   test to pass, not skip. It uses two synthetic homes under one UID.

## 2. Supervised maintenance window

Stop if any user is still gaming. Exit Steam and its web helpers on every
account. Prevent autostart during the window. Have a tested backup of both
private and shared data, configuration files, PAM files and legacy helpers.
Keep an independent administrator session available for recovery.

Use the same checkout throughout. Confirm the repair preview, then run
`sudo ./steam-multiuser.sh --repair` interactively. Record the journal ID.
Verify a second preview reports zero proposed changes and that manifests are
byte-identical. For any unexpected change, stop and review
`sudo ./steam-multiuser.sh --rollback ID --dry-run` before applying rollback.
Do not use `--init`, `--add`, or `--migrate` as generic repair commands.

## 3. Isolation pilot

Use a disposable library and two test accounts first. The launcher refuses to
run with the old PAM hook or existing mounts. On an existing device, transitioning
requires an explicit administrative decision. Identify the exact project-owned
hook, preserve unrelated entries, and retire the project hook only after the
backup and recovery login have been checked. Confirm that no session uses the
old bind before retiring it. Never force or lazily detach a busy mount.
Inspect the underlying targets for data; do not delete their contents.

1. Start `./steam-multiuser.sh --launch` from the terminal as the first user.
   Confirm the browser, store, library, sound, controllers and graphics work.
2. Check the actual Steam process's mount view for both private targets.
   Confirm that the host paths did not change. Verify a native Linux title and
   a Proton title, including save/reload and offline behavior.
3. Switch desktop users. Repeat for the second account. Return to the first
   session and confirm prefix and shader identities remained unchanged. Do not
   perform simultaneous updates. Confirm no cross-account save changes.
4. Test Steam Cloud only with backed-up, disposable data. Stop at a sync conflict.
   Test restart, desktop launch, URI forwarding, autostart, fast switching and
   reboot. Do not distribute desktop integration until all entry paths use the
   tested launcher.
5. If the pilot fails, exit both clients, restore the saved PAM configuration
   and helpers, verify login, and recheck the original mount before playing.

### Concurrent Steam IPC regression

1. Exit all clients, including the system tray. Prevent plain Steam autostart
   on both desktops during this test. Use only `steam-multiuser-v2 --launch`.
2. Start Steam in account A, then switch desktops without signing out and
   start it in account B. In **each** user's separate terminal run
   `steam-multiuser-v2 --status`. Expect a private listener and relay for
   each; the host network need not have a Steam listener. Confirm Store, Cloud,
   audio and controller functionality.
3. In B, launch native Valheim. Verify the expected account and existing saves
   at the menu without starting or overwriting a world. Look for new
   `SteamAPI_Init` errors, failed `GetSteamRealm`/`GetInstallPath` IPC calls
   and `create pipe failed` in `Player.log`. Stop at any identity mismatch.
4. Exit A's Steam, not B's. B must still launch Valheim without a client
   restart. Repeat in reverse order and with a Proton title. Do not run
   concurrent installs or updates. Test `--launch -- steam://store` in the
   second session; it should reuse that session.
5. Exit both clients and verify that the per-user relays and helper processes
   exit. Test online multiplayer and offline startup. LAN discovery, hosting,
   and Remote Play stay postponed to a later release: `pasta` is configured
   for outbound access, not inbound hosting.

`python3 -B -m unittest discover -s tests -p test_ipc.py -v` includes a live
two-process check using synthetic data, **not** authenticated Steam accounts.
Run as a normal user with `passt`, Bubblewrap and `/dev/net/tun`. A skipped
live test is not evidence that the machine supports IPC isolation.

### Valve Proton ownership regression

1. As a normal gaming user, run `steam-multiuser-v2 --check`. Resolve stale
   defaults through Steam's Compatibility UI. First try the installed system
   Proton build. Do not reset prefixes between tests.
2. For a shared Valve build, use `--prepare-proton 3658110 --dry-run` and then
   `--prepare-proton 3658110` (Proton 10). Confirm that the verified copy is
   owned by the gaming user and does not share inodes with the source.
3. Exit Steam fully and start it via `steam-multiuser-v2 --launch`. Confirm
   Steam has registered `proton-steam-multiuser-3658110` in `logs/compat_log.txt`.
   Set a disposable test title to **Proton 10.0 (private)**. Verify the title
   reaches gameplay without a SteamPipe `chmod` traceback in `console-linux.txt`.
4. Repeat on another Linux account. Confirm both users can update their own
   tools without changing shared DLL permissions, saves or the other account's
   prefixes. After a shared build update, check registration refresh on the
   next cold launch, including the low-space and interrupted-copy cases.

### AutoCloud regression

With Steam closed, back up the test saves outside Steam. For an existing dev2/3
private registration preview `--migrate-proton-ids --dry-run`, then migrate as
the gaming account. Repeat the preview: no changes should remain. Verify the
internal compatibility tool ID contains `proton` (the display name alone does
not suffice). Confirm the selected AppID references that exact ID.

Start only via v2. For KCD, confirm the expected playlines appear in Load Game
before making changes. Inspect **new** AppID 379430 lines in `cloud_log.txt`:
Steam should watch the indexed saves with no `Unable to resolve path with root
WinSavedGames` or skipped rule. Stop on any conflict or unexpected empty list.

### Pressure-vessel hard-link regression

1. With `fs.protected_hardlinks` left enabled, compare `--prepare-runtime all --dry-run`
   and `--check` as the gaming user. A preview must not create files.
2. Run `--prepare-runtime all` without sudo. Require a successful hard-link
   probe for every installed container platform. Repeat the preview; no new
   copy should be required. A check should report zero private files at risk.
3. Fully exit Steam and restart via `steam-multiuser-v2 --launch`. Launch a
   Sniper title and check new `console-linux.txt` entries for hard-link or
   copy-fallback warnings. Under `.steam-multiuser/runtimes/1628350/`, compare
   `var/tmp-*/usr/libexec/steam-runtime-tools-0/logger-0.bash` and `shaders/vert.spv`
   with the matching private platform's `files/` paths. Each pair should have
   the same device and inode; neither should share an inode with the depot.
4. Repeat as a second Linux user. Verify the working directories are separate,
   the Steam client starts normally, and updates still reach the shared depot.
   Check preparation after a runtime update and recovery after low disk space.

### Shared depot and compatibility regression

1. As each gaming user, run `--check`. A default mapping to a missing tool
   such as `proton-cachyos` must fail the check. Preview
   `--normalize-compat --dry-run`, then apply it with Steam closed. Repeat
   the preview: no changes should remain. Confirm only `CompatToolMapping`
   `name` tokens changed.
2. `--launch` must refuse a still-missing default. After normalization, a
   cold launch should proceed.
3. `--check` must fail any shared title whose `InstalledDepots` block is
   empty and whose payload is gone. Do not treat StateFlags `4` as healthy
   in that case.
4. Recover a damaged title from one idle Steam client only after every
   account uses a valid default. Confirm the Windows depots remount and the
   install directory is populated again. Leave other accounts idle during
   that verify or reinstall.
5. With two isolated clients running, confirm `--status` warns that
   concurrent updates are unsafe. Play a native and a Proton title; do not
   start overlapping updates.

### Desktop launch regression

1. As the gaming user, preview `--install-desktop --dry-run`. Apply it and
   confirm the menu entry and any existing Steam autostart file invoke
   `--launch`. Stock `/usr/bin/steam` must no longer be the desktop path.
2. Log out and in, or start Steam from the menu. `--status` should show the
   private IPC session. `--remove-desktop` must restore the previous user
   files.

## 4. Transfers and release

Qualify `--migrate` and `--move` on a disposable filesystem, never on the live
shared library. Preview first. Cover matching and conflicting installs, inactive
home backups, Workshop files, AppIDs, build IDs, both Steam registrations, and
file contents. Relocate to a destination with spaces in its path. Cover
interruption, insufficient space, a failed config update, rollback, and retry.
The Bubblewrap CLI sandbox and unit fixtures are the disposable evidence for
this release. Retain both copies until all accounts have verified a later live
transfer, if one is ever required.

Clean Arch package qualification is postponed. When a host with KVM, more RAM,
and more disk is available, run it headless:

1. Use QEMU/KVM with a serial console only, 4 vCPU, 8 GiB RAM, and a 40 GiB
   disk. Boot an official Arch cloud image or a minimal Arch install.
2. Install `base-devel`, `python`, `acl`, `rsync`, `bubblewrap`, `passt`, and
   `shellcheck`.
3. Copy the checkout or built package into the guest. If building from the
   checkout, run `makepkg -f` as a normal user.
4. Inspect the package file list: `/usr/bin/steam-multiuser.sh`,
   `/usr/lib/steam-multiuser/steam_multiuser/*.py`, docs, license, and the
   example config.
5. Install with pacman. Run `/usr/bin/steam-multiuser.sh --version`, `bash -n`,
   `shellcheck`, `sha256sum -c modules.sha256`, and
   `python3 -B -m unittest discover -s tests -b -v`.
6. Require the live IPC and namespace tests to pass, not skip. Save the
   package listing, version output, and test log.

Require passing CI, actual account-switch results, rollback evidence and
explicit approval before publishing any release. The postponed LAN/Remote Play
and clean Arch runs do not block pushing `develop` for CI.

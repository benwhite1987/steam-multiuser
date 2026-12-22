"""Exercise the real CLI in a disposable filesystem, never on a Steam install."""

import os
import pwd
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOX = [
    "bwrap",
    "--unshare-user",
    "--unshare-ipc",
    "--unshare-pid",
    "--unshare-net",
    "--unshare-uts",
    "--unshare-cgroup-try",
    "--die-with-parent",
    "--new-session",
    "--clearenv",
    "--setenv",
    "PATH",
    "/usr/bin",
    "--setenv",
    "HOME",
    "/root",
    "--dir",
    "/usr",
    "--ro-bind",
    "/usr/bin",
    "/usr/bin",
    "--ro-bind",
    "/usr/lib",
    "/usr/lib",
    "--ro-bind",
    "/usr/share",
    "/usr/share",
    "--dir",
    "/usr/local",
    "--symlink",
    "usr/bin",
    "/bin",
    "--symlink",
    "usr/lib",
    "/lib",
    "--ro-bind",
    "/usr/lib64",
    "/lib64",
    "--proc",
    "/proc",
    "--dev",
    "/dev",
    "--tmpfs",
    "/tmp",
    "--dir",
    "/etc",
    # Ubuntu's awk is a symlink into /etc/alternatives.
    "--ro-bind-try",
    "/etc/alternatives",
    "/etc/alternatives",
    "--dir",
    "/root",
    "--dir",
    "/run",
    "--dir",
    "/var",
    "--dir",
    "/home",
    "--uid",
    "0",
    "--gid",
    "0",
    "--ro-bind",
    str(ROOT),
    "/home/code",
    "--chdir",
    "/home/code",
    "--",
    "/bin/bash",
    "-c",
]
# Migration has to become the fake gaming UIDs. The default sandbox maps only
# the caller to root, so this variant keeps an outer subordinate UID map.
MAPPED_BOX = [
    "bwrap",
    "--unshare-ipc",
    "--unshare-pid",
    "--unshare-net",
    "--unshare-uts",
    "--unshare-cgroup-try",
    "--die-with-parent",
    "--new-session",
    "--clearenv",
    "--setenv",
    "PATH",
    "/usr/bin",
    "--setenv",
    "HOME",
    "/root",
    "--dir",
    "/usr",
    "--ro-bind",
    "/usr/bin",
    "/usr/bin",
    "--ro-bind",
    "/usr/lib",
    "/usr/lib",
    "--ro-bind",
    "/usr/share",
    "/usr/share",
    "--dir",
    "/usr/local",
    "--symlink",
    "usr/bin",
    "/bin",
    "--symlink",
    "usr/lib",
    "/lib",
    "--ro-bind",
    "/usr/lib64",
    "/lib64",
    "--proc",
    "/proc",
    "--dev",
    "/dev",
    "--tmpfs",
    "/tmp",
    "--dir",
    "/etc",
    # Ubuntu's awk is a symlink into /etc/alternatives.
    "--ro-bind-try",
    "/etc/alternatives",
    "/etc/alternatives",
    "--dir",
    "/root",
    "--dir",
    "/run",
    "--dir",
    "/var",
    "--dir",
    "/home",
    "--ro-bind",
    str(ROOT),
    "/home/code",
    "--chdir",
    "/home/code",
    "--",
    "/bin/bash",
    "-c",
]


def subordinate_start(path, minimum=2):
    user = pwd.getpwuid(os.getuid()).pw_name
    try:
        lines = Path(path).read_text().splitlines()
    except OSError as exc:
        raise unittest.SkipTest(f"{path} is required to map sandbox UIDs") from exc
    for line in lines:
        name, start, count = line.split(":")
        if name == user and int(count) >= minimum:
            return int(start)
    raise unittest.SkipTest(f"{path} has no subordinate range for {user}")
SETUP = r"""
set -eu
mkdir -p /usr/local/bin /etc/pam.d /run/systemd/system /steam-library/steamapps/common
printf 'root:x:0:0::/root:/bin/bash\nalice:x:1000:0::/home/alice:/bin/bash\n' >/etc/passwd
printf 'gamers:x:0:alice\nroot:x:0:\n' >/etc/group
echo /bin/bash >/etc/shells
echo ID=cachyos >/etc/os-release
touch /etc/pam.d/system-login
S=/steam-library/steamapps
A=/home/alice/.local/share/Steam/steamapps
mkdir -p "$S/downloading" "$A/common"
touch "$S/downloading/partial"
chmod 644 "$S/downloading/partial"
printf '"AppState"\n{\n"appid" "42"\n"installdir" "Lab Game"\n"StateFlags" "6"\n}\n' > "$S/appmanifest_42.acf"
snapshot() {
    find /etc /usr/local /steam-library /home/alice /var /root -printf '%p %m %u %g %T@\n' | sort
    find /etc /usr/local /steam-library /home/alice /var /root -type f -exec sha256sum {} + | sort
}
"""


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap required for CLI integration tests")
class CliTests(unittest.TestCase):
    def sandbox(self, script, timeout=15):
        result = subprocess.run(
            BOX + [SETUP + script],
            stdin=subprocess.DEVNULL,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        return result.stdout

    def mapped_sandbox(self, script, timeout=30):
        uid = subordinate_start("/etc/subuid")
        # auto maps the subordinate groups, including the nobody group bwrap leaves behind.
        subordinate_start("/etc/subgid", 65534)
        command = [
            "unshare",
            "--user",
            "--map-root-user",
            # util-linux 2.39 keeps only the last --map-users/--map-groups.
            f"--map-users=1000:{uid}:2",
            "--map-groups=auto",
            *MAPPED_BOX,
            SETUP + script,
        ]
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        return result.stdout

    def test_repair_is_bounded_idempotent_and_reversible(self):
        self.sandbox(r"""
cp "$S/appmanifest_42.acf" /tmp/before.acf
mkdir -p "$S/common/Lab Game"
touch "$S/common/Lab Game/readonly"
chmod 444 "$S/common/Lab Game/readonly"
./steam-multiuser.sh --init --yes
test "$(stat -c %a "$S/appmanifest_42.acf")" = 664
test "$(stat -c %a "$S/common/Lab Game/readonly")" = 444
cmp /tmp/before.acf "$S/appmanifest_42.acf"
./steam-multiuser.sh --repair --dry-run | grep -F '0 directories, 0 manifests'
./steam-multiuser.sh --rollback "$(basename /var/lib/steam-multiuser/*.jsonl .jsonl)" --yes
test "$(stat -c %a "$S/appmanifest_42.acf")" = 644
cmp /tmp/before.acf "$S/appmanifest_42.acf"
""")

    def test_unattended_or_preview_cannot_change_system(self):
        self.sandbox(r"""
snapshot > /tmp/before
./steam-multiuser.sh --init --dry-run
rc=0; ./steam-multiuser.sh --init || rc=$?
test "$rc" = 2
snapshot | diff -u /tmp/before -
""")

    def test_move_preserves_original_and_private_files_and_supports_rollback(self):
        self.sandbox(r"""
printf 'root:x:0:0::/root:/bin/bash\n' >/etc/passwd
printf 'gamers:x:0:\n' >/etc/group
mkdir -p /mnt "$S/common/Lab Game" "$S/compatdata"
echo prefix > "$S/compatdata/save"
./steam-multiuser.sh --init --yes
rc=0; ./steam-multiuser.sh --move /steam-library/nested --yes || rc=$?
test "$rc" = 2
./steam-multiuser.sh --move '/mnt/Game Drive' --yes >/tmp/log
grep -F "/mnt/Game Drive" /etc/steam-multiuser.conf
cmp "$S/appmanifest_42.acf" '/mnt/Game Drive/steamapps/appmanifest_42.acf'
test -f "$S/compatdata/save"
test ! -f '/mnt/Game Drive/steamapps/compatdata/save'
journal=$(grep -F 'Recovery journal:' /tmp/log)
./steam-multiuser.sh --rollback "${journal##* }" --yes
test ! -e /etc/steam-multiuser.conf
test -f "$S/compatdata/save"
""")

    def test_migrate_copies_personal_games_and_supports_rollback_and_retry(self):
        self.mapped_sandbox(
            r"""
# The default fixture leaves an incomplete shared manifest. Migration inventories
# the shared library after copying, so start from an empty managed library.
echo "sandbox_id=$(id)"
echo "uid_map=$(tr '\n' ';' </proc/self/uid_map)"
echo "gid_map=$(tr '\n' ';' </proc/self/gid_map)"
rm -f "$S/appmanifest_42.acf" "$S/downloading/partial"
printf 'root:x:0:0::/root:/bin/bash\nalice:x:1000:0::/home/alice:/bin/bash\nbob:x:1001:0::/home/bob:/bin/bash\n' >/etc/passwd
printf 'gamers:x:0:alice,bob\nroot:x:0:\n' >/etc/group
B=/home/bob/.local/share/Steam/steamapps
mkdir -p "$A/common/Lab Game" "$A/workshop/content/42" "$A/../config" \
         "$B/common/Lab Game" "$B/workshop/content/42" /home/bob/.local/share/Steam/config
echo unchanged > "$A/common/Lab Game/example"
echo custom > "$A/workshop/content/42/mod"
echo unchanged > "$B/common/Lab Game/example"
echo custom > "$B/workshop/content/42/mod"
manifest='"AppState" { "appid" "42" "buildid" "7" "StateFlags" "4" "SizeOnDisk" "9" "installdir" "Lab Game" }'
printf '%s\n' "$manifest" > "$A/appmanifest_42.acf"
printf '%s\n' "$manifest" > "$B/appmanifest_42.acf"
vdf='"libraryfolders" { "0" { "path" "/home/alice/.local/share/Steam" "apps" { "42" "9" "98" "1" } } }'
printf '%s\n' "$vdf" > "$A/libraryfolders.vdf"
printf '%s\n' '"libraryfolders" { "0" { "path" "/home/bob/.local/share/Steam" "apps" { "42" "9" } } }' > "$B/libraryfolders.vdf"
# The sandbox passwd entries use primary group root; there is no alice/bob group.
chown -R alice:root /home/alice
chown -R bob:root /home/bob
./steam-multiuser.sh --init --yes

snapshot_all() {
    find /etc /usr/local /steam-library /home/alice /home/bob /var /root -printf '%p %m %u %g %T@\n' | sort
    find /etc /usr/local /steam-library /home/alice /home/bob /var /root -type f -exec sha256sum {} + | sort
}
snapshot_all > /tmp/before
./steam-multiuser.sh --migrate --dry-run
snapshot_all | diff -u /tmp/before -
test -f "$A/appmanifest_42.acf"
test ! -e "$S/common/Lab Game"

./steam-multiuser.sh --migrate --yes >/tmp/migrate.log
grep -Fq 'Recovery journal:' /tmp/migrate.log
cmp "$A/common/Lab Game/example" "$S/common/Lab Game/example"
test "$(cat "$S/workshop/content/42/mod")" = custom
test "$(cat "$A/common/Lab Game/example")" = unchanged
test "$(cat "$B/workshop/content/42/mod")" = custom
test ! -e "$A/appmanifest_42.acf"
test ! -e "$B/appmanifest_42.acf"
test -f "$S/appmanifest_42.acf"
test -n "$(find "$A" -maxdepth 1 -name '.appmanifest_42.acf.*.bak')"
test -n "$(find "$B" -maxdepth 1 -name '.appmanifest_42.acf.*.bak')"
grep -Fq '/steam-library' "$A/libraryfolders.vdf"
grep -Fq '/steam-library' "$B/libraryfolders.vdf"
grep -Fq '"42"' "$A/libraryfolders.vdf"
grep -Fq '"98"' "$A/libraryfolders.vdf"

journal=$(grep -F 'Recovery journal:' /tmp/migrate.log)
./steam-multiuser.sh --rollback "${journal##* }" --yes
test -f "$A/appmanifest_42.acf"
test -f "$B/appmanifest_42.acf"
grep -Fq '"42"' "$A/libraryfolders.vdf"
test "$(cat "$A/common/Lab Game/example")" = unchanged
test -f "$S/common/Lab Game/example"

# A conflicting duplicate must keep both personal trees and publish nothing new.
rm -rf "$S/common/Lab Game" "$S/workshop/content/42" "$S/appmanifest_42.acf"
echo user-data > "$B/common/Lab Game/unique.txt"
chown bob:root "$B/common/Lab Game/unique.txt"
rc=0; ./steam-multiuser.sh --migrate --yes >/tmp/conflict.log 2>&1 || rc=$?
test "$rc" = 2
grep -Fq 'Different content' /tmp/conflict.log
test "$(cat "$B/common/Lab Game/unique.txt")" = user-data
test -f "$A/appmanifest_42.acf"
test -f "$B/appmanifest_42.acf"
test ! -e "$S/common/Lab Game"

rm "$B/common/Lab Game/unique.txt"
./steam-multiuser.sh --migrate --yes >/tmp/retry.log
test -f "$S/appmanifest_42.acf"
test "$(cat "$S/common/Lab Game/example")" = unchanged
test ! -e "$A/appmanifest_42.acf"
test "$(cat "$A/common/Lab Game/example")" = unchanged
""",
            timeout=30,
        )

    def test_manual_install_coexists_with_legacy_manager(self):
        self.sandbox(r"""
echo legacy > /usr/local/bin/steam-multiuser.sh
./steam-multiuser.sh --install --yes
test "$(/usr/local/bin/steam-multiuser.sh --version)" = "$(./steam-multiuser.sh --version)"
test "$(/usr/local/bin/steam-multiuser-v2 --version)" = "$(./steam-multiuser.sh --version)"
grep -Fx legacy /usr/local/lib/steam-multiuser/legacy-steam-multiuser.sh
/usr/local/bin/steam-multiuser-v2 --uninstall --yes
test ! -e /usr/local/bin/steam-multiuser-v2
grep -Fx legacy /usr/local/bin/steam-multiuser.sh
test ! -s /etc/pam.d/system-login
""")

    def test_launcher_upgrade_and_uninstall_across_revisions(self):
        self.sandbox(r"""
mkdir /tmp/previous
cp -r steam-multiuser.sh steam_multiuser /tmp/previous/
echo 'VERSION = "old"' > /tmp/previous/steam_multiuser/__init__.py
/tmp/previous/steam-multiuser.sh --install --yes
/usr/local/bin/steam-multiuser-v2 --version | grep -Fx old
./steam-multiuser.sh --upgrade --dry-run
/usr/local/bin/steam-multiuser-v2 --version | grep -Fx old
./steam-multiuser.sh --upgrade --yes
test "$(/usr/local/bin/steam-multiuser-v2 --version)" = "$(./steam-multiuser.sh --version)"
test "$(/usr/local/bin/steam-multiuser.sh --version)" = "$(./steam-multiuser.sh --version)"
./steam-multiuser.sh --upgrade --yes | grep 'already current'
/usr/local/bin/steam-multiuser-v2 --uninstall --yes
test ! -e /usr/local/bin/steam-multiuser-v2
test ! -e /usr/local/bin/steam-multiuser.sh
test ! -e /usr/local/lib/steam-multiuser/steam_multiuser/proton.py
""")

    def test_proton_copy_cannot_be_created_as_root(self):
        self.sandbox(r"""
snapshot > /tmp/before
rc=0; ./steam-multiuser.sh --prepare-proton 3658110 --yes || rc=$?
test "$rc" = 2
rc=0; ./steam-multiuser.sh --prepare-runtime all --yes || rc=$?
test "$rc" = 2
rc=0; ./steam-multiuser.sh --normalize-compat --yes || rc=$?
test "$rc" = 2
rc=0; ./steam-multiuser.sh --install-desktop --yes || rc=$?
test "$rc" = 2
rc=0; ./steam-multiuser.sh --remove-desktop --yes || rc=$?
test "$rc" = 2
snapshot | diff -u /tmp/before -
""")

    def test_upgrade_rejects_locally_changed_launcher(self):
        self.sandbox(r"""
./steam-multiuser.sh --install --yes
echo '# local edit' >> /usr/local/bin/steam-multiuser-v2
snapshot > /tmp/before
rc=0; ./steam-multiuser.sh --upgrade --yes || rc=$?
test "$rc" = 2
snapshot | diff -u /tmp/before -
""")

    def test_help_version_and_config_are_not_executed(self):
        self.sandbox(r"""
echo 'touch /tmp/unexpected' > /etc/steam-multiuser.conf
snapshot > /tmp/before
./steam-multiuser.sh --help
./steam-multiuser.sh --version
./steam-multiuser.sh --check || test $? = 2
test ! -e /tmp/unexpected
snapshot | diff -u /tmp/before -
""")

    def test_checks_do_not_install_repair_create_groups_or_change_metadata(self):
        self.sandbox(r"""
snapshot > /tmp/before
for mode in '' '--check' '--check --deep' '--status'; do
    rc=0; ./steam-multiuser.sh $mode || rc=$?
    test "$rc" = 1
done
snapshot | diff -u /tmp/before -
echo 'root:x:0:' > /etc/group
snapshot > /tmp/before
rc=0; ./steam-multiuser.sh --check || rc=$?
test "$rc" = 1
snapshot | diff -u /tmp/before -
""")

    def test_invalid_arguments_never_fall_through_to_repair(self):
        self.sandbox(r"""
snapshot > /tmp/before
for args in '--ad alice' '--check --add alice' '--add' '--move' '--help --repair' \
            '--move /tmp/test --migrate' '--deep --repair' '--check --yes' \
            '--normalize-compat --install-desktop'; do
    rc=0; ./steam-multiuser.sh $args || rc=$?
    test "$rc" = 2
done
snapshot | diff -u /tmp/before -
""")


class OutputTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [str(ROOT / "steam-multiuser.sh"), *args],
            stdin=subprocess.DEVNULL,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def test_piped_help_version_and_check_stay_plain(self):
        help_result = self.run_cli("--help")
        version_result = self.run_cli("--version")
        check_result = self.run_cli("--check")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertEqual(version_result.returncode, 0, version_result.stderr)
        self.assertIn(check_result.returncode, (0, 1, 2), check_result.stderr)
        self.assertEqual(version_result.stdout, "2.0.0-dev8\n")
        for text in (help_result.stdout, version_result.stdout, check_result.stdout):
            self.assertNotIn("\033", text)
            self.assertNotIn("_____", text)
        for token in ("DESCRIPTION", "MODES", "--launch", "--prepare-proton", "SUDO REFERENCE"):
            self.assertIn(token, help_result.stdout)
        self.assertIn("SUMMARY", check_result.stdout)
        self.assertIn("issue(s)", check_result.stdout)
        self.assertIn("[INFO]", check_result.stdout)
        self.assertNotIn("steam-multiuser\n", help_result.stdout.split("DESCRIPTION", 1)[0])

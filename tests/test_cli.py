"""Exercise the real CLI in a disposable filesystem, never on a Steam install."""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOX = [
    "bwrap",
    "--unshare-all",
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
    "--dir",
    "/root",
    "--dir",
    "/run",
    "--dir",
    "/var",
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
    def sandbox(self, script):
        result = subprocess.run(
            BOX + [SETUP + script],
            stdin=subprocess.DEVNULL,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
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
./steam-multiuser.sh --rollback "$(awk '/^Recovery journal:/ {print $3}' /tmp/log)" --yes
test ! -e /etc/steam-multiuser.conf
test -f "$S/compatdata/save"
""")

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

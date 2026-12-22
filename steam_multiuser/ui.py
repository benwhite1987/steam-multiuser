"""Terminal presentation for the v2 manager. No system changes."""

import os
import sys

RESET = "\033[0m"
RED = "\033[0;31m"
GREEN = "\033[0;32m"
YELLOW = "\033[1;33m"
BLUE = "\033[0;34m"
BOLD = "\033[1m"
CYAN = "\033[0;36m"
BOLD_CYAN = "\033[1;36m"
WHITE = "\033[0;37m"
GRAY = "\033[0;90m"
MAGENTA = "\033[0;35m"
BOLD_RED = "\033[1;31m"
BOLD_GREEN = "\033[1;32m"
BOLD_YELLOW = "\033[1;33m"
BOLD_CYAN_BOOK = "\033[1;36m"
BOLD_MAGENTA = "\033[1;35m"

RULE = "══════════════════════════════════════════"
BOOKS = (
    RED,
    GREEN,
    BLUE,
    YELLOW,
    MAGENTA,
    CYAN,
    BOLD_RED,
    BOLD_GREEN,
    BLUE,
    BOLD_YELLOW,
    BOLD_CYAN_BOOK,
    RED,
    BOLD_MAGENTA,
    GREEN,
)


def color_enabled(stream=None):
    stream = sys.stdout if stream is None else stream
    if "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
        return False
    return hasattr(stream, "isatty") and stream.isatty()


def paint(text, code, stream=None):
    if color_enabled(stream):
        return f"{code}{text}{RESET}"
    return str(text)


def emit(message="", *, stream=None, flush=False):
    print(message, file=sys.stdout if stream is None else stream, flush=flush)


def tagged(label, color, message, *, stream=None, gap=" ", flush=False):
    stream = sys.stdout if stream is None else stream
    emit(f"{paint(label, color, stream)}{gap}{message}", stream=stream, flush=flush)


def passed(message):
    tagged("[PASS]", GREEN, message)


def fail(message):
    tagged("[FAIL]", RED, message)


def warn(message, *, stream=None):
    tagged("[WARN]", YELLOW, message, stream=stream)


def info(message):
    tagged("[INFO]", BLUE, message)


def fix(message, *, flush=False):
    tagged("[FIX ]", YELLOW, message, gap="  ", flush=flush)


def step(message, preview, *, flush=False):
    if preview:
        tagged("[INFO]", BLUE, message, flush=flush)
    else:
        fix(message, flush=flush)


def header(title):
    emit()
    emit(paint(RULE, BOLD))
    emit(paint(f" {title}", BOLD))
    emit(paint(RULE, BOLD))


def prompt(message):
    text = f"{message} [y/N] "
    return input(paint(text, YELLOW) if color_enabled() else text)


def confirmed(message):
    return sys.stdin.isatty() and prompt(message).lower() in ("y", "yes")


def usage_error(message):
    emit(paint(f"steam-multiuser: {message}", RED, sys.stderr), stream=sys.stderr)
    emit("Run steam-multiuser.sh --help for usage.", stream=sys.stderr)


def preview_done():
    info("Preview only. No changes made.")


def banner(library):
    if not color_enabled():
        return
    blank = "     "
    gap = " "

    def row(*cells):
        emit("   " + gap.join(cells))

    def book(index):
        color = BOOKS[index]
        return (
            paint("_____", color),
            paint("|   |", color),
            paint("|___|", color),
        )

    tops, mids, bases = zip(*(book(i) for i in range(14)))
    shelf = paint("=========================================", GRAY)
    emit()
    # Shelf 1 — heights 8 5 9 6 7 4 8, bottom-aligned over 10 rows.
    row(blank, blank, tops[2], blank, blank, blank, blank)
    row(blank, blank, mids[2], blank, blank, blank, blank)
    row(tops[0], blank, mids[2], blank, blank, blank, tops[6])
    row(mids[0], blank, mids[2], blank, tops[4], blank, mids[6])
    row(mids[0], blank, mids[2], tops[3], mids[4], blank, mids[6])
    row(mids[0], tops[1], mids[2], mids[3], mids[4], blank, mids[6])
    row(mids[0], mids[1], mids[2], mids[3], mids[4], tops[5], mids[6])
    row(mids[0], mids[1], mids[2], mids[3], mids[4], mids[5], mids[6])
    row(mids[0], mids[1], mids[2], mids[3], mids[4], mids[5], mids[6])
    row(bases[0], bases[1], bases[2], bases[3], bases[4], bases[5], bases[6])
    emit(f"   {shelf}")
    # Shelf 2 — heights 6 9 4 8 5 7 3.
    row(blank, tops[8], blank, blank, blank, blank, blank)
    row(blank, mids[8], blank, tops[10], blank, blank, blank)
    row(blank, mids[8], blank, mids[10], blank, tops[12], blank)
    row(tops[7], mids[8], blank, mids[10], blank, mids[12], blank)
    row(mids[7], mids[8], blank, mids[10], tops[11], mids[12], blank)
    row(mids[7], mids[8], tops[9], mids[10], mids[11], mids[12], blank)
    row(mids[7], mids[8], mids[9], mids[10], mids[11], mids[12], tops[13])
    row(mids[7], mids[8], mids[9], mids[10], mids[11], mids[12], mids[13])
    row(bases[7], bases[8], bases[9], bases[10], bases[11], bases[12], bases[13])
    emit(f"   {shelf}")
    emit()
    emit(f"   {paint('steam-multiuser', BOLD_CYAN)}")
    emit(f"   {paint('Shared library manager · multi-user Steam on Linux', CYAN)}")
    emit(f"   {paint('──────────────────────────────────────────────────', GRAY)}")
    emit(
        "   "
        + paint(
            "Usage: steam-multiuser.sh [--check] [--status] [--launch] [--help]",
            WHITE,
        )
    )
    emit(f"   {paint('  --check    diagnose only, no changes', GRAY)}")
    emit(f"   {paint('  --status   quick group, permissions, mount and IPC check', GRAY)}")
    emit(f"   {paint('  --launch   start Steam with private mounts and IPC', GRAY)}")
    emit(f"   {paint(f'  --add      onboard a new user to {library}', GRAY)}")
    emit(f"   {paint('  --help     show detailed usage and documentation', GRAY)}")
    emit()


def _mode(name, requires, *lines):
    emit(f"   {paint(name, WHITE)}")
    emit(f"   {paint(requires, GRAY)}")
    for line in lines:
        emit(f"   {line}")
    emit()


def print_help(library="/steam-library", group="gamers"):
    emit(paint("DESCRIPTION", CYAN))
    emit(f"   steam-multiuser.sh manages a shared Steam game library at {paint(str(library), WHITE)}")
    emit("   for multiple Linux user accounts. It handles permissions, enrollment,")
    emit("   and isolated Steam launches — keeping game files shared while keeping")
    emit("   saves, prefixes, shader caches, and Steam IPC private per user.")
    emit()
    emit(paint("MODES", CYAN))
    emit()
    _mode(
        "(no arguments)",
        "Requires: no sudo needed",
        "Runs the same read-only diagnostic as --check. Makes no changes.",
    )
    _mode(
        "--check",
        "Requires: no sudo needed",
        "Read-only diagnostic of the shared library, enrolled accounts, private",
        "mounts, Steam IPC, compatibility tools, and desktop launchers.",
        f"{paint('--deep', WHITE)} also inspects game and staging trees.",
    )
    _mode(
        "--status",
        "Requires: no sudo needed",
        "Quick group, permission, mount, and IPC check.",
    )
    _mode(
        "--launch",
        "Requires: no sudo needed  |  gaming user",
        "Starts Steam with private networking, IPC, and mounts. Pass Steam",
        "arguments after --. A failed launch does not fall back to the host network.",
        f"Example: {paint('steam-multiuser.sh --launch -- steam://store', WHITE)}",
    )
    _mode(
        "--install-desktop / --remove-desktop",
        "Requires: no sudo needed  |  gaming user",
        "Routes this user's Steam menu and autostart entries through --launch,",
        "or restores the previous entries.",
    )
    _mode(
        "--init",
        "Requires: sudo",
        f"Creates the {paint(group, WHITE)} group, library directories, and shared permissions.",
    )
    _mode(
        "--add USERNAME",
        "Requires: sudo",
        f"Enrolls a local user in {paint(group, WHITE)} and registers the shared library.",
        f"{paint('Before running --add:', YELLOW)} the user must have logged in and launched",
        "Steam at least once so their ~/.local/share/Steam directory exists.",
        "After membership changes, they must log out and back in.",
        f"Example: {paint('sudo steam-multiuser.sh --add kidaccount', WHITE)}",
    )
    _mode(
        "--remove USERNAME",
        "Requires: sudo",
        "Unenrolls a user. Game and save data stay in place.",
    )
    _mode(
        "--repair",
        "Requires: sudo",
        "Repairs shared directory and manifest permissions. Does not edit game content.",
    )
    _mode(
        "--migrate",
        "Requires: sudo  |  Steam must be closed on all accounts",
        f"Copies enrolled users' completed games and matching Workshop content into {paint(str(library), WHITE)}.",
        "Original trees remain in place. Private prefixes, shader caches, and userdata stay private.",
        f"{paint('What gets copied:', YELLOW)}  steamapps/common/ and matching Workshop content",
        f"{paint('What stays put:', YELLOW)}    steamapps/compatdata/, shadercache/, and userdata/",
    )
    _mode(
        "--move PATH",
        "Requires: sudo  |  Steam must be closed on all accounts",
        "Copies the shared library to a new path and updates registrations.",
        "The original library stays in place.",
        f"{paint('Important:', YELLOW)} the destination parent directory must already exist.",
        f"{paint('Example:', YELLOW)}  sudo steam-multiuser.sh --move /mnt/gamedrive/steam",
    )
    _mode(
        "--rollback ID",
        "Requires: sudo",
        "Restores journaled permissions, membership, manifests, and metadata.",
    )
    _mode(
        "--prepare-runtime APPID|all",
        "Requires: no sudo needed  |  gaming user",
        "Prepares this user's private Linux runtime platforms and tests private hard links.",
    )
    _mode(
        "--prepare-proton APPID",
        "Requires: no sudo needed  |  gaming user",
        "Registers a private copy of a shared Valve Proton tool. Use the tool AppID.",
    )
    _mode(
        "--normalize-compat",
        "Requires: no sudo needed  |  Steam closed",
        "Replaces known missing compatibility aliases with installed tools.",
    )
    _mode(
        "--migrate-proton-ids",
        "Requires: no sudo needed  |  Steam closed",
        "Repairs legacy private Proton IDs and matching AutoCloud selections.",
    )
    _mode(
        "--install / --upgrade / --uninstall",
        "Requires: sudo",
        "Installs, updates, or removes the manual v2 commands under /usr/local.",
        "Uninstall leaves game data, private tools, accounts, groups, and journals in place.",
    )
    _mode("--version", "Requires: no sudo needed", "Prints the manager version.")
    _mode("--help", "Requires: no sudo needed", "Shows this help text.")
    emit(f"   {paint('--dry-run', WHITE)} previews a maintenance command without writes.")
    emit(f"   {paint('--yes', WHITE)} approves a maintenance command without a terminal prompt.")
    emit()

    emit(paint("SUDO REFERENCE", CYAN))
    emit()
    rows = (
        (True, "sudo steam-multiuser.sh --init", "initialize the library"),
        (True, "sudo steam-multiuser.sh --add USER", "onboard a user"),
        (True, "sudo steam-multiuser.sh --repair", "repair shared permissions"),
        (True, "sudo steam-multiuser.sh --migrate", "copy games into the library"),
        (True, "sudo steam-multiuser.sh --move PATH", "relocate the library"),
        (False, "steam-multiuser.sh --check", "diagnose only"),
        (False, "steam-multiuser.sh --status", "quick status"),
        (False, "steam-multiuser.sh --launch", "isolated Steam launch"),
        (False, "steam-multiuser.sh --prepare-proton APPID", "private Valve Proton"),
        (False, "steam-multiuser.sh --help", "this help text"),
    )
    for sudo, command, label in rows:
        tag = paint("sudo required", GREEN) if sudo else paint("no sudo needed", GRAY)
        emit(f"   {tag}    {paint(command, WHITE)}  {label}")
    emit()
    emit("   With no arguments, the command runs --check and makes no changes.")
    emit()

    emit(paint("TYPICAL FIRST-TIME SETUP WORKFLOW", CYAN))
    emit()
    emit(f"   {paint('1.', WHITE)} Create {paint(str(library), WHITE)} on your chosen drive or partition")
    emit(f"   {paint('2.', WHITE)} Run {paint('sudo steam-multiuser.sh --init', WHITE)}")
    emit(f"   {paint('3.', WHITE)} For each user, launch Steam once, then run")
    emit(f"      {paint('sudo steam-multiuser.sh --add USERNAME', WHITE)}")
    emit(f"   {paint('4.', WHITE)} If games are already installed in home directories, preview")
    emit(f"      {paint('sudo steam-multiuser.sh --migrate --dry-run', WHITE)} and then migrate")
    emit(f"   {paint('5.', WHITE)} Each user logs out and back in, then runs")
    emit(f"      {paint('steam-multiuser.sh --install-desktop', WHITE)} and {paint('--launch', WHITE)}")
    emit()

    emit(paint("FILES", CYAN))
    emit()
    emit(f"   {paint('/etc/steam-multiuser.conf', WHITE)}                 configuration (library path, group)")
    emit(f"   {paint(str(library) + '/steamapps/compatdata', WHITE)}   locked private mount target")
    emit(f"   {paint(str(library) + '/steamapps/shadercache', WHITE)}  locked private mount target")
    emit(f"   {paint('/usr/local/bin/steam-multiuser.sh', WHITE)}        manual v2 command")
    emit(f"   {paint('/usr/bin/steam-multiuser.sh', WHITE)}              packaged v2 command")
    emit()

    emit(paint("TROUBLESHOOTING", CYAN))
    emit()
    emit("   Full diagnostic with no changes:")
    emit(f"   {paint('steam-multiuser.sh --check', GRAY)}")
    emit()
    emit("   Preview a permission repair:")
    emit(f"   {paint('sudo steam-multiuser.sh --repair --dry-run', GRAY)}")
    emit()
    emit("   Isolated launch and desktop routing:")
    emit(f"   {paint('steam-multiuser.sh --install-desktop', GRAY)}")
    emit(f"   {paint('steam-multiuser.sh --launch', GRAY)}")
    emit()
    emit("   Cloud sync log:")
    emit(f"   {paint('~/.local/share/Steam/logs/cloud_log.txt', GRAY)}")
    emit()

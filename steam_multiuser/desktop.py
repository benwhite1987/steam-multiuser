"""Per-user Steam desktop and autostart entries that invoke the v2 launcher."""

import json
import os
import shlex
import stat
import subprocess
from pathlib import Path

from . import ui
from .private import owned_directory

MARKER = "X-Steam-Multiuser=v2"
DESKTOP_NAMES = ("steam.desktop", "steam-native.desktop")
AUTOSTART_NAMES = ("steam.desktop", "steam-native.desktop")


def launcher():
    for path in (
        Path("/usr/local/bin/steam-multiuser-v2"),
        Path("/usr/bin/steam-multiuser.sh"),
    ):
        if path.is_file() and os.access(path, os.X_OK) and not path.is_symlink():
            return path
    checkout = Path(__file__).resolve().parents[1] / "steam-multiuser.sh"
    if checkout.is_file() and os.access(checkout, os.X_OK):
        return checkout
    raise ValueError("No steam-multiuser launcher found")


def _home():
    return Path.home()


def _backup_dir(home):
    return home / ".local/share/Steam/.steam-multiuser/desktop"


def _targets(home):
    apps = home / ".local/share/applications"
    autostart = home / ".config/autostart"
    files = [apps / name for name in DESKTOP_NAMES]
    files.extend(path for name in AUTOSTART_NAMES if (path := autostart / name).exists())
    return files


def _rewrite_exec(line, command):
    if not line.startswith("Exec="):
        return line
    value = line[5:]
    silent = " -silent" if value.endswith(" -silent") or " -silent " in f" {value} " else ""
    args = "%U" if "%U" in value or "%u" in value else ""
    # Preserve Steam URI actions such as steam://store.
    uri = ""
    for token in value.split():
        if token.startswith(("steam://", "steamlink://")):
            uri = token
            break
    forwarded = uri or args
    exec_line = f"Exec={command} --launch"
    if forwarded or silent:
        exec_line += " --"
        if forwarded:
            exec_line += f" {forwarded}"
        if silent:
            exec_line += " -silent"
    return exec_line


def render(original, command):
    lines = []
    seen_marker = False
    for line in original.splitlines():
        if line.startswith("Exec="):
            lines.append(_rewrite_exec(line, command))
        elif line.startswith("TryExec="):
            lines.append(f"TryExec={command}")
        elif line.startswith("X-Steam-Multiuser="):
            lines.append(MARKER)
            seen_marker = True
        else:
            lines.append(line)
    if not seen_marker:
        lines.append(MARKER)
    text = "\n".join(lines) + "\n"
    if "Exec=" not in text:
        raise ValueError("Desktop entry has no Exec line")
    return text


def _stock(name):
    path = Path("/usr/share/applications") / name
    if path.is_file() and not path.is_symlink():
        return path.read_text(encoding="utf-8")
    return (
        "[Desktop Entry]\n"
        "Name=Steam\n"
        "Type=Application\n"
        "Exec=/usr/bin/steam %U\n"
        "Icon=steam\n"
        "Terminal=false\n"
        "Categories=Network;FileTransfer;Game;\n"
    )


def _read_user(path):
    if not path.exists():
        return None
    info = path.lstat()
    if (
        path.is_symlink()
        or not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
    ):
        raise ValueError(f"Refusing unexpected desktop file: {path}")
    return path.read_bytes()


def plan(home=None):
    home = Path(home) if home is not None else _home()
    command = shlex.quote(str(launcher()))
    planned = []
    for path in _targets(home):
        current = _read_user(path)
        source = current.decode() if current is not None else _stock(path.name)
        updated = render(source, command).encode()
        if current != updated:
            planned.append((path, current, updated))
    return planned


def install(*, preview=False, home=None):
    if os.getuid() == 0:
        raise ValueError("Install desktop entries as the gaming user, without sudo")
    home = Path(home) if home is not None else _home()
    planned = plan(home)
    ui.step(f"Desktop integration: {len(planned)} file(s)", preview)
    for path, current, _ in planned:
        action = "update" if current is not None else "create"
        ui.info(f"  {action} {path}")
    if preview or not planned:
        return
    backup = _backup_dir(home)
    owned_directory(backup.parent.parent, create=True)
    owned_directory(backup.parent, create=True)
    backup.mkdir(mode=0o700, exist_ok=True)
    owned_directory(backup)
    manifest = {}
    for path, current, updated in planned:
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        if current is not None:
            saved = backup / path.name
            if path.parent.name == "autostart":
                saved = backup / f"autostart-{path.name}"
            if not saved.exists():
                saved.write_bytes(current)
                saved.chmod(0o600)
            manifest[str(path)] = saved.name
        else:
            manifest[str(path)] = None
        tmp = path.with_name(f".{path.name}.steam-multiuser")
        tmp.write_bytes(updated)
        tmp.chmod(0o644)
        tmp.replace(path)
    (backup / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    _refresh(home)


def remove(*, preview=False, home=None):
    if os.getuid() == 0:
        raise ValueError("Remove desktop entries as the gaming user, without sudo")
    home = Path(home) if home is not None else _home()
    backup = _backup_dir(home)
    manifest_path = backup / "manifest.json"
    actions = []
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
        for raw, saved in manifest.items():
            path = Path(raw)
            current = _read_user(path) if path.exists() else None
            if current is None:
                continue
            if MARKER.encode() not in current:
                raise ValueError(f"Desktop file is no longer managed: {path}")
            actions.append((path, saved, current))
    else:
        for path in _targets(home):
            current = _read_user(path)
            if current and MARKER.encode() in current:
                actions.append((path, None, current))
    ui.step(f"Desktop removal: {len(actions)} file(s)", preview)
    for path, saved, _ in actions:
        ui.info(f"  {'restore' if saved else 'remove'} {path}")
    if preview or not actions:
        return
    for path, saved, current in actions:
        if saved:
            original = (backup / saved).read_bytes()
            path.write_bytes(original)
        else:
            path.unlink()
    _refresh(home)


def diagnose(report, home=None):
    if os.getuid() == 0:
        return
    home = Path(home) if home is not None else _home()
    autostart = home / ".config/autostart"
    for name in AUTOSTART_NAMES:
        path = autostart / name
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if MARKER not in text or "--launch" not in text:
            report.warn(
                f"{path.name} starts Steam outside v2; run --install-desktop as this user"
            )
    menu = home / ".local/share/applications/steam.desktop"
    if menu.is_file() and MARKER in menu.read_text(encoding="utf-8", errors="replace"):
        ui.passed("Desktop launcher: Steam menu entry uses --launch")
    elif (Path("/usr/share/applications/steam.desktop")).is_file():
        report.warn("Steam menu entry still uses the stock launcher; run --install-desktop")


def _refresh(home):
    tool = Path("/usr/bin/update-desktop-database")
    directory = home / ".local/share/applications"
    if tool.is_file() and directory.is_dir():
        subprocess.run([str(tool), str(directory)], check=False, stdout=subprocess.DEVNULL)

"""Discover Steam compatibility tools without executing them or rewriting Steam settings."""

import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import metadata, ui
from .private import copy_verified, owned_directory

# Steam's internal compatibility IDs, not folder names or localized display names.
VALVE = {
    "1493710": "proton_experimental",
    "2180100": "proton_hotfix",
    "4628710": "proton_11",
    "3658110": "proton_10",
    "2805730": "proton_9",
    "2348590": "proton_8",
    "1887720": "proton_7",
    "1580130": "proton_63",
    "1420170": "proton_513",
    "1245040": "proton_5",
    "1113280": "proton_411",
    "1054830": "proton_42",
    "961940": "proton_316",
    "858280": "proton_37",
}
SYSTEM_TOOLS = (
    Path("/usr/share/steam/compatibilitytools.d"),
    Path("/usr/local/share/steam/compatibilitytools.d"),
)
PREFIX = "steam-multiuser-"
# Steam AutoCloud identifies Windows roots by the internal key, not the
# display name or compatmanager_layer_name (ValveSoftware/steam-for-linux #14021).
TOOL_PREFIX = "proton-" + PREFIX
FIXUPS = "steampipe_fixups.json"


def shared_for(home, apps):
    """Do not duplicate a user's existing Valve tool in their shared registration."""
    return {key: size for key, size in apps.items() if key not in VALVE or not personal(home, key)}


def personal(home, appid):
    return (home / "steamapps" / f"appmanifest_{appid}.acf").is_file()


@dataclass(frozen=True)
class Build:
    appid: str
    name: str
    source: Path
    revision: str

    @property
    def key(self):
        return TOOL_PREFIX + self.appid

    @property
    def label(self):
        return f"{self.name} (private)"

    def registration(self, home):
        # Keep the directory and existing verified payload stable across the ID migration.
        return home / "compatibilitytools.d" / (PREFIX + self.appid)

    def cache(self, home):
        return home / ".steam-multiuser" / self.appid

    def descriptor(self):
        tool = {
            "install_path": ".",
            "display_name": self.label,
            "from_oslist": "windows",
            "to_oslist": "linux",
        }
        return metadata.serialize({"compatibilitytools": {"compat_tools": {self.key: tool}}})


def build(cfg, appid):
    if appid not in VALVE:
        raise ValueError(f"Not a supported Valve Proton AppID: {appid!r}")
    record = metadata.manifest(cfg.apps / f"appmanifest_{appid}.acf")
    name, buildid = record.get("name"), record.get("buildid")
    if not isinstance(name, str) or not name.startswith("Proton ") or not name.isprintable():
        raise ValueError(f"Unexpected Proton manifest: {appid}")
    if record.get("StateFlags") != "4" or not isinstance(buildid, str) or not buildid.isdecimal():
        raise ValueError(f"{name} is not fully installed; finish its Steam update first")
    source = cfg.apps / "common" / record["installdir"]
    if source.resolve(strict=True) != source or not os.access(source / "proton", os.X_OK):
        raise ValueError(f"Invalid Proton source: {source}")
    # Steam can reissue a depot without changing the directory name. Exclude
    # user-specific manifest fields and the mutable fixup completion marker.
    digest = hashlib.sha256()
    for filename in ("proton", "version", "toolmanifest.vdf", FIXUPS):
        digest.update(metadata.read_regular(source / filename))
    return Build(appid, name, source, f"{buildid}-{digest.hexdigest()[:16]}")


def mapping_block(text):
    """Locate one compatibility block without parsing or serializing unrelated settings."""
    matches = list(re.finditer(r'"CompatToolMapping"\s*\{', text))
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("Ambiguous CompatToolMapping sections")
    start = matches[0]
    depth, pos = 1, start.end()
    while depth:
        token = metadata.TOKEN.match(text, pos)
        if not token:
            raise ValueError("Invalid CompatToolMapping section")
        pos = token.end()
        depth += (token.group() == "{") - (token.group() == "}")
    return start.start(), pos


def mappings(home):
    """Parse just CompatToolMapping. Do not log or reserialize config.vdf."""
    path = home / "config/config.vdf"
    if not path.exists():
        return {}
    text = metadata.read_regular(path).decode()
    span = mapping_block(text)
    if not span:
        return {}
    items = metadata.parse(text[slice(*span)])["CompatToolMapping"]
    return {
        key: item["name"]
        for key, item in items.items()
        if key.isdecimal()
        and isinstance(item, dict)
        and isinstance(item.get("name"), str)
        and item["name"]
    }


def check_cloud_ids(home):
    """Stop before Steam can move saves out of a prefix it cannot restore."""
    tools = registered(home / "compatibilitytools.d")
    for appid in VALVE:
        if PREFIX + appid in tools:
            raise ValueError(
                "Legacy private Proton registration; run --migrate-proton-ids before launching Steam"
            )
    for selected in mappings(home).values():
        if selected.startswith(PREFIX) and selected.removeprefix(PREFIX) in VALVE:
            raise ValueError(
                "Legacy private Proton selection; run --migrate-proton-ids before launching Steam"
            )
        if selected.startswith(TOOL_PREFIX) and selected not in tools:
            raise ValueError(
                f"Missing private tool {selected!r}; restore its registration before launching Steam"
            )


def registered(directory):
    tools = {}
    for path in directory.glob("*/compatibilitytool.vdf"):
        try:
            entries = metadata.parse(metadata.read_regular(path).decode())["compatibilitytools"][
                "compat_tools"
            ]
            if not isinstance(entries, dict):
                continue
            for key, info in entries.items():
                if not isinstance(info, dict) or not isinstance(info.get("install_path", "."), str):
                    continue
                root = path.parent / info.get("install_path", ".")
                if (root / "toolmanifest.vdf").is_file() and os.access(root / "proton", os.X_OK):
                    tools[key] = info.get("display_name", key)
        except (OSError, ValueError, KeyError, TypeError):
            continue  # Other compatibility tools need not use Steam's quoted Proton format.
    return tools


def fixup_targets(root):
    manifest = json.loads(metadata.read_regular(root / FIXUPS))
    for field in ("no_write_paths", "empty_dirs"):
        if not isinstance(manifest, dict) or not isinstance(manifest.get(field), list):
            raise ValueError(f"Invalid {FIXUPS} in {root}")
        for name in manifest[field]:
            if (
                not isinstance(name, str)
                or not name
                or Path(name).is_absolute()
                or ".." in Path(name).parts
            ):
                raise ValueError(f"Invalid path in {FIXUPS}")
            path = root / name
            if path.resolve() != path:
                raise ValueError(f"Unexpected symlink in {FIXUPS}: {path}")
            if field == "no_write_paths":
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError(f"Invalid fixup target: {path}")
                yield info


def diagnose(cfg, home, warn, *, launching=False):
    """A valid explicit per-game preference always wins over our recommendation."""
    system = {}
    for directory in SYSTEM_TOOLS:
        system.update(registered(directory))
    local = registered(home / "compatibilitytools.d")
    preferred = system.get("proton-cachyos-slr") or next(iter(system.values()), None)
    if preferred and not launching:
        ui.info(f"Preferred system Proton: {preferred!r}")
    try:
        choices = mappings(home)
    except (ValueError, OSError):
        warn("Cannot read Steam compatibility preferences; review Settings → Compatibility")
        return
    for game, selected in choices.items():
        if selected.startswith(PREFIX) and selected.removeprefix(PREFIX) in VALVE:
            warn(
                f"Unsafe AutoCloud ID for {game}: {selected!r}; run --migrate-proton-ids with Steam closed"
            )
            continue
        if selected in system or selected in local or selected in VALVE.values():
            continue
        if selected.lower().startswith(("proton", "ge-proton", PREFIX)):
            if game == "0":
                continue  # Missing defaults are a shared-library integrity failure.
            scope = f"AppID {game}"
            hint = f"select {preferred!r}" if preferred else "select an installed tool"
            warn(f"Steam {scope} references missing tool {selected!r}; {hint} in Compatibility")
    for appid, key in VALVE.items():
        used = ["default" if k == "0" else k for k, v in choices.items() if v == key]
        if personal(home, appid):
            continue
        opted_in = (home / "compatibilitytools.d" / (PREFIX + appid)).is_symlink()
        if launching and not used:
            continue
        if not (cfg.apps / f"appmanifest_{appid}.acf").exists():
            if opted_in:
                warn(f"Private Proton {appid}: shared source missing; keeping the last copy")
            continue
        try:
            tool = build(cfg, appid)
            private = tool.key in local
            if not launching:
                if private:
                    current = (
                        tool.registration(home).resolve()
                        == (tool.cache(home) / tool.revision).resolve()
                    )
                    status = "current" if current else "refresh pending on next launch"
                    line = f"{tool.label}: {status}"
                    if current:
                        ui.passed(line)
                    else:
                        ui.info(line)
                else:
                    ui.info(
                        f"{tool.name}: shared source, private copy available via --prepare-proton {appid}"
                    )
            if not used:
                continue
            if any(info.st_uid != os.getuid() for info in fixup_targets(tool.source)):
                step = f"select {tool.label!r}" if private else f"run --prepare-proton {appid}"
                warn(
                    f"Shared {tool.name} ({', '.join(used)}) cannot chmod another user's files; {step}"
                )
        except (OSError, ValueError, RuntimeError) as exc:
            warn(f"Proton {appid}: {exc}")


def _check_link(tool, home):
    link = tool.registration(home)
    if not link.is_symlink():
        if link.exists():
            raise ValueError(f"Refusing to overwrite existing tool: {link}")
        return None
    target = link.readlink()
    if (
        target.parent != tool.cache(home)
        or not re.fullmatch(r"[0-9]+-[0-9a-f]{16}", target.name)
        or link.lstat().st_uid != os.getuid()
    ):
        raise ValueError(f"Unmanaged registration: {link}")
    return target


def _validate_copy(tool, dest):
    owned_directory(dest)
    if metadata.read_regular(dest / "compatibilitytool.vdf") != tool.descriptor().encode():
        raise ValueError(f"Unexpected private tool descriptor: {dest}")
    if not os.access(dest / "proton", os.X_OK) or not (dest / "toolmanifest.vdf").is_file():
        raise ValueError(f"Incomplete private tool: {dest}")
    if any(info.st_uid != os.getuid() for info in fixup_targets(dest)):
        raise ValueError(f"Found non-owned Proton fixup files in {dest}")


def _stage(tool, stage):
    # The stamp belongs to the source installation. Proton must run its own
    # SteamPipe restoration on the new, independently owned files.
    excludes = [
        "--exclude=/dist.lock",
        "--exclude=/files/steampipe_fixups_mtime",
        "--exclude=__pycache__/",
    ]
    copy_verified(tool.source, stage, excludes)
    descriptor = stage / "compatibilitytool.vdf"
    with descriptor.open("x", encoding="utf-8") as f:
        f.write(tool.descriptor())
    _validate_copy(tool, stage)


def prepare(cfg, home, appid, *, preview=False, automatic=False):
    """Publish a private local compatibility tool, never shadow Steam's update depot."""
    from .transfer import space, tree_size

    if os.getuid() == 0:
        raise ValueError("Prepare Proton as the gaming account, without sudo")
    tool = build(cfg, appid)
    home = home.resolve(strict=True)
    if cfg.library == home or cfg.library in home.parents:
        raise ValueError("Private Steam home overlaps the shared library")
    owned_directory(home)
    link = tool.registration(home)
    cache = tool.cache(home)
    dest = cache / tool.revision
    for folder in (link.parent, cache.parent, cache):
        if folder.exists() or folder.is_symlink():
            owned_directory(folder)
    previous = _check_link(tool, home)
    if previous and previous.exists() and PREFIX + appid in registered(link.parent):
        raise ValueError("Run --migrate-proton-ids before refreshing this legacy registration")
    if previous == dest and dest.exists():
        _validate_copy(tool, dest)
        if not automatic:
            ui.passed(f"{tool.label} is already current")
        return
    required = 0 if dest.exists() else tree_size(tool.source)
    space(cache if cache.exists() else home, required)
    ui.step(f"Prepare {tool.label}: {required:,} bytes under {cache}", preview, flush=True)
    if preview:
        return
    for folder in (link.parent, cache.parent, cache):
        owned_directory(folder, create=True)
    fd = os.open(cache, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if _check_link(tool, home) != previous:
            raise ValueError("Proton registration changed; retry")
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            stage = Path(tmp) / "build"
            if dest.exists() or dest.is_symlink():
                _validate_copy(tool, dest)
            else:
                _stage(tool, stage)
            if build(cfg, appid) != tool:
                raise ValueError(
                    "The shared Proton build changed during copying; retry after updates"
                )
            if stage.exists():
                stage.rename(dest)
            # Keep the previous revision usable until the verified build is ready.
            temp_link = Path(tmp) / "registration"
            temp_link.symlink_to(dest, target_is_directory=True)
            temp_link.replace(link)
    finally:
        os.close(fd)
    ui.fix(
        f"Registered {tool.label}. Select it in the game's Compatibility settings after restarting Steam."
    )


def refresh(cfg, home, warn):
    """Only refresh tools this user explicitly prepared. Never block a system tool launch."""
    for appid in VALVE:
        if (home / "compatibilitytools.d" / (PREFIX + appid)).is_symlink():
            try:
                prepare(cfg, home, appid, automatic=True)
            except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
                warn(f"Private Proton {appid} refresh skipped: {exc}")

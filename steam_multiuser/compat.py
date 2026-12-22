"""Offline repair of known-invalid Steam compatibility tool aliases."""

import json
import os
import tempfile
from pathlib import Path

from . import cloud, metadata, proton, transaction, ui
from .private import owned_directory

# CachyOS previously registered the native build as proton-cachyos. The current
# Steam Linux Runtime package publishes proton-cachyos-slr instead.
ALIASES = {"proton-cachyos": "proton-cachyos-slr"}


def available(home):
    tools = {name: name for name in proton.VALVE.values()}
    for directory in proton.SYSTEM_TOOLS:
        tools.update(proton.registered(directory))
    tools.update(proton.registered(home / "compatibilitytools.d"))
    return tools


def replacements(home):
    have = available(home)
    return {
        old: new
        for old, new in ALIASES.items()
        if old not in have and new in have
    }


def missing(home):
    have = available(home)
    found = []
    try:
        choices = proton.mappings(home)
    except (OSError, ValueError):
        return [("?", "unreadable")]
    for game, selected in choices.items():
        if selected in have:
            continue
        if selected.lower().startswith(("proton", "ge-proton", proton.PREFIX, proton.TOOL_PREFIX)):
            found.append((game, selected))
    return found


def check_launch(home):
    """Refuse a cold start that can make Steam drop shared Windows depots."""
    proton.check_cloud_ids(home)
    issues = missing(home)
    if issues == [("?", "unreadable")]:
        raise ValueError("Cannot read Steam compatibility preferences; not launching Steam")
    default = next((selected for game, selected in issues if game == "0"), None)
    if default:
        alias = replacements(home).get(default)
        if alias:
            raise ValueError(
                f"Default compatibility tool {default!r} is missing; "
                "run --normalize-compat with Steam closed"
            )
        raise ValueError(
            f"Default compatibility tool {default!r} is missing; "
            "select an installed tool before launching Steam"
        )


def diagnose(home, report):
    issues = missing(home)
    if issues == [("?", "unreadable")]:
        report.warn("Cannot read Steam compatibility preferences; review Settings → Compatibility")
        return
    aliases = replacements(home)
    for game, selected in issues:
        scope = "default" if game == "0" else f"AppID {game}"
        alias = aliases.get(selected)
        if game == "0":
            hint = (
                f"run --normalize-compat to select {alias!r}"
                if alias
                else "select an installed tool"
            )
            report.fail(f"Steam {scope} references missing tool {selected!r}; {hint}")
        elif alias:
            report.warn(
                f"Steam {scope} references missing tool {selected!r}; "
                f"run --normalize-compat to select {alias!r}"
            )
    if not issues:
        ui.passed("Steam compatibility selections use installed tools")


def normalize(cfg, home, *, preview):
    if not os.getuid():
        raise ValueError("Normalize compatibility settings as the gaming user, never root")
    if not preview:
        transaction.offline()
    home = home.resolve(strict=True)
    owned_directory(home)
    if cfg.library == home or cfg.library in home.parents:
        raise ValueError("Private Steam home overlaps the shared library")
    config = home / "config/config.vdf"
    planned = replacements(home)
    changes = {}
    if not planned:
        ui.info("Compatibility aliases: no known missing tool has an installed replacement")
        return
    if not config.exists():
        ui.info("Compatibility aliases: no config.vdf to update")
        return
    original, mode = cloud._read(config)
    changed, changes = cloud.retarget(original, planned)
    ui.step(f"Compatibility aliases: {len(changes)} selection(s)", preview)
    for game, old in changes.items():
        ui.info(f"  {game}: {old} -> {planned[old]}")
    if preview or not changes or changed == original:
        return
    cache = home / ".steam-multiuser"
    owned_directory(cache, create=True)
    backup = Path(tempfile.mkdtemp(prefix="compat-", dir=cache))
    ui.fix(f"Compatibility backup: {backup}", flush=True)
    transaction.atomic(
        backup / "previous-mappings.json", json.dumps(changes).encode(), 0o600, None
    )
    transaction.sync_directory(backup.parent)
    transaction.offline()
    try:
        transaction.atomic(config, changed, mode, original)
        if metadata.read_regular(config) != changed:
            raise ValueError(f"Could not verify {config}")
        remaining = {game: selected for game, selected in missing(home) if selected in planned}
        if remaining:
            raise ValueError("Compatibility alias verification failed")
    except BaseException:
        if metadata.read_regular(config) == changed:
            transaction.atomic(config, original, mode, changed)
        raise

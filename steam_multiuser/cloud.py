"""Offline migration of dev2/dev3 private Proton IDs for Windows AutoCloud."""

import json
import os
import stat
import tempfile
from pathlib import Path

from . import metadata, proton, transaction, ui
from .private import owned_directory


def retarget(original, replacements):
    """Change only numeric CompatToolMapping/<appid>/name string tokens.

    config.vdf can contain sensitive, unrelated settings. Keep comments, line
    endings and every other byte intact. Never include it in a backup or log.
    """
    text = original.decode()
    span = proton.mapping_block(text)
    if span is None:
        return original, {}
    start, end = span
    block = text[start:end]
    expected = metadata.parse(block)
    changes = {}
    for game, fields in expected["CompatToolMapping"].items():
        if not game.isdecimal() or not isinstance(fields, dict):
            continue
        name = fields.get("name")
        if isinstance(name, str) and name in replacements:
            changes[game] = name
            fields["name"] = replacements[name]

    # Only patch quoted scalar values under the exact path above. Validate
    # the resulting object independently before committing to the user's file.
    path = []
    key = None
    edits = []
    for token in metadata.TOKEN.finditer(block):
        word = token.group()
        if word.isspace() or word.startswith("//"):
            continue
        if word == "{":
            path.append(key)
            key = None
        elif word == "}":
            path.pop()
        elif key is None:
            key = word[1:-1]
        else:
            if len(path) == 2 and path[1] in changes and key == "name":
                edits.append((token.start(), token.end(), replacements[changes[path[1]]]))
            key = None
    for lo, hi, value in reversed(edits):
        block = block[:lo] + f'"{value}"' + block[hi:]
    if len(edits) != len(changes) or metadata.parse(block) != expected:
        raise ValueError("Compatibility selection verification failed")
    return (text[:start] + block + text[end:]).encode(), changes


def _read(path):
    info = path.lstat()
    if (
        path.resolve(strict=True) != path
        or not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or info.st_mode & 0o022
        or os.listxattr(path)
    ):
        raise ValueError(f"Refusing unexpected permissions, attributes or links: {path}")
    return metadata.read_regular(path), stat.S_IMODE(info.st_mode)


def migrate_ids(cfg, home, *, preview):
    if not os.getuid():
        raise ValueError("Migrate private tools as the gaming user, never root")
    if not preview:
        transaction.offline()
    home = home.resolve(strict=True)
    owned_directory(home)
    config = home / "config/config.vdf"
    selections = proton.mappings(home)
    edits = []
    replacements = {}
    for appid in proton.VALVE:
        old_key = proton.PREFIX + appid
        link = home / "compatibilitytools.d" / old_key
        if not link.is_symlink() and old_key not in selections.values():
            continue
        tool = proton.build(cfg, appid)
        owned_directory(link.parent)
        target = proton._check_link(tool, home)
        if target is None:
            raise ValueError(f"Missing private registration: {link}")
        for folder in (target.parent.parent, target.parent, target):
            owned_directory(folder)
        path = target / "compatibilitytool.vdf"
        original, mode = _read(path)
        corrected = tool.descriptor().encode()
        legacy = corrected.replace(f'"{tool.key}"'.encode(), f'"{old_key}"'.encode(), 1)
        if original not in (legacy, corrected):
            raise ValueError(f"Not a generated private tool descriptor: {path}")
        if original == legacy:
            edits.append((path, original, corrected, mode))
        replacements[old_key] = tool.key

    changes = {}
    if replacements and config.exists():
        original, mode = _read(config)
        changed, changes = retarget(original, replacements)
        if changed != original:
            edits.append((config, original, changed, mode))
    ui.step(
        f"Private tool migration: {len(edits) - bool(changes)} descriptor(s), "
        f"{len(changes)} selection(s)",
        preview,
    )
    for game, old in changes.items():
        ui.info(f"  {game}: {old} -> {replacements[old]}")
    if preview or not edits:
        return

    # Save only the managed registration(s) and the minimal inverse mapping.
    backup = Path(tempfile.mkdtemp(prefix="cloud-ids-", dir=home / ".steam-multiuser"))
    ui.fix(f"Registration backup: {backup}", flush=True)
    transaction.atomic(backup / "previous-mappings.json", json.dumps(changes).encode(), 0o600, None)
    for path, old, _, _ in edits:
        if path != config:
            transaction.atomic(backup / f"{path.parent.parent.name}.vdf", old, 0o600, None)
    transaction.sync_directory(backup.parent)
    transaction.offline()
    try:
        for path, old, new, mode in edits:
            transaction.atomic(path, new, mode, old)
            if metadata.read_regular(path) != new:
                raise ValueError(f"Could not verify {path}")
        proton.check_cloud_ids(home)
    except BaseException:
        # Don't overwrite a concurrent edit. A partial migration is detected
        # by check_cloud_ids on launch and can be safely retried offline.
        for path, old, new, mode in reversed(edits):
            if metadata.read_regular(path) == new:
                transaction.atomic(path, old, mode, new)
        raise

"""Manual installation of the v2 manager. Never writes PAM."""

import hashlib
from pathlib import Path

from . import admin, metadata, transaction, ui

PREFIX = Path("/usr/local")
BIN = PREFIX / "bin/steam-multiuser-v2"
PUBLIC = PREFIX / "bin/steam-multiuser.sh"
LIB = PREFIX / "lib/steam-multiuser"
LEGACY = LIB / "legacy-steam-multiuser.sh"
MARKER = LIB / "install-id"
MODULES = (
    "__init__",
    "admin",
    "cli",
    "cloud",
    "compat",
    "config",
    "depots",
    "desktop",
    "diagnostics",
    "install",
    "ipc",
    "isolation",
    "metadata",
    "permissions",
    "private",
    "proton",
    "runtime",
    "transaction",
    "transfer",
    "ui",
    "writers",
)
MANAGED = {BIN, PUBLIC, MARKER, LEGACY}


def is_v2_launcher(content):
    return b"steam_multiuser/cli.py" in content and b"/usr/bin/python3 -IB" in content


def managed(path):
    return path in MANAGED or path.parent == LIB / "steam_multiuser"


def receipt():
    """Reconstruct the complete current installation, including unchanged modules."""
    admin.trusted_parent(MARKER)
    identifier = metadata.read_regular(MARKER).decode().strip()
    current = identifier
    files = {}
    seen = set()
    while current:
        if current in seen:
            raise ValueError("Circular installation journal")
        seen.add(current)
        events = transaction.journal(current, installer=True)
        for item in events[1:]:
            path = Path(item["path"])
            if item["event"] != "replace" or not managed(path):
                raise ValueError("Unexpected file in installation journal")
            files.setdefault(path, item["new"])
        current = events[0].get("previous")
    if MARKER not in files or BIN not in files:
        raise ValueError("Incomplete installation journal")
    return identifier, files


def _public_state(installed):
    """Return current public command bytes and any v1 payload that must be preserved."""
    if PUBLIC.is_symlink():
        raise ValueError(f"Refusing unexpected symlink: {PUBLIC}")
    if not PUBLIC.exists():
        return None, None
    current = metadata.read_regular(PUBLIC)
    if PUBLIC in installed or is_v2_launcher(current):
        return current, None
    return current, current


def manual(txn, remove, *, upgrade=False):
    previous, installed = receipt() if remove or upgrade else (None, {})
    old = {}
    for path, digest in installed.items():
        admin.trusted_parent(path)
        old[path] = metadata.read_regular(path)
        if hashlib.sha256(old[path]).hexdigest() != digest:
            raise ValueError(f"Modified installation file: {path}; review manually")
    public, legacy = _public_state(installed if remove or upgrade else {})
    if public is not None and PUBLIC not in old:
        old[PUBLIC] = public
    if remove:
        restore = old.get(LEGACY)
        for path in sorted(installed, key=lambda p: p == MARKER):
            if path == PUBLIC and restore is not None:
                ui.step(f"Restore {PUBLIC}", txn.preview)
                if not txn.preview:
                    transaction.atomic(PUBLIC, restore, 0o755, old.get(PUBLIC))
                continue
            ui.step(f"Remove {path}", txn.preview)
            if not txn.preview:
                path.unlink()
        if restore is None and PUBLIC.exists() and PUBLIC not in installed:
            # Older side-by-side installs never owned the public command name.
            pass
        return
    source = Path(__file__).resolve().parent
    entry = source.parent / "steam-multiuser.sh"
    if not entry.is_file():
        raise ValueError("Run --install from a trusted source checkout")
    launcher = metadata.read_regular(entry)
    files = [
        (LIB / "steam_multiuser" / f"{name}.py", metadata.read_regular(source / f"{name}.py"))
        for name in MODULES
    ]
    files.extend(((BIN, launcher), (PUBLIC, launcher)))
    if legacy is not None:
        if LEGACY.exists():
            existing = metadata.read_regular(LEGACY)
            if existing != legacy:
                raise ValueError(f"Existing legacy backup does not match {PUBLIC}")
            old[LEGACY] = existing
        files.append((LEGACY, legacy))
        ui.step(f"Preserve legacy manager as {LEGACY}", txn.preview)
    if upgrade and all(old.get(path) == contents for path, contents in files):
        ui.passed("Manual installation already current")
        return
    files.append((MARKER, txn.id.encode()))
    for dest, _ in files:
        if dest.is_symlink() or (dest.exists() and dest not in old):
            raise ValueError(f"Refusing to overwrite {dest}; uninstall a previous v2 copy first")
    ui.step(
        f"{'Upgrade' if upgrade else 'Install'} {PUBLIC}, {BIN} and modules under {LIB}",
        txn.preview,
    )
    if txn.preview:
        return
    txn.record("manual-install", previous=previous)
    for directory in (PREFIX, PREFIX / "bin", PREFIX / "lib", LIB, LIB / "steam_multiuser"):
        admin.trusted_parent(directory)
        if not directory.exists():
            directory.mkdir()
            directory.chmod(0o755)
    # New dependencies first; update the receipt only after every file verifies.
    files.sort(key=lambda item: (item[0] == MARKER, item[0] in old))
    try:
        for dest, content in files:
            admin.trusted_parent(dest)
            txn.replace(
                dest,
                old.get(dest),
                content,
                create_mode=0o755 if dest in (BIN, PUBLIC, LEGACY) else 0o644,
            )
            if dest in (BIN, PUBLIC, LEGACY):
                dest.chmod(0o755)
    except BaseException:
        transaction.rollback(txn.id, False, installer=True)
        raise

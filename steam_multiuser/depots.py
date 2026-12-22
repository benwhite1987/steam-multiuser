"""Detect shared titles whose Windows depots were dropped or left incomplete."""

from . import metadata, ui

# Steam StateFlags bits that mean an update, verify or download is in flight.
BUSY = (
    256  # UpdateRunning
    | 512  # UpdatePaused
    | 1024  # UpdateStarted
    | 65536  # Reconfiguring
    | 131072  # Validating
    | 262144  # AddingFiles
    | 524288  # Preallocating
    | 1048576  # Downloading
    | 2097152  # Staging
    | 4194304  # Committing
    | 8388608  # UpdateStopping
)


def _flags(record):
    value = record.get("StateFlags", "0")
    return int(value) if isinstance(value, str) and value.isdecimal() else 0


def _depots(record):
    depots = record.get("InstalledDepots")
    return depots if isinstance(depots, dict) else {}


def payload_files(path):
    if not path.is_dir() or path.is_symlink():
        return 0
    count = 0
    for item in path.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                count += 1
        except OSError:
            continue
    return count


def inspect(cfg):
    """Return damaged installs, in-flight updates and leftover download trees."""
    damaged, busy, leftovers = [], [], []
    downloading = cfg.apps / "downloading"
    for path in metadata.manifests(cfg.apps):
        record = metadata.manifest(path)
        appid = record["appid"]
        name = record.get("name") if isinstance(record.get("name"), str) else appid
        flags = _flags(record)
        depots = _depots(record)
        size = record.get("SizeOnDisk", "0")
        install = cfg.apps / "common" / record["installdir"]
        files = payload_files(install)
        download = downloading / appid
        leftover = download.is_dir() and not download.is_symlink()
        if leftover:
            leftovers.append((appid, name, download))
        if flags & BUSY or leftover:
            busy.append((appid, name, flags, leftover))
        empty = not depots
        if empty and (size == "0" or files == 0):
            damaged.append(
                {
                    "appid": appid,
                    "name": name,
                    "flags": flags,
                    "size": size,
                    "files": files,
                    "result": record.get("UpdateResult", "0"),
                    "installdir": record["installdir"],
                }
            )
    return damaged, busy, leftovers


def diagnose(cfg, report, *, status=False):
    try:
        damaged, busy, leftovers = inspect(cfg)
    except (OSError, ValueError, TypeError) as exc:
        report.fail(f"Cannot inspect shared depot state: {exc}")
        return
    if busy:
        names = ", ".join(f"{name} ({appid})" for appid, name, _, _ in busy[:5])
        extra = "" if len(busy) <= 5 else f" and {len(busy) - 5} more"
        report.warn(
            f"Shared library update in progress or leftover download state: {names}{extra}"
        )
    if status:
        return
    if damaged:
        for item in damaged:
            report.fail(
                f"{item['name']} ({item['appid']}): 0 installed depots, "
                f"SizeOnDisk {item['size']}, {item['files']} file(s) in "
                f"{item['installdir']!r}; Steam dropped the shared payload"
            )
        ui.info(
            "Recover damaged titles only after every account uses a valid "
            "compatibility default. Then, with other accounts idle, verify or "
            "reinstall those games from one Steam client."
        )
    elif leftovers:
        report.warn(
            f"{len(leftovers)} leftover download director"
            f"{'y' if len(leftovers) == 1 else 'ies'} under steamapps/downloading"
        )

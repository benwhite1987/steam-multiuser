"""CLI: parse and validate the complete request before consulting the device."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from steam_multiuser import VERSION, config, diagnostics


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="steam-multiuser.sh",
        add_help=False,
        allow_abbrev=False,
        description="Shared Steam library manager",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("-h", "--help", action="store_true", help="show usage")
    modes.add_argument("--version", action="store_true", help="print version")
    modes.add_argument("--check", action="store_true", help="read-only diagnostic (default)")
    modes.add_argument(
        "--status", action="store_true", help="quick group, permissions, mount and IPC check"
    )
    modes.add_argument(
        "--launch",
        action="store_true",
        help="launch Steam with private networking, IPC and mounts; pass arguments after --",
    )
    modes.add_argument(
        "--prepare-proton",
        metavar="APPID",
        help="register a private copy of a shared Valve Proton tool (as the gaming user)",
    )
    modes.add_argument(
        "--migrate-proton-ids",
        action="store_true",
        help="repair legacy private tool IDs and matching AutoCloud selections with Steam closed",
    )
    modes.add_argument(
        "--prepare-runtime",
        metavar="APPID|all",
        help="prepare user-owned Linux runtime platforms and test private hard links",
    )
    modes.add_argument(
        "--normalize-compat",
        action="store_true",
        help="replace known missing compatibility aliases with installed tools, Steam closed",
    )
    modes.add_argument(
        "--install-desktop",
        action="store_true",
        help="route this user's Steam menu and autostart entries through --launch",
    )
    modes.add_argument(
        "--remove-desktop",
        action="store_true",
        help="restore this user's previous Steam desktop and autostart entries",
    )
    modes.add_argument(
        "--install", action="store_true", help="install a separate steam-multiuser-v2 command"
    )
    modes.add_argument(
        "--upgrade", action="store_true", help="update a verified manual v2 installation only"
    )
    modes.add_argument(
        "--uninstall", action="store_true", help="remove only the manual v2 installation"
    )
    modes.add_argument(
        "--init", action="store_true", help="initialize library directories and group"
    )
    modes.add_argument(
        "--repair", action="store_true", help="repair shared directory and manifest permissions"
    )
    modes.add_argument("--add", metavar="USER", help="enroll account and register the library")
    modes.add_argument(
        "--remove", metavar="USER", help="unenroll without deleting game or user data"
    )
    modes.add_argument(
        "--migrate", action="store_true", help="copy and verify enrolled users' games"
    )
    modes.add_argument(
        "--move", metavar="PATH", help="relocate the shared library, retaining the original"
    )
    modes.add_argument(
        "--rollback", metavar="ID", help="restore metadata and permissions from a journal"
    )
    parser.add_argument("--deep", action="store_true", help="also inspect game and staging trees")
    apply = parser.add_mutually_exclusive_group()
    apply.add_argument(
        "--dry-run", action="store_true", help="preview a maintenance command without writes"
    )
    apply.add_argument(
        "--yes", action="store_true", help="explicitly approve maintenance without a terminal"
    )
    argv = sys.argv[1:] if argv is None else argv
    if argv[:2] == ["--launch", "--"]:
        steam_args, argv = argv[2:], argv[:1]
    else:
        steam_args = []
    args = parser.parse_args(argv)
    action = next(
        (
            key
            for key in (
                "init",
                "repair",
                "add",
                "remove",
                "rollback",
                "migrate",
                "move",
                "install",
                "upgrade",
                "uninstall",
                "migrate_proton_ids",
                "prepare_proton",
                "prepare_runtime",
                "normalize_compat",
                "install_desktop",
                "remove_desktop",
            )
            if getattr(args, key) not in (None, False)
        ),
        None,
    )
    if args.deep and (action or args.status or args.launch or args.help or args.version):
        parser.error("--deep requires diagnostic mode")
    if (args.yes or args.dry_run) and not action:
        parser.error("--yes/--dry-run require a maintenance operation")
    if args.help:
        parser.print_help()
        return 0
    if args.version:
        print(VERSION)
        return 0
    if args.launch:
        from steam_multiuser.isolation import launch

        return launch(config.load(), steam_args)
    if not action:
        return diagnostics.check(config.load(), deep=args.deep, status=args.status)
    if args.migrate_proton_ids:
        from steam_multiuser import cloud

        if os.getuid() == 0:
            parser.error("Migrate private Proton IDs without sudo")
        if (
            not args.dry_run
            and not args.yes
            and (
                not sys.stdin.isatty()
                or input(
                    "Update legacy private Proton IDs and their Steam selections? [y/N] "
                ).lower()
                not in ("y", "yes")
            )
        ):
            parser.error("Not confirmed; use --dry-run to preview")
        cloud.migrate_ids(
            config.load(), config.steam_home(config.current_user()), preview=args.dry_run
        )
        return 0
    if args.normalize_compat:
        from steam_multiuser import compat

        if os.getuid() == 0:
            parser.error("Normalize compatibility settings without sudo")
        if (
            not args.dry_run
            and not args.yes
            and (
                not sys.stdin.isatty()
                or input(
                    "Replace missing compatibility aliases with installed tools? [y/N] "
                ).lower()
                not in ("y", "yes")
            )
        ):
            parser.error("Not confirmed; use --dry-run to preview")
        compat.normalize(
            config.load(), config.steam_home(config.current_user()), preview=args.dry_run
        )
        if args.dry_run:
            print("Preview only. No changes made.")
        return 0
    if args.install_desktop or args.remove_desktop:
        from steam_multiuser import desktop

        if os.getuid() == 0:
            parser.error("Change desktop entries without sudo")
        if (
            not args.dry_run
            and not args.yes
            and (
                not sys.stdin.isatty()
                or input("Update this user's Steam desktop entries? [y/N] ").lower()
                not in ("y", "yes")
            )
        ):
            parser.error("Not confirmed; use --dry-run to preview")
        if args.remove_desktop:
            desktop.remove(preview=args.dry_run)
        else:
            desktop.install(preview=args.dry_run)
        if args.dry_run:
            print("Preview only. No changes made.")
        return 0
    if args.prepare_proton is not None or args.prepare_runtime is not None:
        from steam_multiuser import proton, runtime

        if os.getuid() == 0:
            parser.error("Prepare private tools as the gaming user without sudo")
        cfg = config.load()
        if cfg.gid not in {*os.getgroups(), os.getgid()}:
            parser.error(f"Group {cfg.group} is not active in this session")
        home = config.steam_home(config.current_user())
        if not (home / "steamapps").is_dir():
            parser.error("Initialize Steam for this account first")
        if not args.yes and not args.dry_run:
            if not sys.stdin.isatty() or input(
                "Prepare private tool files? [y/N] "
            ).lower() not in ("y", "yes"):
                parser.error("Not confirmed; use --dry-run to preview")
        if args.prepare_runtime is not None:
            keys = (
                runtime.installed(cfg) if args.prepare_runtime == "all" else [args.prepare_runtime]
            )
            if not keys:
                parser.error("No supported shared Steam Linux Runtimes found")
            for key in keys:
                rt = runtime.prepare(cfg, home, key, preview=args.dry_run)
                if args.dry_run and rt.base.is_dir():
                    print(f"{rt.depot.name}: current private platform; no copy required")
                elif not args.dry_run:
                    print(f"{rt.depot.name}: private hard-link probe passed; {rt.work}")
        else:
            proton.prepare(cfg, home, args.prepare_proton, preview=args.dry_run)
        if args.dry_run:
            print("Preview only. No changes made.")
        return 0
    if not args.dry_run and os.geteuid() != 0:
        parser.error("Maintenance requires root; use --dry-run to preview")
    if (
        args.dry_run
        and os.getuid()
        and action in ("add", "remove", "rollback", "migrate", "move", "uninstall", "upgrade")
    ):
        parser.error("Cross-account previews and rollback require root")

    from steam_multiuser import admin, transaction

    os.environ["PATH"] = "/usr/bin:/bin"
    os.umask(0o077)
    cfg = None if action in ("rollback", "install", "uninstall", "upgrade") else config.load()
    print(
        f"{'Preview' if args.dry_run else 'Maintenance'}: --{action} "
        f"{getattr(args, action) if getattr(args, action) is not True else ''} "
        f"{cfg.library if cfg else ''}"
    )
    txn = transaction.Transaction(args.dry_run)

    def run():
        if args.install or args.uninstall or args.upgrade:
            from steam_multiuser import install

            install.manual(txn, args.uninstall, upgrade=args.upgrade)
        elif args.rollback is not None:
            transaction.rollback(args.rollback, args.dry_run)
        elif args.init:
            admin.initialize(cfg, txn)
        elif args.repair:
            admin.repair(cfg, txn)
        elif args.migrate or args.move is not None:
            from steam_multiuser import transfer

            if args.migrate:
                transfer.migrate(cfg, txn)
            else:
                transfer.move(cfg, args.move, txn)
        else:
            admin.enroll(
                cfg,
                args.remove if args.remove is not None else args.add,
                args.remove is not None,
                txn,
            )

    if args.dry_run:
        run()
        print("Preview only. No changes made.")
    else:
        if not args.yes and (
            not sys.stdin.isatty() or input("Proceed? [y/N] ").lower() not in ("y", "yes")
        ):
            parser.error("Not confirmed; use --dry-run for a preview")
        # A launcher upgrade never operates on Steam, its config, or game data.
        with transaction.locked(code_only=args.upgrade):
            run()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, EOFError, subprocess.CalledProcessError) as exc:
        print(f"steam-multiuser: {exc}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)

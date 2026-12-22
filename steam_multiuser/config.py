"""Non-executable configuration and identity resolution."""

import grp
import os
import pwd
import re
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path

CONF = Path("/etc/steam-multiuser.conf")
SHARED = ("common", "workshop", "downloading", "temp")
PRIVATE = ("compatdata", "shadercache")


def library_path(value):
    path = Path(value)
    if (
        path.anchor != "/"
        or not path.name
        or ".." in path.parts
        or not value.isprintable()
        or ":" in value
    ):
        raise ValueError(f"Expected an absolute library directory, got {value!r}")
    return path


@dataclass(frozen=True)
class Config:
    library: Path = Path("/steam-library")
    group: str = "gamers"

    @property
    def apps(self):
        return self.library / "steamapps"

    @property
    def gid(self):
        try:
            return grp.getgrnam(self.group).gr_gid
        except KeyError:
            raise ValueError(f"Group {self.group!r} not found; run --init") from None

    def serialize(self):
        return f"LIBRARY={shlex.quote(str(self.library))}\nGAMERS_GROUP={self.group}\n"


def parse_config(text):
    values = {}
    for number, line in enumerate(text.splitlines(), 1):
        tokens = shlex.split(line, comments=True)
        if not tokens:
            continue
        key, _, value = tokens[0].partition("=")
        if len(tokens) != 1 or key not in {"LIBRARY", "GAMERS_GROUP"} or key in values or not value:
            raise ValueError(f"Invalid or duplicate setting on config line {number}")
        values[key] = value
    group = values.get("GAMERS_GROUP", "gamers")
    if not re.fullmatch(r"[a-zA-Z_][\w.-]*", group, re.ASCII):
        raise ValueError("Invalid GAMERS_GROUP")
    return Config(library_path(values.get("LIBRARY", "/steam-library")), group)


def load():
    try:
        info = CONF.lstat()
    except FileNotFoundError:
        return Config()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f"{CONF} must be a root-owned regular file writable only by root")
    return parse_config(CONF.read_text(encoding="utf-8"))


def account(name):
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        raise ValueError(f"Unknown user: {name!r}") from None
    if (
        not user.pw_uid
        or not user.pw_name
        or user.pw_name.startswith("-")
        or not Path(user.pw_dir).is_absolute()
        or user.pw_dir == "/"
        or Path(user.pw_shell).name in {"false", "nologin"}
    ):
        raise ValueError(f"Not a gaming account: {name!r}")
    return user


def members(cfg):
    group = grp.getgrnam(cfg.group)
    names = set(group.gr_mem)
    names.update(u.pw_name for u in pwd.getpwall() if u.pw_gid == group.gr_gid and u.pw_uid)
    return [account(n) for n in sorted(names)]


def steam_home(user):
    home = Path(user.pw_dir)
    standard = home / ".local/share/Steam"
    if not standard.is_dir() and (home / ".steam/root").is_dir():
        return home / ".steam/root"
    return standard


def mountpoints():
    def decode(path):
        return Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), path))

    with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as stream:
        return {decode(line.split()[4]) for line in stream}


def current_user():
    return pwd.getpwuid(os.getuid())

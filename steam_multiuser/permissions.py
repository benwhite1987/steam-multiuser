"""Linux POSIX ACL checks. The group mode bits alone can be just the ACL mask."""

import errno
import os
import stat
import struct

from .config import SHARED, mountpoints

ACCESS = "system.posix_acl_access"
DEFAULT = "system.posix_acl_default"
GROUP_OBJ, GROUP, MASK = 4, 8, 16


def xattr(target, name):
    try:
        if isinstance(target, int):
            return os.getxattr(target, name)
        return os.getxattr(target, name, follow_symlinks=False)
    except OSError as exc:
        if exc.errno in (errno.ENODATA, errno.ENOTSUP):
            return None
        raise


def effective(raw, owner_gid, gid, fallback=0):
    if raw is None:
        return fallback if owner_gid == gid else 0
    # linux/posix_acl_xattr.h: version then (tag, permissions, numeric ID).
    if raw[:4] != b"\x02\0\0\0" or (len(raw) - 4) % 8:
        raise ValueError("Malformed or unsupported Linux ACL")
    rights, mask = 0, 7
    for tag, perms, ident in struct.iter_unpack("<HHI", raw[4:]):
        if (tag == GROUP_OBJ and owner_gid == gid) or (tag == GROUP and ident == gid):
            rights |= perms
        if tag == MASK:
            mask = perms
    return rights & mask


def problems(path, gid):
    st = path.lstat()
    directory = stat.S_ISDIR(st.st_mode)
    if not directory and not stat.S_ISREG(st.st_mode):
        return ["not a managed regular file or directory"]
    issues = []
    if st.st_gid != gid:
        issues.append("wrong group")
    required = 7 if directory or st.st_mode & 0o111 else 6
    rights = effective(xattr(path, ACCESS), st.st_gid, gid, (st.st_mode >> 3) & 7)
    if rights & required != required:
        issues.append("insufficient effective group permissions")
    if directory:
        if not st.st_mode & stat.S_ISGID:
            issues.append("missing setgid")
        if effective(xattr(path, DEFAULT), st.st_gid, gid) != 7:
            issues.append("missing or restricted default ACL")
    return issues


def children(cfg, on_error=None, *, excluded=()):
    """Never descend into prefixes, shader caches, links or nested mounts."""
    mounts = mountpoints()
    pending = [cfg.apps / name for name in SHARED]
    while pending:
        parent = pending.pop()
        try:
            if parent in mounts or parent.is_symlink() or not parent.is_dir():
                continue
            for path in parent.iterdir():
                if path in mounts or path in excluded:
                    continue
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    pending.append(path)
                elif not stat.S_ISREG(mode):
                    continue
                yield path
        except OSError as exc:
            if on_error is None:
                raise
            on_error(exc)

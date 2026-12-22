"""Steam text KeyValues. Parse entire objects; never edit ACF state fields."""

import os
import re
import stat
from pathlib import Path

# Steam's library and app files use quoted strings, nested objects and // comments.
# Reject unsupported directives, ambiguous duplicates and trailing junk on edit.
TOKEN = re.compile(r'\s+|//[^\n]*|[{}]|"(?:[^"\\]|\\.)*"')


def parse(text):
    pos = 0
    tokens = []
    text = text.removeprefix("\ufeff")
    while pos < len(text):
        match = TOKEN.match(text, pos)
        if not match:
            raise ValueError(f"Invalid KeyValues token at offset {pos}")
        pos = match.end()
        word = match.group()
        if not (word.isspace() or word.startswith("//")):
            tokens.append(word)
    words = iter(tokens)

    def string(word):
        if not word or not word.startswith('"'):
            raise ValueError("Expected a quoted KeyValues string")
        return re.sub(r'\\(["\\])', r"\1", word[1:-1])

    def block(depth):
        if depth > 64:
            raise ValueError("Excessive KeyValues nesting")
        obj = {}
        for word in words:
            if word == "}" and depth:
                return obj
            key = string(word)
            if key in obj:
                raise ValueError(f"Duplicate KeyValues key: {key!r}")
            value = next(words, None)
            obj[key] = block(depth + 1) if value == "{" else string(value)
        if depth:
            raise ValueError("Unclosed KeyValues object")
        return obj

    return block(0)


def serialize(data):
    def quote(s):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def lines(obj, prefix):
        for key, value in obj.items():
            if isinstance(value, dict):
                yield prefix + quote(key)
                yield prefix + "{"
                yield from lines(value, prefix + "\t")
                yield prefix + "}"
            else:
                yield prefix + quote(key) + "\t\t" + quote(value)

    result = "\n".join(lines(data, "")) + "\n"
    if parse(result) != data:
        raise ValueError("KeyValues round-trip mismatch")
    return result


def read_regular(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError(f"Not a regular file: {path}")
        limit = 16 * 1024 * 1024
        data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"Metadata too large: {path}")
        return data


def manifest(path):
    data = parse(read_regular(path).decode()).get("AppState")
    if not isinstance(data, dict):
        raise ValueError(f"Missing AppState: {path}")
    appid, directory = data.get("appid"), data.get("installdir")
    if (
        not isinstance(appid, str)
        or not re.fullmatch("[0-9]+", appid)
        or path.name != f"appmanifest_{appid}.acf"
    ):
        raise ValueError(f"Invalid appid: {path}")
    if (
        not isinstance(directory, str)
        or not directory
        or directory in (".", "..")
        or "/" in directory
        or not directory.isprintable()
    ):
        raise ValueError(f"Invalid installdir: {path}")
    return data


def manifests(apps):
    return sorted(p for p in apps.iterdir() if p.match("appmanifest_*.acf"))


def registrations(home):
    return [home / d / "libraryfolders.vdf" for d in ("steamapps", "config")]


def folders(data):
    obj = data.get("libraryfolders")
    if not isinstance(obj, dict):
        raise ValueError("Missing libraryfolders object")
    return obj


def entry(data, library):
    matches = [
        item
        for key, item in folders(data).items()
        if key.isdecimal()
        and isinstance(item, dict)
        and isinstance(item.get("path"), str)
        and Path(item["path"]) == library
    ]
    if len(matches) > 1:
        raise ValueError(f"Multiple entries for {library}")
    return matches[0] if matches else None

#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes the files of a release: python3 packaging/build.py <folder>. It prints the version.

nortlight.zip and nortlight.tar.gz have the plug-in folder, ready to copy. The Windows installer is made after them,
from nortlight.iss.
"""
import io
import os
import re
import sys
import tarfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def version():
    with open(os.path.join(ROOT, "nortlight", "nortlight_core", "__init__.py"), encoding="utf-8") as f:
        return re.search(r'__version__ = "([\d.]+)"', f.read())[1]


def files():
    """(path here, path in the package), always in the same order."""
    for folder, folders, names in os.walk(os.path.join(ROOT, "nortlight")):
        folders[:] = sorted(name for name in folders if name != "__pycache__")
        for name in sorted(names):
            if not name.endswith(".pyc"):
                path = os.path.join(folder, name)
                yield path, os.path.relpath(path, ROOT).replace(os.sep, "/")
    yield os.path.join(ROOT, "LICENSE"), "nortlight/LICENSE"


def content(path):
    """The file as it goes in the package. The packages are made on Windows, where Git changes the ends of the lines,
    and with those Linux and macOS cannot run a script by itself."""
    with open(path, "rb") as f:
        data = f.read()
    return data.replace(b"\r\n", b"\n") if path.endswith((".py", ".po", ".pot", "LICENSE")) else data


def mode(name):
    return 0o755 if name == "nortlight/nortlight.py" else 0o644      # also when it is made on Windows


def build(folder):
    os.makedirs(folder, exist_ok=True)
    with zipfile.ZipFile(os.path.join(folder, "nortlight.zip"), "w", zipfile.ZIP_DEFLATED) as package:
        for path, name in files():
            entry = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.compress_type, entry.create_system, entry.external_attr = zipfile.ZIP_DEFLATED, 3, (0o100000 | mode(name)) << 16
            package.writestr(entry, content(path))
    with tarfile.open(os.path.join(folder, "nortlight.tar.gz"), "w:gz") as package:
        for path, name in files():
            entry = package.gettarinfo(path, name)
            data = content(path)
            entry.size, entry.mode, entry.uid, entry.gid, entry.uname, entry.gname = len(data), mode(name), 0, 0, "", ""
            package.addfile(entry, io.BytesIO(data))


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist"))
    print(version())

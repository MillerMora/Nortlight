# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloads small neural networks and runs them on the user's own computer. No GIMP imports.

Each one is a tool with a single job, without prompts, and no photo leaves the computer. They are downloaded once, only
if the user asks, and checked before they are used. Microsoft's ONNX Runtime (MIT) runs them. It is called through its
C interface, so that no Python package has to be installed. Where they come from: branch "networks" of the repository.
"""
import ctypes
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zlib
from array import array

from .pauses import meanwhile

OWN = "https://raw.githubusercontent.com/MillerMora/Nortlight/47d3b76bd80c5809cfda6be6dbc27145d86eed74/"
OWN2 = "https://raw.githubusercontent.com/MillerMora/Nortlight/d9b1f13a5c6b6c22a18275697c6ee209dee9805a/"
OWN3 = "https://raw.githubusercontent.com/MillerMora/Nortlight/f5b350e8eb7c1e4b1f24a184ea7776e0a7d03926/"
OWN4 = "https://raw.githubusercontent.com/MillerMora/Nortlight/f475c3be0870a9a5a955d2811a499a2bee6e694d/"
OWN5 = "https://raw.githubusercontent.com/MillerMora/Nortlight/77c0172799dc258872cb2940781bfde57a856340/"
# What each tool needs: name, address, where it starts, its size there and its SHA-256.
FILES = {
    "subject": [("u2netp.onnx", OWN3 + "u2netp.onnx", 0, 4574861,
                 "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"),
                ("silueta.onnx", OWN3 + "silueta.onnx", 0, 44173029,
                 "75da6c8d2f8096ec743d071951be73b4a8bc7b3e51d9a6625d63644f90ffeedb")],
    "object": [("object-look.onnx", OWN + "object-look.onnx", 0, 6522651, "71ef003757fef081f4e2ecb0ed0ed32c4dc7b50cc6c5ef74f109de975ee7a74e"),
               ("object-find.onnx", OWN + "object-find.onnx", 0, 4503630, "621e155cf9b258d76c13e5fc33123181089d8f0eb0f541006e4677038d7a3e14")],
    "face": [("face-find.onnx", OWN5 + "face-find.onnx", 0, 222938, "f8e990618ce8b1a99101fda328ea75688aad75626a927fa5b711ebf0d4d8a68f"),
             ("face-points.onnx", OWN5 + "face-points.onnx", 0, 1233487, "6bc737c4cb9e0a9cca5621195be25d0d0cde4839a0a83ca38b4240711e686d31"),
             ("face-eyes.onnx", OWN5 + "face-eyes.onnx", 0, 1351962, "a5f5901c1d68cbdca51dec0378796dcd0bdb0563496e2a4b5355db80dbc13404")],
    "parts": [("parts.onnx", OWN5 + "parts.onnx", 0, 8342888, "da152cee390bd5ca3caf92d75c5623a72145c61886b215d7689cae179c91076d")],
    "sky": [("sky.onnx", OWN4 + "sky.onnx", 0, 2295765, "02618635973cd6c439203630f105e17533dbc37b7a161bda2c07bee4a9619bb0")],
    "noise": [("noise.onnx", OWN + "noise.onnx", 0, 1709457, "825c80a64615e468d3c570c27db7bbb51c43935583b0f72c93ab13f2763e9de8")],
    # 4 times, and 2 times (for 2 it is twice as fast as 4 times made smaller, and as faithful).
    "enlarge": [("enlarge.onnx", OWN + "enlarge.onnx", 0, 2443592, "53ffdecfc623c38aff8df6079e3fa340b8e6fea31e430fe0532e827a717c85e8"),
                ("enlarge2.onnx", OWN2 + "enlarge2.onnx", 0, 1210493, "a67e7e15d6030122bb7baf62eff241f7fcc86534a9812721883940c9cab20863")],
    "depth": [("depth.onnx", OWN + "depth.onnx", 0, 25711607, "7520abe3e188d1d10da68db41f83d89225bc7e1c48d026f717cb622f495fbff6")],
}
WHEELS, VERSION = "https://files.pythonhosted.org/packages/", "1.23.2"
# Each package has more things than are needed: only the library is taken out of it.
ENGINES = {
    ("linux", "x86_64"): ("libonnxruntime.so", "f2/2b/b57c8a2466a3126dbe0a792f56ad7290949b02f47b86216cd47d857e4b77/onnxruntime-1.23.2-cp313-cp313-"
                          "manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl", 43810, 8128944,
                          "718c3fb0785d5ea06061b92c32ce4ad35be1bd4c71ae6192efe06f1ab21f0f8a"),
    ("linux", "arm64"): ("libonnxruntime.so", "1c/a1/428ee29c6eaf09a6f6be56f836213f104618fb35ac6cc586ff0f477263eb/onnxruntime-1.23.2-cp313-cp313-"
                         "manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl", 43810, 7074836,
                         "ab8c4363e06ac80b3d1279ea55ebea44e906c5b131ba783ff684a067540c0e94"),
    ("darwin", "x86_64"): ("libonnxruntime.dylib", "fe/f9/2d49ca491c6a986acce9f1d1d5fc2099108958cc1710c28e89a032c9cfe9/onnxruntime-1.23.2-cp313-cp313-"
                           "macosx_13_0_x86_64.whl", 174710, 8450467, "c9f3dd702cac2170e89dda2a18fcfcd33a52330ed8671fc30969eefd0de19a74"),
    ("darwin", "arm64"): ("libonnxruntime.dylib", "3d/41/fba0cabccecefe4a1b5fc8020c44febb334637f133acefc7ec492029dd2c/onnxruntime-1.23.2-cp313-cp313-"
                          "macosx_13_0_arm64.whl", 174710, 7511608, "6c895a1e485b54bdae3cf88e55ab48650a695bf369aab98f21114ace8c35e1fa"),
    ("win32", "x86_64"): ("onnxruntime.dll", "4a/93/aba75358133b3a941d736816dd392f687e7eab77215a6e429879080b76b6/onnxruntime-1.23.2-cp313-cp313-"
                          "win_amd64.whl", 44373, 5772161, "c23ac24e40ef4f94201d2b9265482ec211a28dfbf2c480273de35db97a38adbb"),
}


class Problem(Exception):
    """kind: system, download, damaged, library or engine."""

    def __init__(self, kind, detail=""):
        super().__init__(detail)
        self.kind = kind


class Interrupted(Exception):
    pass


def engine():
    machine = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
    if sys.platform == "win32" and machine == "arm64":       # Windows runs programs made for the other processor
        machine = "x86_64"
    if (sys.platform, machine) not in ENGINES:
        raise Problem("system", "%s %s" % (sys.platform, machine))
    name, wheel, *rest = ENGINES[sys.platform, machine]
    return (name, WHEELS + wheel, *rest)


def place(folder, part):
    """The names carry the version, so an update of Nortlight asks for the new files and not for the same ones."""
    return os.path.join(folder, part[4][:8] + "-" + part[0])


def missing(folder, name):
    """name: a tool, or several of them."""
    parts = [part for one in ([name] if isinstance(name, str) else name) for part in FILES[one]]
    return [part for part in [engine()] + parts if not os.path.exists(place(folder, part))]


def is_ready(folder, name):
    try:
        return not missing(folder, name)
    except Problem:
        return False


def megabytes(folder, name):
    return sum(part[3] for part in missing(folder, name)) / 1e6


def stored(folder):
    """How many bytes each network takes on the disk. What is not known, or runs them, goes under an empty name."""
    owners, result = {os.path.basename(place(folder, part)): name for name, files in FILES.items() for part in files}, {}
    try:
        for entry in os.scandir(folder):
            if entry.is_file():
                owner = owners.get(entry.name, "")
                result[owner] = result.get(owner, 0) + entry.stat().st_size
    except OSError:
        pass
    return result


def forget(folder, name=None):
    """Delete one network, or all of them. Without networks, what runs them goes too. Raises OSError if a file is in use."""
    for part in FILES.get(name, ()):
        if os.path.exists(place(folder, part)):
            os.remove(place(folder, part))
    if os.path.isdir(folder) and (name is None or not any(stored(folder).get(other) for other in FILES)):
        shutil.rmtree(folder)


def fetch(url, start, size, progress):
    """Some bytes of a file on the internet."""
    span = "%d-%d" % (start, start + size - 1)
    try:
        request = urllib.request.Request(url, headers={"Range": "bytes=" + span, "User-Agent": "Nortlight"})
        with urllib.request.urlopen(request, timeout=30) as answer:
            if start and answer.status != 206:
                raise Problem("download", "no ranges")
            data = bytearray()
            while len(data) < size:
                piece = answer.read(min(1 << 16, size - len(data)))
                if not piece:
                    break
                data += piece
                progress(len(data))
            return bytes(data)
    except Interrupted:
        raise
    except (OSError, ValueError, Problem) as e:      # some copies of Python do not know which web sites to trust; curl does
        curl = shutil.which("curl")
        if not curl:
            raise Problem("download", str(e)) from None
        hide = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        done = subprocess.run([curl, "-fsSL", "--max-time", "600", "-r", span, url], stdout=subprocess.PIPE, stderr=subprocess.PIPE, **hide)
        if done.returncode:
            raise Problem("download", done.stderr.decode("utf-8", "replace").strip() or str(e)) from None
        return done.stdout


WAITS = (3, 10, 30)                          # seconds between tries


def patient(url, start, size, progress):
    """The same, but if the server is busy it tries again. Without internet it says so at once."""
    for wait in WAITS:
        try:
            return fetch(url, start, size, progress)
        except Problem as e:
            if not re.search(r"\b(429|50[0-4])\b", str(e)):
                raise
        for _second in range(wait):
            progress(0)                      # it can be cancelled while it waits
            time.sleep(1)
    return fetch(url, start, size, progress)


def download(folder, name, progress=lambda share: None):
    """Bring what is missing. progress(share from 0 to 1) can raise Interrupted."""
    os.makedirs(folder, exist_ok=True)
    parts, before = missing(folder, name), 0
    total = sum(part[3] for part in parts) or 1
    for part in parts:
        file, url, start, size, digest = part
        data = patient(url, start, size, lambda n: progress((before + n) / total))
        if url.startswith(WHEELS):
            try:
                data = zlib.decompress(data, -15)
            except zlib.error:
                raise Problem("damaged", file) from None
        if hashlib.sha256(data).hexdigest() != digest:
            raise Problem("damaged", file)
        with open(place(folder, part) + ".part", "wb") as f:
            f.write(data)
        os.replace(place(folder, part) + ".part", place(folder, part))
        before += size
        progress(before / total)
    progress(1.0)


# The places of the functions in the table of ONNX Runtime. They never change: new ones go at the end.
MESSAGE, NEW_ENV, NEW_SESSION, RUN, NEW_OPTIONS, NO_ARENA, OPTIMIZE, THREADS, NEW_TENSOR, DATA, NEW_MEMORY = 2, 3, 8, 9, 10, 19, 23, 24, 49, 51, 69
FREE_ENV, FREE_STATUS, FREE_MEMORY, FREE_SESSION, FREE_VALUE, FREE_OPTIONS = 92, 93, 94, 95, 96, 100
FLOAT, LONG, ALL = 1, 7, 99
libraries = {}


SYSTEM = ["/lib/%s-linux-gnu" % {"arm64": "aarch64"}.get(platform.machine(), platform.machine()), "/lib64", "/usr/lib64", "/lib", "/usr/lib"]


def load(path, folders=SYSTEM):
    """Load a library. The AppImage of GIMP leaves out small ones that every Linux has: those are taken from the system."""
    for _attempt in range(8):
        try:
            return ctypes.CDLL(path)
        except OSError as e:
            absent = str(e).split(":")[0]
            if sys.platform != "linux" or "cannot open shared object file" not in str(e) or os.path.basename(absent) != absent:
                raise Problem("library", str(e)) from None
            for folder in folders:
                try:
                    ctypes.CDLL(os.path.join(folder, absent), ctypes.RTLD_GLOBAL)
                    break
                except OSError:
                    continue
            else:
                raise Problem("library", str(e)) from None
    raise Problem("library", path)


class Library:
    def __init__(self, path):
        library = load(path)
        library.OrtGetApiBase.restype = ctypes.POINTER(ctypes.c_void_p)
        table = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_uint32)(library.OrtGetApiBase()[0])(int(VERSION.split(".")[1]))
        if not table:
            raise Problem("library", "version")
        self.table = ctypes.cast(table, ctypes.POINTER(ctypes.c_void_p))

    def call(self, number, *values):
        """Numbers go as C integers, and the rest as addresses. Raises Problem if it goes wrong."""
        kinds = [ctypes.c_size_t if isinstance(v, int) else type(v) if isinstance(v, ctypes.c_int) else ctypes.c_void_p for v in values]
        status = ctypes.CFUNCTYPE(ctypes.c_void_p, *kinds)(self.table[number])(*values)
        if status:
            text = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p)(self.table[MESSAGE])(status)
            self.free(FREE_STATUS, ctypes.c_void_p(status))
            raise Problem("engine", (text or b"").decode("utf-8", "replace"))

    def make(self, number, *values):
        """The functions that make something leave its address in their last value."""
        made = ctypes.c_void_p()
        self.call(number, *values, ctypes.cast(ctypes.byref(made), ctypes.c_void_p))
        return made

    def free(self, number, thing):
        ctypes.CFUNCTYPE(None, ctypes.c_void_p)(self.table[number])(thing)


class Network:
    """One file, ready to be used many times."""

    def __init__(self, folder, part):
        path = place(folder, engine())
        self.library = library = libraries.get(path) or libraries.setdefault(path, Library(path))
        with open(place(folder, part), "rb") as f:
            self.data = f.read()             # it has to stay in memory while the network is used
        if hashlib.sha256(self.data).hexdigest() != part[4]:
            os.remove(place(folder, part))
            raise Problem("damaged", part[0])
        self.env = library.make(NEW_ENV, ctypes.c_int(3), ctypes.c_char_p(b"nortlight"))
        options = library.make(NEW_OPTIONS)
        library.call(THREADS, options, ctypes.c_int(min(8, os.cpu_count() or 1)))
        library.call(OPTIMIZE, options, ctypes.c_int(ALL))
        library.call(NO_ARENA, options)      # gives back the memory after each use: up to three times less, and as fast
        self.session = library.make(NEW_SESSION, self.env, ctypes.c_char_p(self.data), len(self.data), options)
        library.free(FREE_OPTIONS, options)
        self.memory = library.make(NEW_MEMORY, ctypes.c_int(0), ctypes.c_int(0))

    def run(self, given, wanted):
        """given: {name: (shape, array of floats or of 64-bit integers)}. wanted: {name: how many numbers}. Returns bytes, 4 for each number."""
        library, tensors, kept = self.library, [], []
        outputs = (ctypes.c_void_p * len(wanted))()
        try:
            for shape, values in given.values():
                sizes, long = (ctypes.c_int64 * len(shape))(*shape), values.typecode == "q"
                data = ((ctypes.c_int64 if long else ctypes.c_float) * len(values)).from_buffer(values)
                kept += [sizes, data]
                tensors.append(library.make(NEW_TENSOR, self.memory, ctypes.cast(data, ctypes.c_void_p), ctypes.sizeof(data),
                                            ctypes.cast(sizes, ctypes.c_void_p), len(shape), ctypes.c_int(LONG if long else FLOAT)))
            inputs = (ctypes.c_void_p * len(tensors))(*(t.value for t in tensors))
            names = [(ctypes.c_char_p * len(group))(*(n.encode() for n in group)) for group in (given, wanted)]
            meanwhile(lambda: library.call(RUN, self.session, ctypes.c_void_p(), ctypes.cast(names[0], ctypes.c_void_p), ctypes.cast(inputs, ctypes.c_void_p),
                                           len(tensors), ctypes.cast(names[1], ctypes.c_void_p), len(wanted), ctypes.cast(outputs, ctypes.c_void_p)))
            return [ctypes.string_at(library.make(DATA, ctypes.c_void_p(outputs[i])).value, 4 * count) for i, count in enumerate(wanted.values())]
        finally:
            for value in [t.value for t in tensors] + list(outputs):
                if value:
                    library.free(FREE_VALUE, ctypes.c_void_p(value))


opened = {}


def network(folder, name, number=0):
    """The same one each time: getting it ready takes longer than using it."""
    key = name, number
    if key not in opened:
        opened[key] = Network(folder, FILES[name][number])
    return opened[key]


def floats(data):
    result = array("f")
    result.frombytes(data)
    return result

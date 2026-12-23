# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the main subject of a photo with a small neural network, on the user's own computer. No GIMP imports.

It is a tool with one job: it says how much each part of a photo belongs to its subject. It creates nothing, and no
photo leaves the computer. The network is U2-Net in its small version (Qin et al., 2020; Apache-2.0), and Microsoft's
ONNX Runtime (MIT) runs it. Both are downloaded once, only if the user asks, and checked before they are used.
ONNX Runtime is called through its C interface, so that no Python package has to be installed.
"""
import ctypes
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import zlib
from array import array

from .focus import box, components

SIDE = 320                                   # the size of picture that the network was trained with
MODEL = ("u2netp.onnx", "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx", 0, 4574861,
         "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8")
WHEELS, VERSION = "https://files.pythonhosted.org/packages/", "1.23.2"
# Each package has more things than are needed: only the library is taken out of it. Where it starts, and its size there.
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


def engine():
    machine = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
    if sys.platform == "win32" and machine == "arm64":       # Windows runs programs made for the other processor
        machine = "x86_64"
    if (sys.platform, machine) not in ENGINES:
        raise Problem("system", "%s %s" % (sys.platform, machine))
    name, wheel, *rest = ENGINES[sys.platform, machine]
    return (name, WHEELS + wheel, *rest)


def parts():
    return engine(), MODEL


def megabytes():
    return sum(part[3] for part in parts()) / 1e6


def is_ready(folder):
    """The names carry the version, so an update of Nortlight asks for the new files and not for the same ones."""
    try:
        return all(os.path.exists(place(folder, part)) for part in parts())
    except Problem:
        return False


def place(folder, part):
    return os.path.join(folder, part[4][:8] + "-" + part[0])


def stored(folder):
    """How many bytes the downloaded files take."""
    try:
        return sum(entry.stat().st_size for entry in os.scandir(folder) if entry.is_file())
    except OSError:
        return 0


def forget(folder):
    """Delete what was downloaded, also what an older version left. Raises OSError if a file is in use."""
    if os.path.isdir(folder):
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


class Interrupted(Exception):
    pass


def download(folder, progress=lambda share: None):
    """Bring what is missing. progress(share from 0 to 1) can raise Interrupted."""
    os.makedirs(folder, exist_ok=True)
    total, before = sum(part[3] for part in parts()), 0
    for part in parts():
        name, url, start, size, digest = part
        goal = place(folder, part)
        if not os.path.exists(goal):
            data = fetch(url, start, size, lambda n: progress((before + n) / total))
            if name != MODEL[0]:
                try:
                    data = zlib.decompress(data, -15)
                except zlib.error:
                    raise Problem("damaged", name) from None
            if hashlib.sha256(data).hexdigest() != digest:
                raise Problem("damaged", name)
            with open(goal + ".part", "wb") as f:
                f.write(data)
            os.replace(goal + ".part", goal)
        before += size
        progress(before / total)


# The places of the functions in the table of ONNX Runtime. They never change: new ones go at the end.
MESSAGE, NEW_ENV, NEW_SESSION, RUN, NEW_OPTIONS, OPTIMIZE, THREADS, NEW_TENSOR, DATA, NEW_MEMORY = 2, 3, 8, 9, 10, 23, 24, 49, 51, 69
FREE_ENV, FREE_STATUS, FREE_MEMORY, FREE_SESSION, FREE_VALUE, FREE_OPTIONS = 92, 93, 94, 95, 96, 100
FLOAT, ALL = 1, 99
INPUT, OUTPUT = b"input.1", b"1959"         # the names that the network gives them
libraries = {}


class Library:
    def __init__(self, path):
        try:
            library = ctypes.CDLL(path)
        except OSError as e:
            raise Problem("library", str(e)) from None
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


def prepare(pixels):
    """What the network expects of a picture of 320 x 320: three planes, around zero."""
    top = max(1, max(pixels)) / 255.0
    planes = array("f")
    for channel, (middle, spread) in enumerate(((0.485, 0.229), (0.456, 0.224), (0.406, 0.225))):
        table = [(v / 255.0 / top - middle) / spread for v in range(256)]
        planes.extend([table[v] for v in pixels[channel::3]])
    return planes


def find(folder, pixels):
    """How much each point belongs to the subject (0-1). pixels: 320 x 320, three bytes per pixel."""
    path = place(folder, engine())
    library = libraries.get(path) or libraries.setdefault(path, Library(path))
    with open(place(folder, MODEL), "rb") as f:
        model = f.read()
    if hashlib.sha256(model).hexdigest() != MODEL[4]:
        os.remove(place(folder, MODEL))
        raise Problem("damaged", MODEL[0])
    planes, made = prepare(pixels), []

    def make(free, number, *values):
        thing = library.make(number, *values)
        made.append((free, thing))
        return thing
    try:
        env = make(FREE_ENV, NEW_ENV, ctypes.c_int(3), ctypes.c_char_p(b"nortlight"))
        options = make(FREE_OPTIONS, NEW_OPTIONS)
        library.call(THREADS, options, ctypes.c_int(min(8, os.cpu_count() or 1)))
        library.call(OPTIMIZE, options, ctypes.c_int(ALL))
        session = make(FREE_SESSION, NEW_SESSION, env, ctypes.c_char_p(model), len(model), options)
        memory = make(FREE_MEMORY, NEW_MEMORY, ctypes.c_int(0), ctypes.c_int(0))
        shape, data = (ctypes.c_int64 * 4)(1, 3, SIDE, SIDE), (ctypes.c_float * len(planes)).from_buffer(planes)
        tensor = make(FREE_VALUE, NEW_TENSOR, memory, ctypes.cast(data, ctypes.c_void_p), ctypes.sizeof(data),
                      ctypes.cast(shape, ctypes.c_void_p), 4, ctypes.c_int(FLOAT))
        given, wanted = (ctypes.c_char_p * 1)(INPUT), (ctypes.c_char_p * 1)(OUTPUT)
        inputs, outputs = (ctypes.c_void_p * 1)(tensor.value), (ctypes.c_void_p * 1)()
        library.call(RUN, session, ctypes.c_void_p(), *(ctypes.cast(v, ctypes.c_void_p) for v in (given, inputs)), 1,
                     ctypes.cast(wanted, ctypes.c_void_p), 1, ctypes.cast(outputs, ctypes.c_void_p))
        made.append((FREE_VALUE, ctypes.c_void_p(outputs[0])))
        result = library.make(DATA, made[-1][1])
        return list(ctypes.cast(result, ctypes.POINTER(ctypes.c_float * (SIDE * SIDE)))[0])
    finally:
        for free, thing in reversed(made):
            library.free(free, thing)



# What is done with the answer of the network.

def spread(values, columns, rows, width, height):
    """The same grid with another number of cells, without steps."""
    def line(n, cells):
        result = []
        for x in range(n):
            p = min(max(0.0, (x + 0.5) * cells / n - 0.5), cells - 1.0)
            left = min(int(p), max(0, cells - 2))
            result.append((left, min(left + 1, cells - 1), p - left))
        return result
    across, result = line(width, columns), []
    for top, bottom, share in line(height, rows):
        a, b = values[top * columns:(top + 1) * columns], values[bottom * columns:(bottom + 1) * columns]
        mixed = [m + (n - m) * share for m, n in zip(a, b)]
        result += [mixed[i] + (mixed[j] - mixed[i]) * u for i, j, u in across]
    return result


def closer(values, width, height):
    """Where to look again, if the subject is small in the photo: left, top, right, bottom. Or nothing."""
    cells = [i for i, v in enumerate(values) if v > 0.5]
    if not cells:
        return None
    xs, ys = [i % SIDE for i in cells], [i // SIDE for i in cells]
    left, right, top, bottom = min(xs) * width / SIDE, (max(xs) + 1) * width / SIDE, min(ys) * height / SIDE, (max(ys) + 1) * height / SIDE
    more = 0.35 * max(right - left, bottom - top)
    area = max(0, int(left - more)), max(0, int(top - more)), min(width, int(right + more)), min(height, int(bottom + more))
    small = (area[2] - area[0]) * (area[3] - area[1]) <= 0.7 * width * height
    return area if small and min(area[2] - area[0], area[3] - area[1]) >= 16 else None


def tidy(values, width, height):
    """Without the loose pieces that are small next to the subject, and with firmer borders."""
    groups = components([v > 0.35 for v in values], width, height)
    worth = [sum(values[i] for i in group) for group in groups]
    near, best = [0.0] * len(values), max(worth, default=0.0)
    for group, value in zip(groups, worth):
        if value >= 0.08 * best:
            for i in group:
                near[i] = 1.0
    near = box(near, width, height, max(1, round(max(width, height) / 100)))
    return [min(1.0, max(0.0, (v - 0.2) / 0.6)) if n > 0 else 0.0 for v, n in zip(values, near)]


def correct(values, painted, grown, wanted):
    """What the user painted is as they say. What goes on from it too, unless the network was sure of the opposite."""
    goal = float(wanted)
    return [goal if p or g and abs(v - goal) < 0.97 else v for v, p, g in zip(values, painted, grown)]

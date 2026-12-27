# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""On Windows, the windows of a plug-in stay in front of the one of GIMP.

The other systems tie one window to the other. On Windows that would hang GIMP, so it does not do it, and a click on the photo
left the window of the tool behind. From 3.2.6 GIMP keeps them in front by itself; this is for the versions before that one.
"""
import ctypes
import os
import sys

from gi.repository import Gimp, GLib

EVERY = 120                                  # milliseconds between two looks at which window is active
FRONT = -1                                   # HWND_TOPMOST
ONLY_ORDER = 0x0001 | 0x0002 | 0x0010        # SetWindowPos: without moving, resizing or activating
OWNER = 4                                    # GetWindow: the window that this one belongs to
following = []


def is_needed():
    return sys.platform == "win32" and (Gimp.MAJOR_VERSION, Gimp.MINOR_VERSION, Gimp.MICRO_VERSION) < (3, 2, 6)


def follow(window):
    """While this window is open, those of this process are in front of GIMP, and never in front of other programs."""
    if not is_needed() or following:
        return
    try:
        order = Order()
    except (OSError, AttributeError):
        return
    following.append(GLib.timeout_add(EVERY, order.look))
    window.connect("destroy", lambda _w: stop())


def stop():
    while following:
        GLib.source_remove(following.pop())


class Order:
    def __init__(self):
        self.user = user = ctypes.WinDLL("user32")
        handle, number = ctypes.c_void_p, ctypes.c_uint
        self.each = ctypes.WINFUNCTYPE(ctypes.c_int, handle, ctypes.c_ssize_t)
        for name, answer, *values in (("GetForegroundWindow", handle), ("GetWindow", handle, handle, number), ("IsWindowVisible", ctypes.c_int, handle),
                                      ("GetWindowThreadProcessId", number, handle, ctypes.POINTER(number)), ("EnumWindows", ctypes.c_int, self.each, ctypes.c_ssize_t),
                                      ("SetWindowPos", ctypes.c_int, handle, handle, *[ctypes.c_int] * 4, number)):
            one = getattr(user, name)
            one.restype, one.argtypes = answer, values
        self.ours, self.gimp, self.in_front = os.getpid(), {os.getppid()}, None
        known = Gimp.progress_get_window_handle()
        if known and known.get_size() == ctypes.sizeof(handle):
            self.gimp.add(self.process_of(int.from_bytes(known.get_data(), "little")))

    def process_of(self, window):
        number = ctypes.c_uint(0)
        self.user.GetWindowThreadProcessId(window, ctypes.byref(number))
        return number.value

    def windows(self):
        """Those of this process that do not belong to another one, which goes with its owner."""
        found = []

        def one(window, _value):
            if self.process_of(window) == self.ours and self.user.IsWindowVisible(window) and not self.user.GetWindow(window, OWNER):
                found.append(window)
            return 1
        self.user.EnumWindows(self.each(one), 0)
        return found

    def look(self):
        active = self.user.GetForegroundWindow()
        if active:                           # there is none for a moment when it changes
            wanted = self.process_of(active) in (self.ours, *self.gimp)
            if wanted != self.in_front:      # only when it changes: a list that is open must not end up behind its window
                windows = self.windows()
                for window in windows:
                    self.user.SetWindowPos(window, FRONT if wanted else active, 0, 0, 0, 0, ONLY_ORDER)
                self.in_front = wanted if windows else None
        return True

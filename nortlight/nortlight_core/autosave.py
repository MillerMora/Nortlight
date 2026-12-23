# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Copies of the open images every few minutes, in case GIMP or the computer stops.

A small process waits in the background while this is turned on. It never saves over the files of the user: GIMP
would also take the copy for the document. It saves a duplicate, which shares its pixels and costs little memory.
"""
import hashlib
import json
import os
import re
import time

from gi.repository import Gimp, Gio, GLib

from .engine import every_layer

DAYS = 7                                     # older copies are deleted
LOOK = 20                                    # seconds between looks at the settings
REST = 40                                    # after a save that took 1 second, wait at least 40
DEFAULTS = {"on": False, "minutes": 5}


def folder():
    return os.path.join(Gimp.directory(), "nortlight-recovery")


def settings_path():
    return os.path.join(Gimp.directory(), "nortlight-autosave.json")


def read_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            found = json.load(f)
        return {"on": bool(found["on"]), "minutes": min(120.0, max(0.05, float(found["minutes"])))}
    except (OSError, ValueError, KeyError, TypeError):
        return dict(DEFAULTS)


def write_settings(on, minutes):
    write_json(settings_path(), {"on": on, "minutes": minutes})


def write_json(path, data):
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".part", path)


def copies():
    """The copies that can be recovered, newest first: name, time, size and path of the file."""
    result = []
    try:
        names = os.listdir(folder())
    except OSError:
        return result
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder(), name[:-5] + ".xcf")
        try:
            with open(os.path.join(folder(), name), encoding="utf-8") as f:
                about = json.load(f)
            result.append({"name": str(about["name"]), "time": float(about["time"]), "size": os.path.getsize(path), "path": path})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(result, key=lambda c: -c["time"])


def forget(path):
    """Delete a copy and what is noted about it."""
    for name in (path, os.path.splitext(path)[0] + ".json"):
        try:
            os.remove(name)
        except FileNotFoundError:
            pass


def clean_up(now=None):
    """Delete the copies that are too old, and what an interrupted save left behind."""
    now = now or time.time()
    for copy in copies():
        if now - copy["time"] > DAYS * 86400:
            forget(copy["path"])
    try:
        for name in os.listdir(folder()):
            path = os.path.join(folder(), name)
            if (".part" in name or name.startswith("lock-")) and now - os.path.getmtime(path) > 86400:
                os.remove(path)
    except OSError:
        pass


def title(image):
    """The name of the file, without what GIMP adds around it."""
    file = image.get_xcf_file() or image.get_imported_file() or image.get_file()
    return file.get_basename() if file else image.get_name()


def state(image):
    """A short text that changes when the image does. A tiny change can escape it: see Service.due."""
    picture = image.get_thumbnail(256, 256, Gimp.PixbufTransparency.KEEP_ALPHA)
    mark = hashlib.sha1(picture.get_pixels())
    for layer in every_layer(image.get_layers()):
        mark.update(repr((layer.get_id(), layer.get_name(), layer.get_visible(), layer.get_opacity(), layer.get_width(),
                          layer.get_height(), *layer.get_offsets()[1:])).encode())
    return mark.hexdigest()


def save_copy(image, path):
    copy = image.duplicate()
    try:
        copy.undo_disable()
        part = path[:-4] + ".part.xcf"
        if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, copy, Gio.File.new_for_path(part), None):
            raise OSError("could not save " + part)
        os.replace(part, path)
    finally:
        copy.delete()
    write_json(path[:-4] + ".json", {"name": title(image), "time": time.time()})


def recover(path):
    """Open a copy as a new image without a name, so that saving it does not write over the copy."""
    loaded = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(path))
    image = loaded.duplicate()
    loaded.delete()
    Gimp.Display.new(image)
    Gimp.displays_flush()
    return image


class Service:
    """What the process in the background does, until GIMP closes or it is turned off."""

    def __init__(self):
        self.known, self.loop, self.rest_until, self.lock = {}, GLib.MainLoop(), 0.0, None

    def alone(self):
        """Whether no other process is already doing this for the same GIMP."""
        try:
            import fcntl
        except ImportError:                  # not on this system: nothing to compare with
            return True
        self.lock = open(os.path.join(folder(), "lock-%d" % os.getppid()), "w", encoding="utf-8")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def run(self):
        os.makedirs(folder(), exist_ok=True)
        if not self.alone():
            return
        clean_up()
        self.look()
        GLib.timeout_add_seconds(max(1, min(LOOK, int(read_settings()["minutes"] * 60))), self.look)
        self.loop.run()

    def path(self, image):
        name = re.sub(r"[^\w-]+", "_", os.path.splitext(title(image))[0])[:40] or "image"
        return os.path.join(folder(), "%d-%d-%s.xcf" % (os.getppid(), image.get_id(), name))

    def look(self):
        """Save the images that need it. Returns whether to go on."""
        settings = read_settings()
        if not settings["on"]:
            self.loop.quit()
            return False
        now, wait, open_now = time.time(), settings["minutes"] * 60, {}
        for image in Gimp.get_images():
            entry = open_now[image.get_id()] = self.known.get(image.get_id()) or {"next": now + wait, "state": None, "same": 0, "path": None}
            if image.get_parasite("nortlight-keeper") or not image.is_dirty():         # nothing that the user has not saved
                if entry["path"]:
                    forget(entry["path"])
                entry.update(next=now + wait, state=None, path=None)
            elif now >= max(entry["next"], self.rest_until):
                self.save(image, entry, wait)
        for number, entry in self.known.items():
            if number not in open_now and entry["path"]:     # the user closed it
                forget(entry["path"])
        self.known = open_now
        return True

    def save(self, image, entry, wait):
        start = time.time()
        try:
            now = state(image)
            entry["same"] = entry["same"] + 1 if now == entry["state"] else 0
            if entry["same"] % 3 == 0:       # looks the same: skip it, but not forever
                path = self.path(image)
                if entry["path"] and entry["path"] != path:
                    forget(entry["path"])
                save_copy(image, path)
                entry.update(path=path, state=now)
        except (OSError, GLib.Error, AttributeError):        # no space left, or the image was closed meanwhile
            pass
        took = time.time() - start
        entry["next"] = time.time() + wait
        # Saving stops GIMP for a moment: with heavy images it happens less often.
        self.rest_until = time.time() + took * REST

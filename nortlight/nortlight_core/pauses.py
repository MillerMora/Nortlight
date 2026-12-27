# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Long work that lets the window answer. Pure Python, no GIMP imports.

What is slow calls breathe() now and then. By itself that does nothing. While a window is open, it gives the window a moment to
follow the mouse and to draw, and if what is being worked out is no longer wanted, the work ends there.
"""
import contextlib
import threading
import time

EVERY = 0.02                                 # seconds of work between two moments
turn = None                                  # what is done in each moment
last = 0.0
kept = 0                                     # more than 0: what is being worked out will be needed again, whatever comes next


@contextlib.contextmanager
def needed():
    """What is done here is only done once for each photo: a new stroke or a slider does not end it, only closing the window."""
    global kept
    kept += 1
    try:
        yield
    finally:
        kept -= 1


class Stopped(BaseException):
    """The work is no longer wanted. It is not an error, so nothing that looks for errors takes it."""


def breathe():
    global last
    if turn is not None and time.monotonic() - last > EVERY:
        try:
            turn()
        finally:
            last = time.monotonic()


def meanwhile(call):
    """Do something long outside of Python, that cannot be stopped, without stopping the window. Returns its answer."""
    if turn is None:
        return call()
    answer = []

    def work():
        try:
            answer.append((call(), None))
        except Exception as e:
            answer.append((None, e))
    worker = threading.Thread(target=work)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.01)
            breathe()
    finally:
        worker.join()                        # what it uses cannot go before it ends
    result, problem = answer[0]
    if problem:
        raise problem
    return result

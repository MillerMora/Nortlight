# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""The frames of an animation. Pure Python, no GIMP imports.

A frame is {"ms": how long it lasts, "state": {layer: [visible, opacity, x, y]}}. Groups have no place of their own:
x and y are None. A layer that is not in a frame did not exist yet, so it is hidden there.
"""
import math

SHORTEST, LONGEST = 20, 60000                # milliseconds. Many programs slow down GIF frames of less than 20


def ease(t):
    return 0.5 - 0.5 * math.cos(math.pi * t)


def between(a, b, t):
    """The state at t (0 to 1) of the way from one state to another."""
    result = {}
    for key in {**a, **b}:
        old, new = a.get(key), b.get(key)
        start, end = old or [False, 0.0, *new[2:]], new or [False, 0.0, *old[2:]]
        from_, to = (start[1] if start[0] else 0.0), (end[1] if end[0] else 0.0)
        opacity = from_ + (to - from_) * t
        place = [None, None] if start[2] is None or end[2] is None else [round(p + (q - p) * t) for p, q in zip(start[2:], end[2:])]
        # Hidden at both ends: keep its own opacity, for when somebody shows it.
        result[key] = [True, round(opacity, 2), *place] if start[0] or end[0] else [False, start[1], *place]
    return result


def tween(frames, at, count, smooth):
    """Add frames between the one at this position and the next (after the last one, the first)."""
    a, b = frames[at], frames[(at + 1) % len(frames)]
    steps = [i / (count + 1) for i in range(1, count + 1)]
    new = [{"ms": a["ms"], "state": between(a["state"], b["state"], ease(t) if smooth else t)} for t in steps]
    return frames[:at + 1] + new + frames[at + 1:]


def joined(frames):
    """Equal frames in a row become a single longer one."""
    result = []
    for frame in frames:
        if result and result[-1]["state"] == frame["state"]:
            result[-1] = {**frame, "ms": result[-1]["ms"] + frame["ms"]}
        else:
            result.append(frame)
    return result


def moved(frames, chosen, step):
    """Move the chosen positions one place back (-1) or forward (1). Returns (frames, where they are now)."""
    chosen = sorted(chosen)
    if not chosen or chosen[0] + step < 0 or chosen[-1] + step >= len(frames):
        return frames, chosen
    frames = list(frames)
    for i in chosen if step < 0 else reversed(chosen):
        frames[i], frames[i + step] = frames[i + step], frames[i]
    return frames, [i + step for i in chosen]


def dropped(frames, chosen, to):
    """Take the chosen positions and put them before the one at "to". Returns (frames, where they are now)."""
    chosen = sorted(set(chosen))
    start = to - sum(i < to for i in chosen)
    rest = [frame for i, frame in enumerate(frames) if i not in chosen]
    return rest[:start] + [frames[i] for i in chosen] + rest[start:], list(range(start, start + len(chosen)))


def seen(frames, key):
    """Whether some frame shows this layer."""
    return any(frame["state"].get(key, [False])[0] for frame in frames)


def use_copy(frames, names):
    """The frames show the copies of some layers instead of the layers. names: {layer: its copy}."""
    result = []
    for frame in frames:
        state = dict(frame["state"])
        for old, new in names.items():
            if old in state:
                state[new] = state[old]
                state[old] = [False, *state[old][1:]]
        result.append({**frame, "state": state})
    return result


def one_per_layer(state, top_layers, ms, keep=()):
    """A frame for each top layer, from the lowest to the highest. The ones to keep show in all of them."""
    shown = [key for key in reversed(top_layers) if key not in keep]
    return [{"ms": ms, "state": {key: [key == one or key in keep, *value[1:]] if key in top_layers else list(value)
                                 for key, value in state.items()}} for one in shown]


def usable(data):
    """What was saved in an image, without anything that would break the window."""
    result = []
    for frame in data.get("frames", []) if isinstance(data, dict) else []:
        try:
            state = {str(key): [bool(v[0]), min(100.0, max(0.0, float(v[1]))), *(None if n is None else int(n) for n in v[2:4])]
                     for key, v in frame["state"].items() if len(v) == 4}
            result.append({"ms": min(LONGEST, max(SHORTEST, int(frame["ms"]))), "state": state})
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return result

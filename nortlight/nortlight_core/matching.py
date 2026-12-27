# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding things in photos: alignment, patches, corners and tones. Pure Python, no GIMP imports."""
import math
from operator import sub

from .pauses import breathe


def solve(matrix, values):
    """Solve a small system of linear equations."""
    n = len(values)
    rows = [list(map(float, r)) + [float(v)] for r, v in zip(matrix, values)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(rows[r][i]))
        if abs(rows[pivot][i]) < 1e-9:
            raise ValueError("no solution")
        rows[i], rows[pivot] = rows[pivot], rows[i]
        for r in range(n):
            if r != i:
                k = rows[r][i] / rows[i][i]
                rows[r] = [a - k * b for a, b in zip(rows[r], rows[i])]
    return [rows[i][n] / rows[i][i] for i in range(n)]


def homography(source, target):
    """The 3 x 3 perspective matrix, as 9 numbers, that takes four points to other four."""
    matrix, values = [], []
    for (x, y), (u, v) in zip(source, target):
        matrix += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        values += [u, v]
    return solve(matrix, values) + [1.0]


def project(m, x, y):
    w = m[6] * x + m[7] * y + m[8]
    return (m[0] * x + m[1] * y + m[2]) / w, (m[3] * x + m[4] * y + m[5]) / w


def convex(points):
    turns = []
    for i in range(4):
        (ax, ay), (bx, by), (cx, cy) = points[i], points[(i + 1) % 4], points[(i + 2) % 4]
        turns.append((bx - ax) * (cy - by) - (by - ay) * (cx - bx))
    return all(t > 1e-6 for t in turns)


def percentiles(values, low, high):
    """The levels (0-255) that leave a fraction of the pixels below and above."""
    counts = [0] * 256
    for v in values:
        counts[v] += 1
    return levels_between(counts, low, high)


def levels_between(counts, low, high):
    total, result = sum(counts), []
    for order, share in ((range(256), low), (range(255, -1, -1), high)):
        seen = 0
        for level in order:
            seen += counts[level]
            if seen > total * share:
                result.append(level)
                break
    return result


class Gray:
    """A grayscale picture: width, height and one byte per pixel."""

    def __init__(self, width, height, data):
        self.width, self.height, self.data = width, height, data

    def patch(self, x, y, half):
        size = 2 * half + 1
        if x < half or y < half or x + half >= self.width or y + half >= self.height:
            return None
        rows = []
        for row in range(y - half, y + half + 1):
            start = row * self.width + x - half
            rows.extend(self.data[start:start + size])
        return rows


def difference(a, b):
    """How different two patches are, ignoring that one is brighter."""
    d = list(map(sub, a, b))
    mean = sum(d) / len(d)
    return sum([abs(v - mean) for v in d]) / len(d)


SOME = 5                                     # does not divide the width of a patch, so it takes all columns


def find_patch(a, b, x, y, half, guess, reach):
    """Where the area around (x, y) of picture a is in picture b, as (x, y), or None."""
    breathe()
    wanted = a.patch(x, y, half)
    if wanted is None:
        return None
    mean = sum(wanted) / len(wanted)
    if sum([abs(v - mean) for v in wanted]) / len(wanted) < 3:       # plain sky: could be anywhere
        return None
    cx, cy = round(guess[0]), round(guess[1])
    # First with a part of the pixels, to discard most places. Then the best ones with all of them.
    others, quick, few = {}, {}, wanted[::SOME]
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            other = b.patch(cx + dx, cy + dy, half)
            if other is not None:
                others[dx, dy] = other
                quick[dx, dy] = difference(few, other[::SOME])
    if not quick:
        return None
    scores = {place: difference(wanted, others[place]) for place in sorted(quick, key=quick.get)[:12]}
    dx, dy = min(scores, key=scores.get)
    for place in ((dx - 1, dy), (dx + 1, dy), (dx, dy - 1), (dx, dy + 1)):
        if place in others:
            scores[place] = difference(wanted, others[place])
    if abs(dx) == reach or abs(dy) == reach:
        return None                          # the best is on the edge of the search: not reliable

    def refine(before, after):
        middle = scores[dx, dy]
        if before is None or after is None or before + after <= 2 * middle:
            return 0.0
        return 0.5 * (before - after) / (before + after - 2 * middle)
    return (cx + dx + refine(scores.get((dx - 1, dy)), scores.get((dx + 1, dy))),
            cy + dy + refine(scores.get((dx, dy - 1)), scores.get((dx, dy + 1))))


def fit_similarity(pairs):
    """Shift, rotation and scale (a, b, tx, ty) that best take points to others, ignoring bad pairs."""
    pairs = list(pairs)
    while True:
        n = len(pairs)
        if n < 3:
            return None
        mx, my = sum(p[0][0] for p in pairs) / n, sum(p[0][1] for p in pairs) / n
        mu, mv = sum(p[1][0] for p in pairs) / n, sum(p[1][1] for p in pairs) / n
        size = sum((x - mx) ** 2 + (y - my) ** 2 for (x, y), _q in pairs) or 1e-9
        a = sum((x - mx) * (u - mu) + (y - my) * (v - mv) for (x, y), (u, v) in pairs) / size
        b = sum((x - mx) * (v - mv) - (y - my) * (u - mu) for (x, y), (u, v) in pairs) / size
        fit = a, b, mu - a * mx + b * my, mv - b * mx - a * my
        errors = [math.dist(apply_similarity(fit, *p), q) for p, q in pairs]
        limit = max(0.75, 2.5 * sorted(errors)[n // 2])
        good = [pair for pair, error in zip(pairs, errors) if error <= limit]
        if len(good) == n:
            return fit
        pairs = good


def apply_similarity(fit, x, y):
    a, b, tx, ty = fit
    return a * x - b * y + tx, b * x + a * y + ty


def joined(second, first):
    """One step that does the first one and then the second one."""
    a, b, _tx, _ty = second
    c, d, tx, ty = first
    return a * c - b * d, a * d + b * c, *apply_similarity(second, tx, ty)


def even_tones(levels, *more):
    """The same pictures with their tones spread evenly, as lists. So photos with more or less light look alike.

    The tones are counted in the largest of the levels, and more are other pictures of the same photo."""
    data, seen, table = levels[-1].data, 0, bytearray()
    for tone in range(256):
        count = data.count(tone)
        table.append(round((seen + count / 2) / len(data) * 255))
        seen += count
    return [Gray(one.width, one.height, bytes(one.data).translate(bytes(table))) for one in [*levels, *more]]


def mismatch(fit, a, b):
    """How different two pictures are when the first one is moved like that. Without what falls out of the other one."""
    total = count = 0
    for y in range(1, a.height, 3):
        for x in range(1, a.width, 3):
            u, v = apply_similarity(fit, x, y)
            u, v = round(u), round(v)
            if 0 <= u < b.width and 0 <= v < b.height:
                total += abs(a.data[y * a.width + x] - b.data[v * b.width + u])
                count += 1
    return total / count if count > a.width * a.height / 18 else 255.0


def align(level_a, level_b):
    """Similarity from picture a to picture b. Each argument is a list of Gray, small to large."""
    small_a, small_b = level_a[0], level_b[0]
    half = min(small_a.width, small_a.height) // 2 - 1
    reach = max(6, max(small_a.width, small_a.height) // 7)
    # First the overall shift, comparing the center of one with the whole other.
    half = max(6, half - reach)
    found = find_patch(small_a, small_b, small_a.width // 2, small_a.height // 2, half,
                       (small_a.width // 2, small_a.height // 2), reach)
    if found is None:
        return None
    fit = (1.0, 0.0, found[0] - small_a.width // 2, found[1] - small_a.height // 2)
    for previous, a, b in zip(level_a, level_a[1:], level_b[1:]):
        k = a.width / previous.width
        fit = (fit[0], fit[1], fit[2] * k, fit[3] * k)
        better = refine_fit(fit, a, b, 13, max(4, math.ceil(k * 1.5)))
        if better is None:
            return None
        fit = better
    return fit


def refine_fit(fit, a, b, half, reach, grid=6):
    pairs = []
    for row in range(grid):
        for column in range(grid):
            x = round(a.width * (column + 0.5) / grid)
            y = round(a.height * (row + 0.5) / grid)
            found = find_patch(a, b, x, y, half, apply_similarity(fit, x, y), reach)
            if found:
                pairs.append(((x, y), found))
    return fit_similarity(pairs) if len(pairs) >= 4 else None


def smooth_fill(values, hole, columns, rows):
    """The values in the hole that go on from those around it as smoothly as possible: each one is the average of its neighbors."""
    inside = [i for i, h in enumerate(hole) if h]
    if not inside or len(inside) == len(values):
        return values
    around = {j for i in inside for j in neighbors(i, columns, rows) if not hole[j]}
    average = sum(values[j] for j in around) / len(around)
    for i in inside:
        values[i] = average
    links = []
    for i in inside:
        near = neighbors(i, columns, rows)
        links.append((i, *(near * 4)[:4]) if len(near) != 3 else (i, *near, near[1]))
    size = max(3.0, len(inside) ** 0.5)
    push = 2.0 / (1.0 + math.sin(math.pi / size))                # with this, the changes cross the hole much sooner
    for _turn in range(max(20, round(2.2 * size))):
        breathe()
        for i, a, b, c, d in links:
            values[i] += push * ((values[a] + values[b] + values[c] + values[d]) / 4 - values[i])
    return values


def neighbors(i, columns, rows):
    x, y = i % columns, i // columns
    return [j for j, ok in ((i - 1, x), (i + 1, x < columns - 1), (i - columns, y), (i + columns, y < rows - 1)) if ok]


STEPS = [(-2, 0), (2, 0), (0, -2), (0, 2), (-1, 0), (1, 0), (0, -1), (0, 1)]


def best_source(pixels, width, height, hole, start=None, reach=None, avoid=frozenset(), wide=0, some=0):
    """The shift (dx, dy) whose surroundings look most like those of a hole, and with nothing strange inside.

    pixels: list of (r, g, b). hole: set of indexes. Without a start, the whole picture is searched.
    avoid: more indexes that cannot be copied, such as other things that will be covered too.
    wide: cells around the hole that are compared too. So what is copied goes on with lines and grain.
    some: return that many good shifts that are apart from each other, as (score, shift), instead of the best one.
    """
    ring = set()
    for index in hole:
        x, y = index % width, index // width
        for dx, dy in STEPS + [(k * wide, m * wide) for k, m in STEPS[4:] if wide]:
            u, v = x + dx, y + dy
            if 0 <= u < width and 0 <= v < height and v * width + u not in hole and v * width + u not in avoid:
                ring.add((u, v))
    ring = sorted(ring)
    if not ring:
        return None
    ring = ring[::max(1, len(ring) // 160)]
    inside = sorted(hole)
    inside = [(i % width, i // width) for i in inside[::max(1, len(inside) // 120)]]
    xs, ys = [p[0] for p in inside], [p[1] for p in inside]
    x_range, y_range = (-min(xs), width - 1 - max(xs)), (-min(ys), height - 1 - max(ys))
    if start:
        x_range = max(x_range[0], start[0] - reach), min(x_range[1], start[0] + reach)
        y_range = max(y_range[0], start[1] - reach), min(y_range[1], start[1] + reach)
    wanted = [pixels[v * width + u] for u, v in ring]
    # What one would expect in the hole: the colors around it, more of the nearest ones. Something else that is there,
    # such as a boat in the sea, would be copied with the rest.
    expected = []
    for x, y in inside[::max(1, len(inside) // 60)]:
        weights = [1.0 / ((x - u) ** 2 + (y - v) ** 2) for u, v in ring]
        total = sum(weights)
        expected.append((x, y, *(sum(w * c[i] for w, c in zip(weights, wanted)) / total for i in range(3))))
    share, blocked = 0.8 * len(ring) / len(expected), hole | avoid
    best, best_score, good = None, math.inf, []
    for dy in range(y_range[0], y_range[1] + 1):
        breathe()
        for dx in range(x_range[0], x_range[1] + 1):
            # Farther is slightly worse: light and focus change across a photo.
            score = 0.12 * math.hypot(dx, dy) / max(width, height) * len(ring) * 60
            if any((y + dy) * width + x + dx in blocked for x, y in inside):
                continue
            for (u, v), (r, g, b) in zip(ring, wanted):
                x, y = u + dx, v + dy
                if 0 <= x < width and 0 <= y < height:
                    r2, g2, b2 = pixels[y * width + x]
                    score += abs(r - r2) + abs(g - g2) + abs(b - b2)
                else:
                    score += 60
                if score >= best_score:
                    break
            else:
                for x, y, r, g, b in expected:
                    r2, g2, b2 = pixels[(y + dy) * width + x + dx]
                    score += share * (abs(r - r2) + abs(g - g2) + abs(b - b2))
                    if score >= best_score:
                        break
                else:
                    if not some:
                        best, best_score = (dx, dy), score
                        continue
                    close = [g for g in good if abs(g[1][0] - dx) < 3 and abs(g[1][1] - dy) < 3]
                    if not close or score < min(close)[0]:
                        good = sorted([g for g in good if g not in close] + [(score, (dx, dy))])[:some]
                        best_score = good[-1][0] if len(good) == some else math.inf
    return good if some else best

# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Separating the subject of a photo from the rest, with or without hints. Pure Python, no GIMP imports.

The photo is divided into a few hundred patches of even color. A first guess says which ones are the subject:
those that are cut off from the edges of the photo by a change of color. Then the best border is found by
comparing the colors of both sides, and the hints of the user, if any, always win. Nothing here knows what
a person, a wall or a sky is.
"""
import heapq
import math
from collections import deque

from .pauses import breathe

PATCHES = 700


def to_lab(colors):
    """sRGB lists (0-1) to Lab, where distances are close to what the eye sees."""
    def linear(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    table = [linear(i / 255) for i in range(256)]
    result = [[], [], []]
    for r, g, b in zip(*colors):
        r, g, b = table[round(r * 255)], table[round(g * 255)], table[round(b * 255)]
        x, y, z = (f((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505), f(0.2126 * r + 0.7152 * g + 0.0722 * b),
                   f((0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089))
        result[0].append(116 * y - 16)
        result[1].append(500 * (x - y))
        result[2].append(200 * (y - z))
    return result


class Regions:
    """The patches of a photo, and the choice of which ones belong to the subject."""

    def __init__(self, colors, width, height, sharp=None, blurred=0.0):
        self.width, self.height = width, height
        self.lab = to_lab(colors)
        self.grow(PATCHES)
        self.connect()
        self.compare()
        self.guess(self.of_cells(sharp) if sharp else None, blurred)

    def grow(self, wanted):
        """Patches that start on a grid and take the nearest and most similar cells first (SNIC)."""
        width, height, lab = self.width, self.height, self.lab
        step = max(3.0, math.sqrt(width * height / wanted))
        rows, columns = max(1, round(height / step)), max(1, round(width / step))
        heap, sums = [], []
        for row in range(rows):
            for column in range(columns):
                i = int((row + 0.5) * height / rows) * width + int((column + 0.5) * width / columns)
                heap.append((0.0, i, len(sums)))
                sums.append([0.0, 0.0, 0.0, 0.0, 0.0, 0])
        labels, tight = [-1] * (width * height), (10.0 / step) ** 2
        lightness, green_red, blue_yellow = lab
        heapq.heapify(heap)
        pop, push = heapq.heappop, heapq.heappush
        while heap:
            _distance, i, k = pop(heap)
            if labels[i] >= 0:
                continue
            if not i & 511:
                breathe()
            labels[i] = k
            x, y, s = i % width, i // width, sums[k]
            s[0] += lightness[i]
            s[1] += green_red[i]
            s[2] += blue_yellow[i]
            s[3] += x
            s[4] += y
            s[5] += 1
            n = s[5]
            ml, ma, mb, mx, my = s[0] / n, s[1] / n, s[2] / n, s[3] / n, s[4] / n
            for j, u, v, inside in ((i - 1, x - 1, y, x > 0), (i + 1, x + 1, y, x < width - 1),
                                    (i - width, x, y - 1, y > 0), (i + width, x, y + 1, y < height - 1)):
                if inside and labels[j] < 0:
                    d = ((lightness[j] - ml) ** 2 + (green_red[j] - ma) ** 2 + (blue_yellow[j] - mb) ** 2
                         + tight * ((u - mx) ** 2 + (v - my) ** 2))
                    push(heap, (d, j, k))
        self.labels = labels
        self.sizes = [s[5] for s in sums]
        self.means = [tuple(v / max(1, s[5]) for v in s[:3]) for s in sums]
        self.places = [(s[3] / max(1, s[5]) / width, s[4] / max(1, s[5]) / height) for s in sums]
        self.count = len(sums)

    def connect(self):
        """Which patches touch, how long their border is and how strong the change of color across it."""
        width, height, labels = self.width, self.height, self.labels
        lightness, green_red, blue_yellow = self.lab
        borders = {}
        for i in range(width * height):
            if not i & 4095:
                breathe()
            a = labels[i]
            for j in ((i + 1) if i % width < width - 1 else -1, i + width if i < width * (height - 1) else -1):
                if j >= 0 and labels[j] != a:
                    key = (a, labels[j]) if a < labels[j] else (labels[j], a)
                    change = math.sqrt((lightness[i] - lightness[j]) ** 2 + (green_red[i] - green_red[j]) ** 2
                                       + (blue_yellow[i] - blue_yellow[j]) ** 2)
                    entry = borders.setdefault(key, [0, 0.0])
                    entry[0] += 1
                    entry[1] += change
        self.edges = {key: (length, total / length, math.dist(self.means[key[0]], self.means[key[1]]))
                      for key, (length, total) in borders.items()}
        self.around = [[] for _k in range(self.count)]
        for (a, b), (_length, _step, apart) in self.edges.items():
            self.around[a].append((b, apart))
            self.around[b].append((a, apart))
        self.rim = [0] * self.count                # cells on the edge of the photo, by patch
        for x in range(width):
            self.rim[labels[x]] += 1
            self.rim[labels[(height - 1) * width + x]] += 1
        for y in range(height):
            self.rim[labels[y * width]] += 1
            self.rim[labels[y * width + width - 1]] += 1

    def compare(self):
        """How alike each pair of patches is, once: the search for the border asks for it many times."""
        self.alike, self.weigh = [], []
        for (x, y), (ml, ma, mb) in zip(self.places, self.means):
            breathe()
            alike, weigh = [], []
            for (u, v), (nl, na, nb), size in zip(self.places, self.means, self.sizes):
                # Colors nearby count more: the same brown may be the subject here and the wall over there.
                w = size * (0.15 + math.exp(-((x - u) ** 2 + (y - v) ** 2) / 0.03))
                weigh.append(w)
                alike.append(w * math.exp(-((ml - nl) ** 2 + (ma - na) ** 2 + (mb - nb) ** 2) / 160.0))
            self.alike.append(alike)
            self.weigh.append(weigh)

    def travel(self, start, slack):
        """Cost of going from one patch to all others, paying for each change of color."""
        costs = [math.inf] * self.count
        costs[start], heap = 0.0, [(0.0, start)]
        while heap:
            cost, a = heapq.heappop(heap)
            if cost > costs[a] or cost > 40:
                continue
            for b, apart in self.around[a]:
                new = cost + max(0.0, apart - slack)
                if new < costs[b]:
                    costs[b] = new
                    heapq.heappush(heap, (new, b))
        return costs

    def guess(self, sharp, blurred):
        """How likely each patch is to be the subject, from 0 to 1, before looking at any hint.

        Something that belongs to the background usually goes on until the edge of the photo. The subject
        may touch the edge, but it is large compared with the piece of edge it takes (Zhu et al., 2014).
        """
        steps = sorted(apart for _l, _s, apart in self.edges.values())
        slack = steps[len(steps) // 5] if steps else 1.0
        self.spread = max(4.0, steps[len(steps) // 2]) if steps else 4.0
        behind, near = [], []
        for k in range(self.count):
            breathe()
            weights = [math.exp(-c * c / 200.0) if c < 40 else 0.0 for c in self.travel(k, slack)]
            area = sum(w * s for w, s in zip(weights, self.sizes))
            edge = sum(w * r for w, r in zip(weights, self.rim))
            behind.append(1.0 - math.exp(-((edge / math.sqrt(max(area, 1.0))) ** 2) / 2.0))
            near.append(weights)
        contrast = []
        for k in range(self.count):
            breathe()
            total = 0.0
            for j in range(self.count):
                away = (self.places[k][0] - self.places[j][0]) ** 2 + (self.places[k][1] - self.places[j][1]) ** 2
                total += behind[j] * self.sizes[j] * math.dist(self.means[k], self.means[j]) * math.exp(-away / 0.32)
            contrast.append(total)
        top = sorted(contrast)[int(self.count * 0.97)] or 1.0
        scores = []
        for k, (x, y) in enumerate(self.places):
            center = math.exp(-((x - 0.5) ** 2 + (y - 0.52) ** 2) / 0.14)
            score = min(1.0, contrast[k] / top) * (1.0 - behind[k]) * (0.35 + 0.65 * center)
            if sharp:                              # with a blurred background, focus says more than color
                # The less clear the blur, the less it can save what goes on until the edge of the photo.
                score += (sharp[k] * (0.6 + 0.4 * center) * (1.0 - behind[k] * (1.0 - blurred)) - score) * blurred
            scores.append(score)
        # Patches of the same thing share their score, so that a shirt with squares does not fall apart.
        for k, weights in enumerate(near):
            weights[k] += 2.0
        shared = [sum(w * s * z for w, s, z in zip(weights, scores, self.sizes)) / sum(w * z for w, z in zip(weights, self.sizes))
                  for weights in near]
        high = max(shared) or 1.0
        self.score = [min(1.0, s / high) for s in shared]
        self.behind, self.near = behind, near

    def of_cells(self, values):
        """Average of some values, one per cell, in each patch."""
        totals = [0.0] * self.count
        for k, v in zip(self.labels, values):
            totals[k] += v
        return [t / max(1, s) for t, s in zip(totals, self.sizes)]

    def marked(self, strokes):
        """Patches under some brush strokes, as (keep, leave). The last stroke wins where they cross."""
        width, height, side = self.width, self.height, max(self.width, self.height)
        cells = {}
        for stroke in strokes:
            r = max(0.8, stroke["size"] * side)
            points = [(x * width, y * height) for x, y in stroke["points"]]
            for (ax, ay), (bx, by) in zip(points, points[1:] or points):
                steps = max(1, math.ceil(math.dist((ax, ay), (bx, by)) / max(1.0, r / 2)))
                for n in range(steps + 1):
                    px, py = ax + (bx - ax) * n / steps, ay + (by - ay) * n / steps
                    for y in range(max(0, int(py - r)), min(height - 1, int(py + r)) + 1):
                        for x in range(max(0, int(px - r)), min(width - 1, int(px + r)) + 1):
                            if (x + 0.5 - px) ** 2 + (y + 0.5 - py) ** 2 <= r * r:
                                cells[y * width + x] = stroke["keep"]
        votes = {}
        for i, wanted in cells.items():
            entry = votes.setdefault(self.labels[i], [0, 0])
            entry[wanted] += 1
        # A patch that the brush only brushes past, at its very edge, was not meant.
        solid = {k: v for k, v in votes.items() if sum(v) >= min(4, 0.12 * self.sizes[k])}
        return {k for k, v in solid.items() if v[1] >= v[0]}, {k for k, v in solid.items() if v[1] < v[0]}

    def select(self, keep=(), leave=(), score=None, rounds=4, cut=None):
        """Which patches are the subject. keep and leave: patches the user marked. score: another first guess."""
        keep, leave, score = set(keep), set(leave), score or self.score
        cut = cut or max(0.28, otsu(sorted(score)))
        chosen = [s > cut for s in score]
        prior = [min(0.96, max(0.04, (s * s + 0.003) / (s * s + cut * cut + 0.003))) for s in score]
        for k in range(self.count) if keep or leave else ():
            wanted, unwanted = self.reach(k, keep, 0.006), self.reach(k, leave, 0.5)
            if k in keep or k not in leave and wanted > max(0.6, unwanted):
                chosen[k], prior[k] = True, max(prior[k], 0.7)
            elif k in leave or unwanted > max(0.6, wanted):
                chosen[k], prior[k] = False, min(prior[k], 0.3)
        for _again in range(rounds):
            if not any(chosen) or all(chosen):
                break
            inside = [k for k in range(self.count) if chosen[k]]
            outside = [k for k in range(self.count) if not chosen[k]]
            new = self.cut(self.costs(inside, outside, prior, keep, leave))
            if new == chosen:
                break
            chosen = new
        return self.fill(self.main_parts(chosen, keep), leave)

    def quick(self, keep, leave, size=0.5):
        """What was painted and what goes on from it, instead of the subject of the photo. size: from 0 to 1."""
        if not keep:
            return [False] * self.count
        far = 0.015 * 30 ** size
        score = [self.reach(k, keep, far) for k in range(self.count)]
        chosen = self.select(keep, leave, score, rounds=3, cut=0.35)
        # Only what is joined to a stroke: the same color somewhere else is another thing.
        result = [False] * self.count
        for group in self.groups(chosen):
            if any(k in keep for k in group):
                for k in group:
                    result[k] = True
        return result

    def reach(self, k, marks, distance):
        """How much some marks say about a patch: only through even color, and less the farther it is.

        A mark to remove reaches far, because a background is large. One to keep stays close: it is
        usually a hand or a shoe that was missing, next to something of a similar color.
        """
        near, (x, y) = self.near[k], self.places[k]
        return max((min(1.0, near[j]) * math.exp(-((x - self.places[j][0]) ** 2 + (y - self.places[j][1]) ** 2) / distance)
                    for j in marks), default=0.0)

    def groups(self, chosen):
        """Patches of the selection that touch each other, as lists."""
        seen, result = set(), []
        for start in range(self.count):
            if chosen[start] and start not in seen:
                seen.add(start)
                group = [start]
                for k in group:
                    for j, _apart in self.around[k]:
                        if chosen[j] and j not in seen:
                            seen.add(j)
                            group.append(j)
                result.append(group)
        return result

    def main_parts(self, chosen, keep):
        """Without the loose pieces that are small next to the subject, unless the user marked them."""
        groups = self.groups(chosen)
        worth = [sum(self.score[k] * self.sizes[k] for k in group) for group in groups]
        best, result = max(worth, default=0.0), [False] * self.count
        for group, value in zip(groups, worth):
            if value >= 0.15 * best or any(k in keep for k in group):
                for k in group:
                    result[k] = True
        return result

    def fill(self, chosen, leave):
        """Close the holes inside the subject, except those that look like the background seen through a gap."""
        chosen, seen = list(chosen), set()
        for start in range(self.count):
            if chosen[start] or start in seen:
                continue
            group, open_side = [start], False
            seen.add(start)
            for k in group:
                open_side = open_side or self.rim[k] > 0
                for j, _apart in self.around[k]:
                    if not chosen[j] and j not in seen:
                        seen.add(j)
                        group.append(j)
            if open_side or any(k in leave for k in group):
                continue
            rest = [j for j in range(self.count) if not chosen[j] and j not in group]
            subject = [j for j in range(self.count) if chosen[j]]
            behind, front = (sum(self.sizes[k] * sum(self.alike[k][j] for j in side) / (sum(self.weigh[k][j] for j in side) + 1e-6)
                                 for k in group) for side in (rest, subject))
            if behind < 4.0 * front or sum(self.sizes[k] for k in group) < 0.004 * self.width * self.height:
                for k in group:
                    chosen[k] = True
        return chosen

    def costs(self, inside, outside, prior, keep, leave):
        """For each patch, the price of calling it background and of calling it subject."""
        def likelihood(k, group, marked):
            alike, weigh = self.alike[k], self.weigh[k]
            total, weight = sum([alike[j] for j in group]), sum([weigh[j] for j in group])
            if k in group_sets[id(group)]:         # a patch is no evidence about itself
                total, weight = total - alike[k], weight - weigh[k]
            total += 5.0 * sum(alike[j] for j in marked)       # what the user marked counts six times
            weight += 5.0 * sum(weigh[j] for j in marked)
            return total / weight + 2e-3 if weight > 0 else 2e-3
        group_sets = {id(inside): set(inside), id(outside): set(outside)}
        result = []
        for k in range(self.count):
            breathe()
            if k in keep:
                result.append((1e6, 0.0))
            elif k in leave:
                result.append((0.0, 1e6))
            else:
                f, b = likelihood(k, inside, keep), likelihood(k, outside, leave)
                p = f / (f + b)
                size = math.sqrt(self.sizes[k])
                # A mark also speaks for what continues from it without a change of color.
                pull, push = 2.0 * self.reach(k, keep, 0.006), 3.0 * self.reach(k, leave, 0.5)
                result.append((size * (pull - math.log(max(1e-3, (1 - p) * (1 - prior[k]) ** 0.8))),
                               size * (push - math.log(max(1e-3, p * prior[k] ** 0.8)))))
        return result

    def cut(self, costs):
        """The cheapest border: few and strong edges, and each side with the colors that suit it (max-flow)."""
        source, sink = self.count, self.count + 1
        graph = [[] for _k in range(self.count + 2)]

        def link(a, b, there, back):
            graph[a].append([b, there, len(graph[b])])
            graph[b].append([a, back, len(graph[a]) - 1])
        for k, (as_background, as_subject) in enumerate(costs):
            common = min(as_background, as_subject)
            if as_background > common:
                link(source, k, as_background - common, 0.0)
            if as_subject > common:
                link(k, sink, as_subject - common, 0.0)
        for (a, b), (length, step, apart) in self.edges.items():
            change = max(apart, step) / self.spread
            weight = length * 1.6 * (0.06 + math.exp(-change * change / 1.6))
            link(a, b, weight, weight)
        while True:                                # Dinic
            depth, queue = {source: 0}, deque([source])
            while queue:
                a = queue.popleft()
                for b, room, _r in graph[a]:
                    if room > 1e-9 and b not in depth:
                        depth[b] = depth[a] + 1
                        queue.append(b)
            if sink not in depth:
                return [k in depth for k in range(self.count)]
            position = [0] * len(graph)
            while push_flow(graph, depth, position, source, sink):
                pass

    def cells(self, chosen):
        return [chosen[k] for k in self.labels]


def push_flow(graph, depth, position, source, sink):
    """One more path from source to sink, without recursion."""
    path, a = [], source
    while a != sink:
        found = False
        while position[a] < len(graph[a]):
            edge = graph[a][position[a]]
            if edge[1] > 1e-9 and depth.get(edge[0], -1) == depth[a] + 1:
                path.append((a, edge))
                a, found = edge[0], True
                break
            position[a] += 1
        if not found:
            if not path:
                return False
            a, _edge = path.pop()
            position[a] += 1
    flow = min(edge[1] for _a, edge in path)
    for _a, edge in path:
        edge[1] -= flow
        graph[edge[0]][edge[2]][1] += flow
    return True


def otsu(values):
    """The level that best splits some numbers between 0 and 1 in two groups."""
    counts = [0] * 64
    for v in values:
        counts[min(63, int(v * 64))] += 1
    total, all_sum = len(values), sum(i * c for i, c in enumerate(counts))
    best, level, low, low_sum = -1.0, 0.5, 0, 0
    for i, c in enumerate(counts):
        low, low_sum = low + c, low_sum + i * c
        if low == 0 or low == total:
            continue
        gap = low_sum / low - (all_sum - low_sum) / (total - low)
        if low * (total - low) * gap * gap > best:
            best, level = low * (total - low) * gap * gap, (i + 1) / 64
    return level


def painted(strokes, columns, rows):
    """What the strokes cover, with soft borders: one byte per cell."""
    result, side = bytearray(columns * rows), max(columns, rows)
    for stroke in strokes:
        breathe()
        radius, value = max(1.0, stroke["size"] * side), 255 if stroke["keep"] else 0
        points = [(x * columns, y * rows) for x, y in stroke["points"]]
        for (ax, ay), (bx, by) in zip(points, points[1:] or points):
            dx, dy = bx - ax, by - ay
            long = dx * dx + dy * dy or 1.0
            for y in range(max(0, int(min(ay, by) - radius - 1)), min(rows, int(max(ay, by) + radius + 2))):
                for x in range(max(0, int(min(ax, bx) - radius - 1)), min(columns, int(max(ax, bx) + radius + 2))):
                    t = min(1.0, max(0.0, ((x + 0.5 - ax) * dx + (y + 0.5 - ay) * dy) / long))
                    far = ((x + 0.5 - ax - t * dx) ** 2 + (y + 0.5 - ay - t * dy) ** 2) ** 0.5 - radius
                    if far < 0.5:
                        i, share = y * columns + x, min(1.0, 0.5 - far)
                        result[i] = max(result[i], round(255 * share)) if value else min(result[i], round(255 * (1 - share)))
    return bytes(result)


def enclosed(cells, columns, rows):
    """The same cells, and also those that they surround: to go around something is to paint it."""
    outside, todo = bytearray(columns * rows), []
    border = [y * columns + x for y in range(rows) for x in (0, columns - 1)] + [y * columns + x for x in range(columns) for y in (0, rows - 1)]
    for i in border:
        if not cells[i] and not outside[i]:
            outside[i] = 1
            todo.append(i)
    while todo:
        i = todo.pop()
        x = i % columns
        for j, ok in ((i - 1, x), (i + 1, x < columns - 1), (i - columns, i >= columns), (i + columns, i < columns * (rows - 1))):
            if ok and not cells[j] and not outside[j]:
                outside[j] = 1
                todo.append(j)
    return [not o for o in outside]

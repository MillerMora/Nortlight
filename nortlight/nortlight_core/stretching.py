# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Change the shape of a photo by stretching the areas that matter less. Pure Python, no GIMP imports.

Each column and each row of the photo gets its own size, so what is upright or level stays so (Panozzo, Weber and Sorkine,
"Robust image retargeting via axis-aligned deformation", 2012). What matters keeps its shape: its columns change as much
as its rows. The sizes are those that change the shapes least, with a total that fills the new size.
"""
from array import array
from operator import itemgetter

COLUMNS = ROWS = 36
LEAST, MOST = 0.22, 3.5                      # how much a column can change, against the average of all of them
EVEN = 0.02                                  # how much it is preferred that all change the same
SMOOTH = 0.25                                # and that each one changes like the ones beside it


def reduced(values, width, height, columns=COLUMNS, rows=ROWS, share=0.0):
    """A grid with the average of each cell. share: from 0 to 1, how much its largest value counts instead."""
    result = []
    for row in range(rows):
        top, bottom = row * height // rows, max(row * height // rows + 1, (row + 1) * height // rows)
        for column in range(columns):
            left, right = column * width // columns, max(column * width // columns + 1, (column + 1) * width // columns)
            cell = [v for y in range(top, bottom) for v in values[y * width + left:y * width + right]]
            result.append((1 - share) * sum(cell) / len(cell) + share * max(cell))
    return result


def detail(lights, width, height):
    """How much happens at each cell, from 0 to 1: a plain sky or a wall can be stretched, and a crowd cannot."""
    result = [0.0] * (width * height)
    for y in range(height - 1):
        for x in range(width - 1):
            i = y * width + x
            result[i] = abs(lights[i + 1] - lights[i]) + abs(lights[i + width] - lights[i])
    return [min(1.0, 4 * v) for v in result]


def solve_even(matrix, values):
    """The unknowns of a system whose matrix is the same across its diagonal: half of the work of any other."""
    n, rows, values = len(values), [row[i:] for i, row in enumerate(matrix)], list(values)
    for i in range(n - 1):
        first = rows[i]
        for j in range(i + 1, n):
            if first[j - i]:
                k = first[j - i] / first[0]
                rows[j] = [a - k * b for a, b in zip(rows[j], first[j - i:])]
                values[j] -= k * values[i]
    result = [0.0] * n
    for i in range(n - 1, -1, -1):
        result[i] = (values[i] - sum(a * b for a, b in zip(rows[i][1:], result[i + 1:]))) / rows[i][0]
    return result


def balanced(weights, across, down, columns=COLUMNS, rows=ROWS):
    """How much each column and each row changes: (columns, rows), with averages across and down.

    weights: how much the shape of each cell matters."""
    count = columns + rows
    matrix, values = [[0.0] * (count + 2) for _i in range(count + 2)], [0.0] * (count + 2)
    each = 1.0 / rows                        # so that the numbers do not depend on how fine the grid is
    for row in range(rows):
        for column in range(columns):
            w, j = weights[row * columns + column] * each, columns + row
            matrix[column][column] += w
            matrix[j][j] += w
            matrix[column][j] -= w
            matrix[j][column] -= w
    for start, long, wanted in ((0, columns, across), (columns, rows, down)):
        for i in range(start, start + long):
            matrix[i][i] += EVEN
            values[i] += EVEN * wanted
            if i > start:
                matrix[i][i] += SMOOTH
                matrix[i - 1][i - 1] += SMOOTH
                matrix[i][i - 1] -= SMOOTH
                matrix[i - 1][i] -= SMOOTH
    for k, (start, long, wanted) in enumerate(((0, columns, across), (columns, rows, down))):
        for i in range(start, start + long):
            matrix[count + k][i] = matrix[i][count + k] = 1.0
        values[count + k] = long * wanted
    limits = [(LEAST * wanted, MOST * wanted) for wanted, long in ((across, columns), (down, rows)) for _i in range(long)]
    fixed = {}
    while True:                              # the ones that go out of the limits stay there, and the rest is found again
        free = [i for i in range(count) if i not in fixed] + [count, count + 1]
        found = solve_even([[matrix[i][j] for j in free] for i in free], [values[i] - sum(matrix[i][j] * v for j, v in fixed.items()) for i in free])
        result = dict(zip(free, found))
        out = {i: min(max(result[i], limits[i][0]), limits[i][1]) for i in free[:-2] if not limits[i][0] <= result[i] <= limits[i][1]}
        if not out:
            break
        fixed.update(out)
    every = [fixed.get(i, result.get(i)) for i in range(count)]
    return every[:columns], every[columns:]


def shape(across, down):
    """How far from its shape a cell is: 0 nothing, 1 twice as wide or as tall."""
    return max(across, down) / max(1e-6, min(across, down)) - 1


def sizes(weights, across, down, columns=COLUMNS, rows=ROWS, turns=6):
    """How much each column and each row changes, without leaving any part of what matters worse than the rest of it.

    With the average alone, a large body would keep its shape at the expense of its small head."""
    strongest = max(weights) or 1.0
    matters = [(i % columns, i // columns, w / strongest) for i, w in enumerate(weights) if w > 0.5 * strongest]
    now, best, least = list(weights), None, None
    for _turn in range(turns):
        found = balanced(now, across, down, columns, rows)
        worst = [shape(found[0][x], found[1][y]) * w for x, y, w in matters]
        if best is None or max(worst) < least:
            best, least = found, max(worst)
        if least < 0.1:
            break
        for (x, y, _w), v in zip(matters, worst):            # what came out worse counts more the next time
            now[y * columns + x] *= 0.5 + 2.5 * v / max(worst)
    # It can never be worse than changing everything the same.
    limit, part = shape(across, down), 1.0
    if least > limit:
        low, high = 0.0, 1.0
        for _step in range(12):
            part = (low + high) / 2
            worst = max(shape(across + part * (best[0][x] - across), down + part * (best[1][y] - down)) * w for x, y, w in matters)
            low, high = (part, high) if worst <= limit else (low, part)
        part = low
    return [across + part * (v - across) for v in best[0]], [down + part * (v - down) for v in best[1]]


def places(changes, count):
    """Where count + 1 points of the new side, all at the same distance, come from in the old one. Both go from 0 to 1.

    The change goes from each column to the next one little by little, so nothing shows where one ends."""
    fine, n = 8, len(changes)
    speeds = []
    for i in range(n * fine):
        x = (i + 0.5) / fine - 0.5
        low = min(n - 1, max(0, int(x // 1)))
        high, t = min(n - 1, low + 1), min(1.0, max(0.0, x - low))
        speeds.append(changes[low] * (1 - t) + changes[high] * t)
    total, ends = sum(speeds), [0.0]
    for v in speeds:
        ends.append(ends[-1] + v / total)
    result, k = [], 0
    for i in range(count + 1):
        wanted = i / count
        while k < len(speeds) - 1 and ends[k + 1] < wanted:
            k += 1
        result.append(min(1.0, max(0.0, (k + (wanted - ends[k]) / (ends[k + 1] - ends[k])) / len(speeds))))
    return result


class Quick:
    """The picture with its new shape at once, for a preview: each pixel is one of the photo, without mixing any."""

    def __init__(self, pixels, width, height):
        """pixels: three bytes for each one."""
        data = bytearray(b"\xff") * (4 * width * height)
        for c in range(3):
            data[c::4] = pixels[c::3]
        whole = array("I", bytes(data))
        self.size, self.rows = (width, height), [whole[y * width:(y + 1) * width] for y in range(height)]

    def picture(self, across, down, width, height):
        """Four bytes for each pixel of a picture of that size."""
        (w, h), columns, rows = self.size, places(across, width), places(down, height)
        pick = itemgetter(*[min(w - 1, int((a + b) / 2 * w)) for a, b in zip(columns, columns[1:])])
        made = {}
        result = []
        for a, b in zip(rows, rows[1:]):
            y = min(h - 1, int((a + b) / 2 * h))
            if y not in made:
                made[y] = array("I", pick(self.rows[y])).tobytes()
            result.append(made[y])
        return b"".join(result)


def bent(weights, across, down, columns=COLUMNS, rows=ROWS):
    """How much the shape of what matters changed after all: 0 nothing, 1 twice as wide or as tall."""
    total = sum(weights[row * columns + column] for row in range(rows) for column in range(columns)) or 1e-9
    return sum(weights[row * columns + column] * shape(across[column], down[row])
               for row in range(rows) for column in range(columns)) / total

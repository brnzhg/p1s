"""How easily a sliced part tips over while printing, estimated from its G-code.

The printed part (without supports) is treated as resting on the outline of
everything touching the bed. The tip angle is how far it leans before its
centre of mass passes the edge of that outline. It is optimistic when supports
make up most of the base, because parts break away from them.
"""

import math
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass

STEADY_DEGREES = 20.0
"""Below this, warn. A 74 mm part at 10 degrees fell over 80% of the way up."""

_WORD = re.compile(r"([XYE])(-?\d*\.?\d+)")
Point = tuple[float, float]


@dataclass(frozen=True)
class Stability:
    height_mm: float
    base_mm: tuple[float, float]
    tip_angle: float

    @property
    def steady(self) -> bool:
        return self.tip_angle >= STEADY_DEGREES

    def summary(self) -> dict[str, object]:
        return {**asdict(self), "steady": self.steady}


def hull(points: Iterable[Point]) -> list[Point]:
    """Convex hull, counter-clockwise."""
    ordered = sorted(set(points))
    if len(ordered) < 3:
        return ordered

    def half(sequence: Iterable[Point]) -> list[Point]:
        chain: list[Point] = []
        for p in sequence:
            while len(chain) > 1 and (
                (chain[-1][0] - chain[-2][0]) * (p[1] - chain[-2][1])
                - (chain[-1][1] - chain[-2][1]) * (p[0] - chain[-2][0])
            ) <= 0:
                chain.pop()
            chain.append(p)
        return chain[:-1]

    return half(ordered) + half(reversed(ordered))


def edge_distance(point: Point, outline: list[Point]) -> float:
    """Distance from ``point`` to the nearest edge line; negative when outside."""
    if len(outline) < 3:
        return 0.0
    distances = []
    for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1], strict=True):
        cross = (bx - ax) * (point[1] - ay) - (by - ay) * (point[0] - ax)
        distances.append(cross / math.hypot(bx - ax, by - ay))
    return min(distances)


def measure(gcode: Iterable[str]) -> Stability | None:
    """Read Bambu Studio G-code (relative extrusion); None if it prints nothing."""
    feature, x, y, z, first = "Custom", 0.0, 0.0, 0.0, None
    base: set[Point] = set()
    weight = mx = my = mz = height = 0.0
    for line in gcode:
        if line.startswith("; FEATURE:"):
            feature = line[10:].strip()
        elif line.startswith("; Z_HEIGHT:"):
            z = float(line[11:])
        elif line[:3] in ("G1 ", "G2 ", "G3 "):
            words = {k: float(v) for k, v in _WORD.findall(line.split(";")[0])}
            nx, ny, e = words.get("X", x), words.get("Y", y), words.get("E", 0.0)
            if e > 0 and (nx, ny) != (x, y) and feature != "Custom":
                first = z if first is None else first
                if z <= first + 1e-6:
                    base.update([(round(x, 2), round(y, 2)), (round(nx, 2), round(ny, 2))])
                if not feature.startswith("Support") and feature not in ("Brim", "Skirt"):
                    weight += e
                    mx, my, mz = mx + e * (x + nx) / 2, my + e * (y + ny) / 2, mz + e * z
                    height = max(height, z)
            x, y = nx, ny
    if not weight or not base:
        return None
    outline = hull(base)
    margin = edge_distance((mx / weight, my / weight), outline)
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    return Stability(
        height_mm=round(height, 1),
        base_mm=(round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)),
        tip_angle=round(math.degrees(math.atan2(margin, mz / weight)), 1),
    )

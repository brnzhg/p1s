"""Rotate binary STL files, so a part can be printed in another orientation than it was modelled."""

import math
import struct
from pathlib import Path

Matrix = tuple[tuple[float, float, float], ...]


def rotation(x: float, y: float, z: float) -> Matrix:
    """Degrees about the fixed X, then Y, then Z axis."""
    (ca, sa), (cb, sb), (cc, sc) = (
        (math.cos(math.radians(v)), math.sin(math.radians(v))) for v in (x, y, z)
    )
    return (
        (cb * cc, sa * sb * cc - ca * sc, ca * sb * cc + sa * sc),
        (cb * sc, sa * sb * sc + ca * cc, ca * sb * sc - sa * cc),
        (-sb, sa * cb, ca * cb),
    )


def rotate(source: Path, target: Path, angles: tuple[float, float, float]) -> None:
    data = bytearray(source.read_bytes())
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else -1
    if len(data) != 84 + 50 * count:
        raise ValueError(f"Can only rotate binary STL files, and {source} is not one")
    m = rotation(*angles)
    facet = struct.Struct("<12f")
    for at in range(84, len(data), 50):
        v = facet.unpack_from(data, at)
        facet.pack_into(data, at, *(
            row[0] * v[i] + row[1] * v[i + 1] + row[2] * v[i + 2]
            for i in range(0, 12, 3) for row in m
        ))
    target.write_bytes(data)

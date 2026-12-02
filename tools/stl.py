"""Read STL surfaces (binary or ASCII) into shared points and triangles.

read(data) returns (points, triangles): points as [x, y, z] lists in order
of first use, triangles as a flat list of point indices, three per facet.
Corners with exactly the same coordinates become one point, so the surface
can be painted and smoothed across facets. Facets that collapse to a line
or a point are left out. Facet normals in the file are ignored; the corner
order (counter-clockwise seen from outside) gives the orientation.
"""
import re
import struct

_VERTEX = re.compile(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)")


def _corners(data):
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if len(data) == 84 + 50 * n:
            for f in range(n):
                v = struct.unpack_from("<9f", data, 84 + 50 * f + 12)
                yield v[0:3], v[3:6], v[6:9]
            return
    if not data.lstrip().startswith(b"solid"):
        raise ValueError("not an STL file (neither binary nor ASCII)")
    corners = [tuple(float(x) for x in m.groups()) for m in _VERTEX.finditer(data)]
    if len(corners) % 3:
        raise ValueError("ASCII STL: number of vertices is not a multiple of 3")
    for i in range(0, len(corners), 3):
        yield corners[i], corners[i + 1], corners[i + 2]


def read(data):
    index, points, triangles = {}, [], []
    try:
        for facet in _corners(data):
            ids = []
            for c in facet:
                if c not in index:
                    index[c] = len(points)
                    points.append(list(c))
                ids.append(index[c])
            if len(set(ids)) == 3:
                triangles += ids
    except (struct.error, ValueError) as e:
        raise ValueError("cannot read STL: %s" % e)
    if not triangles:
        raise ValueError("STL has no triangles")
    if any(x != x or abs(x) == float("inf") for p in points for x in p):
        raise ValueError("STL has coordinates that are not finite numbers")
    return points, triangles

"""Generate config/grafana/maps/borders-dashed.geojson: country outlines cut
into short dashes, for the dashed borders on the map. Grafana's GeoJSON
style draws only solid lines, so the dashes are in the data.

Source: Natural Earth 1:10m admin 0 countries, Ukrainian point of view
(public domain), https://github.com/nvkelso/natural-earth-vector, file
geojson/ne_10m_admin_0_countries_ukr.geojson. Crimea is part of Ukraine, as
in Grafana's own country map. The outlines are simplified to about the
1:110m scale, and islands shorter than ISLAND are left out.

    python3 tools/borders.py path/to/ne_10m_admin_0_countries_ukr.geojson
"""
import json
import math
import pathlib
import sys

DASH = 0.8  # degrees along the outline
GAP = 0.6
TOLERANCE = 0.1  # simplification, degrees
ISLAND = 2.0  # rings shorter than this (degrees) are left out
OUT = pathlib.Path(__file__).resolve().parent.parent / "config" / "grafana" / "maps" / "borders-dashed.geojson"


def length(ring):
    return sum(math.hypot(x2 - x1, y2 - y1) for (x1, y1), (x2, y2) in zip(ring, ring[1:]))


def simplify(points, tol):
    """Douglas-Peucker, iterative."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = points[a], points[b]
        dx, dy = x2 - x1, y2 - y1
        norm = math.hypot(dx, dy)
        best, idx = 0.0, None
        for i in range(a + 1, b):
            x, y = points[i]
            d = abs(dy * (x - x1) - dx * (y - y1)) / norm if norm else math.hypot(x - x1, y - y1)
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(points, keep) if k]


def dashes(ring):
    """Cut one closed ring into [start, ..., end] pieces DASH long, GAP apart."""
    out, cur, on, left = [], [ring[0]], True, DASH
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        seg = math.hypot(x2 - x1, y2 - y1)
        pos = 0.0
        while seg - pos > left:
            pos += left
            t = pos / seg
            p = [x1 + (x2 - x1) * t, y1 + (y2 - y1) * t]
            if on:
                cur.append(p)
                out.append(cur)
            cur = [p]
            on = not on
            left = DASH if on else GAP
        left -= seg - pos
        if on:
            cur.append([x2, y2])
    if on and len(cur) > 1:
        out.append(cur)
    return out


def main(src):
    data = json.loads(pathlib.Path(src).read_text())
    lines = []
    for f in data["features"]:
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        for poly in polys:
            for ring in poly:
                if length(ring) < ISLAND:
                    continue
                ring = simplify(ring, TOLERANCE)
                for d in dashes(ring):
                    lines.append([[round(x, 2), round(y, 2)] for x, y in d])
    out = {"type": "FeatureCollection", "features": [{
        "type": "Feature",
        "properties": {"source": "Natural Earth 1:10m admin 0 countries, Ukrainian point of view, simplified; public domain"},
        "geometry": {"type": "MultiLineString", "coordinates": lines}}]}
    OUT.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    print(f"{len(lines)} dashes, {OUT.stat().st_size // 1024} KiB")


if __name__ == "__main__":
    main(sys.argv[1])

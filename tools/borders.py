"""Generate config/grafana/maps/borders-dashed.geojson: country outlines cut
into short dashes, for the dashed borders on the map. Grafana's GeoJSON
style draws only solid lines, so the dashes are in the data.

Source: Natural Earth 1:110m admin 0 countries (public domain),
https://github.com/nvkelso/natural-earth-vector

    python3 tools/borders.py path/to/ne_110m_admin_0_countries.geojson
"""
import json
import math
import pathlib
import sys

DASH = 0.8  # degrees along the outline
GAP = 0.6
OUT = pathlib.Path(__file__).resolve().parent.parent / "config" / "grafana" / "maps" / "borders-dashed.geojson"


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
                for d in dashes(ring):
                    lines.append([[round(x, 2), round(y, 2)] for x, y in d])
    out = {"type": "FeatureCollection", "features": [{
        "type": "Feature",
        "properties": {"source": "Natural Earth 1:110m admin 0 countries, public domain"},
        "geometry": {"type": "MultiLineString", "coordinates": lines}}]}
    OUT.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    print(f"{len(lines)} dashes, {OUT.stat().st_size // 1024} KiB")


if __name__ == "__main__":
    main(sys.argv[1])

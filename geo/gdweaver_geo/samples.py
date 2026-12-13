"""Synthetic sample data: a small made-up town on a hill, as an .osm file and an .hgt tile.

For tests and first runs without downloading anything. The places and names are invented."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .dem import write_hgt
from .project import LocalFrame

ORIGIN = (45.5, 6.5)          # inside the N45E006 tile


def hill(side: int = 1201, peak: float = 900.0, base: float = 400.0) -> np.ndarray:
    """A smooth hill (about 1.5 km wide) whose top is 0.01° (1.1 km) north of ORIGIN, so the
    sample town sits on its southern slope: heights in metres, row 0 north."""
    y, x = np.mgrid[0:side, 0:side] / (side - 1)
    r2 = (x - 0.5) ** 2 + (y - 0.49) ** 2
    return base + (peak - base) * np.exp(-r2 / (2 * 0.01 ** 2))


def write_sample(folder: str | Path) -> tuple[Path, Path]:
    """Write sample.osm (8 buildings, 3 roads around ORIGIN) and N45E006.hgt into folder."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    hgt = write_hgt(folder / "N45E006.hgt", hill())
    frame = LocalFrame(*ORIGIN)
    nodes: list[str] = []
    ways: list[str] = []
    nid = [0]

    def node(x: float, z: float) -> int:
        nid[0] += 1
        lat, lon = frame.to_geo(x, z)
        nodes.append(f'  <node id="{nid[0]}" lat="{float(lat):.8f}" lon="{float(lon):.8f}"/>')
        return nid[0]

    wid = 1000

    def way(refs: list[int], tags: dict[str, str]) -> None:
        nonlocal wid
        wid += 1
        body = "".join(f'<nd ref="{r}"/>' for r in refs) + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
        ways.append(f'  <way id="{wid}">{body}</way>')

    # buildings: rectangles, an L shape, one tagged in feet, one with levels, one untagged height
    specs = [((-60, -40), (20, 12), {"building": "yes", "height": "9"}),
             ((-20, -40), (16, 16), {"building": "house", "building:levels": "2"}),
             ((20, -40), (30, 14), {"building": "commercial", "height": "40 ft"}),
             ((-60, 30), (14, 20), {"building": "yes"}),
             ((40, 30), (24, 24), {"building": "church", "height": "22 m"})]
    for (cx, cz), (w, d), tags in specs:
        ring = [node(cx - w / 2, cz - d / 2), node(cx + w / 2, cz - d / 2),
                node(cx + w / 2, cz + d / 2), node(cx - w / 2, cz + d / 2)]
        if len(ways) % 2:
            ring = ring[::-1]                                    # both windings occur in OSM
        way(ring + [ring[0]], tags)
    lshape = [(0, 20), (20, 20), (20, 30), (10, 30), (10, 45), (0, 45)]
    ring = [node(x - 10, z) for x, z in lshape]
    way(ring + [ring[0]], {"building": "yes", "height": "7"})
    tiny = [node(80, 80), node(80.5, 80), node(80.5, 80.5)]
    way(tiny + [tiny[0]], {"building": "shed"})                   # under 1 m²: skipped
    bow = [node(-80, 60), node(-60, 75), node(-60, 60), node(-80, 70)]     # lobes of unequal area
    way(bow + [bow[0]], {"building": "yes"})                     # self-intersecting: skipped
    # roads
    main = [node(x, 0) for x in range(-100, 101, 25)]
    way(main, {"highway": "primary", "name": "Main Street"})
    side = [node(0, z) for z in (-100, -60, -20, 0)]
    way(side, {"highway": "residential"})
    bend = [node(-100, 80), node(-40, 70), node(0, 90), node(60, 60)]
    way(bend, {"highway": "track"})
    lat0, lon0 = frame.to_geo(-120, 120)
    lat1, lon1 = frame.to_geo(120, -120)
    osm = folder / "sample.osm"
    osm.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<osm version="0.6" generator="gdweaver-geo sample">\n'
                   f'  <bounds minlat="{float(lat0):.8f}" minlon="{float(lon0):.8f}" maxlat="{float(lat1):.8f}" maxlon="{float(lon1):.8f}"/>\n'
                   + "\n".join(nodes + ways)
                   + '\n  <relation id="9"><member type="way" ref="1001" role="outer"/><tag k="type" v="multipolygon"/><tag k="building" v="yes"/></relation>\n</osm>\n')
    return osm, hgt

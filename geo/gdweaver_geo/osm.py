"""OpenStreetMap XML (.osm) files: buildings and roads, with the standard library only.

Reads a local file such as an export from openstreetmap.org or a Overpass "out meta" result
saved as XML. Nothing is downloaded. Supported: closed ways tagged building=* (outer rings
only; multipolygon relations are skipped and counted), ways tagged highway=* as centre lines.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

LEVEL_HEIGHT = 3.0       # metres per building:levels when no height tag is given

# Carriageway widths in metres by highway class (typical values, overridable).
ROAD_WIDTHS = {
    "motorway": 14.0, "trunk": 12.0, "primary": 10.0, "secondary": 8.0, "tertiary": 7.0,
    "residential": 6.0, "unclassified": 5.5, "service": 4.0, "living_street": 5.0,
    "pedestrian": 4.0, "track": 3.0, "footway": 2.0, "path": 1.5, "cycleway": 2.0, "steps": 2.0,
}


@dataclass
class Building:
    id: int
    ring: list[tuple[float, float]]          # (lat, lon), closed ring without the repeated end
    height: float | None                     # metres, from height / building:levels, else None
    tags: dict[str, str] = field(default_factory=dict)


@dataclass
class Road:
    id: int
    points: list[tuple[float, float]]        # (lat, lon) centre line
    kind: str                                # the highway=* value
    width: float
    tags: dict[str, str] = field(default_factory=dict)


@dataclass
class OsmData:
    buildings: list[Building]
    roads: list[Road]
    bounds: tuple[float, float, float, float] | None     # (min_lat, min_lon, max_lat, max_lon)
    skipped: dict[str, int]                              # reason -> count

    def bbox(self) -> tuple[float, float, float, float]:
        """The file's <bounds>, or the extent of everything read: (min_lat, west, max_lat,
        east). Longitudes take the shortest span, so an area across the antimeridian has
        west > east (as in GeoJSON), not a span of nearly 360 degrees."""
        if self.bounds:
            return self.bounds
        pts = [p for b in self.buildings for p in b.ring] + [p for r in self.roads for p in r.points]
        if not pts:
            raise ValueError("no buildings or roads, and the file has no <bounds>")
        lats, lons = zip(*pts)
        west, east = lon_span(lons)
        return min(lats), west, max(lats), east


def lon_span(lons: "Iterable[float]") -> tuple[float, float]:
    """(west, east) of the shortest longitude interval holding every value, in -180..180.
    west > east when the interval crosses the antimeridian."""
    s = sorted({(float(x) + 180.0) % 360.0 - 180.0 for x in lons})
    if not s:
        raise ValueError("no longitudes")
    # the widest gap between neighbours (the wrap-around gap included) is outside the area
    gap, i = max([(s[k + 1] - s[k], k) for k in range(len(s) - 1)] + [(s[0] + 360.0 - s[-1], len(s) - 1)])
    if i == len(s) - 1:
        return s[0], s[-1]
    return s[i + 1], s[i]


def bbox_center(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    """(lat, lon) centre of a bbox from OsmData.bbox(), across the antimeridian too."""
    min_lat, west, max_lat, east = bbox
    width = (east - west) % 360.0
    lon = (west + width / 2 + 180.0) % 360.0 - 180.0
    return (min_lat + max_lat) / 2, lon


_NUM = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(m|ft|')?\s*$")


def parse_height(text: str | None) -> float | None:
    """'12', '12.5 m', "40'", '30 ft' -> metres; anything else -> None."""
    if not text:
        return None
    m = _NUM.match(text)
    if not m:
        return None
    v = float(m.group(1))
    return v * 0.3048 if m.group(2) in ("ft", "'") else v


def building_height(tags: dict[str, str]) -> float | None:
    h = parse_height(tags.get("height")) or parse_height(tags.get("building:height"))
    if h:
        return h
    lv = tags.get("building:levels")
    try:
        levels = float(lv) if lv else 0.0
    except ValueError:
        return None
    return levels * LEVEL_HEIGHT if levels > 0 else None     # 0 or negative: unknown height


def road_width(tags: dict[str, str]) -> float:
    w = parse_height(tags.get("width"))
    if w:
        return w
    lanes = tags.get("lanes")
    if lanes and lanes.isdigit():
        return 3.25 * int(lanes)
    return ROAD_WIDTHS.get(tags.get("highway", ""), 5.0)


def load_osm(path: str | Path) -> OsmData:
    """Parse an .osm XML file into buildings and roads (lat/lon, metres for sizes)."""
    nodes: dict[int, tuple[float, float]] = {}
    buildings: list[Building] = []
    roads: list[Road] = []
    skipped: dict[str, int] = {}
    bounds = None

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    for _, el in ET.iterparse(str(path), events=("end",)):
        tag = el.tag
        if tag == "bounds":
            bounds = (float(el.get("minlat")), float(el.get("minlon")),
                      float(el.get("maxlat")), float(el.get("maxlon")))
        elif tag == "node":
            lat, lon = el.get("lat"), el.get("lon")
            if lat is None or lon is None:     # deleted nodes in history files (visible="false")
                skip("node without coordinates")
            else:
                nodes[int(el.get("id"))] = (float(lat), float(lon))
            el.clear()
        elif tag == "way":
            tags = {t.get("k"): t.get("v") for t in el.findall("tag")}
            refs = [int(n.get("ref")) for n in el.findall("nd")]
            wid = int(el.get("id"))
            if "building" in tags and tags["building"] != "no":
                if len(refs) < 4 or refs[0] != refs[-1]:
                    skip("building way that is not a closed ring")
                elif any(r not in nodes for r in refs):
                    skip("building with nodes outside the file")
                else:
                    buildings.append(Building(wid, [nodes[r] for r in refs[:-1]], building_height(tags), tags))
            elif "highway" in tags:
                pts = [nodes[r] for r in refs if r in nodes]
                if len(pts) < 2:
                    skip("road with fewer than 2 nodes in the file")
                elif tags.get("area") == "yes":
                    skip("highway area")
                else:
                    if len(pts) < len(refs):
                        skip("road clipped at the file's edge")
                    roads.append(Road(wid, pts, tags["highway"], road_width(tags), tags))
            el.clear()
        elif tag == "relation":
            rtags = {t.get("k"): t.get("v") for t in el.findall("tag")}
            if "building" in rtags or rtags.get("type") == "multipolygon":
                skip("multipolygon relation (not supported)")
            el.clear()
    return OsmData(buildings, roads, bounds, skipped)

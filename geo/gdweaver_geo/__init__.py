"""GDWeaver Geo (prototype): real places as Godot scenes, from local OpenStreetMap and
elevation files. Terrain from SRTM .hgt tiles (or any numpy grid), buildings extruded from their
footprints, roads draped on the terrain. Nothing is downloaded; no GIS library is needed.

A separate package from gdweaver: the core does not depend on it. See README.md."""
from __future__ import annotations

from .build import GeoReport, GeoScene, build_scene, building_mesh_data, ground_height, road_mesh_data, triangulate
from .dem import Elevation, from_array, read_hgt, write_hgt
from .osm import Building, OsmData, Road, bbox_center, load_osm, lon_span
from .project import LocalFrame, haversine

__version__ = "0.1.0a1"

__all__ = [
    "build_scene", "GeoScene", "GeoReport", "load_osm", "OsmData", "lon_span", "bbox_center", "Building", "Road",
    "read_hgt", "write_hgt", "from_array", "Elevation", "LocalFrame", "haversine",
    "ground_height", "building_mesh_data", "road_mesh_data", "triangulate",
]

"""Geographic coordinates to a local metric frame for Godot.

Godot's frame here: +X east, +Y up, -Z north (Godot's forward), metres. The projection is a
local tangent plane at an origin (an equirectangular projection with the WGS84 radii of
curvature at the origin's latitude): within a few kilometres of the origin it is good to well
under a metre, which is what a game scene of a town or a valley needs. It is not a survey
projection: areas tens of kilometres across distort, and a warning in the docs says so.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

A = 6378137.0                 # WGS84 semi-major axis, metres
F = 1 / 298.257223563
E2 = F * (2 - F)


@dataclass(frozen=True)
class LocalFrame:
    """A local east/north frame in metres around (lat0, lon0), mapped to Godot X/Z."""
    lat0: float
    lon0: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.lat0) and math.isfinite(self.lon0)):
            raise ValueError(f"LocalFrame origin must be finite, got ({self.lat0}, {self.lon0})")
        if not -89.0 <= self.lat0 <= 89.0:
            # east-west metres per degree go to zero at the poles: a flat local frame can't work
            raise ValueError(f"LocalFrame latitude {self.lat0} is too close to a pole (|lat| <= 89)")
        if not -180.0 <= self.lon0 <= 180.0:
            raise ValueError(f"LocalFrame longitude {self.lon0} is outside -180..180")

    @property
    def _radii(self) -> tuple[float, float]:
        phi = math.radians(self.lat0)
        s = math.sin(phi)
        w = math.sqrt(1 - E2 * s * s)
        n = A / w                          # prime vertical radius
        m = A * (1 - E2) / (w ** 3)        # meridional radius
        return m, n * math.cos(phi)

    def to_local(self, lat: np.ndarray | float, lon: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
        """(lat, lon) degrees -> (x, z) metres: x east, z = -north."""
        m, nc = self._radii
        north = np.radians(np.asarray(lat, dtype=np.float64) - self.lat0) * m
        # wrap to -180..180 so points across the antimeridian stay next to the origin
        dlon = (np.asarray(lon, dtype=np.float64) - self.lon0 + 180.0) % 360.0 - 180.0
        east = np.radians(dlon) * nc
        return east, -north

    def to_geo(self, x: np.ndarray | float, z: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
        """(x, z) metres -> (lat, lon) degrees. The inverse of to_local()."""
        m, nc = self._radii
        lat = self.lat0 + np.degrees(-np.asarray(z, dtype=np.float64) / m)
        lon = self.lon0 + np.degrees(np.asarray(x, dtype=np.float64) / nc)
        lon = (lon + 180.0) % 360.0 - 180.0
        return lat, lon


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres on a sphere of the WGS84 mean radius (for checks)."""
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))

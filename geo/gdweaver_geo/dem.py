"""Elevation models: SRTM .hgt tiles, or any numpy grid with its geographic extent.

An Elevation is a regular lat/lon grid of heights in metres with bilinear sampling. read_hgt
reads the SRTM/NASADEM .hgt format (big-endian int16, 1201x1201 or 3601x3601, row 0 at the
north edge, named for its south-west corner). Voids (-32768) are filled from the nearest valid
neighbours along each row and reported, not silently zeroed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

VOID = -32768


@dataclass
class Elevation:
    """heights[row, col]: row 0 at max_lat (north), col 0 at min_lon (west); grid-registered."""
    heights: np.ndarray
    min_lat: float
    min_lon: float
    max_lat: float
    max_lon: float
    voids_filled: int = 0

    def sample(self, lat: np.ndarray | float, lon: np.ndarray | float) -> np.ndarray:
        """Bilinear height at (lat, lon) degrees. Points outside the grid raise ValueError."""
        lat = np.asarray(lat, dtype=np.float64)
        lon = np.asarray(lon, dtype=np.float64)
        rows, cols = self.heights.shape
        eps = 1e-9
        if (np.any(lat < self.min_lat - eps) or np.any(lat > self.max_lat + eps)
                or np.any(lon < self.min_lon - eps) or np.any(lon > self.max_lon + eps)):
            raise ValueError(f"points outside the elevation grid ({self.min_lat}..{self.max_lat}, "
                             f"{self.min_lon}..{self.max_lon})")
        r = (self.max_lat - lat) / (self.max_lat - self.min_lat) * (rows - 1)
        c = (lon - self.min_lon) / (self.max_lon - self.min_lon) * (cols - 1)
        r = np.clip(r, 0, rows - 1)
        c = np.clip(c, 0, cols - 1)
        r0 = np.minimum(np.floor(r).astype(int), rows - 2)
        c0 = np.minimum(np.floor(c).astype(int), cols - 2)
        fr, fc = r - r0, c - c0
        h = self.heights
        top = h[r0, c0] * (1 - fc) + h[r0, c0 + 1] * fc
        bot = h[r0 + 1, c0] * (1 - fc) + h[r0 + 1, c0 + 1] * fc
        return top * (1 - fr) + bot * fr


_HGT_NAME = re.compile(r"^([NS])(\d{2})([EW])(\d{3})", re.IGNORECASE)


def read_hgt(path: str | Path) -> Elevation:
    """An SRTM .hgt tile. Its name gives the south-west corner (N45E006.hgt: 45N 6E)."""
    path = Path(path)
    m = _HGT_NAME.match(path.name)
    if not m:
        raise ValueError(f"{path.name}: .hgt files are named for their south-west corner, like N45E006.hgt")
    lat = int(m.group(2)) * (1 if m.group(1).upper() == "N" else -1)
    lon = int(m.group(4)) * (1 if m.group(3).upper() == "E" else -1)
    raw = np.fromfile(path, dtype=">i2")
    side = int(round(raw.size ** 0.5))
    if side * side != raw.size or side not in (1201, 3601):
        raise ValueError(f"{path.name}: {raw.size} samples is not a 1201x1201 or 3601x3601 tile")
    h = raw.reshape(side, side).astype(np.float64)
    voids = int(np.count_nonzero(raw == VOID))
    if voids:
        h = _fill_voids(h, raw.reshape(side, side) == VOID)
    return Elevation(h, lat, lon, lat + 1, lon + 1, voids)


def _fill_voids(h: np.ndarray, void: np.ndarray) -> np.ndarray:
    if void.all():
        raise ValueError("the tile has no valid samples")
    out = h.copy()
    idx = np.arange(h.shape[1])
    for r in range(h.shape[0]):
        v = void[r]
        if v.any():
            ok = ~v
            if ok.any():
                out[r, v] = np.interp(idx[v], idx[ok], h[r, ok])
            else:
                out[r, v] = np.nan
    if np.isnan(out).any():               # whole rows void: fill from columns
        for c in range(h.shape[1]):
            col = out[:, c]
            bad = np.isnan(col)
            if bad.any():
                good = ~bad
                out[bad, c] = np.interp(np.flatnonzero(bad), np.flatnonzero(good), col[good])
    return out


def from_array(heights: np.ndarray, min_lat: float, min_lon: float, max_lat: float, max_lon: float) -> Elevation:
    """An Elevation from your own grid (row 0 north). For GeoTIFFs, read them with a GIS library
    of your choice and pass the array and its bounds here: gdweaver-geo does not depend on one."""
    h = np.asarray(heights, dtype=np.float64)
    if h.ndim != 2 or min(h.shape) < 2:
        raise ValueError(f"heights must be a 2-D grid of at least 2x2, got {h.shape}")
    if not np.all(np.isfinite(h)):
        raise ValueError("heights contain NaN or infinity")
    if not (max_lat > min_lat and max_lon > min_lon):
        raise ValueError(f"bounds must have max > min, got lat {min_lat}..{max_lat}, lon {min_lon}..{max_lon}")
    return Elevation(h, min_lat, min_lon, max_lat, max_lon)


def write_hgt(path: str | Path, heights: np.ndarray) -> Path:
    """Write a .hgt tile (for tests and samples). heights: (1201|3601, same) metres, row 0 north."""
    h = np.asarray(heights)
    if h.shape not in ((1201, 1201), (3601, 3601)):
        raise ValueError(".hgt tiles are 1201x1201 or 3601x3601")
    Path(path).write_bytes(np.round(h).astype(">i2").tobytes())
    return Path(path)

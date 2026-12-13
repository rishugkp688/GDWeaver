"""gdweaver.visual without an engine: PNG reading and writing, image comparison and golden
checks. (Godot reading our PNGs and us reading Godot's is checked in test_render.py.)"""
from __future__ import annotations

import struct
import zlib

import numpy as np
import pytest

from gdweaver import visual
from gdweaver.visual import ImageMismatch


def _png_with_filters(a: np.ndarray, filters: list[int]) -> bytes:
    """Encode `a` (h, w, ch) uint8 with the given PNG filter per row (0-4), as libpng may."""
    h, w, ch = a.shape
    stride = w * ch
    rows = []
    prev = np.zeros(stride, np.int32)
    for y in range(h):
        cur = a[y].reshape(stride).astype(np.int32)
        f = filters[y % len(filters)]
        out = np.zeros(stride, np.int32)
        for x in range(stride):
            left = cur[x - ch] if x >= ch else 0
            up = prev[x]
            ul = prev[x - ch] if x >= ch else 0
            if f == 0:
                pred = 0
            elif f == 1:
                pred = left
            elif f == 2:
                pred = up
            elif f == 3:
                pred = (left + up) >> 1
            else:
                pa, pb, pc = abs(up - ul), abs(left - ul), abs(left + up - 2 * ul)
                pred = left if pa <= pb and pa <= pc else (up if pb <= pc else ul)
            out[x] = (cur[x] - pred) & 255
        rows.append(bytes([f]) + out.astype(np.uint8).tobytes())
        prev = cur

    def chunk(k: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d) & 0xFFFFFFFF)
    ctype = {1: 0, 2: 4, 3: 2, 4: 6}[ch]
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


@pytest.mark.parametrize("ch", [1, 2, 3, 4])
def test_png_round_trip_every_channel_count(tmp_path, ch):
    rng = np.random.default_rng(ch)
    a = (rng.random((13, 17, ch)) * 256).astype(np.uint8)
    p = visual.write_png(tmp_path / f"x{ch}.png", a)
    back = visual.read_png(p)
    assert np.array_equal(back, a[..., 0] if ch == 1 else a)


@pytest.mark.parametrize("ch", [1, 3, 4])
def test_png_reader_undoes_every_filter(tmp_path, ch):
    rng = np.random.default_rng(10 + ch)
    a = (rng.random((10, 9, ch)) * 256).astype(np.uint8)
    f = tmp_path / "f.png"
    f.write_bytes(_png_with_filters(a, [0, 1, 2, 3, 4]))
    back = visual.read_png(f)
    assert np.array_equal(back, a[..., 0] if ch == 1 else a)


def test_png_rejects_what_it_cannot_read(tmp_path):
    f = tmp_path / "bad.png"
    f.write_bytes(b"not a png")
    with pytest.raises(ValueError, match="not a PNG"):
        visual.read_png(f)
    with pytest.raises(ValueError, match="shape"):
        visual.write_png(tmp_path / "x.png", np.zeros((2, 2, 5), np.uint8))
    with pytest.raises(TypeError, match="uint8 or float"):
        visual.write_png(tmp_path / "x.png", np.zeros((2, 2), np.int32))
    visual.write_png(tmp_path / "keep.png", np.zeros((2, 2), np.uint8))
    with pytest.raises(FileExistsError):
        visual.write_png(tmp_path / "keep.png", np.zeros((2, 2), np.uint8), overwrite=False)


def test_write_png_rounds_float_images(tmp_path):
    a = np.array([[[0.0, 0.5, 1.0]]], np.float32)
    assert visual.read_png(visual.write_png(tmp_path / "f.png", a)).tolist() == [[[0, 128, 255]]]


def test_compare_counts_changed_pixels():
    a = np.zeros((10, 10, 3), np.uint8)
    b = a.copy()
    assert visual.compare(a, b).identical
    b[0, 0] = (10, 0, 0)       # over the default 2/255 threshold
    b[1, 1] = (1, 1, 1)        # under it
    d = visual.compare(a, b)
    assert d.max_diff == 10 and d.changed == pytest.approx(0.01)
    assert d.diff_image.shape == (10, 10) and d.diff_image[0, 0] == 255 and d.diff_image[5, 5] == 0
    assert "changed 1.000% of pixels" in str(d)
    assert visual.compare(a, b, threshold=20).changed == 0
    with pytest.raises(ValueError, match="shape"):
        visual.compare(a, np.zeros((10, 11, 3), np.uint8))


def test_compare_float_data_treats_matching_inf_as_equal():
    a = np.array([[1.0, np.inf], [2.0, 3.0]], np.float32)
    b = a.copy()
    assert visual.compare(a, b).identical
    b[1, 1] = 3.0001            # under 1e-3 of the largest finite value
    assert visual.compare(a, b).changed == 0
    b[0, 1] = 5.0               # inf became finite: changed
    assert visual.compare(a, b).changed == pytest.approx(0.25)


def test_assert_matches_writes_then_checks_the_golden(tmp_path, monkeypatch):
    monkeypatch.delenv(visual.UPDATE_ENV, raising=False)
    g = tmp_path / "goldens" / "shot.png"
    a = np.full((20, 20, 3), 100, np.uint8)
    visual.assert_matches(a, g)                          # first run: writes it
    assert np.array_equal(visual.read_png(g), a)
    visual.assert_matches(a, g)                          # identical: passes
    b = a.copy()
    b[:2] = 200                                          # 10% of pixels
    with pytest.raises(ImageMismatch, match=r"changed 10\.000% of pixels"):
        visual.assert_matches(b, g)
    assert (tmp_path / "goldens" / "shot.png.actual.png").exists()
    assert (tmp_path / "goldens" / "shot.png.diff.png").exists()
    assert np.array_equal(visual.read_png(g), a)         # a failure never replaces the golden
    visual.assert_matches(b, g, max_changed=0.2)         # allowed amount of change
    assert not (tmp_path / "goldens" / "shot.png.diff.png").exists()   # a pass removes stale failure files
    monkeypatch.setenv(visual.UPDATE_ENV, "1")
    visual.assert_matches(b, g)                          # accept the new picture
    monkeypatch.delenv(visual.UPDATE_ENV)
    visual.assert_matches(b, g)
    with pytest.raises(ImageMismatch, match="shape"):
        visual.assert_matches(np.zeros((5, 5, 3), np.uint8), g)


def test_float_goldens_use_npy(tmp_path):
    depth = np.array([[1.5, np.inf]], np.float32)
    g = tmp_path / "depth.npy"
    visual.assert_matches(depth, g)
    visual.assert_matches(depth, g)
    with pytest.raises(ImageMismatch):
        visual.assert_matches(np.array([[1.9, np.inf]], np.float32), g, max_changed=0)
    assert (tmp_path / "depth.npy.actual.npy").exists()


def test_pictures_of_ids_and_depth():
    ids = np.array([[0, 1], [2, 1]], np.int32)
    c = visual.colorize_ids(ids)
    assert c.shape == (2, 2, 3) and c[0, 0].tolist() == [0, 0, 0]
    assert c[0, 1].tolist() == c[1, 1].tolist() != c[1, 0].tolist()
    d = visual.depth_to_png(np.array([[1.0, 3.0], [np.inf, 2.0]]))
    assert d.tolist() == [[255, 0], [0, 128]]


def test_edge_cases_empty_images_and_inverted_depth_range():
    z = np.zeros((0, 0, 3), np.uint8)
    d = visual.compare(z, z)
    assert d.identical and d.mean_diff == 0.0
    with pytest.raises(ValueError, match="far"):
        visual.depth_to_png(np.ones((2, 2)), near=5.0, far=1.0)

"""Sidewalk ground heights from the graded road profile (pavement edges).

A sidewalk's ground is sampled from the terrain every couple of metres, so a kerb sits on whatever the 2 m lattice
says at that point, and sinks or floats where the lattice steps. This module smooths the ground along the walk
(Gaussian in arc length) and clamps it to the road's graded height +/- MAX_OFFSET_M.

Used by roads.drape_walks() only when BNE_SIDEWALK_GROUND=smooth (default: off, behaviour unchanged).
"""
import os

import numpy as np

ON = os.environ.get("BNE_SIDEWALK_GROUND", "off").strip().lower() in ("smooth", "on", "1", "true")
SIGMA_M = 1.5             # m: Gaussian smoothing length along the walk
MAX_OFFSET_M = 0.20       # m: the walk ground may sit at most this far above/below the road's graded height
MIN_REVEAL_M = 0.04       # m: a walk never sits closer to the road than this (keeps the kerb visible)


def _gaussian_weights(stations, sigma):
    """Row-normalised Gaussian weights (n, n) over arc-length stations. Pure."""
    d = stations[:, None] - stations[None, :]
    w = np.exp(-0.5 * (d / sigma) ** 2)
    return w / w.sum(axis=1, keepdims=True)


def smooth_walk_ground(stations, ground_z, road_z, sigma=SIGMA_M, max_offset=MAX_OFFSET_M):
    """Smoothed sidewalk ground heights, clamped to road_z +/- max_offset. Non-finite inputs fall back to road_z."""
    s = np.asarray(stations, np.float64)
    g = np.asarray(ground_z, np.float64)
    r = np.asarray(road_z, np.float64)
    if len(s) < 2:
        return r.copy()
    ok = np.isfinite(g) & np.isfinite(r)
    if not ok.any():
        return r.copy()
    g = np.where(ok, g, np.interp(s, s[ok], g[ok]))
    r_ok = np.isfinite(r)
    if r_ok.any():
        r = np.where(r_ok, r, np.interp(s, s[r_ok], r[r_ok]))
    smooth = _gaussian_weights(s, sigma) @ g
    return np.clip(smooth, r - max_offset, r + max_offset)


def apply_reveal_floor(walk_z, road_z, min_reveal=MIN_REVEAL_M):
    """The walk top at least min_reveal above the road, so the kerb keeps a visible face. Pure."""
    return np.maximum(np.asarray(walk_z, np.float64), np.asarray(road_z, np.float64) + min_reveal)

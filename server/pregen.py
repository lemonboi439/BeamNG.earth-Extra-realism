"""Map Builder / pregen (the user: a tab in the mod's settings with the world map, click-drag-release a square of
tiles, outline them, discard tiles not connected to the centre, pregen the missing tiles and build a fixed map).

What it does, using the existing pipelines (no parallel world builder):

* the tiles are the road geotiles (geotiles.Z = 17), the same anchor-free content tiles a saved area's "world"
  phase pre-builds into the revisit cache (areas.py, earthd.Server.prebuild_geo);
* selecting a rectangle keeps only the 4-connected clump containing the tile nearest its centre (discard rule) and
  stores it as the current selection;
* Pregen adds a saved area in mode "world" (fast: the game's physics are paused while it runs, areas.py's fast
  mode) for the selected clump: its data phase downloads the map data / DEM / imagery it needs, its world phase
  builds every road geotile of the clump into the revisit cache ahead of play;
* Build fixed map writes a self-contained manifest under <cache>/fixedmaps/<id>/manifest.json listing the built
  geotiles and their revisit keys (the keys are pinned through <cache>/areas/pack_<id>.world so the revisit cache's
  trim never drops them), and activates it. Expanding a map is another clump: select, Pregen, Add to map;
* the fixed map can be served offline/fixed by the server (pack tiles only) and the UI shows loaded, selected and
  pack tiles on the world map (grid view, server/covermap.py still serves the cache view).

State: <cache>/pregen/state.json (selection, current area, active pack). All methods take self.lock.
"""
import base64
import json
import math
import os
import threading
import time

import geotiles

Z = geotiles.Z                 # road geotiles' zoom (17)
SUBDIR = "pregen"
PACKS = "fixedmaps"
STATE = "state.json"
STORE_VERSION = 1
MAX_SIDE = 80                  # geotiles a side in one selection (areas' world limit caps the km2: 400)
MAX_VIEW_CELLS = 4096          # cells a map view may ask for (64 x 64)
PREBUILT_TTL_S = 8.0           # how long a tile's built/not-built answer is kept for the map
NEIGH = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _clamp_tile(v):
    n = 1 << Z
    return max(0, min(n - 1, int(v)))


def _slug(name, fallback="map"):
    s = "".join(c.lower() if c.isalnum() else "-" for c in str(name or "")).strip("-")
    while "--" in s:
        s = s.replace("--", "-")
    return (s[:40] or fallback)


def tile_bounds(tiles):
    """(s, w, n, e) of a list of (gx, gy) geotiles (the union of their lat/lon boxes)."""
    s = w = 1e9
    n = e = -1e9
    for gx, gy in tiles:
        _la, _lo, ts, tw, tn, te = geotiles.info(gx, gy, Z)
        s, w, n, e = min(s, ts), min(w, tw), max(n, tn), max(e, te)
    if s > n:
        raise ValueError("no tiles")
    return float(s), float(w), float(n), float(e)


def connected_component(tiles, seed=None):
    """The 4-connected component of `tiles` containing seed (default: the tile nearest the set's centre), sorted."""
    cells = set(tiles)
    if not cells:
        return []
    if seed is None:
        xs = [x for x, _ in cells]
        ys = [y for _, y in cells]
        cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
        seed = min(cells, key=lambda t: (t[0] - cx) ** 2 + (t[1] - cy) ** 2)
    if seed not in cells:
        seed = min(cells, key=lambda t: (t[0] - seed[0]) ** 2 + (t[1] - seed[1]) ** 2)
    seen = {seed}
    stack = [seed]
    while stack:
        x, y = stack.pop()
        for dx, dy in NEIGH:
            q = (x + dx, y + dy)
            if q in cells and q not in seen:
                seen.add(q)
                stack.append(q)
    return sorted(seen)


def rect_tiles(x0, y0, x1, y1):
    """The geotiles of the rectangle (inclusive), x0..x1 west..east, y0..y1 north..south."""
    x0, x1 = sorted((_clamp_tile(x0), _clamp_tile(x1)))
    y0, y1 = sorted((_clamp_tile(y0), _clamp_tile(y1)))
    return [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]


class Pregen:
    """One per server: the Map Builder's state and the fixed map packs. server: an earthd.Server (areas, geo_prebuilt,
    mapdata, cache_dir, ...). notify(): something changed."""

    def __init__(self, cache_dir, server, notify=None):
        self.cache_dir = cache_dir
        self.dir = os.path.join(cache_dir, SUBDIR)
        self.packs_dir = os.path.join(cache_dir, PACKS)
        self.s = server
        self.notify = notify or (lambda: None)
        self.lock = threading.RLock()
        self.selected = set()
        self.box = None
        self.area_id = None
        self.name = ""
        self.pack_id = None
        self.packs = {}
        self._prebuilt = {}         # (gx, gy) -> (bool, monotonic)
        self._load()
        self._load_packs()

    # --- the store ----------------------------------------------------------------------------------
    def _state_path(self):
        return os.path.join(self.dir, STATE)

    def _load(self):
        try:
            with open(self._state_path(), encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(doc, dict):
            return
        try:
            sel = [(int(t[0]), int(t[1])) for t in doc.get("selected", [])]
            if sel:
                self.selected = set(sel)
                self.box = tile_bounds(sel)
            self.area_id = doc.get("areaId") or None
            self.name = str(doc.get("name", ""))[:60]
            self.pack_id = doc.get("packId") or None
        except (TypeError, ValueError):
            pass

    def _save(self):
        doc = {"v": STORE_VERSION, "selected": [list(t) for t in sorted(self.selected)],
               "areaId": self.area_id, "name": self.name, "packId": self.pack_id}
        try:
            os.makedirs(self.dir, exist_ok=True)
            p = self._state_path()
            tmp = f"{p}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, indent=1)
            os.replace(tmp, p)
        except OSError:
            pass

    def _load_packs(self):
        try:
            names = os.listdir(self.packs_dir)
        except OSError:
            return
        for n in names:
            p = os.path.join(self.packs_dir, n, "manifest.json")
            try:
                with open(p, encoding="utf-8") as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(m, dict) and m.get("id"):
                self.packs[m["id"]] = m

    # --- the map's question -------------------------------------------------------------------------
    def _available(self):
        if getattr(self.s, "areas", None) is None:
            return "saved areas need the download cache"
        if getattr(self.s, "mapdata", None) is None:
            return "map data is off"
        if not hasattr(self.s, "geo_prebuilt"):
            return "this server cannot build geotiles"
        return None

    def _built(self, gx, gy, now):
        key = (gx, gy)
        got = self._prebuilt.get(key)
        if got is not None and now - got[1] < PREBUILT_TTL_S:
            return got[0]
        try:
            v = self.s.geo_prebuilt(gx, gy) is not None
        except Exception:
            v = False
        self._prebuilt[key] = (v, now)
        return v

    def pack_tiles(self):
        m = self.packs.get(self.pack_id) if self.pack_id else None
        if not m:
            return set()
        return {(int(t[0]), int(t[1])) for t in m.get("tiles", [])}

    def query(self, x0, y0, x1, y1):
        """The map's grid view of geotiles x0..x1, y0..y1 (inclusive): {z, x0, y0, w, h, cells (base64, one byte a
        tile, north row first: bit 0 built in the revisit cache, bit 1 selected, bit 2 in the active fixed map,
        bit 3 in the current pregen target), selected, box, area, pack, packs}."""
        x0, x1 = sorted((_clamp_tile(x0), _clamp_tile(x1)))
        y0, y1 = sorted((_clamp_tile(y0), _clamp_tile(y1)))
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if w * h > MAX_VIEW_CELLS:
            raise ValueError(f"map builder view: {w} x {h} tiles (at most {MAX_VIEW_CELLS})")
        now = time.monotonic()
        with self.lock:
            sel = set(self.selected)
            ptiles = self.pack_tiles()
            target = self._target_tiles()
        cells = bytearray(w * h)
        for j in range(h):
            gy = y0 + j
            for i in range(w):
                gx = x0 + i
                t = (gx, gy)
                v = 0
                if self._built(gx, gy, now):
                    v |= 1
                if t in sel:
                    v |= 2
                if t in ptiles:
                    v |= 4
                if t in target:
                    v |= 8
                cells[j * w + i] = v
        out = {"z": Z, "x0": x0, "y0": y0, "w": w, "h": h,
               "cells": base64.b64encode(bytes(cells)).decode("ascii")}
        out.update(self.status())
        return out

    def _target_tiles(self):
        """The tiles the current pregen area covers (its box at Z), or empty."""
        a = self._area()
        if not a:
            return set()
        box = (a.get("s"), a.get("w"), a.get("n"), a.get("e"))
        if any(v is None for v in box):
            return set()
        # (the area's box is the selection's lat/lon box: its geotiles at Z)
        try:
            return set(rect_tiles(*self._box_tiles(box)))
        except Exception:
            return set()

    @staticmethod
    def _box_tiles(box):
        s, w, n, e = box
        ax, ay = geotiles.tile_of(n, w, Z)
        bx, by = geotiles.tile_of(s, e, Z)
        return ax, ay, bx, by

    def _area(self):
        """The current pregen area's message entry, or None."""
        areas = getattr(self.s, "areas", None)
        if areas is None or not self.area_id:
            return None
        try:
            msg = areas.message()
        except Exception:
            return None
        for a in msg.get("areas", []):
            if a.get("id") == self.area_id:
                out = dict(a)
                out["fast"] = msg.get("fast") == self.area_id
                return out
        return None

    def _pack_summary(self, m):
        return {"id": m.get("id"), "name": m.get("name", ""), "z": m.get("z", Z),
                "tiles": len(m.get("tiles", [])), "created": m.get("created", 0),
                "box": m.get("box"), "active": m.get("id") == self.pack_id}

    def status(self):
        with self.lock:
            a = self._area()
            active = self.packs.get(self.pack_id) if self.pack_id else None
            sel = sorted(self.selected)
            return {
                "z": Z,
                "available": self._available() is None,
                "reason": self._available() or "",
                "name": self.name,
                "selected": [[x, y] for x, y in sel],
                "selectedCount": len(sel),
                "box": list(self.box) if self.box else None,
                "area": a,
                "pack": self._pack_summary(active) if active else None,
                "packs": [self._pack_summary(m) for m in sorted(self.packs.values(),
                                                                 key=lambda m: -float(m.get("created", 0)))],
            }

    # --- the selection ------------------------------------------------------------------------------
    def select(self, x0, y0, x1, y1):
        """Pick the rectangle of geotiles (inclusive): keep only the 4-connected clump containing the tile nearest
        the rectangle's centre (discard the rest); the selection's lat/lon box is stored. Returns status()."""
        x0, x1 = sorted((_clamp_tile(x0), _clamp_tile(x1)))
        y0, y1 = sorted((_clamp_tile(y0), _clamp_tile(y1)))
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if w > MAX_SIDE or h > MAX_SIDE:
            raise ValueError(f"selection too large: {w} x {h} tiles (at most {MAX_SIDE} a side; add several clumps "
                             "to make a bigger map)")
        tiles = rect_tiles(x0, y0, x1, y1)
        kept = connected_component(tiles)
        with self.lock:
            self.selected = set(kept)
            self.box = tile_bounds(kept)
            self.name = self.name or ""
            self._save()
        self.notify()
        return self.status()

    def select_box(self, s, w, n, e):
        """select() for a lat/lon box (the UI's drag rectangle)."""
        x0, y0 = geotiles.tile_of(n, w, Z)
        x1, y1 = geotiles.tile_of(s, e, Z)
        return self.select(x0, y0, x1, y1)

    def clear_selection(self):
        with self.lock:
            self.selected = set()
            self.box = None
            self._save()
        self.notify()
        return self.status()

    # --- pregen ------------------------------------------------------------------------------------
    def start(self, name="", fast=True):
        """Start pregen of the selected clump: a saved area in mode "world" (downloads its data, builds every road
        geotile of the clump into the revisit cache). Returns status(); an error is in "error"."""
        with self.lock:
            if not self.selected:
                return {**self.status(), "error": "Select a square of tiles first"}
            box = self.box or tile_bounds(self.selected)
            label = str(name or "").strip()[:60] or self.name or "Map Builder"
            if self.area_id and self._area() is not None:
                try:            # (one clump at a time)
                    self.s.areas.command(self.area_id, "delete")
                except Exception:
                    pass
            areas = getattr(self.s, "areas", None)
            if areas is None:
                return {**self.status(), "error": "saved areas need the download cache"}
            ok, info = areas.add(box[0], box[1], box[2], box[3], label, "world", bool(fast))
            if not ok:
                return {**self.status(), "error": str(info)}
            self.area_id = info
            self.name = label
            self._save()
        self.notify()
        return self.status()

    def cmd(self, op):
        """pause / resume / delete the current pregen area."""
        with self.lock:
            aid = self.area_id
        if not aid or getattr(self.s, "areas", None) is None:
            return {"ok": False, "error": "no pregen running"}
        ok = self.s.areas.command(aid, str(op))
        if op == "delete" and ok:
            with self.lock:
                if self.area_id == aid:
                    self.area_id = None
                    self._save()
        self.notify()
        return {**self.status(), "ok": bool(ok)}

    # --- fixed map packs ---------------------------------------------------------------------------
    def build(self, name="", expand=False):
        """Write a fixed-map manifest for the built geotiles of the selection (with the active pack's tiles when
        expand=True), pin its keys and activate it. Returns status(); an error is in "error"."""
        with self.lock:
            tiles = set(self.selected)
            old = self.packs.get(self.pack_id) if (expand and self.pack_id) else None
            if old:
                tiles |= {(int(t[0]), int(t[1])) for t in old.get("tiles", [])}
            if not tiles:
                return {**self.status(), "error": "Nothing selected to build"}
            entries, missing = [], []
            for gx, gy in sorted(tiles):
                try:
                    k = self.s.geo_prebuilt(gx, gy)
                except Exception:
                    k = None
                if k is None:
                    missing.append((gx, gy))
                else:
                    entries.append([gx, gy, k])
            if missing:
                return {**self.status(), "error": f"{len(missing)} of {len(tiles)} tiles are not built yet: "
                                                   "run Pregen and wait until it is done"}
            label = str(name or "").strip()[:60] or (old.get("name") if old else "") or self.name or "Fixed map"
            pid = f"{_slug(label)}-{int(time.time())}"
            k = 1
            while pid in self.packs or os.path.exists(os.path.join(self.packs_dir, pid)):
                k += 1
                pid = f"{_slug(label)}-{int(time.time())}-{k}"
            box = tile_bounds(tiles)
            m = {"v": 1, "id": pid, "name": label, "z": Z, "box": list(box),
                 "tiles": entries, "created": time.time(), "area": self.area_id}
            d = os.path.join(self.packs_dir, pid)
            try:
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
                    json.dump(m, f, indent=1)
                # pin the revisit keys (areas.pinned_world reads <cache>/areas/*.world)
                ad = os.path.join(self.cache_dir, "areas")
                os.makedirs(ad, exist_ok=True)
                wp = os.path.join(ad, f"pack_{pid}.world")
                tmp = f"{wp}.{os.getpid()}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write("".join(e[2] + "\n" for e in entries))
                os.replace(tmp, wp)
            except OSError as e:
                return {**self.status(), "error": f"could not write the fixed map: {e}"}
            self.packs[pid] = m
            self._prebuilt.clear()
            if old:
                self._delete_pack_files(old["id"])
                self.packs.pop(old["id"], None)
            self.pack_id = pid
            self.name = label
            self._save()
        self.notify()
        return self.status()

    def _delete_pack_files(self, pid):
        import shutil
        shutil.rmtree(os.path.join(self.packs_dir, pid), ignore_errors=True)
        try:
            os.remove(os.path.join(self.cache_dir, "areas", f"pack_{pid}.world"))
        except OSError:
            pass

    def pack_cmd(self, pid, op):
        """activate / delete a fixed map pack."""
        with self.lock:
            m = self.packs.get(pid)
            if not m:
                return {**self.status(), "error": "no such map"}
            if op == "activate":
                self.pack_id = pid
                self.name = m.get("name", self.name)
            elif op == "delete":
                self._delete_pack_files(pid)
                self.packs.pop(pid, None)
                if self.pack_id == pid:
                    self.pack_id = None
            else:
                return {**self.status(), "error": f"unknown op {op!r}"}
            self._save()
        self.notify()
        return self.status()

    def active_pack(self):
        """The active fixed map manifest, or None."""
        with self.lock:
            return self.packs.get(self.pack_id) if self.pack_id else None

    def allows(self, gx, gy):
        """Is geotile (gx, gy) inside the active fixed map (True with no active pack)? The fixed-map gate."""
        m = self.active_pack()
        if m is None:
            return True
        return any(int(t[0]) == int(gx) and int(t[1]) == int(gy) for t in m.get("tiles", []))


def _dir_room(path):
    try:
        import shutil
        return shutil.disk_usage(path).free
    except OSError:
        return 0

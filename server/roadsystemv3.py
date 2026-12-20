"""Hyper-Realistic Roads System v3 — the thin spec/geography layer (M0-M5).

The system is driven by three environment variables (see docs/ROADSYSTEMV3_M0.md):

  COUNTRY_CODE          force the working country: GB (UK alias), DE, FR, IT, ES, US (any ISO-2 accepted)
  ROAD_DETAIL           1..5: surface/wear detail tier and LOD budget
  ROAD_MARKING_DENSITY  0.1..1.0: deterministic share of painted markings kept

When none of them is set this module's hooks are no-ops, so every existing default key, plan and test stays
unchanged.  Geographical presets are applied before seeded fallbacks: explicit map/Overture/OSM data still wins;
these rules only fill the gaps (materials, default paint, kerb restrictions, parking dimensions, road text).

All random choices are deterministic hashes of the road/side/coordinates (never Python's hash(), never time).
"""
from dataclasses import dataclass, field, replace as dc_replace
import hashlib
import json
import math
import os

VERSION = "hyper-real-roads-v3.0"
SPEC_ENV = ("COUNTRY_CODE", "ROAD_DETAIL", "ROAD_MARKING_DENSITY")
COUNTRIES = ("GB", "DE", "FR", "IT", "ES", "US")
COUNTRY_ALIASES = {
    "UK": "GB", "GBR": "GB", "UNITED KINGDOM": "GB", "GREAT BRITAIN": "GB",
    "ENGLAND": "GB", "SCOTLAND": "GB", "WALES": "GB", "NORTHERN IRELAND": "GB",
}
# ROAD_DETAIL 1..5 -> roadwear tier (0 none, 1 basic polish/joints, 2 full)
DETAIL_TIER = {1: 0, 2: 1, 3: 2, 4: 2, 5: 2}
# ROAD_DETAIL -> default screen-space LOD tau (px, 0 = distance rule only); higher detail -> tighter error budget
DETAIL_LOD_PX = {1: 0.0, 2: 2.5, 3: 1.5, 4: 1.0, 5: 0.6}
# ROAD_DETAIL -> relative memory allowance for generated road detail (used by budgets/consumers that opt in)
DETAIL_RAM = {1: 0.6, 2: 0.8, 3: 1.0, 4: 1.2, 5: 1.4}
DEFAULT_DENSITY = 1.0
MIN_DENSITY, MAX_DENSITY = 0.1, 1.0
MIN_DETAIL, MAX_DETAIL = 1, 5

# geographical red-route area: Greater London (TfL red routes), approximate outer boundary
LONDON_BOX = (-0.56, 51.24, 0.36, 51.73)

# surface token -> sidewalk material (sidewalks.MATERIALS)
PAVEMENT_MATERIALS = {
    "asphalt": "bne_eu_asphalt_walk", "light_asphalt": "bne_eu_walk_light_asphalt",
    "concrete": "bne_eu_walk_concrete", "slabs": "bne_eu_walk_slabs",
    "pavers": "bne_eu_walk_pavers", "pavers_mixed": "bne_eu_walk_pavers_mixed",
    "stone": "bne_eu_walk_stone", "gravel": "bne_eu_walk_gravel",
    "brick": "bne_sidewalk_brick", "tactile": "bne_eu_tactile",
}
EUROPEAN_EDGE_COUNTRIES = frozenset({"GB", "DE", "FR", "IT", "ES"})


@dataclass(frozen=True)
class Preset:
    code: str
    name: str
    left_hand: bool = False
    mph: bool = False
    europe_edges: bool = False
    marking_style: str | None = None
    pavements: tuple = ("concrete",)
    independent_sides: bool = False
    kerb_material: str = "bne_eu_curb"
    crosswalk_material: str = "crossing_white"
    wear: dict = field(default_factory=dict)
    parking: dict = field(default_factory=dict)
    paint: dict = field(default_factory=dict)
    text: dict = field(default_factory=dict)


# ----- environment parsing ---------------------------------------------------------------------------------------

def _raw(name):
    if name == "COUNTRY_CODE":
        v = os.environ.get("COUNTRY_CODE")
    elif name == "ROAD_DETAIL":
        v = os.environ.get("ROAD_DETAIL")
    elif name == "ROAD_MARKING_DENSITY":
        v = os.environ.get("ROAD_MARKING_DENSITY")
    else:
        return None
    if v is None:
        return None
    v = v.strip()
    return v or None


def canonical_country(value):
    """ISO-2 upper-case code for value ('uk' -> 'GB'), or None unless it is 2 ASCII letters / a known alias."""
    if value is None:
        return None
    s = str(value).strip().upper()
    if not s:
        return None
    s = COUNTRY_ALIASES.get(s, s)
    if len(s) == 2 and s.isascii() and s.isalpha():
        return s
    return None


def country_code():
    """The forced country code from COUNTRY_CODE, canonicalised (`UK` -> `GB`), or None when unset/invalid."""
    return canonical_country(_raw("COUNTRY_CODE"))


def detail_level():
    """ROAD_DETAIL as an int clamped to 1..5, or None when unset/invalid."""
    raw = _raw("ROAD_DETAIL")
    if raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return max(MIN_DETAIL, min(MAX_DETAIL, int(round(v))))


def detail_tier():
    """roadwear tier implied by ROAD_DETAIL (1->0, 2->1, 3-5->2), or None."""
    lv = detail_level()
    return None if lv is None else DETAIL_TIER[lv]


def lod_px():
    """Default screen-space LOD tau (px) implied by ROAD_DETAIL, or None when ROAD_DETAIL is unset."""
    lv = detail_level()
    return None if lv is None else DETAIL_LOD_PX[lv]


def ram_scale():
    """Relative memory allowance implied by ROAD_DETAIL (1.0 when unset)."""
    lv = detail_level()
    return 1.0 if lv is None else DETAIL_RAM[lv]


def _density_parse(raw):
    if raw is None:
        return None
    try:
        v = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return max(MIN_DENSITY, min(MAX_DENSITY, v))


def marking_density():
    """ROAD_MARKING_DENSITY clamped to 0.1..1.0; 1.0 when unset/invalid (keep every marking)."""
    v = _density_parse(_raw("ROAD_MARKING_DENSITY"))
    return DEFAULT_DENSITY if v is None else v


def marking_density_explicit():
    """Whether ROAD_MARKING_DENSITY holds a valid value (even 1.0)."""
    return _density_parse(_raw("ROAD_MARKING_DENSITY")) is not None


def active():
    """Whether any v3 spec variable is set to a valid value (all v3 hooks are no-ops otherwise)."""
    return country_code() is not None or detail_level() is not None or marking_density_explicit()


# ----- deterministic hashing / thinning ---------------------------------------------------------------------------

def _key_bytes(parts):
    return json.dumps(parts, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")


def h01(*parts):
    """Deterministic uniform float in [0, 1) of any JSON-able parts (blake2s, platform independent)."""
    d = hashlib.blake2s(_key_bytes(parts), digest_size=8).digest()
    return int.from_bytes(d, "little") / 18446744073709551616.0


def keep_marking(*parts, density=None):
    """Whether a marking with deterministic identity `parts` is kept at ROAD_MARKING_DENSITY (always True at 1.0)."""
    d = marking_density() if density is None else max(MIN_DENSITY, min(MAX_DENSITY, float(density)))
    if d >= MAX_DENSITY:
        return True
    return h01("marking", *parts) < d


# ----- country presets --------------------------------------------------------------------------------------------

DEFAULT_PARKING = {
    "spot_len": 6.5, "spot_w": 2.5, "curb_off": 1.25, "both_sides_m": 9.0, "corner_clear": 9.0,
    "stall_line": "line_white", "bay_w": 2.6, "bay_d": 5.5, "aisle": 7.0,
}
DEFAULT_WEAR = {"condition_bias": 0.0, "damage_scale": 1.0}

PRESETS = {
    "GB": Preset(
        "GB", "United Kingdom", left_hand=True, mph=True, europe_edges=True, marking_style="GB",
        pavements=("asphalt", "concrete", "slabs", "pavers", "light_asphalt", "stone"),
        independent_sides=True, kerb_material="bne_uk_kerb", crosswalk_material="bne_uk_crosswalk",
        wear={"condition_bias": -0.05, "damage_scale": 1.15},
        parking={"spot_len": 6.0, "spot_w": 2.4, "curb_off": 1.20, "both_sides_m": 8.4, "corner_clear": 10.0,
                 "stall_line": "line_white", "bay_w": 2.4, "bay_d": 5.0, "aisle": 6.4},
        paint={"kerb_restriction": "double_yellow", "red_routes": True},
        text={"stop": 0.12, "a20": 0.10},
    ),
    "DE": Preset(
        "DE", "Deutschland", left_hand=False, mph=False, europe_edges=True, marking_style="DE",
        pavements=("concrete", "slabs", "slabs", "pavers", "pavers_mixed", "light_asphalt"),
        independent_sides=True, crosswalk_material="crossing_white",
        wear={"condition_bias": -0.02, "damage_scale": 1.05},
        parking={"spot_len": 5.8, "spot_w": 2.35, "curb_off": 1.15, "both_sides_m": 8.6, "corner_clear": 8.0,
                 "stall_line": "line_white", "bay_w": 2.5, "bay_d": 5.0, "aisle": 6.5},
        paint={"kerb_restriction": "none", "red_routes": False},
        text={},
    ),
    "FR": Preset(
        "FR", "France", left_hand=False, mph=False, europe_edges=True, marking_style="FR",
        pavements=("asphalt", "light_asphalt", "concrete", "slabs", "pavers"),
        independent_sides=True, crosswalk_material="crossing_white",
        wear={"condition_bias": -0.03, "damage_scale": 1.08},
        parking={"spot_len": 5.0, "spot_w": 2.25, "curb_off": 1.10, "both_sides_m": 8.0, "corner_clear": 6.0,
                 "stall_line": "line_white", "bay_w": 2.3, "bay_d": 4.9, "aisle": 6.0},
        paint={"kerb_restriction": "none", "red_routes": False},
        text={},
    ),
    "IT": Preset(
        "IT", "Italia", left_hand=False, mph=False, europe_edges=True, marking_style="IT",
        pavements=("stone", "slabs", "pavers", "pavers", "concrete", "light_asphalt"),
        independent_sides=True, crosswalk_material="crossing_white",
        wear={"condition_bias": -0.06, "damage_scale": 1.2},
        parking={"spot_len": 4.9, "spot_w": 2.2, "curb_off": 1.05, "both_sides_m": 7.6, "corner_clear": 5.0,
                 "stall_line": "line_white", "bay_w": 2.3, "bay_d": 4.8, "aisle": 5.8},
        paint={"kerb_restriction": "none", "red_routes": False},
        text={},
    ),
    "ES": Preset(
        "ES", "Espana", left_hand=False, mph=False, europe_edges=True, marking_style="ES",
        pavements=("slabs", "pavers", "pavers", "concrete", "light_asphalt"),
        independent_sides=True, crosswalk_material="crossing_white",
        wear={"condition_bias": -0.04, "damage_scale": 1.1},
        parking={"spot_len": 4.8, "spot_w": 2.2, "curb_off": 1.05, "both_sides_m": 7.5, "corner_clear": 5.0,
                 "stall_line": "line_white", "bay_w": 2.3, "bay_d": 4.7, "aisle": 5.8},
        paint={"kerb_restriction": "none", "red_routes": False},
        text={},
    ),
    "US": Preset(
        "US", "United States", left_hand=False, mph=True, europe_edges=False, marking_style="US",
        pavements=("concrete", "asphalt", "concrete", "brick"),
        independent_sides=True, crosswalk_material="crossing_white",
        wear={"condition_bias": -0.02, "damage_scale": 1.05},
        parking=dict(DEFAULT_PARKING),
        paint={"kerb_restriction": "none", "red_routes": False},
        text={},
    ),
}
DEFAULT_PRESET = Preset("", "Default", pavements=("concrete",), wear=dict(DEFAULT_WEAR),
                        parking=dict(DEFAULT_PARKING))


def effective_country(country=None):
    """The country in force for v3 choices: COUNTRY_CODE when set (it overrides geography), else the explicit one."""
    f = country_code()
    if f is not None:
        return f
    return canonical_country(country) if country is not None else None


def preset(country=None):
    """The Preset for an explicit country, else forced COUNTRY_CODE, else the neutral default."""
    c = effective_country(country)
    return PRESETS.get(c, DEFAULT_PRESET)


def is_gb(country):
    return effective_country(country) == "GB"


def european_edges(country=None):
    """Should European street-edge profiles be enabled for this country under v3?"""
    c = effective_country(country)
    return c in EUROPEAN_EDGE_COUNTRIES


def preset_country(country=None):
    """Effective ISO band for marking/crosswalk/pavement choices (explicit, else forced, else '')."""
    c = effective_country(country)
    return c or ""


# ----- surface / wear (M1) ----------------------------------------------------------------------------------------

def wear_condition(condition, country=None, cls=None, urban=False):
    """Adjust a road surface condition (-1 unknown, 0 ruined .. 1 new) by country/detail geography, clamped 0..1.
    Unknown conditions (-1) stay unknown so native default seeded condition is kept."""
    if condition < 0.0 or not active():
        return condition
    p = preset(country)
    bias = float(p.wear.get("condition_bias", 0.0))
    lv = detail_level()
    if lv is not None:
        # detail 5 = most worn/varied (more potholes/patches), detail 2 = cleaner, detail 1 has no wear anyway
        bias += {1: 0.0, 2: 0.04, 3: 0.0, 4: -0.04, 5: -0.08}[lv]
    return max(0.0, min(1.0, float(condition) + bias))


# ----- pavements (M2) ---------------------------------------------------------------------------------------------

def pavement_material(surface):
    return PAVEMENT_MATERIALS.get(str(surface or "").lower(), "bne_eu_walk_concrete")


def tune_street(street, country, lon, lat, spec, name="", vary_width=True):
    """Per-side pavement materials/widths for a europewalks.Street when v3 is active and the country supports
    independent pavements. Pure; returns the input street unchanged when inactive/unsupported. Explicit mapped
    widths (vary_width False) are kept; only the country's surface palette is applied."""
    if street is None or not active():
        return street
    c = canonical_country(country)
    p = PRESETS.get(c)
    if p is None or not p.independent_sides or not (street.left or street.right):
        return street
    palette = p.pavements or ("concrete",)
    cls = str(getattr(spec, "cls", "") or "")
    key0 = (c, round(float(lon), 5), round(float(lat), 5), cls, str(name or ""), round(float(spec.width), 2))

    def side_walk(walk, side):
        if walk is None:
            return None
        k = key0 + ("left" if side > 0 else "right",)
        # palette already weights repeats; pick by hash with the side in the key -> independent left/right
        surface = palette[int(h01("pavement", *k) * len(palette)) % len(palette)]
        # width variation +-10% around the planned width, keeping usable pavement (0.85..2.8 m)
        factor = (0.90 + 0.20 * h01("pave-w", *k)) if vary_width else 1.0
        width = max(0.85, min(2.8, float(walk.width) * factor))
        return walk._replace(width=round(width, 2), surface=surface)

    return street._replace(left=side_walk(street.left, 1), right=side_walk(street.right, -1))


# ----- road markings (M3) -----------------------------------------------------------------------------------------

def in_london(lon, lat):
    if lon is None or lat is None:
        return False
    x0, y0, x1, y1 = LONDON_BOX
    return x0 <= float(lon) <= x1 and y0 <= float(lat) <= y1


def is_red_route(country, cls, urban, lon, lat):
    """TfL-style red route: a GB urban trunk/primary road inside the Greater London box."""
    return (effective_country(country) == "GB" and bool(urban and cls in ("trunk", "primary"))
            and in_london(lon, lat))


def uk_paint_plan(country, cls, urban, lon, lat, key, *, width=None):
    """Deterministic UK paint variant for one road when v3 is active and country is GB, else None.
    Returns {"red": bool, "kerb": None|'single_yellow'|'double_yellow'|'single_red'|'double_red',
             "centre": 'white'|'none', "merge": bool, "ahead": bool}.  `key` is a stable road identity tuple."""
    if not active() or effective_country(country) != "GB":
        return None
    paved_cls = cls not in ("footway", "path", "cycleway", "steps", "raceway")
    if not paved_cls:
        return None
    red = is_red_route(country, cls, urban, lon, lat)
    r_kerb = h01("uk-kerb", *key)
    r_centre = h01("uk-centre", *key)
    if red:
        kerb = "single_red" if r_kerb < 0.22 else "double_red"
        return {"red": True, "kerb": kerb, "centre": "none" if r_centre < 0.06 else "white",
                "merge": False, "ahead": False}
    if urban and cls in ("primary", "secondary", "tertiary", "residential", "unclassified", "living_street"):
        if r_kerb < 0.42:
            kerb = "double_yellow"
        elif r_kerb < 0.66:
            kerb = "single_yellow"
        else:
            kerb = None
        centre = "none" if r_centre < 0.08 else "white"
        merge = bool(cls in ("primary", "secondary", "tertiary") and h01("uk-merge", *key) < 0.18)
        ahead = bool(cls in ("primary", "secondary", "tertiary") and h01("uk-ahead", *key) < 0.22)
        return {"red": False, "kerb": kerb, "centre": centre, "merge": merge, "ahead": ahead}
    # rural: occasional merge/ahead arrows on major roads, otherwise plain white
    merge = bool(cls in ("primary", "secondary", "trunk") and h01("uk-merge", *key) < 0.12)
    ahead = bool(cls in ("primary", "secondary", "trunk") and h01("uk-ahead", *key) < 0.14)
    return {"red": False, "kerb": None, "centre": "white", "merge": merge, "ahead": ahead}


# tiny block stroke font (normalised cell [0,1] x [0,1], y across the letter width, x up the letter height)
_GLYPHS = {
    "S": [[(0.92, 0.85), (0.72, 0.95), (0.28, 0.95), (0.08, 0.78), (0.08, 0.62), (0.25, 0.52), (0.75, 0.48),
           (0.92, 0.36), (0.92, 0.18), (0.72, 0.05), (0.28, 0.05), (0.08, 0.15)]],
    "T": [[(0.05, 0.95), (0.95, 0.95)], [(0.5, 0.95), (0.5, 0.05)]],
    "O": [[(0.5, 0.95), (0.15, 0.85), (0.05, 0.5), (0.15, 0.15), (0.5, 0.05), (0.85, 0.15), (0.95, 0.5),
           (0.85, 0.85), (0.5, 0.95)]],
    "0": [[(0.5, 0.95), (0.15, 0.85), (0.05, 0.5), (0.15, 0.15), (0.5, 0.05), (0.85, 0.15), (0.95, 0.5),
           (0.85, 0.85), (0.5, 0.95)]],
    "P": [[(0.12, 0.05), (0.12, 0.95), (0.7, 0.95), (0.92, 0.82), (0.92, 0.62), (0.7, 0.48), (0.12, 0.48)]],
    "A": [[(0.08, 0.05), (0.5, 0.95), (0.92, 0.05)], [(0.26, 0.38), (0.74, 0.38)]],
    "2": [[(0.08, 0.8), (0.25, 0.95), (0.75, 0.95), (0.92, 0.8), (0.92, 0.6), (0.08, 0.05), (0.95, 0.05)]],
}


def text_plan(country, spec, key, lon, lat, urban):
    """Which UK road text ('STOP' / 'A20') is painted on a road, or None."""
    if not active() or effective_country(country) != "GB":
        return None
    cls = getattr(spec, "cls", "")
    if getattr(spec, "kind", "") != "paved" or cls in ("motorway", "trunk", "raceway"):
        return None
    p = preset("GB")
    if urban and cls in ("residential", "tertiary", "unclassified", "living_street", "service"):
        if h01("uk-stop-text", *key) < float(p.text.get("stop", 0.0)):
            return "STOP"
    if cls in ("primary", "secondary"):
        if h01("uk-a20-text", *key) < float(p.text.get("a20", 0.0)):
            return "A20"
    return None


def place_local(pts, s, lateral, strokes, reverse=False):
    """World (k, 3) polylines of local strokes [(u across left, v along travel) ...] centred at station s,
    lateral metres +left of the centreline. reverse: read in the reverse direction (the oncoming lane)."""
    import numpy as np
    pts = np.asarray(pts, np.float64)
    if not strokes or len(pts) < 2:
        return []
    seg = np.hypot(np.diff(pts[:, 0]), np.diff(pts[:, 1]))
    st = np.r_[0.0, np.cumsum(seg)]
    total = float(st[-1])
    if total < 1.0:
        return []
    s = max(0.0, min(total, float(s)))
    i = int(np.searchsorted(st, s, side="right") - 1)
    i = max(0, min(len(pts) - 2, i))
    d = pts[i + 1, :2] - pts[i, :2]
    n0 = float(np.hypot(d[0], d[1])) or 1.0
    t = d / n0
    n = np.array([-t[1], t[0]])
    f = (s - st[i]) / max(float(seg[i]), 1e-9)
    c2 = pts[i, :2] + d * f
    z = float(pts[i, 2] + (pts[i + 1, 2] - pts[i, 2]) * f)
    off = c2 + n * float(lateral)
    if reverse:
        t = -t
        n = -n
    out = []
    for stroke in strokes:
        arr = np.empty((len(stroke), 3), np.float64)
        for k, (u, v) in enumerate(stroke):
            q = off + n * u + t * v
            arr[k, 0], arr[k, 1], arr[k, 2] = q[0], q[1], z
        out.append(arr)
    return out


def text_strokes(text, height=3.0, width=1.8):
    """Strokes of text laid across a lane in local (u across in [-width/2, width/2], v along in [-height/2, height/2]):
    returns [[(u, v), ...], ...]. Reads from v=-height/2 upward; elongated along the road like UK road lettering."""
    chars = [ch for ch in str(text).upper() if ch in _GLYPHS]
    if not chars:
        return []
    cell = width / len(chars)
    gap = cell * 0.14
    out = []
    for i, ch in enumerate(chars):
        u0 = -width / 2 + i * cell + gap / 2
        span = cell - gap
        for stroke in _GLYPHS[ch]:
            out.append([(u0 + p[1] * span, (p[0] - 0.5) * height) for p in stroke])
    return out


def place_text(pts, s, lateral, text, height=3.0, width=1.8, reverse=False):
    """World (k, 3) polylines of road text centred at station s, lateral metres +left of the centreline. reverse:
    read in the reverse direction (for the oncoming lane). Returns [] for unknown glyphs/too-short roads."""
    return place_local(pts, s, lateral, text_strokes(text, height, width), reverse=reverse)


def paint_strokes(kind, scale=1.0):
    """Local strokes (u across, v along) of a painted road arrow: 'ahead' or 'merge' (leans to its left)."""
    if kind == "ahead":
        return [[(0.0, -1.7 * scale), (0.0, 0.9 * scale)],
                [(0.0, 0.9 * scale), (-0.55 * scale, 0.15 * scale)],
                [(0.0, 0.9 * scale), (0.55 * scale, 0.15 * scale)]]
    if kind == "merge":
        return [[(0.0, -1.5 * scale), (0.0, 0.0), (-0.15 * scale, 0.45 * scale)],
                [(-0.15 * scale, 0.45 * scale), (-0.65 * scale, 0.35 * scale)],
                [(-0.15 * scale, 0.45 * scale), (-0.15 * scale, 1.0 * scale)]]
    return []


def arrow_placed(pts, s, lateral, kind, scale=1.0, reverse=False):
    return place_local(pts, s, lateral, paint_strokes(kind, scale), reverse=reverse)


# ----- parking (M4) -----------------------------------------------------------------------------------------------

def parking_rules(country=None):
    """Parking dimensions/material for the preset (copies merged over defaults)."""
    p = preset(country)
    out = dict(DEFAULT_PARKING)
    out.update(p.parking or {})
    return out


# ----- lane configurations --------------------------------------------------------------------------------------------

# Lane count presets by country and road class.
# These are the typical lane counts for each road class in each country.
# Used when OSM data does not specify lane counts, or to validate/override them.

LANE_COUNTS = {
    # (country_code, road_class) -> typical lane count
    # UK
    ("GB", "motorway"): 4,
    ("GB", "trunk"): 3,
    ("GB", "primary"): 3,
    ("GB", "secondary"): 2,
    ("GB", "tertiary"): 2,
    ("GB", "residential"): 1,
    ("GB", "unclassified"): 1,
    ("GB", "footway"): 0,
    ("GB", "cycleway"): 1,
    # Germany
    ("DE", "motorway"): 3,
    ("DE", "trunk"): 3,
    ("DE", "primary"): 2,
    ("DE", "secondary"): 2,
    ("DE", "tertiary"): 1,
    ("DE", "residential"): 1,
    ("DE", "unclassified"): 1,
    ("DE", "footway"): 0,
    ("DE", "cycleway"): 1,
    # France
    ("FR", "motorway"): 3,
    ("FR", "trunk"): 2,
    ("FR", "primary"): 2,
    ("FR", "secondary"): 1,
    ("FR", "tertiary"): 1,
    ("FR", "residential"): 1,
    ("FR", "unclassified"): 1,
    ("FR", "footway"): 0,
    ("FR", "cycleway"): 1,
    # Italy
    ("IT", "motorway"): 3,
    ("IT", "trunk"): 2,
    ("IT", "primary"): 2,
    ("IT", "secondary"): 1,
    ("IT", "tertiary"): 1,
    ("IT", "residential"): 1,
    ("IT", "unclassified"): 1,
    ("IT", "footway"): 0,
    ("IT", "cycleway"): 1,
    # Spain
    ("ES", "motorway"): 3,
    ("ES", "trunk"): 3,
    ("ES", "primary"): 2,
    ("ES", "secondary"): 2,
    ("ES", "tertiary"): 1,
    ("ES", "residential"): 1,
    ("ES", "unclassified"): 1,
    ("ES", "footway"): 0,
    ("ES", "cycleway"): 1,
    # US
    ("US", "motorway"): 4,
    ("US", "trunk"): 3,
    ("US", "primary"): 3,
    ("US", "secondary"): 2,
    ("US", "tertiary"): 2,
    ("US", "residential"): 1,
    ("US", "unclassified"): 1,
    ("US", "footway"): 0,
    ("US", "cycleway"): 1,
}

def lane_count(spec, country=None):
    """Return the typical lane count for a road specification.
    Uses OSM data if available; falls back to country/road-class preset.
    """
    country = country or effective_country(country)
    # Try to get lane count from spec if available
    if hasattr(spec, "lanes") and spec.lanes is not None:
        return spec.lanes
    # Fall back to preset
    key = (country, getattr(spec, "cls", "") or "") if country else (None, getattr(spec, "cls", "") or "")
    if key[0] is not None and key in LANE_COUNTS:
        return LANE_COUNTS[key]
    # Default: return 2 for anything we don't know
    return 2

def lane_width(spec, country=None):
    """Return the typical lane width for a road specification (metres).
    Uses country-specific presets.
    """
    country = country or effective_country(country)
    # Country-specific lane widths
    widths = {
        "GB": 3.5,      # UK: 3.5 m lanes (standard)
        "DE": 3.5,      # Germany: 3.5 m lanes
        "FR": 3.5,      # France: 3.5 m lanes
        "IT": 3.5,      # Italy: 3.5 m lanes
        "ES": 3.5,      # Spain: 3.5 m lanes
        "US": 3.7,      # US: 3.7 m lanes (wider)
    }
    w = widths.get(country, 3.5)
    # Narrower lanes in urban/residential
    cls = getattr(spec, "cls", "") or ""
    if cls in ("residential", "unclassified", "footway", "cycleway"):
        w = max(2.5, w - 1.0)
    return w

# ----- regional road signs --------------------------------------------------------------------------------------------

# Sign configurations by country.
# Each sign type has: material, pole design, mounting, and country-specific variants.

SIGN_CONFIG = {
    # sign_type: {country: {material, pole, mounting, notes}}
    "stop": {
        "GB": {"material": "stop_sign_uk", "pole": "uk_stop_pole", "mounting": "ground",
               "notes": "Red circular sign with white 'STOP', tall black pole"},
        "DE": {"material": "stop_sign_de", "pole": "de_stop_pole", "mounting": "ground",
               "notes": "Red octagonal sign with white 'STOP'"},
        "FR": {"material": "stop_sign_fr", "pole": "fr_stop_pole", "mounting": "ground",
               "notes": "Red circular sign with white 'STOP', square pole"},
        "IT": {"material": "stop_sign_it", "pole": "it_stop_pole", "mounting": "ground",
               "notes": "Red circular sign with white 'STOP'"},
        "ES": {"material": "stop_sign_es", "pole": "es_stop_pole", "mounting": "ground",
               "notes": "Red circular sign with white 'STOP'"},
        "US": {"material": "stop_sign_us", "pole": "us_stop_pole", "mounting": "ground",
               "notes": "Red octagonal sign with white 'STOP'"},
    },
    "give_way": {
        "GB": {"material": "give_way_uk", "pole": "uk_give_way_pole", "mounting": "ground",
               "notes": "Triangular sign with red border, amber 'GIVE WAY'"},
        "DE": {"material": "give_way_de", "pole": "de_give_way_pole", "mounting": "ground",
               "notes": "Triangular sign with red border"},
        "FR": {"material": "give_way_fr", "pole": "fr_give_way_pole", "mounting": "ground",
               "notes": "Triangular sign with red border"},
        "IT": {"material": "give_way_it", "pole": "it_give_way_pole", "mounting": "ground",
               "notes": "Triangular sign with red border"},
        "ES": {"material": "give_way_es", "pole": "es_give_way_pole", "mounting": "ground",
               "notes": "Triangular sign with red border"},
        "US": {"material": "give_way_us", "pole": "us_give_way_pole", "mounting": "ground",
               "notes": "Triangular sign with red border, white yield}"},
    },
    "speed_limit": {
        "GB": {"material": "speed_limit_uk", "pole": "uk_speed_pole", "mounting": "ground",
               "notes": "Rectangular white sign with red border, black number (mph)"},
        "DE": {"material": "speed_limit_de", "pole": "de_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border, black number (km/h)"},
        "FR": {"material": "speed_limit_fr", "pole": "fr_speed_pole", "mounting": "ground",
               "notes": "Circular red-bordered sign, black number (km/h)"},
        "IT": {"material": "speed_limit_it", "pole": "it_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border, black number (km/h)"},
        "ES": {"material": "speed_limit_es", "pole": "es_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border, black number (km/h)"},
        "US": {"material": "speed_limit_us", "pole": "us_speed_pole", "mounting": "ground",
               "notes": "Rectangular white sign with black number (mph)"},
    },
    "traffic_light": {
        "GB": {"material": "traffic_light_uk", "pole": "uk_tl_pole", "mounting": "ground_or_overhead",
               "notes": "Tall black pole with standard 3-colour lights"},
        "DE": {"material": "traffic_light_de", "pole": "de_tl_pole", "mounting": "ground_or_overhead",
               "notes": "Standard German traffic light pole"},
        "FR": {"material": "traffic_light_fr", "pole": "fr_tl_pole", "mounting": "ground_or_overhead",
               "notes": "French traffic light pole"},
        "IT": {"material": "traffic_light_it", "pole": "it_tl_pole", "mounting": "ground_or_overhead",
               "notes": "Italian traffic light pole"},
        "ES": {"material": "traffic_light_es", "pole": "es_tl_pole", "mounting": "ground_or_overhead",
               "notes": "Spanish traffic light pole"},
        "US": {"material": "traffic_light_us", "pole": "us_tl_pole", "mounting": "ground_or_overhead",
               "notes": "US-style pole with 3-colour lights"},
    },
    # Additional sign types for P3
    "no_entry": {
        "GB": {"material": "no_entry_uk", "pole": "uk_stop_pole", "mounting": "ground",
               "notes": "White rectangular sign with red circle and black 'NO ENTRY'"},
        "DE": {"material": "no_entry_de", "pole": "de_stop_pole", "mounting": "ground",
               "notes": "White rectangular sign with red circle and black horizontal bar"},
        "FR": {"material": "no_entry_fr", "pole": "fr_stop_pole", "mounting": "ground",
               "notes": "White rectangular sign with red circle and black pedestrian"},
        "IT": {"material": "no_entry_it", "pole": "it_stop_pole", "mounting": "ground",
               "notes": "White rectangular sign with red circle and black pedestrian"},
        "ES": {"material": "no_entry_es", "pole": "es_stop_pole", "mounting": "ground",
               "notes": "White rectangular sign with red circle and black pedestrian"},
        "US": {"material": "no_entry_us", "pole": "us_stop_pole", "mounting": "ground",
               "notes": "White rectangular sign with red circle and black 'DO NOT ENTER'"},
    },
    "speed_limit_end": {
        "GB": {"material": "speed_limit_end_uk", "pole": "uk_speed_pole", "mounting": "ground",
               "notes": "Rectangular white sign with red diagonal slash, mph"},
        "DE": {"material": "speed_limit_end_de", "pole": "de_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border and diagonal slash, km/h"},
        "FR": {"material": "speed_limit_end_fr", "pole": "fr_speed_pole", "mounting": "ground",
               "notes": "Circular red-bordered sign with diagonal slash, km/h"},
        "IT": {"material": "speed_limit_end_it", "pole": "it_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border and diagonal slash, km/h"},
        "ES": {"material": "speed_limit_end_es", "pole": "es_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border and diagonal slash, km/h"},
        "US": {"material": "speed_limit_end_us", "pole": "us_speed_pole", "mounting": "ground",
               "notes": "Rectangular white sign with black diagonal slash, mph"},
    },
    "weight_limit": {
        "GB": {"material": "weight_limit_uk", "pole": "uk_speed_pole", "mounting": "ground",
               "notes": "Rectangular white sign with red border and black number (tonnes)"},
        "DE": {"material": "weight_limit_de", "pole": "de_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border and black number (tonnes)"},
        "FR": {"material": "weight_limit_fr", "pole": "fr_speed_pole", "mounting": "ground",
               "notes": "Circular red-bordered sign and black number (tonnes)"},
        "IT": {"material": "weight_limit_it", "pole": "it_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border and black number (tonnes)"},
        "ES": {"material": "weight_limit_es", "pole": "es_speed_pole", "mounting": "ground",
               "notes": "Circular white sign with red border and black number (tonnes)"},
        "US": {"material": "weight_limit_us", "pole": "us_speed_pole", "mounting": "ground",
               "notes": "Rectangular white sign with black number (tonnes)"},
    },
}


def sign_config(sign_type, country=None):
    """Return the sign configuration for a given type and country.
    Returns default config if country not recognised, or None if sign type unknown.
    """
    country = country or effective_country(country)
    if sign_type not in SIGN_CONFIG:
        return None
    country_cfg = SIGN_CONFIG[sign_type].get(country)
    if country_cfg is not None:
        return country_cfg
    # Return first country's config as fallback
    first_country = next(iter(SIGN_CONFIG[sign_type]))
    return SIGN_CONFIG[sign_type][first_country]


def sign_material(sign_type, country=None):
    """Return the material name for a sign of given type and country."""
    cfg = sign_config(sign_type, country)
    if cfg is None:
        return None
    return cfg["material"]


def sign_pole(sign_type, country=None):
    """Return the pole design for a sign of given type and country."""
    cfg = sign_config(sign_type, country)
    if cfg is None:
        return None
    return cfg["pole"]


# ----- traffic light infrastructure ---------------------------------------------------------------------------------

# Traffic light pole configurations by country.
# These are the pole designs and mounting arrangements used in each country.

TRAFFIC_LIGHT_POLE = {
    "GB": "uk_tl_pole",     # Tall black pole
    "DE": "de_tl_pole",     # Standard German pole
    "FR": "fr_tl_pole",     # French pole
    "IT": "it_tl_pole",     # Italian pole
    "ES": "es_tl_pole",     # Spanish pole
    "US": "us_tl_pole",     # US-style pole
}

# Traffic light configurations by country.
# These specify the light arrangement, colours, and positioning.

TRAFFIC_LIGHT_CONFIG = {
    "GB": {"colours": ["red", "amber", "green"], "arrangement": "vertical", "mounting": "ground_or_overhead"},
    "DE": {"colours": ["red", "yellow", "green"], "arrangement": "vertical", "mounting": "ground_or_overhead"},
    "FR": {"colours": ["red", "amber", "green"], "arrangement": "horizontal", "mounting": "ground"},
    "IT": {"colours": ["red", "amber", "green"], "arrangement": "vertical", "mounting": "ground_or_overhead"},
    "ES": {"colours": ["red", "amber", "green"], "arrangement": "vertical", "mounting": "ground_or_overhead"},
    "US": {"colours": ["red", "yellow", "green"], "arrangement": "vertical", "mounting": "ground_or_overhead"},
}


def traffic_light_config(country=None):
    """Return the traffic light configuration for a given country."""
    country = country or effective_country(country)
    return TRAFFIC_LIGHT_CONFIG.get(country, TRAFFIC_LIGHT_CONFIG["GB"])


def traffic_light_pole(country=None):
    """Return the traffic light pole design for a given country."""
    country = country or effective_country(country)
    return TRAFFIC_LIGHT_POLE.get(country, TRAFFIC_LIGHT_POLE["GB"])


# ----- traffic light pedestrian configurations ---------------------------------------------------------------------------

# pedestrian crossing configurations by country.
# These specify pedestrian signal types, crossing arrangements, and signalling patterns.

TRAFFIC_LIGHT_PED = {
    # country: {crossing_type, pedestrian_colour, signal_text, notes}
    "GB": {"crossing_type": "zebra", "pedestrian_colour": "white", "signal_text": "Green Man",
           "notes": "Zebra crossing, white 'Green Man' pedestrian signal"},
    "DE": {"crossing_type": "zebra", "pedestrian_colour": "white", "signal_text": "Mann",
           "notes": "Zebra crossing, white 'Mann' pedestrian signal"},
    "FR": {"crossing_type": "pelican", "pedestrian_colour": "white", "signal_text": "Homo Faber",
           "notes": "Pelican crossing with pedestrian-operated buttons"},
    "IT": {"crossing_type": "zebra", "pedestrian_colour": "white", "signal_text": "Uomo",
           "notes": "Zebra crossing, white 'Uomo' pedestrian signal"},
    "ES": {"crossing_type": "zebra", "pedestrian_colour": "white", "signal_text": "Peatón",
           "notes": "Zebra crossing, white 'Peatón' pedestrian signal"},
    "US": {"crossing_type": "crosswalk", "pedestrian_colour": "white", "signal_text": "Walk",
           "notes": "Marked crosswalk with 'Walk/Don't Walk' signals"},
}

def traffic_light_ped_config(country=None):
    """Return the pedestrian crossing configuration for a given country."""
    country = country or effective_country(country)
    return TRAFFIC_LIGHT_PED.get(country, TRAFFIC_LIGHT_PED["GB"])


def traffic_light_ped_sign(country=None):
    """Return the pedestrian signal sign material for a given country."""
    country = country or effective_country(country)
    return sign_material("crosswalk", country) or sign_material("stop", country)


# ----- pavement improvements --------------------------------------------------------------------------------------

# Pavement types and features by country.
# These expand the variety of pavement materials and features.

PAVEMENT_TYPES = {
    # type: {country: {material, description}}
    "concrete_slab": {
        "GB": {"material": "pavement_concrete_slab_uk", "desc": "Standard concrete slab"},
        "DE": {"material": "pavement_concrete_slab_de", "desc": "Standard concrete slab"},
        "FR": {"material": "pavement_concrete_slab_fr", "desc": "Standard concrete slab"},
        "IT": {"material": "pavement_concrete_slab_it", "desc": "Standard concrete slab"},
        "ES": {"material": "pavement_concrete_slab_es", "desc": "Standard concrete slab"},
        "US": {"material": "pavement_concrete_slab_us", "desc": "Standard concrete slab"},
    },
    "paving_block": {
        "GB": {"material": "pavement_block_uk", "desc": "Small concrete paving block"},
        "DE": {"material": "pavement_block_de", "desc": "Small concrete paving block"},
        "FR": {"material": "pavement_block_fr", "desc": "Small concrete paving block"},
        "IT": {"material": "pavement_block_it", "desc": "Small concrete paving block"},
        "ES": {"material": "pavement_block_es", "desc": "Small concrete paving block"},
        "US": {"material": "pavement_block_us", "desc": "Small concrete paving block"},
    },
    "brick_paving": {
        "GB": {"material": "pavement_brick_uk", "desc": "Brick paving"},
        "DE": {"material": "pavement_brick_de", "desc": "Brick paving"},
        "FR": {"material": "pavement_block_fr", "desc": "Brick paving"},
        "IT": {"material": "pavement_brick_it", "desc": "Brick paving"},
        "ES": {"material": "pavement_brick_es", "desc": "Brick paving"},
        "US": {"material": "pavement_block_us", "desc": "Brick paving"},
    },
    "stone_paving": {
        "GB": {"material": "pavement_stone_uk", "desc": "Stone paving"},
        "DE": {"material": "pavement_stone_de", "desc": "Stone paving"},
        "FR": {"material": "pavement_stone_fr", "desc": "Stone paving"},
        "IT": {"material": "pavement_stone_it", "desc": "Stone paving"},
        "ES": {"material": "pavement_stone_es", "desc": "Stone paving"},
        "US": {"material": "pavement_stone_us", "desc": "Stone paving"},
    },
    "asphalt": {
        "GB": {"material": "pavement_asphalt_uk", "desc": "Asphalt footway"},
        "DE": {"material": "pavement_asphalt_de", "desc": "Asphalt footway"},
        "FR": {"material": "pavement_asphalt_fr", "desc": "Asphalt footway"},
        "IT": {"material": "pavement_asphalt_it", "desc": "Asphalt footway"},
        "ES": {"material": "pavement_asphalt_es", "desc": "Asphalt footway"},
        "US": {"material": "pavement_asphalt_us", "desc": "Asphalt footway"},
    },
}

PAVEMENT_FEATURES = {
    # feature: {country: {description}}
    "grass_strip": {
        "GB": {"desc": "Grass strip between pavement and road"},
        "DE": {"desc": "Grass strip between pavement and road"},
        "FR": {"desc": "Grass strip between pavement and road"},
        "IT": {"desc": "Grass strip between pavement and road"},
        "ES": {"desc": "Grass strip between pavement and road"},
        "US": {"desc": "Grass strip between pavement and road"},
    },
    "tree_pit": {
        "GB": {"desc": "Tree pit with grate"},
        "DE": {"desc": "Tree pit with grate"},
        "FR": {"desc": "Tree pit with grate"},
        "IT": {"desc": "Tree pit with grate"},
        "ES": {"desc": "Tree pit with grate"},
        "US": {"desc": "Tree pit with grate"},
    },
    "tactile_paving": {
        "GB": {"desc": "Tactile paving (blister cones)"},
        "DE": {"desc": "Tactile paving"},
        "FR": {"desc": "Tactile paving"},
        "IT": {"desc": "Tactile paving"},
        "ES": {"desc": "Tactile paving"},
        "US": {"desc": "Truncated domes"},
    },
    "raised_kerb": {
        "GB": {"desc": "Raised kerb (British style)"},
        "DE": {"desc": "Raised kerb"},
        "FR": {"desc": "Raised kerb"},
        "IT": {"desc": "Raised kerb"},
        "ES": {"desc": "Raised kerb"},
        "US": {"desc": "Mountable kerb"},
    },
}


def pavement_material(pavement_type, country=None):
    """Return the material name for a given pavement type and country."""
    country = country or effective_country(country)
    # First check PAVEMENT_MATERIALS (legacy/new style tokens like 'asphalt', 'concrete', etc.)
    if pavement_type in PAVEMENT_MATERIALS:
        return PAVEMENT_MATERIALS[pavement_type]
    # Then check PAVEMENT_TYPES (structured type/country lookups like 'concrete_slab')
    ptype = PAVEMENT_TYPES.get(pavement_type)
    if ptype is None:
        return None
    pc = ptype.get(country)
    if pc is not None:
        return pc["material"]
    # Fallback to first country
    first_country = next(iter(ptype))
    return ptype[first_country]["material"]


def pavement_feature(feature, country=None):
    """Return the description for a given pavement feature and country."""
    country = country or effective_country(country)
    pfeat = PAVEMENT_FEATURES.get(feature)
    if pfeat is None:
        return None
    pc = pfeat.get(country)
    if pc is not None:
        return pc["desc"]
    # Fallback to first country
    first_country = next(iter(pfeat))
    return pfeat[first_country]["desc"]


# ----- roadside environments ------------------------------------------------------------------------------------------

# Roadside environment features by country.
# These include grass verges, tree pits, embankments, and rural features.

ROADSIDE_ENV = {
    # feature: {country: description}
    "grass_verge": {
        "GB": {"desc": "Grass verge with British-style drainage ditch"},
        "DE": {"desc": "Grass verge with shrub border"},
        "FR": {"desc": "Grass verge with tree line"},
        "IT": {"desc": "Grass verge with stone wall"},
        "ES": {"desc": "Grass verge with Mediterranean vegetation"},
        "US": {"desc": "Grass verge with roadside vegetation"},
    },
    "tree_line": {
        "GB": {"desc": "Roadside trees at regular intervals"},
        "DE": {"desc": "Roadside trees with German oak species"},
        "FR": {"desc": "Roadside plane trees"},
        "IT": {"desc": "Roadside cypress trees"},
        "ES": {"desc": "Roadside olive trees"},
        "US": {"desc": "Roadside maple trees"},
    },
    "embankment": {
        "GB": {"desc": "Raised embankment with hedge"},
        "DE": {"desc": "Earth embankment with fencing"},
        "FR": {"desc": "Embankment with ditch and trees"},
        "IT": {"desc": "Terrace embankment with dry stone wall"},
        "ES": {"desc": "Embankment with maquis vegetation"},
        "US": {"desc": "Fill embankment with guardrail"},
    },
    "cutting": {
        "GB": {"desc": "Cutting with side protection"},
        "DE": {"desc": "Cutting with retaining wall"},
        "FR": {"desc": "Cutting with drainage"},
        "IT": {"desc": "Cutting with local stone"},
        "ES": {"desc": "Cutting with vegetation"},
        "US": {"desc": "Cutting with safety barrier"},
    },
    "railings": {
        "GB": {"desc": "Metal railings (British style)"},
        "DE": {"desc": "Metal railing posts"},
        "FR": {"desc": "Decorative railings"},
        "IT": {"desc": "Simple metal railings"},
        "ES": {"desc": "Simple railings"},
        "US": {"desc": "Pipe railings"},
    },
}

def roadside_feature(feature, country=None):
    """Return the description for a given roadside feature and country."""
    country = country or effective_country(country)
    env = ROADSIDE_ENV.get(feature)
    if env is None:
        return None
    feat = env.get(country)
    if feat is not None:
        return feat["desc"]
    # Fallback to first country
    first_country = next(iter(env))
    return env[first_country]["desc"]


RED_LINE_MATERIAL = "bne_line_red"

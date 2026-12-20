"""Opt-in regional German house models (BNE_DE_HOUSES=on).

Known non-house types always retain the upstream model. As requested, untyped
small buildings may be inferred as houses only within mapped residential land.
The regional shares below are visual presets, not measured housing statistics.
"""
import math
import os

import numpy as np
import dmath

import house_regions_de

ON = os.environ.get("BNE_DE_HOUSES", "off").lower() in {"on", "true", "1"}
INFER = os.environ.get("BNE_DE_HOUSES_INFER", "on").lower() not in {"off", "false", "0"}
VERSION = "de-houses-v1"

HOUSE_CLASSES = {"house", "detached", "dwelling_house", "semidetached_house", "semi", "bungalow", "terrace"}
UNTYPED = {"", "yes", "building", "residential"}
NONHOUSE_NAMES = ("kirche", "kirche", "kapelle", "schule", "schule", "rathaus", " Rathaus",
                  "museum", "gymnasium", "turnhalle", "schwimmhalle", "krankenhaus", "klinik",
                  "buero", "büro", "office", "lager", "warehouse", "fabrik", "factory",
                  "einkaufszentrum", "einkaufsmarkt", "shopping_center", "supermarkt",
                  "restaurant", "gasthaus", "hotel", "hotel")

# German federal state (Bundesland) family distributions
# Format: (("facade_type", weight), ...)
# Facade types: render, brick, stone, timber, half-timber (fachwerk)
FAMILIES = {
    "schleswig_holstein": (("render", 60), ("brick", 40)),
    " hamburg": (("render", 70), ("brick", 30)),
    "bremen": (("brick", 65), ("render", 35)),
    "niedersachsen": (("render", 55), ("brick", 45), ("stone", 10)),
    "north_rhine_westphalia": (("render", 50), ("brick", 30), ("stone", 20)),
    "hessen": (("render", 55), ("brick", 35), ("stone", 10)),
    "rhineland_palatinate": (("render", 50), ("stone", 30), ("brick", 20)),
    "baden_wurttemberg": (("render", 45), ("stone", 35), ("brick", 20), ("fachwerk", 15)),
    "bayern": (("render", 50), ("stone", 30), ("brick", 20), ("fachwerk", 10)),
    "saarland": (("render", 60), ("brick", 30), ("stone", 10)),
    "berlin": (("render", 65), ("brick", 25), ("stone", 10)),
    "brandenburg": (("render", 60), ("brick", 30), ("stone", 10)),
    "mecklenburg_vorpommern": (("render", 70), ("brick", 30)),
    "saxony": (("render", 55), ("brick", 35), ("stone", 10)),
    "saxony_anhalt": (("render", 60), ("brick", 30), ("stone", 10)),
    "thuringia": (("render", 55), ("brick", 35), ("stone", 10)),
}

# Regional color palettes per state
PALETTES = {
    "schleswig_holstein": ((.90, .88, .84), (.85, .82, .78), (.80, .77, .72)),  # north German light greys
    "hamburg": ((.88, .85, .80), (.82, .78, .73), (.78, .73, .68)),            # Hanseatic city greys
    "bremen": ((.85, .80, .75), (.78, .72, .66), (.72, .66, .58)),              # brick red tones
    "niedersachsen": ((.88, .85, .80), (.82, .78, .73), (.90, .87, .82)),        # north German
    "north_rhine_westphalia": ((.85, .80, .75), (.78, .72, .66), (.89, .84, .78)), # mixed
    "hessen": ((.87, .83, .78), (.80, .75, .70), (.89, .85, .80)),              # mixture
    "rhineland_palatinate": ((.86, .81, .76), (.79, .74, .68), (.88, .83, .77)),  # Rhineland
    "baden_wurttemberg": ((.82, .77, .71), (.75, .69, .63), (.85, .80, .74), (.68, .62, .55)), # south German with timber
    "bayern": ((.82, .77, .71), (.76, .70, .64), (.88, .83, .77), (.65, .58, .50)),  # Bavarian
    "saarland": ((.88, .85, .80), (.82, .78, .73), (.85, .79, .74)),            # Saarland
    "berlin": ((.88, .85, .80), (.82, .78, .73), (.86, .81, .76)),              # Berlin
    "brandenburg": ((.88, .85, .80), (.82, .78, .73), (.86, .81, .76)),          # Brandenburg
    "mecklenburg_vorpommern": ((.90, .88, .84), (.85, .82, .78), (.80, .77, .72)), # Mecklenburg
    "saxony": ((.85, .80, .75), (.78, .72, .66), (.83, .77, .70)),               # Saxon
    "saxony_anhalt": ((.88, .85, .80), (.82, .78, .73), (.86, .81, .76)),        # Saxony-Anhalt
    "thuringia": ((.87, .83, .78), (.80, .75, .70), (.86, .81, .76)),            # Thuringia
}

BASE_TRims = ((.88, .88, .84), (.29, .39, .42), (.27, .36, .26), (.37, .26, .19), (.42, .24, .22), (.26, .32, .41))
BASE_SHUTTERS = ((.68, .68, .64), (.29, .39, .42), (.24, .32, .38), (.33, .30, .36), (.40, .36, .42))

# Roof types typical for Germany
ROOF_TYPES = ("flat", "gabled", "hipped", "half-hipped", "pyramidal")

# Typical German roof pitches per region
ROOF_PITCHES = {
    "flat": 0.0,
    "gabled": 35.0,
    "hipped": 30.0,
    "half-hipped": 33.0,
    "pyramidal": 38.0,
}

# German shutter colors
SHUTTER_COLORS = ((.68, .68, .64), (.29, .39, .42), (.24, .32, .38), (.33, .30, .36))

# Door styles
DOOR_STYLES = ("modern", "panel", "ledged", "batten")


def _number(value):
    try:
        return float(value) if math.isfinite(float(value)) else None
    except (ValueError, TypeError):
        return None


def eligible(spec, attrs):
    import buildings as b
    cls = str(attrs.get("class") or "").lower()
    if cls not in HOUSE_CLASSES | UNTYPED or attrs.get("_de_part"):
        return False
    if any(k in str(attrs.get("name") or "").lower() for k in NONHOUSE_NAMES):
        return False
    if spec.shop or spec.steeple or spec.deck or (attrs.get("min_height") or 0) > .5:
        return False
    if str(attrs.get("roof_shape") or "").lower().replace("_", "-") not in {"", "gabled", "hipped", "half-hipped",
                                                                           "pyramidal", "flat"}:
        return False
    if str(attrs.get("facade_material") or "").lower() in {"glass", "metal", "steel", "aluminium", "copper"}:
        return False
    area = abs(b._area2(spec.ring)) / 2
    _, _, hl, hw = b.oriented_box(spec.ring)
    floors, height = _number(attrs.get("num_floors")), _number(attrs.get("height"))
    if height is not None and height < 2.5:
        return False
    # German typical: width >= 2.2m, length <= 16m, area ratio >= 0.7
    if not (hw >= 2.2 and hl <= 16 and area / (4 * hl * hw) >= .70):
        return False
    if cls in HOUSE_CLASSES:
        return 40 <= area <= 500 and (floors is None or floors <= 4) and (height is None or height <= 15)
    return (INFER and (cls == "residential" or attrs.get("_de_residential") is True)
            and 45 <= area <= 200 and hw <= 8.0 and hl <= 12 and hl / hw <= 4.0
            and (floors is None or floors <= 2) and (height is None or height <= 8)
            and str(attrs.get("roof_shape") or "").lower() != "flat")


def adapt(spec, attrs, lat, lon):
    if not ON or not eligible(spec, attrs):
        return spec
    import buildings as b
    lat, lon = attrs.get("_de_location", (lat, lon))
    region = house_regions_de.profile(lat, lon, attrs.get("_de_altitude"))
    if region is None:
        return spec
    h = lambda key: b._hash01(spec.seed, "de-house-v1", key)
    pick = lambda values, key: values[min(int(h(key) * len(values)), len(values) - 1)]
    choice = h("family") * 100
    family = FAMILIES[region][-1][0]
    for name, weight in FAMILIES[region]:
        choice -= weight
    if choice < 0:
        family = name
    floors = _number(attrs.get("num_floors"))
    if floors is None:
        floors = 1 if h("floors") < .35 else 2
    floors = max(1, min(4, int(round(floors))))
    fm = str(attrs.get("facade_material") or "").lower()
    if fm in {"brick", "bricks"}:
        family = "brick"
    elif fm in b.STONE_FACADES:
        family = "stone" if fm == "granite" else "granite"
    elif fm in {"wood", "timber"}:
        family = "fachwerk" if h("fachwerk") < .60 else "render"
    elif fm and family in {"fachwerk", "timber"}:
        family = "fachwerk"    # explicit material wins
    palette = PALETTES[region]
    color = pick(palette, "wall")
    if region in {"bayern", "baden_wurttemberg"} and h("rosy") < .20:
        color = pick(((.95, .89, .82), (.92, .86, .78)), "rosy wall")
    mat = "render"
    if family == "brick":
        mat = "brick"
        color = pick(((.80, .40, .25), (.75, .35, .22), (.82, .45, .30)), "brick") if family == "brick" else color
    elif family == "stone":
        mat = "stone"
        color = (.55, .55, .52) if family == "stone" else (.68, .68, .65) if family == "granite" else color
    elif family == "fachwerk":
        mat = "wood"
        color = (.45, .35, .25) if h("fachwerk warm") < .5 else (.55, .45, .35)
    color = b.parse_color(attrs.get("facade_color")) or color
    roof_given = str(attrs.get("roof_shape") or "").lower().replace("_", "-")
    roof = roof_given or ROOF_TYPES[min(int(h("roof_type") * len(ROOF_TYPES)), len(ROOF_TYPES) - 1)]
    if roof == "pyramidal":
        roof = "hipped"
    pitch = ROOF_PITCHES[roof]
    _, _, hl, hw = b.oriented_box(spec.ring)
    if b._area2(spec.ring) / (8 * hl * hw) < .85:
        roof = "flat"
        family = "render" if family in {"fachwerk"} else family
    rise = hw * dmath.tan(math.radians(pitch)) if roof != "flat" else 0.
    rh = _number(attrs.get("roof_height"))
    if rh is not None and rh > 8.:
        return spec
    if rh is not None and rh > 0 and roof != "flat":
        rise = rh
    total_h = _number(attrs.get("height"))
    if total_h is not None and _number(attrs.get("num_floors")) is None:
        floors = max(1, min(4, int(round(max(2.5, total_h - rise) / 3.0))))
        if floors == 1 and family in {"fachwerk"}:
            family = "render"
    if total_h is not None:
        rise = min(rise, max(0., total_h - 2.5 * floors))
        wall_h = total_h - rise
    else:
        wall_h = floors * 3.0 + .2
    if roof != "flat":
        if rise < .10:
            return spec
        pitch = math.degrees(dmath.atan2(rise, hw))
    roof_kind = "flat" if roof == "flat" else ("tile" if h("tile") < .70 else "slate" if h("slate") < .60 else "metal")
    rmat = str(attrs.get("roof_material") or "").lower()
    if rmat in {"slate", "stone"}:
        roof_kind = "slate"
    elif rmat in {"tiles", "tile", "clay", "roof_tiles", "terracotta"}:
        roof_kind = "tile"
    elif rmat in {"metal", "metall", "steel", "metalldeck"}:
        roof_kind = "metal"
    roof_rgb = pick(((.65, .35, .25), (.55, .30, .20), (.70, .40, .30), (.80, .45, .35)), "roof")
    if roof_kind == "slate":
        roof_rgb = pick(((.25, .28, .32), (.30, .33, .37), (.22, .25, .29)), "slate")
    roof_rgb = b.parse_color(attrs.get("roof_color")) or roof_rgb
    roof_look = b.custom_look("bne_de_house_" + roof_kind, roof_rgb)
    if roof == "flat" or rmat in {"metal", "zinc", "steel", "copper", "glass", "concrete", "bitumen", "asphalt", "shingle", "shingles"}:
        roof_look = spec.roof_mat
    trim = pick(BASE_TRims, "trim")
    shutter = pick(BASE_SHUTTERS, "shutter")
    shutter_rgb = (.88, .88, .85) if h("white shutter") < .75 else trim
    spec.fr_house = dict(region=region, family=family, inferred=str(attrs.get("class") or "").lower() in UNTYPED,
                         wall=b.custom_look("bne_de_house_" + mat, color),
                         trim=b.custom_look("bne_de_house_trim", (.90, .89, .84)),
                         shutter=b.custom_look("bne_de_house_shutter", shutter_rgb),
                         timber=b.custom_look("bne_de_house_wood", (.55, .45, .35)), roller=False,
                         panes=2 if family == "fachwerk" or (region in {"bayern", "baden_wurttemberg"} and h("panes") < .60) else 0,
                         plinth=b.custom_look("bne_de_house_stucco", (.60, .58, .52)),
                         balcony=(floors >= 2 and not attrs.get("_de_neighbours")
                                  and (family == "fachwerk" or h("balcony") < .20)),
                         chimney=h("chimney") < .85, dormer=(roof == "gabled" and pitch >= 30 and h("dormer") < .25),
                         eave=.65 if family == "fachwerk" else .08 if attrs.get("_de_neighbours") else .25)
    return spec
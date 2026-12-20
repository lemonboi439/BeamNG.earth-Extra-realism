"""Offline German house scenery zones, using administrative region data.

These are representative architectural presets, not surveyed house styles.
Bundesland (state) boundaries are used for regional profiling.
"""
from functools import lru_cache
import json
import math
from pathlib import Path

import countrybounds

DATA = Path(__file__).with_name("data")
VERSION = "de-house-regions-v1"


@lru_cache(maxsize=1)
def metadata():
    return json.loads((DATA / "de_house_regions.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=3)
def _index(member):
    return countrybounds.BandIndex(DATA / f"de_house_{member}.bin")


def profile(lat, lon, altitude=None):
    if lat is None or lon is None or not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if not (-25.0 < lon < 20.0 and 44.5 < lat < 55.0) or countrybounds.bundled().at(lat, lon) != "DE":
        return None
    meta = metadata()
    # Check major Bundesland boundaries first
    for special in ("bayern", "baden_wurttemberg", "north_rhine_westphalia", "hessen"):
        x0, y0, x1, y1 = meta["bounds"][special]
        if x0 <= lon <= x1 and y0 <= lat <= y1 and _index(special).at(lat, lon):
            return special
    # Then check smaller states/regions
    for special in ("bremen", "hamburg", "berlin", "saarland", "mecklenburg_vorpommern",
                    "schleswig_holstein", "niedersachsen", "brandenburg", "saxony",
                    "saxony_anhalt", "thuringia"):
        x0, y0, x1, y1 = meta["bounds"][special]
        if x0 <= lon <= x1 and y0 <= lat <= y1 and _index(special).at(lat, lon):
            return special
    return "central"
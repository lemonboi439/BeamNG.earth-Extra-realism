import os
import math
import sys
import types
import unittest
from contextlib import contextmanager
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import budget  # noqa: E402
import europewalks  # noqa: E402
import furniture  # noqa: E402
import markings  # noqa: E402
import navgraph  # noqa: E402
import parking  # noqa: E402
import roads  # noqa: E402
import roadsystemv3 as v3  # noqa: E402
import roadwear  # noqa: E402

SPEC_ENV = ("COUNTRY_CODE", "ROAD_DETAIL", "ROAD_MARKING_DENSITY", "BNE_ROAD_WEAR", "BNE_EU_ROAD_DETAILS")


@contextmanager
def env(**extra):
    """Temporarily set only the given spec values (others unset), restoring the environment after."""
    keep = {k: os.environ[k] for k in SPEC_ENV if k in os.environ}
    saved = dict(keep)
    try:
        for k in SPEC_ENV:
            os.environ.pop(k, None)
        for k, val in extra.items():
            os.environ[k] = val
        yield
    finally:
        for k in SPEC_ENV:
            os.environ.pop(k, None)
        os.environ.update(saved)


class EnvTest(unittest.TestCase):
    def test_unset_is_inactive_and_defaults(self):
        with env():
            self.assertIsNone(v3.country_code())
            self.assertIsNone(v3.detail_level())
            self.assertIsNone(v3.detail_tier())
            self.assertIsNone(v3.lod_px())
            self.assertEqual(v3.marking_density(), 1.0)
            self.assertEqual(v3.marking_density_explicit(), False)
            self.assertFalse(v3.active())
            self.assertEqual(v3.ram_scale(), 1.0)

    def test_country_aliases_and_invalid(self):
        cases = {"uk": "GB", "GBR": "GB", "United Kingdom": "GB", "england": "GB",
                 "Scotland": "GB",
                 "de": "DE", "Fr": "FR", "it": "IT", "es": "ES", "us": "US", "zzz": None, "123": None, "": None}
        for raw, want in cases.items():
            with env(COUNTRY_CODE=raw):
                self.assertEqual(v3.country_code(), want, raw)
        with env(COUNTRY_CODE="DE"):
            self.assertTrue(v3.active())
        with env(COUNTRY_CODE="nonsense"):
            self.assertFalse(v3.active())

    def test_detail_clamped_and_mapped(self):
        cases = {"0": (1, 0, 0.0), "1": (1, 0, 0.0), "2": (2, 1, 2.5), "3": (3, 2, 1.5),
                 "4": (4, 2, 1.0), "5": (5, 2, 0.6), "99": (5, 2, 0.6), "-3": (1, 0, 0.0)}
        for raw, (lvl, tier, lod) in cases.items():
            with env(ROAD_DETAIL=raw):
                self.assertEqual(v3.detail_level(), lvl, raw)
                self.assertEqual(v3.detail_tier(), tier, raw)
                self.assertEqual(v3.lod_px(), lod, raw)
                self.assertTrue(v3.active())
        with env(ROAD_DETAIL="high"):
            self.assertIsNone(v3.detail_level())
            self.assertFalse(v3.active())
        with env(ROAD_DETAIL="3"):
            self.assertEqual(v3.ram_scale(), 1.0)
        with env(ROAD_DETAIL="5"):
            self.assertEqual(v3.ram_scale(), 1.4)

    def test_marking_density_clamped(self):
        for raw, want in {"0.1": 0.1, "0": 0.1, "-2": 0.1, "0.5": 0.5, "1": 1.0, "2": 1.0}.items():
            with env(ROAD_MARKING_DENSITY=raw):
                self.assertEqual(v3.marking_density(), want, raw)
                self.assertTrue(v3.marking_density_explicit())
                self.assertTrue(v3.active())
        with env(ROAD_MARKING_DENSITY="lots"):
            self.assertEqual(v3.marking_density(), 1.0)
            self.assertFalse(v3.marking_density_explicit())
            self.assertFalse(v3.active())

    def test_hash_and_thinning_are_deterministic(self):
        a = [v3.h01("x", i) for i in range(20)]
        b = [v3.h01("x", i) for i in range(20)]
        self.assertEqual(a, b)
        self.assertTrue(all(0.0 <= x < 1.0 for x in a))
        with env(ROAD_MARKING_DENSITY="1.0"):
            self.assertTrue(all(v3.keep_marking("m", i) for i in range(50)))
        with env(ROAD_MARKING_DENSITY="0.5"):
            got = [v3.keep_marking("m", i) for i in range(200)]
            self.assertEqual(got, [v3.keep_marking("m", i) for i in range(200)])
            frac = sum(got) / len(got)
            self.assertGreater(frac, 0.3)
            self.assertLess(frac, 0.7)


class CountryHookTest(unittest.TestCase):
    def test_forced_country_overrides_navgraph(self):
        with env(COUNTRY_CODE="uk"):
            with mock.patch.object(navgraph, "country_near", side_effect=AssertionError("not consulted")):
                self.assertEqual(navgraph.country_at(None, 48.8, 2.3), "GB")
                self.assertEqual(navgraph.country_at(None, 48.8, 2.3, borders=True), "GB")
        with env():
            with mock.patch.object(navgraph, "country_near", return_value="FR"), \
                 mock.patch.object(navgraph, "border_country", return_value="DE"):
                self.assertEqual(navgraph.country_at(None, 48.8, 7.8, borders=False), "FR")
                self.assertEqual(navgraph.country_at(None, 48.8, 7.8, borders=True), "DE")

    def test_europewalks_forced_country(self):
        for code in ("GB", "DE", "FR", "IT", "ES"):
            with env(COUNTRY_CODE=code):
                self.assertTrue(europewalks.enabled(), code)
                self.assertEqual(europewalks.country_for(10.0, 50.0), code)
                got = europewalks.road_countries(object(), [True, False, True])
                self.assertEqual(list(got), [code, None, code])
        with env(COUNTRY_CODE="US"):
            self.assertFalse(europewalks.enabled())
            self.assertIsNone(europewalks.country_for(10.0, 50.0))
            got = europewalks.road_countries(object(), [True, False])
            self.assertEqual(list(got), [None, None], "US is not a European street-edge territory")
        with env():
            self.assertFalse(europewalks.enabled())


class WearDetailTest(unittest.TestCase):
    def test_tier_precedence(self):
        with env(ROAD_DETAIL="1"), mock.patch.object(roadwear, "ENV_TIER", None):
            self.assertEqual(roadwear.tier_of(None), 0)
            self.assertEqual(roadwear.tier_of("full"), 0)
        with env(ROAD_DETAIL="4"), mock.patch.object(roadwear, "ENV_TIER", None):
            self.assertEqual(roadwear.tier_of("off"), 2)
        with env(ROAD_DETAIL="1"), mock.patch.object(roadwear, "ENV_TIER", 1):
            self.assertEqual(roadwear.tier_of(None), 1, "BNE_ROAD_WEAR wins over ROAD_DETAIL")
        with env(), mock.patch.object(roadwear, "ENV_TIER", None):
            self.assertEqual(roadwear.tier_of(None), roadwear.DEFAULT_TIER)
            self.assertEqual(roadwear.tier_of("off"), 0)
            self.assertEqual(roadwear.tier_of({"tier": "basic"}), 1)

    def test_lod_px_default_from_road_detail(self):
        import earthd
        dummy = types.SimpleNamespace(lod_px=None, s=types.SimpleNamespace(lod_px=9.0))
        conn = types.SimpleNamespace(lod_px=None, s=dummy.s)
        with env(ROAD_DETAIL="5"):
            self.assertEqual(earthd.Connection.lod_px_now(types.SimpleNamespace(lod_px=None, s=dummy.s)), 0.6)
            self.assertEqual(earthd.Connection.lod_px_now(types.SimpleNamespace(lod_px=0.3, s=dummy.s)), 0.3,
                             "the mod's protocol lodPx still wins")
        with env():
            self.assertEqual(earthd.Connection.lod_px_now(conn), 9.0)

    def test_wear_condition_geography(self):
        self.assertEqual(v3.wear_condition(0.5), 0.5, "inactive: unchanged")
        with env(COUNTRY_CODE="GB"):
            self.assertAlmostEqual(v3.wear_condition(0.5), 0.45)
            self.assertEqual(v3.wear_condition(-1.0), -1.0, "unknown stays unknown")
            self.assertEqual(v3.wear_condition(0.02), 0.0, "clamped at 0")
        with env(COUNTRY_CODE="GB", ROAD_DETAIL="5"):
            self.assertAlmostEqual(v3.wear_condition(0.5), 0.37)
        with env(COUNTRY_CODE="IT"):
            self.assertAlmostEqual(v3.wear_condition(0.5), 0.44)
        with env():
            self.assertEqual(v3.preset("GB").code, "GB")
            self.assertEqual(v3.preset(None).code, "", "no forced country -> neutral default")

    def test_tile_chunks_accepts_country_and_is_deterministic(self):
        road = ("a", roads.Spec(10.0, "paved", False, "primary", False),
                np.array([[-300., 128., 0.], [500., 128., 0.]]), 0.0)
        with env(COUNTRY_CODE="GB", ROAD_DETAIL="3"):
            one = roadwear.tile_chunks([road], {}, (0, 0, 256, 256), 2, country="GB")
            two = roadwear.tile_chunks([road], {}, (0, 0, 256, 256), 2, country="GB")
            self.assertTrue(one)
            self.assertEqual([(c["m"], len(c.get("n", ()))) for c in one],
                             [(c["m"], len(c.get("n", ()))) for c in two])


class PavementTest(unittest.TestCase):
    def _spec(self):
        return roads.Spec(8.0, "paved", True, "residential", False)

    def test_tune_street_independent_sides_and_deterministic(self):
        walk = europewalks.Walk(1.65, 0.0, 0.13, "concrete")
        street = europewalks.Street(walk, walk, 0.0, False)
        spec = self._spec()
        with env(COUNTRY_CODE="GB"):
            a = v3.tune_street(street, "GB", -1.0, 53.0, spec, "Test Street")
            b = v3.tune_street(street, "GB", -1.0, 53.0, spec, "Test Street")
            self.assertEqual(a, b)
            palette = v3.preset("GB").pavements
            self.assertIn(a.left.surface, palette)
            self.assertIn(a.right.surface, palette)
            sides = set()
            for i in range(40):
                s = v3.tune_street(street, "GB", -1.0 - i * 0.01, 53.0, spec, "Test Street")
                sides.add((s.left.surface, s.right.surface))
            self.assertGreater(len(sides), 2)
            self.assertTrue(any(l != r or len(l) != len(r) for l, r in sides) or len({l for l, _ in sides}) > 1)
            for s in (a,):
                self.assertGreaterEqual(s.left.width, 0.85)
                self.assertLessEqual(s.left.width, 2.8)
            mapped = v3.tune_street(street, "GB", -1.0, 53.0, spec, "Test Street", vary_width=False)
            self.assertEqual((mapped.left.width, mapped.right.width), (1.65, 1.65),
                             "explicit mapped widths are kept")
        with env():
            self.assertIs(v3.tune_street(street, "GB", -1.0, 53.0, spec, "Test Street"), street)

    def test_plan_applies_tune_only_when_active(self):
        spec = self._spec()
        with mock.patch.object(europewalks, "_locality", return_value=("Testville", "city")):
            with env():
                base = europewalks.plan(spec, "GB", -1.0, 53.0, "Test Street", "both", None, (0.0, 0.0), False)
            with env(COUNTRY_CODE="GB"):
                tuned = europewalks.plan(spec, "GB", -1.0, 53.0, "Test Street", "both", None, (0.0, 0.0), False)
            with env(COUNTRY_CODE="DE"):
                de = europewalks.plan(spec, "DE", -1.0, 53.0, "Test Street", "both", None, (0.0, 0.0), False)
        self.assertTrue(base.street.walks())
        palette = v3.preset("GB").pavements
        for _, walk in tuned.street.walks():
            self.assertIn(walk.surface, palette)
        self.assertIn(de.street.left.surface, v3.preset("DE").pavements)
        # mapped width is respected even with v3 active
        with mock.patch.object(europewalks, "_locality", return_value=("Testville", "city")):
            with env(COUNTRY_CODE="GB"):
                mapped = europewalks.plan(spec, "GB", -1.0, 53.0, "Test Street", "both", 6.0, (0.0, 0.0), False)
        self.assertEqual(mapped.width, 6.0)

    def test_all_present_surfaces_map_to_materials(self):
        for token in v3.PAVEMENT_MATERIALS:
            self.assertTrue(v3.pavement_material(token))
        for p in v3.PRESETS.values():
            for token in p.pavements:
                self.assertIn(token, v3.PAVEMENT_MATERIALS, (p.code, token))

    def test_lane_count_presets(self):
        spec = roads.Spec(10.0, "paved", True, "primary", False)
        for code in ("GB", "DE", "FR", "IT", "ES", "US"):
            with env(COUNTRY_CODE=code):
                lc = v3.lane_count(spec)
                self.assertIn(lc, (2, 3, 4), code)
        with env():
            lc = v3.lane_count(spec)
            self.assertEqual(lc, 2, "unset defaults to 2")

    def test_lane_width_presets(self):
        spec = roads.Spec(10.0, "paved", True, "primary", False)
        for code in ("GB", "DE", "FR", "IT", "ES"):
            with env(COUNTRY_CODE=code):
                lw = v3.lane_width(spec)
                self.assertAlmostEqual(lw, 3.5, places=1, msg=f"{code} lane width")
        with env():
            lw = v3.lane_width(spec)
            self.assertAlmostEqual(lw, 3.5, places=1, msg="unset defaults to 3.5")
        # US has wider lanes
        with env(COUNTRY_CODE="US"):
            lw = v3.lane_width(spec)
            self.assertAlmostEqual(lw, 3.7, 1, "US lane width")

    def test_lane_count_residential_narrow(self):
        spec = roads.Spec(5.0, "paved", True, "residential", False)
        with env(COUNTRY_CODE="GB"):
            lc = v3.lane_count(spec)
            self.assertEqual(lc, 1, "residential GB: 1 lane")
        with env(COUNTRY_CODE="GB"):
            lw = v3.lane_width(spec)
            self.assertAlmostEqual(lw, 2.5, 1, "residential GB: narrow lanes")


class UKPaintTest(unittest.TestCase):
    LINE = np.array([[0.0, 0.0, 0.0], [100.0, 0.0, 0.0]])

    def _spec(self, cls="primary", urban=True, width=10.0, oneway=False):
        return roads.Spec(width, "paved", urban, cls, oneway)

    def test_paint_plan_variants_and_red_routes(self):
        with env():
            self.assertIsNone(v3.uk_paint_plan("GB", "primary", True, -0.12, 51.5, ("k",)))
        with env(COUNTRY_CODE="GB"):
            self.assertIsNotNone(v3.is_red_route("GB", "primary", True, -0.12, 51.5))
            self.assertFalse(v3.is_red_route("GB", "primary", True, -1.5, 53.0))
            self.assertFalse(v3.is_red_route("GB", "residential", True, -0.12, 51.5))
            red = v3.uk_paint_plan("GB", "primary", True, -0.12, 51.5, ("k",))
            self.assertTrue(red["red"])
            self.assertIn(red["kerb"], ("single_red", "double_red"))
            kerbs, centres = set(), set()
            for i in range(200):
                plan = v3.uk_paint_plan("GB", "residential", True, -1.0, 53.0, ("r", i))
                self.assertEqual(plan, v3.uk_paint_plan("GB", "residential", True, -1.0, 53.0, ("r", i)))
                kerbs.add(plan["kerb"])
                centres.add(plan["centre"])
            self.assertTrue({"double_yellow", "single_yellow", None} <= kerbs)
            self.assertEqual(centres, {"none", "white"})
        with env(COUNTRY_CODE="DE"):
            self.assertIsNone(v3.uk_paint_plan("GB", "primary", True, -0.12, 51.5, ("k",)),
                              "COUNTRY_CODE overrides the explicit country")

    def test_extras_uk_red_route_kerb_and_density(self):
        spec = self._spec("primary", True, 10.0)
        with env():
            base = roads.extras(spec, self.LINE, -0.12, country="GB", lat=51.5)
            again = roads._extras_base(spec, self.LINE, -0.12, country="GB")
            self.assertFalse(any(lk.get("m") == "bne_line_red" or lk.get("kind") == "kerb" for lk, _, _ in base))
            self.assertEqual([(lk.get("m"), lk.get("kind")) for lk, _, _ in base],
                             [(lk.get("m"), lk.get("kind")) for lk, _, _ in again])
        with env(COUNTRY_CODE="GB"):
            got = roads.extras(spec, self.LINE, -0.12, country="GB", lat=51.5)
            self.assertTrue(any(lk.get("m") == "bne_line_red" and lk.get("kind") == "kerb" for lk, _, _ in got),
                            "red route kerb line uses the v3 red material")
            self.assertEqual([(lk.get("m"), lk.get("kind"), len(ln)) for lk, _, ln in got],
                             [(lk.get("m"), lk.get("kind"), len(ln)) for lk, _, ln in
                              roads.extras(spec, self.LINE, -0.12, country="GB", lat=51.5)])
            # yellow kerb lines and suppressible centre on an urban residential street
            kinds = set()
            for i in range(80):
                items = roads.extras(self._spec("residential", True, 8.0), self.LINE, -1.0 - i * 0.005, country="GB",
                                     lat=53.0)
                kinds |= {(lk.get("m"), lk.get("kind")) for lk, _, _ in items}
            self.assertIn(("line_yellow", "kerb"), kinds)
            self.assertIn(("line_white", "text"), kinds)

    def test_extras_road_text_stop_and_a20(self):
        found = {}
        with env(COUNTRY_CODE="GB"):
            for cls in ("residential", "primary"):
                for i in range(200):
                    sp = self._spec(cls, True, 8.0 if cls == "residential" else 10.0)
                    items = roads.extras(sp, self.LINE, -0.12 - i * 0.0007, country="GB", lat=51.5)
                    texts = [it for it in items if it[0].get("kind") == "text"]
                    if texts:
                        found[cls] = texts
                        break
        self.assertIn("residential", found, "some town street gets painted STOP")
        self.assertIn("primary", found, "some A-road gets painted A20")
        self.assertTrue(all(len(ln) >= 2 for _, _, ln in found["residential"]))

    def test_marking_density_thins_deterministically(self):
        spec = self._spec("secondary", False, 10.0)
        line = np.array([[0.0, 0.0, 0.0], [300.0, 0.0, 0.0]])
        with env(COUNTRY_CODE="US", ROAD_MARKING_DENSITY="1.0"):
            full = roads.extras(spec, line, -76.0, country="US")
        with env(COUNTRY_CODE="US", ROAD_MARKING_DENSITY="0.2"):
            thin = roads.extras(spec, line, -76.0, country="US")
            thin2 = roads.extras(spec, line, -76.0, country="US")
        self.assertEqual(len(thin), len(thin2))
        self.assertLess(len(thin), len(full))
        self.assertGreaterEqual(len(thin), 0)

    def test_extras_unset_is_identical_to_base(self):
        spec = self._spec("secondary", False, 10.0)
        line = np.array([[0.0, 0.0, 0.0], [100.0, 0.0, 0.0]])
        with env():
            for country in ("GB", "US", "DE"):
                a = roads.extras(spec, line, -0.12, country=country, lat=51.5)
                b = roads._extras_base(spec, line, -0.12, country=country)
                self.assertEqual(len(a), len(b), country)
                for (la, wa, pa), (lb, wb, pb) in zip(a, b):
                    self.assertEqual(la, lb)
                    self.assertAlmostEqual(wa, wb)
                    np.testing.assert_array_equal(pa, pb)


class ExpansionTest(unittest.TestCase):
    def test_italy_and_spain_marking_styles(self):
        it = markings.style("IT")
        es = markings.style("ES")
        self.assertEqual(it.centre, "line_white")
        self.assertEqual(it.centre_urban, (3.0, 4.5))
        self.assertEqual(it.edge_motorway, 0.20)
        self.assertEqual(es.centre, "line_white")
        self.assertEqual(es.centre_rural, (2.0, 5.5))
        self.assertEqual(es.min_centre_m, 5.5)
        self.assertIsNot(it, markings._WHITE)
        self.assertIsNot(es, markings._WHITE)

    def test_all_six_presets_present(self):
        for code in ("GB", "DE", "FR", "IT", "ES", "US"):
            p = v3.preset(code)
            self.assertEqual(p.code, code)
            self.assertTrue(p.pavements)
            self.assertTrue(p.parking)
        self.assertTrue(v3.preset("GB").left_hand and v3.preset("GB").mph)
        self.assertTrue(v3.preset("US").mph and not v3.preset("US").europe_edges)
        for code in ("DE", "FR", "IT", "ES"):
            self.assertTrue(v3.preset(code).europe_edges)
            self.assertFalse(v3.preset(code).left_hand)


class LaneCountTest(unittest.TestCase):
    def test_lane_count_presets(self):
        spec = roads.Spec(10.0, "paved", True, "primary", False)
        for code in ("GB", "DE", "FR", "IT", "ES", "US"):
            with env(COUNTRY_CODE=code):
                lc = v3.lane_count(spec)
                self.assertIn(lc, (2, 3, 4), code)
        with env():
            lc = v3.lane_count(spec)
            self.assertEqual(lc, 2, "unset defaults to 2")

    def test_lane_width_presets(self):
        spec = roads.Spec(10.0, "paved", True, "primary", False)
        for code in ("GB", "DE", "FR", "IT", "ES"):
            with env(COUNTRY_CODE=code):
                lw = v3.lane_width(spec)
                self.assertAlmostEqual(lw, 3.5, places=1, msg=f"{code} lane width")
        with env():
            lw = v3.lane_width(spec)
            self.assertAlmostEqual(lw, 3.5, places=1, msg="unset defaults to 3.5")
        # US has wider lanes
        with env(COUNTRY_CODE="US"):
            lw = v3.lane_width(spec)
            self.assertAlmostEqual(lw, 3.7, 1, "US lane width")

    def test_lane_count_residential_narrow(self):
        spec = roads.Spec(5.0, "paved", True, "residential", False)
        with env(COUNTRY_CODE="GB"):
            lc = v3.lane_count(spec)
            self.assertEqual(lc, 1, "residential GB: 1 lane")
        with env(COUNTRY_CODE="GB"):
            lw = v3.lane_width(spec)
            self.assertAlmostEqual(lw, 2.5, 1, "residential GB: narrow lanes")


class SignTest(unittest.TestCase):
    def test_sign_material(self):
        for code in ("GB", "DE", "FR", "IT", "ES", "US"):
            with env(COUNTRY_CODE=code):
                mat = v3.sign_material("stop", code)
                self.assertIsNotNone(mat, f"stop sign material for {code}")
                mat = v3.sign_material("give_way", code)
                self.assertIsNotNone(mat, f"give_way sign material for {code}")
                mat = v3.sign_material("speed_limit", code)
                self.assertIsNotNone(mat, f"speed_limit sign material for {code}")

    def test_sign_pole(self):
        for code in ("GB", "DE", "FR", "IT", "ES", "US"):
            with env(COUNTRY_CODE=code):
                pole = v3.sign_pole("stop", code)
                self.assertIsNotNone(pole, f"stop sign pole for {code}")
                pole = v3.sign_pole("give_way", code)
                self.assertIsNotNone(pole, f"give_way sign pole for {code}")

    def test_traffic_light_config(self):
        for code in ("GB", "DE", "FR", "IT", "ES", "US"):
            with env(COUNTRY_CODE=code):
                cfg = v3.traffic_light_config(code)
                self.assertIn("colours", cfg)
                self.assertIn("arrangement", cfg)
                self.assertIn("mounting", cfg)

    def test_traffic_light_pole(self):
        for code in ("GB", "DE", "FR", "IT", "ES", "US"):
            with env(COUNTRY_CODE=code):
                pole = v3.traffic_light_pole(code)
                self.assertIsNotNone(pole, f"traffic light pole for {code}")


class FacadeTest(unittest.TestCase):
    pass  # placeholder


if __name__ == "__main__":
    unittest.main()

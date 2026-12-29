"""BNE_ROAD_FOLLOW (roads keep the land's crests and dips): grading.profile_sigma with the switch on and off."""
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import grading  # noqa: E402
import roads  # noqa: E402


def spec(cls, urban=False, **kw):
    return roads.Spec(7.0, "paved", urban, cls, **kw)


class FollowTest(unittest.TestCase):
    def test_off_is_unchanged(self):
        with mock.patch.object(grading, "FOLLOW_ON", False):
            self.assertEqual(grading.profile_sigma(spec("tertiary")), 20.0)
            self.assertEqual(grading.profile_sigma(spec("primary")), grading.SIGMA_MAJOR_M)

    def test_on_shorter_for_minor_classes_majors_kept(self):
        with mock.patch.object(grading, "FOLLOW_ON", True):
            self.assertEqual(grading.profile_sigma(spec("tertiary")), 6.0)
            self.assertEqual(grading.profile_sigma(spec("primary")), 12.0)
            self.assertEqual(grading.profile_sigma(spec("tertiary", link=True)), grading.FOLLOW_LINK_SIGMA_M)
            self.assertEqual(grading.profile_sigma(spec("motorway")), grading.SIGMA_MAJOR_M)
            self.assertEqual(grading.profile_sigma(spec("trunk")), grading.SIGMA_MAJOR_M)
            self.assertEqual(grading.profile_sigma(roads.Spec(4.0, "gravel", False, "track")),
                             grading.DIRT_SIGMA_MINOR_M)      # dirt roads as before

    def test_median_shorter_below_trunk_roads_only(self):
        with mock.patch.object(grading, "FOLLOW_ON", False):
            self.assertEqual(grading.profile_median(spec("tertiary")), grading.MEDIAN_M)
        with mock.patch.object(grading, "FOLLOW_ON", True):
            self.assertEqual(grading.profile_median(spec("tertiary")), grading.FOLLOW_MEDIAN_M)
            self.assertEqual(grading.profile_median(spec("primary", link=True)), grading.FOLLOW_MEDIAN_M)
            # (motorways and trunks keep the long median that takes coarse elevation's tree and bridge spikes out, #271)
            self.assertEqual(grading.profile_median(spec("motorway")), grading.MEDIAN_M)
            self.assertEqual(grading.profile_median(spec("trunk")), grading.MEDIAN_M)
            self.assertEqual(grading.profile_median(roads.Spec(4.0, "gravel", False, "track")), grading.DIRT_MEDIAN_M)
        self.assertEqual(grading.MEDIAN_M, float(os.environ.get("BNE_GRADE_MEDIAN", "24")))   # (never changed in place)

    def test_on_keeps_a_100m_dip(self):
        s = np.arange(0.0, 600.0, grading.PROFILE_STEP)
        z = -2.0 * np.exp(-((s - 300.0) / 25.0) ** 2)         # a 2 m dip about 100 m across
        kept = {}
        for on in (False, True):
            with mock.patch.object(grading, "FOLLOW_ON", on):
                zs = grading.smooth_profile(z, grading.PROFILE_STEP, grading.profile_sigma(spec("tertiary")))
            kept[on] = -float(zs.min()) / 2.0
        self.assertLess(kept[False], 0.7)
        self.assertGreater(kept[True], 0.85)

    def test_profile_half_by_class(self):
        self.assertEqual(grading.profile_half(spec("residential")), 4.0)
        self.assertEqual(grading.profile_half(spec("tertiary")), 6.0)
        self.assertEqual(grading.profile_half(spec("primary")), 8.0)
        self.assertEqual(grading.profile_half(spec("motorway")), 12.0)
        self.assertEqual(grading.profile_half(spec("motorway", link=True)), grading.FOLLOW_LINK_HALF_M)

    def test_profile_reach_is_the_shape_filters_own_support(self):
        with mock.patch.object(grading, "FOLLOW_ON", True):
            self.assertEqual(grading.profile_reach(spec("motorway")),
                             max(grading.SPIKE_MAX_M, 12.0) + grading.PROFILE_STEP)
            self.assertEqual(grading.profile_reach(spec("residential")), 10.0)
            self.assertLess(grading.profile_reach(spec("motorway")), 3.0 * grading.profile_sigma(spec("motorway")))
            self.assertEqual(grading.profile_reach(spec("tertiary"), coarse=True), 3.0 * 20.0 + grading.PROFILE_STEP)
        with mock.patch.object(grading, "FOLLOW_ON", False):
            self.assertEqual(grading.profile_reach(spec("motorway")),
                             3.0 * grading.SIGMA_MAJOR_M + grading.PROFILE_STEP)

    def test_coarse_elevation_keeps_the_long_gaussian_with_follow_on(self):
        with mock.patch.object(grading, "FOLLOW_ON", True):
            self.assertGreater(grading.profile_sigma(spec("tertiary"), coarse=True), grading.profile_sigma(spec("tertiary")))
            self.assertEqual(grading.profile_sigma(spec("tertiary"), coarse=True), 20.0)
            self.assertEqual(grading.profile_sigma(spec("motorway"), coarse=True), grading.SIGMA_MAJOR_M)

    def test_shape_profile_keeps_grades_ends_and_hills_and_noise_falls(self):
        s = np.arange(0.0, 600.0, grading.PROFILE_STEP)
        ramp = 50.0 + 0.05 * s
        np.testing.assert_allclose(grading.shape_profile(ramp, grading.PROFILE_STEP, 8.0), ramp, atol=1e-9,
                                   err_msg="a constant grade stays, to the ends")
        hill = ramp + 2.0 * np.exp(-((s - 300.0) / 25.0) ** 2)
        for cls in ("residential", "tertiary", "primary", "motorway"):
            out = grading.shape_profile(hill, grading.PROFILE_STEP, grading.profile_half(spec(cls)))
            self.assertGreater(out[150] - ramp[150], 1.95, f"{cls}: the 2 m hill's crest kept (>97.5 %)")
            self.assertAlmostEqual(out[0], hill[0], places=9)
            self.assertAlmostEqual(out[-1], hill[-1], places=9)
        rng = np.random.default_rng(1)
        noisy = ramp + rng.normal(0.0, 0.5, len(s))
        out = grading.shape_profile(noisy, grading.PROFILE_STEP, 4.0)
        self.assertLess(float(np.std(out - ramp)), 0.25, "0.5 m sample noise falls to ~0.2 m")

    def test_shape_profile_removes_a_bridge_deck_spike(self):
        s = np.arange(0.0, 400.0, grading.PROFILE_STEP)
        ground = 50.0 + 0.01 * s
        spiked = ground.copy()
        spiked[74:77] += 8.5                   # 8.5 m over 3 samples (6 m), GitHub #271
        out = grading.shape_profile(spiked, grading.PROFILE_STEP, 4.0)
        self.assertLess(float(np.abs(out - ground).max()), 0.01, "no hump left, no dip either")

    def test_plan_follows_hills_on_fine_elevation_only(self):
        s = np.arange(0.0, 600.0, grading.PROFILE_STEP)
        xy = np.stack([s, np.zeros(len(s))], axis=1)
        hill = 100.0 + 2.0 * np.exp(-((s - 300.0) / 25.0) ** 2)
        with mock.patch.object(grading, "FOLLOW_ON", True):
            on = grading._plan(xy, hill, spec("residential"))
            coarse = grading._plan(xy, hill, spec("residential"), coarse=True)
            ramp = 50.0 + 0.01 * s
            spiked = ramp.copy()
            spiked[74:77] += 8.5
            fixed = grading._plan(xy, spiked, spec("residential"))
            self.assertLess(float(np.abs(fixed.z - np.interp(fixed.xy[:, 0], s, ramp)).max()), 0.02)
        with mock.patch.object(grading, "FOLLOW_ON", False):
            off = grading._plan(xy, hill, spec("residential"))
        self.assertGreater(float(on.z.max() - off.z.max()), 0.25, "the Gaussian flattened the hill; the shape filter keeps it")
        self.assertLess(float(coarse.z.max()), float(on.z.max()) - 0.25, "coarse elevation keeps the long smoothing")


if __name__ == "__main__":
    unittest.main()

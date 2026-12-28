import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geotiles  # noqa: E402
import pregen  # noqa: E402
import test_server  # noqa: E402


class FakeAreas:
    def __init__(self):
        self.areas = []
        self.n = 0

    def add(self, s, w, n, e, name="", mode="data", fast=False):
        self.n += 1
        aid = "a%d" % self.n
        self.areas.append({"id": aid, "name": name, "s": s, "w": w, "n": n, "e": e,
                           "state": "done", "done": 3, "total": 3, "msg": "", "mode": mode})
        return True, aid

    def command(self, aid, op):
        if op == "delete":
            self.areas = [a for a in self.areas if a["id"] != aid]
        return True

    def message(self):
        return {"areas": list(self.areas), "fast": ""}


class PregenSessionTest(test_server.ServerHarness):
    """pregen_query / pregen_select / pregen_start / pregen_build / pregen_pack through a session (pregen.py)."""

    def test_pregen_session(self):
        self.hello()
        s = self.server
        s.pregen = pregen.Pregen(os.path.join(self.tmp.name, "cache"), s)
        gx, gy = geotiles.tile_of(51.5, -0.1, 17)

        self.c.send({"type": "pregen_query", "id": 1, "x0": gx - 2, "y0": gy - 2, "x1": gx + 2, "y1": gy + 2})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_query_result" and m["id"] == 1, timeout=10)
        self.assertEqual((m["z"], m["w"], m["h"]), (17, 5, 5))
        self.assertEqual(len(base64.b64decode(m["cells"])), 25)
        self.assertFalse(m["available"])

        self.c.send({"type": "pregen_select", "id": 2, "x0": gx - 1, "y0": gy - 1, "x1": gx + 1, "y1": gy + 1})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 2, timeout=10)
        self.assertEqual(m["selectedCount"], 9)

        self.c.send({"type": "pregen_select", "id": 3, "s": 51.48, "w": -0.11, "n": 51.52, "e": -0.08})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 3, timeout=10)
        self.assertNotIn("error", m)
        self.assertGreater(m["selectedCount"], 0)

        # with areas + mapdata: start pregen (world area), then build after the tiles are built
        s.areas = FakeAreas()
        s.mapdata = object()
        built = set()

        def geo_prebuilt(gx_, gy_):
            return ("k%d_%d" % (gx_, gy_)) if (gx_, gy_) in built else None
        s.geo_prebuilt = geo_prebuilt

        self.c.send({"type": "pregen_select", "id": 4, "x0": gx, "y0": gy, "x1": gx + 1, "y1": gy + 1})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 4, timeout=10)
        self.assertEqual(m["selectedCount"], 4)

        self.c.send({"type": "pregen_start", "id": 5, "name": "Test Map", "fast": True})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 5, timeout=10)
        self.assertNotIn("error", m)
        self.assertEqual(m["area"]["mode"], "world")
        self.assertEqual(s.areas.areas[0]["mode"], "world")

        self.c.send({"type": "pregen_build", "id": 6, "name": "Test Map"})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 6, timeout=10)
        self.assertIn("not built", m.get("error", ""))

        built.update(s.pregen.selected)
        self.c.send({"type": "pregen_build", "id": 7, "name": "Test Map"})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 7, timeout=10)
        self.assertNotIn("error", m)
        pid = m["pack"]["id"]
        self.assertEqual(m["pack"]["tiles"], 4)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "cache", "fixedmaps", pid, "manifest.json")))

        self.c.send({"type": "pregen_query", "id": 8, "x0": gx - 1, "y0": gy - 1, "x1": gx + 2, "y1": gy + 2})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_query_result" and m["id"] == 8, timeout=10)
        cells = base64.b64decode(m["cells"])
        self.assertEqual(sum(1 for c in cells if c & 4), 4)
        self.assertEqual(sum(1 for c in cells if c & 2), 4)

        self.c.send({"type": "pregen_cmd", "id": 9, "op": "delete"})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 9, timeout=10)
        self.assertIsNone(m["area"])

        self.c.send({"type": "pregen_pack", "id": 10, "pack": pid, "op": "delete"})
        m, _ = self.c.until(lambda m: m["type"] == "pregen_result" and m["id"] == 10, timeout=10)
        self.assertIsNone(m["pack"])
        self.assertEqual(m["packs"], [])


if __name__ == "__main__":
    unittest.main()

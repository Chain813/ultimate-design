"""Controlled metric fixtures only. No live calls, paid model or physical survey."""
from copy import deepcopy
import json
from unittest import TestCase

from pyproj import Transformer
from shapely.geometry import LineString, Point, box, mapping
from shapely.ops import transform

from desktop.backend.harness_r1 import gis_tools as gis


_to_geographic = Transformer.from_crs("EPSG:32648", "EPSG:4326", always_xy=True)


def _geo(geometry):
    def to_xy(x, y, z=None):
        return _to_geographic.transform(405000. + x, 3380000. + y)
    return json.loads(json.dumps(mapping(transform(to_xy, geometry))))


def point(x, y):
    return _geo(Point(x, y))


def route(*points):
    return _geo(LineString(points))


def rect(x0, y0, x1, y1):
    return _geo(box(x0, y0, x1, y1))


def _candidate(name, mode, at, x, y):
    return dict(ref=name, mode=mode, allowed=True, parcel_ref="plot_"+name,
                parcel=rect(x-50, y-25, x+50, y+55), from_node_ref=at,
                gate_node_ref="gate_"+name, width_m=2, path=route((x, 0), (x, y)),
                approved_corridor=rect(x-60, -20, x+60, y+60), evidence_refs=["test"])


def case():
    xs = [0, 450, 780, 960, 1640]
    nodes = [dict(node_ref="n"+str(i), level=0, geometry=point(x, 0)) for i, x in enumerate(xs)]
    nodes += [dict(node_ref="gate_old", level=0, geometry=point(780, 100)),
              dict(node_ref="gate_add", level=0, geometry=point(960, 200))]
    edges = [dict(edge_ref="e"+str(i), from_ref=f"n{i}", to_ref=f"n{i+1}", level=0,
                  access_status="verified", open_conditions="always", bidirectional=True,
                  geometry=route((a, 0), (b, 0)), length_m=1, evidence_refs=["test"])
             for i, (a, b) in enumerate(zip(xs, xs[1:]))]
    return dict(scope_ref="test-scope", crs="EPSG:4326", boundary=rect(-50, -120, 1700, 350),
                profile=dict(time="09:00", minutes=15, speed_mps=1, user_group="pedestrian"),
                walk_network=dict(nodes=nodes, edges=edges, barriers=[]),
                origins=[dict(ref=f"r{i}", node_ref=f"n{i}", population=k, evidence_refs=["test"])
                         for i, k in ((0, 80), (1, 20), (3, 10))],
                facilities=[dict(ref="base", node_ref="n4", verified=True, open_conditions="always",
                                 capacity=10, evidence_refs=["test"])],
                candidates=[_candidate("old", "reuse", "n2", 780, 100),
                            _candidate("add", "new", "n3", 960, 200)],
                locked=[])


def _both(scope):
    return {"A": gis.materialize(scope, "old"), "B": gis.materialize(scope, "add")}


class TestPlanningAccess(TestCase):
    def setUp(self):
        self.s = case()

    def test_planning_only_before_after_distances_and_unknown_adequacy(self):
        original = deepcopy(self.s)
        result = gis.compare(self.s, _both(self.s))
        self.assertTrue(result["comparable"])
        base = result["baseline"]
        a, b = result["alternatives"].values()
        for row, expected, covered in ((base, (1640, 1190, 680), 1),
                                       (a, (880, 430, 280), 3), (b, (1160, 710, 200), 2)):
            self.assertEqual(row["coverage"]["covered"], covered)
            for measured, distance in zip(row["origins"], expected):
                self.assertAlmostEqual(measured["seconds"], distance, places=3)
                self.assertAlmostEqual(measured["distance_m"], distance, places=3)
            self.assertIsNone(row["adequacy"])
        self.assertAlmostEqual(a["service_use_area_m2"], 8000, places=3)
        self.assertEqual(b["coverage"]["people"], 30)
        self.assertIsNone(a["capacity"])
        self.assertTrue(a["planning_only"])
        self.assertFalse(base["planning_only"])
        self.assertEqual(original, self.s)
        json.dumps(result, allow_nan=False)

    def test_edit_recomputes_and_keeps_ids(self):
        fc = gis.materialize(self.s, "old")
        marker, line, parcel = fc["features"]
        marker["geometry"] = point(780, 145)
        self.assertEqual(gis.evaluate(self.s, fc)["reason_code"], "disconnected_link")
        line["geometry"] = route((780, 0), (780, 145))
        result = gis.evaluate(self.s, fc)
        self.assertEqual(result["metrics"]["coverage"]["covered"], 2)
        self.assertAlmostEqual(result["metrics"]["proposed_walk_m"], 145, places=3)
        parcel["geometry"] = rect(760, 80, 800, 150)
        self.assertAlmostEqual(gis.evaluate(self.s, fc)["metrics"]["service_use_area_m2"], 2800, places=3)
        parcel["geometry"] = rect(760, 80, 800, 120)
        self.assertEqual(gis.evaluate(self.s, fc)["reason_code"], "outside_parcel")

    def test_profile_threshold_inclusive_and_slower_speed(self):
        fc = gis.materialize(self.s, "old")
        fc["features"][0]["geometry"] = point(780, 120)
        fc["features"][1]["geometry"] = route((780, 0), (780, 120))
        self.assertEqual(gis.evaluate(self.s, fc)["metrics"]["coverage"]["covered"], 3)
        self.s["profile"]["speed_mps"] = .8
        self.assertEqual(gis.evaluate(self.s, fc)["metrics"]["coverage"]["covered"], 2)

    def test_denied_network_fails_closed(self):
        for change in [dict(access_status="private"), dict(open_conditions=["09:00-09:12"]),
                       dict(level=1), dict(level=None), dict(evidence_refs=[]),
                       dict(stitched=True), dict(inferred=True), dict(bidirectional=None),
                       dict(allowed_groups=["staff"]), dict(geometry=route((13, 0), (16, 10)))]:
            s = deepcopy(self.s)
            for edge in s["walk_network"]["edges"]:
                edge.update(change)
            with self.subTest(change=change):
                self.assertEqual(gis.inventory(s)["reason_code"], "no_verified_network")
                with self.assertRaisesRegex(ValueError, "no_verified_network"):
                    gis.materialize(s, "old")
        self.s["walk_network"] = None
        self.assertEqual(gis.inventory(self.s)["reason_code"], "no_verified_network")

    def test_hours_across_midnight(self):
        self.s["profile"]["time"] = "23:50"
        self.s["walk_network"]["edges"][1]["open_conditions"] = ["23:00-00:06"]
        self.assertEqual(gis.inventory(self.s)["counts"]["verified_edges"], 4)
        self.s["walk_network"]["edges"][1]["open_conditions"] = ["23:00-00:05"]
        self.assertEqual(gis.inventory(self.s)["counts"]["verified_edges"], 3)

    def test_unverified_connection_does_not_report_zero(self):
        self.s["walk_network"]["barriers"] = [route((220, -10), (220, 10))]
        result = gis.evaluate(self.s, gis.materialize(self.s, "old"))
        summary = result["metrics"]["coverage"]
        self.assertEqual(summary["unknown"], 1)
        self.assertIsNone(summary["ratio"])
        self.assertIsNone(summary["people"])
        self.assertIsNone(result["metrics"]["origins"][0]["seconds"])

    def test_reverse_multisource_respects_one_way(self):
        edge = self.s["walk_network"]["edges"][0]
        edge.update(bidirectional=False, from_ref="n1", to_ref="n0",
                    geometry=route((450, 0), (0, 0)))
        metrics = gis.evaluate(self.s, gis.materialize(self.s, "old"))["metrics"]
        self.assertEqual(metrics["coverage"]["unknown"], 1)
        self.assertEqual(metrics["origins"][0]["status"], "unknown")
        self.assertEqual(metrics["origins"][1]["status"], "covered")

    def test_missing_population_capacity_and_zero(self):
        self.s["origins"][0]["population"] = 0
        chosen = gis.materialize(self.s, "old")
        result = gis.evaluate(self.s, chosen)
        self.assertEqual(result["metrics"]["coverage"]["people"], 30)
        del self.s["origins"][1]["population"]
        self.s["facilities"] = []
        result = gis.evaluate(self.s, chosen)
        self.assertIsNone(result["baseline"]["coverage"]["covered"])
        self.assertIsNone(result["metrics"]["coverage"]["people"])
        del self.s["origins"]
        result = gis.evaluate(self.s, chosen)
        self.assertEqual(result["metrics"]["coverage"]["basis"], "network_nodes")
        self.assertIsNone(result["metrics"]["coverage"]["people"])
        self.assertIsNone(result["metrics"]["capacity"])

    def test_outside_context_is_not_cut_but_proposals_stay_inside(self):
        self.s["boundary"] = rect(-50, -50, 1100, 350)
        variants = _both(self.s)
        self.assertEqual(gis.compare(self.s, variants)["baseline"]["coverage"]["covered"], 1)
        self.s["boundary"] = rect(-50, -50, 1100, 125)
        self.assertEqual(gis.evaluate(self.s, variants["A"])["reason_code"], "outside_scope")

    def test_disallow_forged_lineage_and_copying_A_to_B(self):
        variants = _both(self.s)
        a = variants["A"]
        self.assertFalse(gis.compare(self.s, dict(A=a, B=a))["comparable"])
        self.s["scope_ref"] = "other-project"
        self.assertEqual(gis.evaluate(self.s, a)["reason_code"], "feature_lineage_mismatch")
        self.s["scope_ref"] = "test-scope"
        a["features"][1]["properties"]["width_m"] = .01
        self.assertEqual(gis.evaluate(self.s, a)["reason_code"], "feature_lineage_mismatch")
        self.s["walk_network"]["nodes"].append(self.s["walk_network"]["nodes"][0])
        self.assertEqual(gis.inventory(self.s)["status"], "blocked")

    def test_site_permission_and_swept_width(self):
        fc = gis.materialize(self.s, "old")
        self.s["locked"] = [rect(780.5, 12, 781.5, 17)]
        self.assertEqual(gis.evaluate(self.s, fc)["reason_code"], "locked_conflict")
        self.s["walk_network"]["barriers"] = self.s.pop("locked")
        self.assertEqual(gis.evaluate(self.s, fc)["reason_code"], "barrier_conflict")
        self.s["walk_network"]["barriers"] = []
        self.s["candidates"][0]["approved_corridor"] = rect(779.2, 0, 782, 150)
        self.assertEqual(gis.evaluate(self.s, fc)["reason_code"], "outside_corridor")
        self.s["candidates"][0]["allowed"] = False
        self.assertEqual(gis.inventory(self.s)["reason_code"], "no_eligible_pair")
        self.assertEqual(gis.evaluate(self.s, fc)["reason_code"], "site_not_permitted")

    def test_unknown_and_duplicate_inputs_are_not_silent_defaults(self):
        self.s["candidates"][0]["evidence_refs"] = []
        with self.assertRaisesRegex(ValueError, "missing_candidate_evidence"):
            gis.materialize(self.s, "old")
        self.s["origins"].append(self.s["origins"][0])
        self.assertEqual(gis.inventory(self.s)["reason_code"], "invalid_or_duplicate_origins")

    def test_paged_inventory_is_stable_and_not_an_export_of_raw_fields(self):
        self.s["origins"] = [dict(ref=f"r{i:05}", node_ref=f"n{i%4}", evidence_refs=["test"])
                             for i in range(10005)]
        audit = gis.inventory(self.s)
        self.assertEqual(audit["counts"]["origins"], 10005)
        page = gis.evidence_page(self.s, "origins", 10000, 50)
        self.assertEqual(len(page["items"]), 5)
        self.assertFalse(page["has_more"])
        self.assertNotIn("coordinates", json.dumps(page))
        self.s["origins"].reverse()
        self.assertEqual(gis.evidence_page(self.s, "origins", 10000, 50), page)
        self.assertEqual(gis.evidence_page(self.s, "nodes", -1)["status"], "blocked")
        self.assertEqual(gis.evidence_page(self.s, "edges", 0, 257)["status"], "blocked")

    def test_groups_must_be_lists_no_substring_or_partial_membership(self):
        for invalid in ("nonpedestrian", [], ["pedestrian", None], {"pedestrian": 1}, [1], None):
            with self.subTest(allowed_groups=invalid):
                s = deepcopy(self.s)
                for kind in ("facilities", "candidates"):
                    s[kind][0]["allowed_groups"] = invalid
                    row = next(r for r in gis.evidence_page(s, kind)["items"]
                               if r["ref"] == s[kind][0]["ref"])
                    self.assertFalse(row["eligible"])
                    self.assertEqual(row["reason_code"], "group_restricted")
                s["walk_network"]["edges"][0]["allowed_groups"] = invalid
                self.assertEqual(gis.inventory(s)["counts"]["verified_edges"], 3)

    def test_different_refs_and_modes_do_not_make_identical_sites_distinct(self):
        pair = self.s["candidates"]
        pair[1] = dict(pair[0], mode="new", ref="add", parcel_ref="alias")
        pair[1]["parcel"] = deepcopy(pair[0]["parcel"])
        pair[1]["parcel"]["coordinates"][0].reverse()
        result = gis.compare(self.s, _both(self.s))
        self.assertFalse(result["comparable"])
        self.assertEqual(result["reason_code"], "duplicate_geometry")

    def test_path_generated_from_anchors_only_under_valid_swept_envelope(self):
        row = self.s["candidates"][0]
        del row["path"]
        fc = gis.materialize(self.s, "old")
        link = fc["features"][1]
        self.assertEqual(link["properties"]["path_origin"], "generated_straight")
        self.assertTrue(link["properties"]["planning_only"])
        self.assertEqual(link["geometry"], route((780, 0), (780, 100)))
        self.assertNotIn("path", row)
        result = gis.evaluate(self.s, fc)
        self.assertEqual(result["metrics"]["coverage"]["covered"], 3)
        self.assertEqual(result["baseline"]["coverage"]["covered"], 1)
        self.s["walk_network"]["barriers"] = [rect(780.5, 12, 781.5, 17)]
        with self.assertRaisesRegex(ValueError, "barrier_conflict"):
            gis.materialize(self.s, "old")
        self.s["walk_network"]["barriers"] = []
        row["path"] = route((780, 0), (765, 90))
        with self.assertRaisesRegex(ValueError, "disconnected_link"):
            gis.materialize(self.s, "old")

    def test_boolean_cannot_stand_in_for_a_trusted_numeric_property(self):
        self.s["candidates"][0]["width_m"] = 1
        fc = gis.materialize(self.s, "old")
        fc["features"][1]["properties"]["width_m"] = True
        self.assertEqual(gis.evaluate(self.s, fc)["reason_code"], "feature_lineage_mismatch")

    def test_candidate_page_preview_matches_whole_network_comparison(self):
        proposals = _both(self.s)
        actual = gis.compare(self.s, proposals)["alternatives"]
        page = gis.evidence_page(self.s, "candidates")
        for row in page["items"]:
            metrics = actual["A" if row["mode"] == "reuse" else "B"]
            self.assertEqual(row["coverage"], metrics["coverage"])
            self.assertEqual(row["service_use_area_m2"], metrics["service_use_area_m2"])
            self.assertEqual(row["proposed_walk_m"], metrics["proposed_walk_m"])
            self.assertNotIn("origins", row)
        self.s["candidates"][0]["allowed"] = False
        page = gis.evidence_page(self.s, "candidates")
        rejected = next(row for row in page["items"] if not row["eligible"])
        self.assertNotIn("coverage", rejected)

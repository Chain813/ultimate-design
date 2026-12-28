"""Strict TDD Parity, Fallback, Edge-Case, ABI-Fuzz & Speedup Benchmark Suite for Rust Spatial Kernel v2."""
from __future__ import annotations

import ctypes
import math
import os
import time
from typing import Any

import networkx as nx
import numpy as np
import pytest
from shapely.geometry import MultiPolygon, Point, Polygon

from desktop.backend.harness_core.rust_spatial_kernel import (
    get_rust_spatial_kernel_status,
    is_rust_spatial_kernel_available,
    load_rust_spatial_kernel,
    reset_rust_spatial_kernel_cache,
    rust_csr_multi_source_dijkstra_cutoff,
    rust_d8_flow_routing,
    rust_grid_lcp_corridors,
    rust_priority_flood_pond_depth,
    rust_raycast_triangles_any,
    rust_raycast_triangles_first_hit,
    rust_sunlight_25d_dual_sweep,
    rust_transit_td_dijkstra,
)
from desktop.backend.harness_engineering.spatial_fields import (
    _D8_OFFSETS,
    _priority_flood_pond_depth,
    solve_spatial_sponge_hydrology,
    solve_wind_ventilation_corridor,
)
from desktop.backend.harness_health.transit_isochrone import (
    _batch_road_dijkstra_cutoff,
    _pack_td_transit_csr,
    _run_time_dependent_dijkstra,
    solve_multimodal_transit_isochrone,
)
from desktop.backend.harness_modeling.mesh_3d import (
    _ray_triangles_first_hit,
    _raycast_mesh_list_any,
    raytrace_scene_3d,
)
from desktop.backend.harness_modeling.scene_ir import build_scene_ir_from_geometries
from desktop.backend.harness_planning.sunlight_fire import (
    _evaluate_sunshine_window_dual,
    _prepare_vectorized_caster_pack,
    solve_sunlight_and_fire,
)


# ---------------------------------------------------------------------------
# Helpers for deterministic synthetic fixtures
# ---------------------------------------------------------------------------
def _make_rect_wgs(lon0: float, lat0: float, dlon: float, dlat: float) -> dict[str, Any]:
    return {
        "type": "Polygon",
        "coordinates": [[
            [lon0, lat0],
            [lon0 + dlon, lat0],
            [lon0 + dlon, lat0 + dlat],
            [lon0, lat0 + dlat],
            [lon0, lat0],
        ]],
    }


def _make_box_tris(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> np.ndarray:
    v = np.array([
        [x0, y0, z0],
        [x1, y0, z0],
        [x1, y1, z0],
        [x0, y1, z0],
        [x0, y0, z1],
        [x1, y0, z1],
        [x1, y1, z1],
        [x0, y1, z1],
    ], dtype=np.float64)
    faces = [
        (0, 1, 2), (0, 2, 3),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (2, 3, 7), (2, 7, 6),
        (1, 2, 6), (1, 6, 5),
        (3, 0, 4), (3, 4, 7),
    ]
    return np.array([[v[a], v[b], v[c]] for a, b, c in faces], dtype=np.float64)


def _py_d8_reference(
    z: np.ndarray,
    finite_mask: np.ndarray,
    parcel_mask: np.ndarray,
    dx: float,
    dy: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    nrows, ncols = z.shape
    step_dists = [math.hypot(dr * dy, dc * dx) for dr, dc in _D8_OFFSETS]
    rec_r = np.full((nrows, ncols), -1, dtype=np.int32)
    rec_c = np.full((nrows, ncols), -1, dtype=np.int32)
    for r in range(nrows):
        for c in range(ncols):
            if not finite_mask[r, c]:
                continue
            zc = float(z[r, c])
            best_slope = 0.0
            br, bc = -1, -1
            for (dr, dc), dstep in zip(_D8_OFFSETS, step_dists, strict=True):
                nr, nc = r + dr, c + dc
                if 0 <= nr < nrows and 0 <= nc < ncols and finite_mask[nr, nc]:
                    dz = zc - float(z[nr, nc])
                    if dz > 1e-9:
                        slp = dz / dstep
                        if slp > best_slope:
                            best_slope = slp
                            br, bc = nr, nc
            rec_r[r, c] = br
            rec_c[r, c] = bc
    active_coords = [
        (float(z[r, c]), r, c)
        for r in range(nrows)
        for c in range(ncols)
        if parcel_mask[r, c] and finite_mask[r, c]
    ]
    active_coords.sort(key=lambda t: (-t[0], t[1], t[2]))
    flow_acc = np.where(parcel_mask, 1.0, 0.0)
    for _, r, c in active_coords:
        nr, nc = int(rec_r[r, c]), int(rec_c[r, c])
        if nr >= 0 and nc >= 0:
            flow_acc[nr, nc] += flow_acc[r, c]
    return rec_r, rec_c, flow_acc


# ---------------------------------------------------------------------------
# 1. Loader, Env-Var Disable, ABI Gate & Fuzz/Error Handling
# ---------------------------------------------------------------------------
def test_loader_available_and_env_disable_cleanly_falls_back(monkeypatch: pytest.MonkeyPatch):
    assert is_rust_spatial_kernel_available() is True
    lib = load_rust_spatial_kernel()
    assert lib is not None
    status = get_rust_spatial_kernel_status()
    assert status["rust_available"] is True
    assert status["mode"] == "rust_cdylib"
    assert status["abi_version"] >= 2
    assert status["dll_path"]

    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    assert is_rust_spatial_kernel_available() is False
    assert load_rust_spatial_kernel() is None
    assert get_rust_spatial_kernel_status()["mode"] == "python_fallback"

    z = np.ones((4, 4), dtype=np.float64)
    m = np.ones((4, 4), dtype=bool)
    assert rust_priority_flood_pond_depth(z, m) is None
    assert rust_d8_flow_routing(z, m, m, 5.0, 5.0) is None
    assert rust_raycast_triangles_any(np.zeros((1, 3)), np.ones((1, 3)), np.zeros((1, 3, 3))) is None
    assert rust_raycast_triangles_first_hit(np.zeros((1, 3)), np.ones((1, 3)), np.zeros((1, 3, 3))) is None
    assert rust_grid_lcp_corridors(z, m, 5.0, 5.0, np.array([0], dtype=np.int32), np.array([15], dtype=np.int32)) is None
    assert rust_csr_multi_source_dijkstra_cutoff(
        2, np.array([0, 1, 1], dtype=np.uint32), np.array([1], dtype=np.uint32),
        np.array([1.0], dtype=np.float64), np.array([0], dtype=np.uint32), 10.0,
    ) is None


def test_loader_handles_missing_dll_gracefully(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from desktop.backend.harness_core import rust_spatial_kernel as rsk

    monkeypatch.setattr(rsk, "_candidate_rust_dll_paths", lambda: [tmp_path / "nonexistent.dll"])
    reset_rust_spatial_kernel_cache()
    try:
        assert is_rust_spatial_kernel_available() is False
        assert load_rust_spatial_kernel() is None
    finally:
        monkeypatch.undo()
        reset_rust_spatial_kernel_cache()
    assert is_rust_spatial_kernel_available() is True


def test_loader_skips_incompatible_old_abi_v1_dll(monkeypatch: pytest.MonkeyPatch, tmp_path):
    import ctypes
    from desktop.backend.harness_core import rust_spatial_kernel as rsk

    fake_dll = tmp_path / "old_v1.dll"
    fake_dll.write_bytes(b"fake")

    class _OldV1Lib:
        def rs_kernel_abi_version(self) -> int:
            return 1

    class _NoAbiSymbolLib:
        pass

    monkeypatch.setattr(rsk, "_candidate_rust_dll_paths", lambda: [fake_dll])
    monkeypatch.setattr(ctypes, "CDLL", lambda _path: _OldV1Lib())
    reset_rust_spatial_kernel_cache()
    try:
        assert is_rust_spatial_kernel_available() is False
        assert load_rust_spatial_kernel() is None
    finally:
        reset_rust_spatial_kernel_cache()

    monkeypatch.setattr(ctypes, "CDLL", lambda _path: _NoAbiSymbolLib())
    try:
        assert is_rust_spatial_kernel_available() is False
        assert load_rust_spatial_kernel() is None
    finally:
        monkeypatch.undo()
        reset_rust_spatial_kernel_cache()
    assert is_rust_spatial_kernel_available() is True


def test_ffi_invalid_inputs_and_zero_length_edge_cases():
    # Zero-length arrays never crash
    z0 = np.empty((0, 0), dtype=np.float64)
    m0 = np.empty((0, 0), dtype=bool)
    out0 = rust_priority_flood_pond_depth(z0, m0)
    assert out0 is not None and out0.shape == (0, 0)

    # Invalid dx <= 0 triggers C-ABI -1 -> None fallback
    z4 = np.ones((4, 4), dtype=np.float64)
    m4 = np.ones((4, 4), dtype=bool)
    assert rust_d8_flow_routing(z4, m4, m4, 0.0, 5.0) is None
    assert rust_d8_flow_routing(z4, m4, m4, -1.0, 5.0) is None
    assert rust_d8_flow_routing(z4, m4, m4, float("nan"), 5.0) is None

    # Raycast zero rays & zero tris & NaN max_t
    empty_rays = np.empty((0, 3), dtype=np.float64)
    empty_tris = np.empty((0, 3, 3), dtype=np.float64)
    hit_empty = rust_raycast_triangles_any(empty_rays, empty_rays, empty_tris)
    assert hit_empty is not None and hit_empty.shape == (0,)
    hit_no_tri, t_no_tri = rust_raycast_triangles_first_hit(
        np.zeros((3, 3)), np.array([[0.0, 0.0, 1.0]] * 3), empty_tris
    )
    assert not np.any(hit_no_tri) and np.all(np.isinf(t_no_tri))
    assert rust_raycast_triangles_any(np.zeros((1, 3)), np.ones((1, 3)), empty_tris, max_t=float("nan")) is None

    # Negative CSR weight -> None
    assert rust_csr_multi_source_dijkstra_cutoff(
        2, np.array([0, 1, 1], dtype=np.uint32), np.array([1], dtype=np.uint32),
        np.array([-2.0], dtype=np.float64), np.array([0], dtype=np.uint32), 100.0,
    ) is None

    # Invalid period_mode -> None
    assert rust_transit_td_dijkstra(
        t0_min=480.0,
        max_budget_min=30.0,
        period_mode=99,
        n_stops=2,
        origin_stop_ids=np.array([0], dtype=np.uint32),
        origin_walk_mins=np.array([1.0], dtype=np.float64),
    ) is None


def test_adversarial_csr_bounds_and_hardened_abi_validation():
    """Verify both Python defense-in-depth (None) and raw Rust C-ABI (-1) reject invalid CSR/domain inputs."""
    lib = load_rust_spatial_kernel()
    assert lib is not None

    # --- 1) Sunlight 2.5D adversarial cases ---
    ring_xy = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]], dtype=np.float64)
    pt_xy = np.array([[5.0, -1.0]], dtype=np.float64)
    pt_owner = np.array([1], dtype=np.int32)
    pt_need_blk = np.array([1], dtype=np.uint8)
    ux = np.array([0.0], dtype=np.float64)
    uy = np.array([-1.0], dtype=np.float64)
    eff_h = np.array([10.0], dtype=np.float64)
    p_owner = np.array([0], dtype=np.int32)
    p_ctx = np.array([0], dtype=np.uint8)
    valid_pro = np.array([0, 1], dtype=np.uint32)
    valid_rvo = np.array([0, 4], dtype=np.uint32)
    out_post = np.empty(1, dtype=np.int32)
    out_blk = np.empty(1, dtype=np.int32)

    def _raw_sun(pro, n_rings, rvo, n_verts, eh, own, blk_ptr):
        return int(
            lib.rs_sunlight_25d_dual_sweep(
                1,
                pro.ctypes.data,
                n_rings,
                rvo.ctypes.data,
                n_verts,
                ring_xy.ctypes.data,
                eh.ctypes.data,
                own.ctypes.data,
                p_ctx.ctypes.data,
                1,
                pt_xy.ctypes.data,
                pt_owner.ctypes.data,
                pt_need_blk.ctypes.data,
                1,
                ux.ctypes.data,
                uy.ctypes.data,
                0,
                out_post.ctypes.data,
                None,
                blk_ptr,
            )
        )

    # Non-zero part_ring_offsets[0]
    bad_pro_nz = np.array([1, 1], dtype=np.uint32)
    assert rust_sunlight_25d_dual_sweep(
        part_ring_offsets=bad_pro_nz, ring_vert_offsets=valid_rvo, ring_xy=ring_xy,
        part_eff_h=eff_h, part_owner=p_owner, part_is_ctx=p_ctx,
        pt_xy=pt_xy, pt_owner=pt_owner, step_ux=ux, step_uy=uy,
    ) is None
    assert _raw_sun(bad_pro_nz, 1, valid_rvo, 4, eff_h, p_owner, None) == -1

    # part_ring_offsets[-1] > n_rings_len
    bad_pro_oob = np.array([0, 5], dtype=np.uint32)
    assert rust_sunlight_25d_dual_sweep(
        part_ring_offsets=bad_pro_oob, ring_vert_offsets=valid_rvo, ring_xy=ring_xy,
        part_eff_h=eff_h, part_owner=p_owner, part_is_ctx=p_ctx,
        pt_xy=pt_xy, pt_owner=pt_owner, step_ux=ux, step_uy=uy,
    ) is None
    assert _raw_sun(bad_pro_oob, 1, valid_rvo, 4, eff_h, p_owner, None) == -1

    # Non-zero ring_vert_offsets[0]
    bad_rvo_nz = np.array([1, 4], dtype=np.uint32)
    assert rust_sunlight_25d_dual_sweep(
        part_ring_offsets=valid_pro, ring_vert_offsets=bad_rvo_nz, ring_xy=ring_xy,
        part_eff_h=eff_h, part_owner=p_owner, part_is_ctx=p_ctx,
        pt_xy=pt_xy, pt_owner=pt_owner, step_ux=ux, step_uy=uy,
    ) is None
    assert _raw_sun(valid_pro, 1, bad_rvo_nz, 4, eff_h, p_owner, None) == -1

    # ring_vert_offsets[-1] > n_verts_len
    bad_rvo_oob = np.array([0, 9], dtype=np.uint32)
    assert rust_sunlight_25d_dual_sweep(
        part_ring_offsets=valid_pro, ring_vert_offsets=bad_rvo_oob, ring_xy=ring_xy,
        part_eff_h=eff_h, part_owner=p_owner, part_is_ctx=p_ctx,
        pt_xy=pt_xy, pt_owner=pt_owner, step_ux=ux, step_uy=uy,
    ) is None
    assert _raw_sun(valid_pro, 1, bad_rvo_oob, 4, eff_h, p_owner, None) == -1

    # Negative & NaN part_eff_h
    for bad_h in (np.array([-1.0], dtype=np.float64), np.array([np.nan], dtype=np.float64)):
        assert rust_sunlight_25d_dual_sweep(
            part_ring_offsets=valid_pro, ring_vert_offsets=valid_rvo, ring_xy=ring_xy,
            part_eff_h=bad_h, part_owner=p_owner, part_is_ctx=p_ctx,
            pt_xy=pt_xy, pt_owner=pt_owner, step_ux=ux, step_uy=uy,
        ) is None
        assert _raw_sun(valid_pro, 1, valid_rvo, 4, bad_h, p_owner, None) == -1

    # Negative part_owner with blocker buffer non-NULL
    bad_own = np.array([-1], dtype=np.int32)
    assert rust_sunlight_25d_dual_sweep(
        part_ring_offsets=valid_pro, ring_vert_offsets=valid_rvo, ring_xy=ring_xy,
        part_eff_h=eff_h, part_owner=bad_own, part_is_ctx=p_ctx,
        pt_xy=pt_xy, pt_owner=pt_owner, step_ux=ux, step_uy=uy,
        pt_need_blocker=pt_need_blk, need_blockers=True,
    ) is None
    assert _raw_sun(valid_pro, 1, valid_rvo, 4, eff_h, bad_own, out_blk.ctypes.data) == -1

    # --- 2) Road CSR Dijkstra adversarial cases ---
    ci = np.array([1], dtype=np.uint32)
    wt = np.array([10.0], dtype=np.float64)
    srcs = np.array([0], dtype=np.uint32)
    out_off = np.empty(2, dtype=np.uint32)
    out_n = np.empty(4, dtype=np.uint32)
    out_d = np.empty(4, dtype=np.float64)
    total_n = ctypes.c_size_t(0)

    for bad_rp in (np.array([1, 1, 1], dtype=np.uint32), np.array([0, 3, 3], dtype=np.uint32)):
        assert rust_csr_multi_source_dijkstra_cutoff(2, bad_rp, ci, wt, srcs, 100.0) is None
        rc = int(
            lib.rs_csr_multi_source_dijkstra_cutoff(
                2, bad_rp.ctypes.data, 1, ci.ctypes.data, wt.ctypes.data,
                srcs.ctypes.data, 1, 100.0, 4,
                out_off.ctypes.data, out_n.ctypes.data, out_d.ctypes.data, ctypes.byref(total_n),
            )
        )
        assert rc == -1

    # --- 3) Transit TD Dijkstra adversarial cases ---
    o_ids = np.array([0], dtype=np.uint32)
    o_wlk = np.array([1.0], dtype=np.float64)
    out_b = np.empty(2, dtype=np.float64)
    out_a = np.empty(2, dtype=np.float64)

    def _raw_td(**ov: Any) -> int:
        return int(
            lib.rs_transit_td_dijkstra(
                ov.get("t0_min", 480.0),
                ov.get("max_budget_min", 30.0),
                ov.get("period_mode", 0),
                2,
                o_ids.ctypes.data,
                o_wlk.ctypes.data,
                1,
                ov.get("x_rp"),
                ov.get("n_xfers", 0),
                ov.get("x_to"),
                ov.get("x_min"),
                ov.get("s_rp"),
                ov.get("n_sched", 0),
                ov.get("s_to"),
                ov.get("s_lid"),
                ov.get("s_mode"),
                ov.get("s_doff"),
                ov.get("n_deps", 0),
                ov.get("s_deps"),
                ov.get("s_trav"),
                ov.get("h_rp"),
                ov.get("n_hw", 0),
                ov.get("h_to"),
                ov.get("h_lid"),
                ov.get("h_mode"),
                ov.get("h_trav"),
                ov.get("h_pk"),
                ov.get("h_opk"),
                ov.get("h_woff"),
                ov.get("n_wins", 0),
                ov.get("h_ws"),
                ov.get("h_we"),
                ov.get("h_whw"),
                out_b.ctypes.data,
                out_a.ctypes.data,
            )
        )

    # 3a) xfer_row_ptr non-zero[0] & OOB[-1]
    x_to = np.array([1], dtype=np.uint32)
    x_min = np.array([2.0], dtype=np.float64)
    for bad_xrp in (np.array([1, 1, 1], dtype=np.uint32), np.array([0, 3, 3], dtype=np.uint32)):
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            xfer_row_ptr=bad_xrp, xfer_to_stop=x_to, xfer_walk_min=x_min,
        ) is None
        assert _raw_td(x_rp=bad_xrp.ctypes.data, n_xfers=1, x_to=x_to.ctypes.data, x_min=x_min.ctypes.data) == -1

    # 3b) sched_row_ptr & sched_dep_offsets non-zero[0] / OOB[-1] & unsorted sched_deps_min
    s_rp_ok = np.array([0, 1, 1], dtype=np.uint32)
    s_to = np.array([1], dtype=np.uint32)
    s_lid = np.array([0], dtype=np.uint32)
    s_mode = np.array([1], dtype=np.uint8)
    s_doff_ok = np.array([0, 2], dtype=np.uint32)
    s_deps_ok = np.array([485.0, 495.0], dtype=np.float64)
    s_trav_ok = np.array([5.0, 5.0], dtype=np.float64)

    for bad_srp in (np.array([1, 1, 1], dtype=np.uint32), np.array([0, 4, 4], dtype=np.uint32)):
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            sched_row_ptr=bad_srp, sched_to_stop=s_to, sched_line_id=s_lid, sched_mode=s_mode,
            sched_dep_offsets=s_doff_ok, sched_deps_min=s_deps_ok, sched_trav_min=s_trav_ok,
        ) is None
        assert _raw_td(
            s_rp=bad_srp.ctypes.data, n_sched=1, s_to=s_to.ctypes.data, s_lid=s_lid.ctypes.data,
            s_mode=s_mode.ctypes.data, s_doff=s_doff_ok.ctypes.data, n_deps=2,
            s_deps=s_deps_ok.ctypes.data, s_trav=s_trav_ok.ctypes.data,
        ) == -1

    for bad_doff in (np.array([1, 2], dtype=np.uint32), np.array([0, 5], dtype=np.uint32)):
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            sched_row_ptr=s_rp_ok, sched_to_stop=s_to, sched_line_id=s_lid, sched_mode=s_mode,
            sched_dep_offsets=bad_doff, sched_deps_min=s_deps_ok, sched_trav_min=s_trav_ok,
        ) is None
        assert _raw_td(
            s_rp=s_rp_ok.ctypes.data, n_sched=1, s_to=s_to.ctypes.data, s_lid=s_lid.ctypes.data,
            s_mode=s_mode.ctypes.data, s_doff=bad_doff.ctypes.data, n_deps=2,
            s_deps=s_deps_ok.ctypes.data, s_trav=s_trav_ok.ctypes.data,
        ) == -1

    unsorted_deps = np.array([500.0, 490.0], dtype=np.float64)
    assert rust_transit_td_dijkstra(
        t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
        origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
        sched_row_ptr=s_rp_ok, sched_to_stop=s_to, sched_line_id=s_lid, sched_mode=s_mode,
        sched_dep_offsets=s_doff_ok, sched_deps_min=unsorted_deps, sched_trav_min=s_trav_ok,
    ) is None
    assert _raw_td(
        s_rp=s_rp_ok.ctypes.data, n_sched=1, s_to=s_to.ctypes.data, s_lid=s_lid.ctypes.data,
        s_mode=s_mode.ctypes.data, s_doff=s_doff_ok.ctypes.data, n_deps=2,
        s_deps=unsorted_deps.ctypes.data, s_trav=s_trav_ok.ctypes.data,
    ) == -1

    # 3c) hw_row_ptr / hw_win_offsets bounds + headway <= 0 + inverted window + t0 + budget = inf
    h_rp_ok = np.array([0, 1, 1], dtype=np.uint32)
    h_to = np.array([1], dtype=np.uint32)
    h_lid = np.array([0], dtype=np.uint32)
    h_mode = np.array([0], dtype=np.uint8)
    h_trav = np.array([5.0], dtype=np.float64)
    h_pk_ok = np.array([6.0], dtype=np.float64)
    h_opk_ok = np.array([12.0], dtype=np.float64)
    h_woff_ok = np.array([0, 1], dtype=np.uint32)
    h_ws_ok = np.array([420.0], dtype=np.float64)
    h_we_ok = np.array([600.0], dtype=np.float64)
    h_whw_ok = np.array([5.0], dtype=np.float64)

    for bad_hrp in (np.array([1, 1, 1], dtype=np.uint32), np.array([0, 3, 3], dtype=np.uint32)):
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            hw_row_ptr=bad_hrp, hw_to_stop=h_to, hw_line_id=h_lid, hw_mode=h_mode,
            hw_travel_min=h_trav, hw_peak_hw=h_pk_ok, hw_offpeak_hw=h_opk_ok,
        ) is None
        assert _raw_td(
            h_rp=bad_hrp.ctypes.data, n_hw=1, h_to=h_to.ctypes.data, h_lid=h_lid.ctypes.data,
            h_mode=h_mode.ctypes.data, h_trav=h_trav.ctypes.data, h_pk=h_pk_ok.ctypes.data,
            h_opk=h_opk_ok.ctypes.data,
        ) == -1

    for bad_woff in (np.array([1, 1], dtype=np.uint32), np.array([0, 4], dtype=np.uint32)):
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            hw_row_ptr=h_rp_ok, hw_to_stop=h_to, hw_line_id=h_lid, hw_mode=h_mode,
            hw_travel_min=h_trav, hw_peak_hw=h_pk_ok, hw_offpeak_hw=h_opk_ok,
            hw_win_offsets=bad_woff, hw_win_start=h_ws_ok, hw_win_end=h_we_ok, hw_win_hw=h_whw_ok,
        ) is None
        assert _raw_td(
            h_rp=h_rp_ok.ctypes.data, n_hw=1, h_to=h_to.ctypes.data, h_lid=h_lid.ctypes.data,
            h_mode=h_mode.ctypes.data, h_trav=h_trav.ctypes.data, h_pk=h_pk_ok.ctypes.data,
            h_opk=h_opk_ok.ctypes.data, h_woff=bad_woff.ctypes.data, n_wins=1,
            h_ws=h_ws_ok.ctypes.data, h_we=h_we_ok.ctypes.data, h_whw=h_whw_ok.ctypes.data,
        ) == -1

    # headway == 0.0 and < 0.0 (peak, offpeak, and window)
    for bad_val in (0.0, -3.0):
        bad_arr = np.array([bad_val], dtype=np.float64)
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            hw_row_ptr=h_rp_ok, hw_to_stop=h_to, hw_line_id=h_lid, hw_mode=h_mode,
            hw_travel_min=h_trav, hw_peak_hw=bad_arr, hw_offpeak_hw=h_opk_ok,
        ) is None
        assert _raw_td(
            h_rp=h_rp_ok.ctypes.data, n_hw=1, h_to=h_to.ctypes.data, h_lid=h_lid.ctypes.data,
            h_mode=h_mode.ctypes.data, h_trav=h_trav.ctypes.data, h_pk=bad_arr.ctypes.data,
            h_opk=h_opk_ok.ctypes.data,
        ) == -1
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            hw_row_ptr=h_rp_ok, hw_to_stop=h_to, hw_line_id=h_lid, hw_mode=h_mode,
            hw_travel_min=h_trav, hw_peak_hw=h_pk_ok, hw_offpeak_hw=h_opk_ok,
            hw_win_offsets=h_woff_ok, hw_win_start=h_ws_ok, hw_win_end=h_we_ok, hw_win_hw=bad_arr,
        ) is None
        assert _raw_td(
            h_rp=h_rp_ok.ctypes.data, n_hw=1, h_to=h_to.ctypes.data, h_lid=h_lid.ctypes.data,
            h_mode=h_mode.ctypes.data, h_trav=h_trav.ctypes.data, h_pk=h_pk_ok.ctypes.data,
            h_opk=h_opk_ok.ctypes.data, h_woff=h_woff_ok.ctypes.data, n_wins=1,
            h_ws=h_ws_ok.ctypes.data, h_we=h_we_ok.ctypes.data, h_whw=bad_arr.ctypes.data,
        ) == -1

    # Inverted window start >= end
    for ws_val, we_val in ((500.0, 500.0), (600.0, 420.0)):
        ws_bad = np.array([ws_val], dtype=np.float64)
        we_bad = np.array([we_val], dtype=np.float64)
        assert rust_transit_td_dijkstra(
            t0_min=480.0, max_budget_min=30.0, period_mode=0, n_stops=2,
            origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
            hw_row_ptr=h_rp_ok, hw_to_stop=h_to, hw_line_id=h_lid, hw_mode=h_mode,
            hw_travel_min=h_trav, hw_peak_hw=h_pk_ok, hw_offpeak_hw=h_opk_ok,
            hw_win_offsets=h_woff_ok, hw_win_start=ws_bad, hw_win_end=we_bad, hw_win_hw=h_whw_ok,
        ) is None
        assert _raw_td(
            h_rp=h_rp_ok.ctypes.data, n_hw=1, h_to=h_to.ctypes.data, h_lid=h_lid.ctypes.data,
            h_mode=h_mode.ctypes.data, h_trav=h_trav.ctypes.data, h_pk=h_pk_ok.ctypes.data,
            h_opk=h_opk_ok.ctypes.data, h_woff=h_woff_ok.ctypes.data, n_wins=1,
            h_ws=ws_bad.ctypes.data, h_we=we_bad.ctypes.data, h_whw=h_whw_ok.ctypes.data,
        ) == -1

    # t0 + max_budget overflows to inf
    assert rust_transit_td_dijkstra(
        t0_min=1e308, max_budget_min=1e308, period_mode=0, n_stops=2,
        origin_stop_ids=o_ids, origin_walk_mins=o_wlk,
    ) is None
    assert _raw_td(t0_min=1e308, max_budget_min=1e308) == -1

    # --- 4) Grid LCP negative FAI & inactive upwind/downwind seeds ---
    fai_neg = np.full((3, 3), 0.1, dtype=np.float64)
    fai_neg[1, 1] = -0.05
    act_all = np.ones((3, 3), dtype=np.uint8)
    up3 = np.array([0, 1, 2], dtype=np.int32)
    dn3 = np.array([6, 7, 8], dtype=np.int32)
    assert rust_grid_lcp_corridors(fai_neg, act_all, 10.0, 10.0, up3, dn3) is None

    # Even on an inactive cell, negative FAI must return -1 / None
    act_hole = act_all.copy()
    act_hole[1, 1] = 0
    assert rust_grid_lcp_corridors(fai_neg, act_hole, 10.0, 10.0, up3, dn3) is None
    out_p = np.empty(9, dtype=np.int32)
    out_s = np.empty(9, dtype=np.int32)
    p_l, s_l = ctypes.c_size_t(0), ctypes.c_size_t(0)
    p_c, s_c = ctypes.c_double(0.0), ctypes.c_double(0.0)
    assert int(
        lib.rs_grid_lcp_corridors(
            fai_neg.ctypes.data, act_hole.ctypes.data, 3, 3, 10.0, 10.0,
            up3.ctypes.data, 3, dn3.ctypes.data, 3, 9,
            out_p.ctypes.data, ctypes.byref(p_l), ctypes.byref(p_c),
            out_s.ctypes.data, ctypes.byref(s_l), ctypes.byref(s_c),
        )
    ) == -1

    # Inactive upwind/downwind seeds are ignored cleanly (never picked as path terminals)
    fai_ok = np.full((3, 3), 0.2, dtype=np.float64)
    act_inact = np.ones((3, 3), dtype=np.uint8)
    act_inact[0, 0] = 0  # inactive upwind seed
    act_inact[2, 2] = 0  # inactive downwind seed
    res_inact = rust_grid_lcp_corridors(
        fai_ok, act_inact, 10.0, 10.0,
        np.array([0, 1], dtype=np.int32),
        np.array([7, 8], dtype=np.int32),
    )
    assert res_inact is not None
    p_nodes, p_cost, _, _ = res_inact
    assert p_nodes[0] == 1 and p_nodes[-1] == 7 and p_cost > 0.0

    # If ALL downwind seeds are inactive -> cleanly returns empty corridors (not error)
    act_no_dn = np.ones((3, 3), dtype=np.uint8)
    act_no_dn[2, :] = 0
    res_empty_dn = rust_grid_lcp_corridors(fai_ok, act_no_dn, 10.0, 10.0, up3, dn3)
    assert res_empty_dn == ([], 0.0, [], 0.0)


# ---------------------------------------------------------------------------
# 2. P0 Parity: Priority-Flood + D8 Routing & Spatial Sponge Hydrology
# ---------------------------------------------------------------------------
def test_p0_priority_flood_and_d8_exact_parity(monkeypatch: pytest.MonkeyPatch):
    rng = np.random.default_rng(2026)
    nr, nc = 45, 50
    z = rng.uniform(10.0, 25.0, size=(nr, nc))
    # Carve two depressions + flat-bottom basin + interior NoData hole
    z[8:16, 8:16] = 4.0
    z[11:13, 11:13] = 2.0
    z[25:33, 25:35] = 6.5
    z[28, 30] = np.nan  # interior NoData outlet
    z[0, 12] = 7.0
    finite_mask = np.isfinite(z)
    parcel_mask = finite_mask.copy()
    parcel_mask[:3, :] = False
    parcel_mask[:, -2:] = False

    # Priority-Flood parity
    pond_rust = _priority_flood_pond_depth(z, finite_mask)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    pond_py = _priority_flood_pond_depth(z, finite_mask)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert np.allclose(pond_rust, pond_py, atol=1e-12, rtol=0.0)

    # D8 routing + accumulation parity (including exact ties & non-square cells)
    res_rust = rust_d8_flow_routing(z, finite_mask, parcel_mask, dx=7.5, dy=11.0)
    assert res_rust is not None
    rr_rust, rc_rust, acc_rust = res_rust
    rr_py, rc_py, acc_py = _py_d8_reference(z, finite_mask, parcel_mask, dx=7.5, dy=11.0)
    assert np.array_equal(rr_rust, rr_py)
    assert np.array_equal(rc_rust, rc_py)
    assert np.allclose(acc_rust, acc_py, atol=1e-12, rtol=0.0)


def test_p0_solve_spatial_sponge_hydrology_end_to_end_parity(monkeypatch: pytest.MonkeyPatch):
    parcel = _make_rect_wgs(120.10, 30.25, 0.004, 0.004)
    buildings = [
        {"id": "b1", "geometry": _make_rect_wgs(120.1006, 30.2506, 0.0008, 0.0008)},
        {"id": "b2", "geometry": _make_rect_wgs(120.1022, 30.2520, 0.0009, 0.0009)},
    ]
    nr, nc = 28, 28
    yy, xx = np.mgrid[0:nr, 0:nc]
    z = 20.0 - 0.15 * xx - 0.1 * yy
    # Carve a real sink depression inside parcel
    z[10:18, 10:18] = 14.0
    z[13:15, 13:15] = 12.2
    z[5, 5] = np.nan

    kwargs = {
        "parcel_boundary": parcel,
        "buildings": buildings,
        "dem_grid": {"z": z.tolist(), "origin": "north_up"},
        "lid_ratios": {"bioretention_pct": 12.0, "permeable_paving_pct": 20.0, "green_roof_pct": 15.0},
        "design_storm_mm": 85.0,
    }
    res_rust = solve_spatial_sponge_hydrology(**kwargs)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    res_py = solve_spatial_sponge_hydrology(**kwargs)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert res_rust["status"] == res_py["status"]
    assert res_rust["reason_code"] == res_py["reason_code"]
    assert res_rust["inundation_hotspots"] == res_py["inundation_hotspots"]
    assert res_rust["subcatchments"] == res_py["subcatchments"]
    assert res_rust["overlay_geojson"] == res_py["overlay_geojson"]
    assert len(res_rust["inundation_hotspots"]) >= 1


# ---------------------------------------------------------------------------
# 3. P1 Parity: 3D BVH Raycast & raytrace_scene_3d
# ---------------------------------------------------------------------------
def test_p1_3d_bvh_raycast_exact_parity(monkeypatch: pytest.MonkeyPatch):
    rng = np.random.default_rng(77)
    boxes = []
    mesh_entries = []
    for ix in range(4):
        for iy in range(4):
            x0, y0 = ix * 18.0, iy * 18.0
            h = 8.0 + float((ix * 5 + iy * 7) % 24)
            tris = _make_box_tris(x0, y0, 0.0, x0 + 9.0, y0 + 10.0, h)
            boxes.append(tris)
            mesh_entries.append((tris.min(axis=(0, 1)), tris.max(axis=(0, 1)), tris))
    all_tris = np.concatenate(boxes, axis=0)

    n_rays = 600
    origins = np.column_stack([
        rng.uniform(-10.0, 80.0, n_rays),
        rng.uniform(-10.0, 80.0, n_rays),
        rng.uniform(0.5, 25.0, n_rays),
    ])
    raw_dirs = rng.normal(size=(n_rays, 3))
    dirs = raw_dirs / np.linalg.norm(raw_dirs, axis=1, keepdims=True)

    # First-hit parity
    h_rust, t_rust = _ray_triangles_first_hit(origins, dirs, all_tris, max_t=150.0)
    any_rust = _raycast_mesh_list_any(origins, dirs, mesh_entries, max_t=150.0)
    any_rust_packed = _raycast_mesh_list_any(origins, dirs, mesh_entries, max_t=150.0, packed_tris=all_tris)

    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    h_py, t_py = _ray_triangles_first_hit(origins, dirs, all_tris, max_t=150.0)
    any_py = _raycast_mesh_list_any(origins, dirs, mesh_entries, max_t=150.0)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert np.array_equal(h_rust, h_py)
    assert np.array_equal(any_rust, any_py)
    assert np.array_equal(any_rust_packed, any_py)
    hit_idx = np.flatnonzero(h_py)
    assert len(hit_idx) > 20
    assert np.allclose(t_rust[hit_idx], t_py[hit_idx], atol=1e-9, rtol=1e-9)
    assert np.all(np.isinf(t_rust[~h_rust]))


def test_p1_raytrace_scene_3d_end_to_end_parity(monkeypatch: pytest.MonkeyPatch):
    site = _make_rect_wgs(104.0600, 30.6500, 0.0020, 0.0020)
    buildings = [
        {
            "building_id": "ctx_north",
            "role": "existing",
            "is_residential": True,
            "podium_floors": 6,
            "tower_floors": 0,
            "floor_height_m": 3.0,
            "roof_type": "flat",
            "geometry": _make_rect_wgs(104.0604, 30.6513, 0.0007, 0.0003),
        },
        {
            "building_id": "prop_south",
            "role": "proposed",
            "is_residential": True,
            "podium_floors": 3,
            "tower_floors": 9,
            "podium_height_m": 9.0,
            "tower_height_m": 27.0,
            "tower_footprint_ratio": 0.55,
            "stepback_m": 3.0,
            "roof_type": "gable",
            "roof_height_m": 4.0,
            "geometry": _make_rect_wgs(104.0604, 30.6504, 0.0007, 0.00035),
        },
        {
            "building_id": "prop_east",
            "role": "proposed",
            "is_residential": True,
            "podium_floors": 8,
            "tower_floors": 0,
            "floor_height_m": 3.0,
            "roof_type": "hip",
            "geometry": _make_rect_wgs(104.0613, 30.6507, 0.0004, 0.0005),
        },
    ]
    scene_ir = build_scene_ir_from_geometries(
        project_id="rust_bvh_test",
        site_boundary_wgs84=site,
        buildings=buildings,
    )
    vc = {"observer_local_m": [10.0, 5.0, 2.0], "target_local_m": [160.0, 170.0, 20.0]}

    res_rust = raytrace_scene_3d(scene_ir, standard_day="dahan", step_minutes=15, view_corridor=vc)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    res_py = raytrace_scene_3d(scene_ir, standard_day="dahan", step_minutes=15, view_corridor=vc)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert res_rust["status"] == res_py["status"]
    assert res_rust["sunlight_3d"] == res_py["sunlight_3d"]
    assert res_rust["offsite_sunlight_3d"] == res_py["offsite_sunlight_3d"]
    assert res_rust["svf_3d"] == res_py["svf_3d"]
    assert res_rust["view_corridor_3d"] == res_py["view_corridor_3d"]


# ---------------------------------------------------------------------------
# 4. P1 Parity: 2.5D Dual Sunlight Sweep & solve_sunlight_and_fire
# ---------------------------------------------------------------------------
def test_p1_sunlight_25d_dual_sweep_concave_hole_multipoly_exact_parity(monkeypatch: pytest.MonkeyPatch):
    # Mix of convex rect, concave L-shape, courtyard with hole, and MultiPolygon
    l_shape = Polygon([(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)])
    courtyard = Polygon(
        [(50, 0), (90, 0), (90, 40), (50, 40)],
        [[(60, 10), (80, 10), (80, 30), (60, 30)]],
    )
    multi = MultiPolygon([
        Polygon([(110, 0), (125, 0), (125, 15), (110, 15)]),
        Polygon([(130, 5), (145, 5), (145, 22), (130, 22)]),
    ])
    ctx_rect = Polygon([(0, 48), (40, 48), (40, 62), (0, 62)])
    ctx_north2 = Polygon([(55, 55), (145, 55), (145, 70), (55, 70)])

    caster_entries = [
        (0, False, [(l_shape, 32.0, False, l_shape.bounds)]),
        (1, False, [(courtyard, 28.0, False, courtyard.bounds)]),
        (2, False, [(multi, 36.0, False, multi.bounds)]),
        (3, True, [(ctx_rect, 21.0, True, ctx_rect.bounds)]),
        (4, True, [(ctx_north2, 18.0, True, ctx_north2.bounds)]),
    ]
    sample_points_by_idx = {
        3: [Point(5.0 + 4.0 * i, 47.95) for i in range(9)],
        4: [Point(60.0 + 10.0 * i, 54.95) for i in range(9)],
        0: [Point(2.0 + 3.0 * i, -0.05) for i in range(9)],
        1: [Point(65.0, 20.0), Point(70.0, 20.0), Point(75.0, 20.0)],  # inside courtyard hole!
    }
    pack = _prepare_vectorized_caster_pack(caster_entries, sill_h=0.9)

    common = {
        "caster_entries": caster_entries,
        "target_indices": [0, 1, 3, 4],
        "sample_points_by_idx": sample_points_by_idx,
        "need_baseline_set": {3, 4},
        "need_blockers_set": {0, 1, 3, 4},
        "site_lat_deg": 35.0,
        "decl_deg": -20.1,
        "start_h": 8.0,
        "end_h": 16.0,
        "step_min": 15,
        "sill_h": 0.9,
        "caster_pack": pack,
    }
    post_r, base_r, blk_r, eff_r, dt_r = _evaluate_sunshine_window_dual(**common)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    post_p, base_p, blk_p, eff_p, dt_p = _evaluate_sunshine_window_dual(**common)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert eff_r == eff_p
    assert dt_r == dt_p
    assert post_r == post_p
    assert base_r == base_p
    # Total blocker hit counts per target must match identically (same blocked step counts)
    for ti in (0, 1, 3, 4):
        assert sum(blk_r[ti].values()) == sum(blk_p[ti].values())
        if blk_p[ti]:
            dom_r = max(blk_r[ti].items(), key=lambda kv: kv[1])[0]
            dom_p = max(blk_p[ti].items(), key=lambda kv: kv[1])[0]
            assert dom_r == dom_p


def test_p1_solve_sunlight_and_fire_end_to_end_parity(monkeypatch: pytest.MonkeyPatch):
    parcel = _make_rect_wgs(116.4000, 39.9000, 0.0025, 0.0025)
    proposed = [
        {
            "building_id": "p_south_podium_tower",
            "role": "proposed",
            "height_m": 45.0,
            "podium_height_m": 12.0,
            "geometry": _make_rect_wgs(116.4004, 39.9004, 0.0008, 0.0004),
            "tower_geometry": _make_rect_wgs(116.40055, 39.9005, 0.0005, 0.00025),
        },
        {
            "building_id": "p_north_l",
            "role": "proposed",
            "height_m": 30.0,
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [116.4004, 39.9012],
                    [116.4014, 39.9012],
                    [116.4014, 39.9014],
                    [116.4007, 39.9014],
                    [116.4007, 39.9017],
                    [116.4004, 39.9017],
                    [116.4004, 39.9012],
                ]],
            },
        },
    ]
    context = [
        {
            "building_id": "ctx_north_res",
            "role": "context",
            "sensitivity": "residential",
            "use_verified": True,
            "height_m": 18.0,
            "geometry": _make_rect_wgs(116.4004, 39.9019, 0.0009, 0.00025),
        },
        {
            "building_id": "ctx_west_school",
            "role": "context",
            "sensitivity": "special_sensitive",
            "use_verified": True,
            "height_m": 15.0,
            "geometry": _make_rect_wgs(116.4015, 39.9019, 0.0006, 0.00025),
        },
    ]
    kwargs = {
        "buildings": proposed,
        "context_buildings": context,
        "parcel_boundary": parcel,
        "standard_day": "dahan",
        "step_minutes": 15,
    }
    res_rust = solve_sunlight_and_fire(**kwargs)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    res_py = solve_sunlight_and_fire(**kwargs)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert res_rust["status"] == res_py["status"]
    assert res_rust["reason_code"] == res_py["reason_code"]
    assert res_rust["sunlight"]["buildings"] == res_py["sunlight"]["buildings"]
    assert res_rust["offsite_sunlight"]["buildings"] == res_py["offsite_sunlight"]["buildings"]


def test_p1_sunlight_25d_empty_parts_and_polar_night_parity(monkeypatch: pytest.MonkeyPatch):
    # 1) Empty casters -> all effective steps unobstructed
    kw_empty = {
        "caster_entries": [],
        "target_indices": [0],
        "sample_points_by_idx": {0: [Point(0.0, 0.0), Point(10.0, 0.0)]},
        "need_baseline_set": {0},
        "need_blockers_set": {0},
        "site_lat_deg": 35.0,
        "decl_deg": -20.1,
        "start_h": 8.0,
        "end_h": 16.0,
        "step_min": 15,
        "sill_h": 0.9,
    }
    pr, br, kr, er, dtr = _evaluate_sunshine_window_dual(**kw_empty)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    pp, bp, kp, ep, dtp = _evaluate_sunshine_window_dual(**kw_empty)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert (pr, br, kr, er, dtr) == (pp, bp, kp, ep, dtp)
    assert pr[0] == [er, er] and br[0] == [er, er]

    # 2) Polar winter night (lat = +75N, dongzhi -23.44 deg -> 0 effective steps)
    poly = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    kw_polar = {
        "caster_entries": [(0, False, [(poly, 20.0, True, poly.bounds)])],
        "target_indices": [0],
        "sample_points_by_idx": {0: [Point(5.0, -0.05)]},
        "need_baseline_set": {0},
        "need_blockers_set": {0},
        "site_lat_deg": 75.0,
        "decl_deg": -23.44,
        "start_h": 9.0,
        "end_h": 15.0,
        "step_min": 15,
        "sill_h": 0.0,
    }
    pr2, br2, kr2, er2, _ = _evaluate_sunshine_window_dual(**kw_polar)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    pp2, bp2, kp2, ep2, _ = _evaluate_sunshine_window_dual(**kw_polar)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert (pr2, br2, kr2, er2) == (pp2, bp2, kp2, ep2)
    assert er2 == 0 and pr2[0] == [0]


# ---------------------------------------------------------------------------
# 5. P2 Parity: Grid LCP Ventilation Corridors
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("wind_deg", [0.0, 90.0, 45.0, 225.0])
def test_p2_wind_ventilation_lcp_corridors_parity(monkeypatch: pytest.MonkeyPatch, wind_deg: float):
    parcel = _make_rect_wgs(114.05, 22.54, 0.006, 0.006)
    buildings = [
        {"id": "b1", "height_m": 60.0, "geometry": _make_rect_wgs(114.0510, 22.5410, 0.0010, 0.0012)},
        {"id": "b2", "height_m": 80.0, "geometry": _make_rect_wgs(114.0528, 22.5425, 0.0012, 0.0010)},
        {"id": "b3", "height_m": 45.0, "geometry": _make_rect_wgs(114.0542, 22.5410, 0.0009, 0.0015)},
        {"id": "b4", "height_m": 55.0, "geometry": _make_rect_wgs(114.0515, 22.5442, 0.0014, 0.0009)},
    ]
    kwargs = {
        "buildings": buildings,
        "parcel_boundary": parcel,
        "prevailing_wind_dir_deg": wind_deg,
        "cell_size_m": 40.0,
    }
    res_rust = solve_wind_ventilation_corridor(**kwargs)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    res_py = solve_wind_ventilation_corridor(**kwargs)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert res_rust["status"] == res_py["status"]
    assert res_rust["mean_fai"] == res_py["mean_fai"]
    assert res_rust["max_fai"] == res_py["max_fai"]
    assert res_rust["ventilation_tier"] == res_py["ventilation_tier"]
    assert len(res_rust["corridors"]) == len(res_py["corridors"])
    assert len(res_rust["corridors"]) >= 1

    # Primary corridor cost must match to floating precision (ties may select equally optimal paths)
    for cr, cp in zip(res_rust["corridors"], res_py["corridors"], strict=True):
        assert cr["corridor_id"] == cp["corridor_id"]
        assert cr["rank"] == cp["rank"]
        if cr["rank"] == 1:
            assert math.isclose(cr["total_resistance_cost"], cp["total_resistance_cost"], abs_tol=1e-3)
        assert cr["cell_count"] >= 2
        assert cr["geometry"] is not None


def test_p2_grid_lcp_direct_cost_and_connectivity_parity():
    rng = np.random.default_rng(123)
    ny, nx_c = 18, 20
    fai = rng.uniform(0.05, 0.85, size=(ny, nx_c))
    # Carve two distinct low-FAI channels
    fai[:, 4] = 0.02
    fai[:, 14] = 0.08
    active = np.ones((ny, nx_c), dtype=bool)
    active[5:9, 9:11] = False
    up = np.array([c for c in range(nx_c)], dtype=np.int32)
    dn = np.array([(ny - 1) * nx_c + c for c in range(nx_c)], dtype=np.int32)

    rust_res = rust_grid_lcp_corridors(fai, active, 12.0, 15.0, up, dn)
    assert rust_res is not None
    p_nodes, p_cost, s_nodes, s_cost = rust_res
    assert len(p_nodes) >= ny
    assert len(s_nodes) >= ny

    # Verify 8-connected step validity & exact cost against NetworkX reference
    G = nx.Graph()
    c_flat = (0.05 + fai * fai).ravel()
    diag = math.hypot(12.0, 15.0)
    for r in range(ny):
        for c in range(nx_c):
            if not active[r, c]:
                continue
            u = r * nx_c + c
            for dr, dc, dist in [(0, 1, 12.0), (1, 0, 15.0), (1, -1, diag), (1, 1, diag)]:
                nr, nc = r + dr, c + dc
                if 0 <= nr < ny and 0 <= nc < nx_c and active[nr, nc]:
                    v = nr * nx_c + nc
                    G.add_edge(u, v, weight=0.5 * (c_flat[u] + c_flat[v]) * dist)
    for u in up.tolist():
        G.add_edge(-1, u, weight=0.0)
    for v in dn.tolist():
        G.add_edge(v, -2, weight=0.0)

    py_p = [n for n in nx.dijkstra_path(G, -1, -2, weight="weight") if n >= 0]
    py_p_cost = sum(G[py_p[i]][py_p[i + 1]]["weight"] for i in range(len(py_p) - 1))
    assert math.isclose(p_cost, py_p_cost, abs_tol=1e-9)
    for a, b in zip(p_nodes, p_nodes[1:]):
        assert abs(a // nx_c - b // nx_c) <= 1 and abs(a % nx_c - b % nx_c) <= 1
        assert active[a // nx_c, a % nx_c] and active[b // nx_c, b % nx_c]
    for a, b in zip(s_nodes, s_nodes[1:]):
        assert abs(a // nx_c - b // nx_c) <= 1 and abs(a % nx_c - b % nx_c) <= 1


# ---------------------------------------------------------------------------
# 6. P2 Parity: CSR Multi-Source Road Dijkstra (incl. BUFFER_TOO_SMALL retry)
# ---------------------------------------------------------------------------
def test_p2_csr_multi_source_dijkstra_buffer_retry_and_parity(monkeypatch: pytest.MonkeyPatch):
    rng = np.random.default_rng(404)
    G = nx.Graph()
    rows, cols = 12, 12
    for r in range(rows):
        for c in range(cols):
            u = r * cols + c
            G.add_node(u)
            if c + 1 < cols:
                G.add_edge(u, u + 1, length_m=float(rng.uniform(40.0, 120.0)))
            if r + 1 < rows:
                G.add_edge(u, u + cols, length_m=float(rng.uniform(40.0, 120.0)))
    # Add heterogeneous string snapped keys matching transit_isochrone.py
    G.add_edge("orig:0", 0, length_m=15.0)
    G.add_edge("stop:S1", 5 * cols + 5, length_m=22.5)
    G.add_edge("stop:S2", 10 * cols + 9, length_m=0.0)
    G.add_node("isolated:99")

    # Direct CSR test forcing BUFFER_TOO_SMALL (initial_capacity=3)
    nodes = list(G.nodes())
    idx = {n: i for i, n in enumerate(nodes)}
    rp = [0]
    ci = []
    wt = []
    for n in nodes:
        for nbr, ed in G[n].items():
            ci.append(idx[nbr])
            wt.append(float(ed["length_m"]))
        rp.append(len(ci))
    srcs = np.array([idx["orig:0"], idx["stop:S1"], idx["stop:S2"], idx[30], idx[60]], dtype=np.uint32)
    direct = rust_csr_multi_source_dijkstra_cutoff(
        len(nodes),
        np.asarray(rp, dtype=np.uint32),
        np.asarray(ci, dtype=np.uint32),
        np.asarray(wt, dtype=np.float64),
        srcs,
        350.0,
        initial_capacity=3,  # forces rc == 1 reallocation & retry!
    )
    assert direct is not None and len(direct) == len(srcs)
    for src_u32, (n_arr, d_arr) in zip(srcs.tolist(), direct, strict=True):
        nx_ref = nx.single_source_dijkstra_path_length(G, nodes[src_u32], cutoff=350.0, weight="length_m")
        rust_map = {nodes[int(k)]: float(v) for k, v in zip(n_arr.tolist(), d_arr.tolist())}
        assert set(rust_map.keys()) == set(nx_ref.keys())
        for k, v in nx_ref.items():
            assert math.isclose(rust_map[k], v, abs_tol=1e-12)

    # Batch helper Rust vs Python fallback parity
    query_keys = ["orig:0", "stop:S1", "stop:S2", "isolated:99", 14, 77]
    res_rust = _batch_road_dijkstra_cutoff(G, query_keys, cutoff=400.0)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    res_py = _batch_road_dijkstra_cutoff(G, query_keys, cutoff=400.0)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert set(res_rust.keys()) == set(res_py.keys())
    for qk in query_keys:
        assert set(res_rust[qk].keys()) == set(res_py[qk].keys())
        for nk, dv in res_py[qk].items():
            assert math.isclose(res_rust[qk][nk], dv, abs_tol=1e-12)


# ---------------------------------------------------------------------------
# 7. P2 Parity: Time-Dependent Multi-Modal Transit Dijkstra & Isochrone Solver
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("period_mode,t0_min", [("auto", 480.0), ("peak", 780.0), ("offpeak", 480.0), ("auto", 1450.0)])
def test_p2_transit_td_dijkstra_exact_parity(
    monkeypatch: pytest.MonkeyPatch, period_mode: str, t0_min: float
):
    origin_stop_walks = {"S0": 4.0, "S5": 9.5}
    stop_transfer_walks = {
        "S1": [("S3", 3.5)],
        "S3": [("S1", 3.5), ("S4", 2.0)],  # S1->S3->S4 must NOT chain double walk transfer!
    }
    sched_adj = {
        "S0": [{
            "to_stop_id": "S1",
            "line_id": "R1",
            "mode": "rail",
            "departures_min": [482.0, 490.0, 785.0, 1455.0],
            "travel_minutes": [6.0, 5.5, 6.0, 7.0],
        }],
        "S1": [{
            "to_stop_id": "S2",
            "line_id": "R1",
            "mode": "rail",
            "departures_min": [495.5, 504.0, 791.0, 1462.0],
            "travel_minutes": [4.5, 5.0, 4.5, 5.0],
        }],
    }
    hw_adj = {
        "S2": [{
            "to_stop_id": "S3",
            "line_id": "B1",
            "mode": "bus",
            "travel_min": 5.0,
            "peak_headway_min": 6.0,
            "offpeak_headway_min": 18.0,
            "windows": [],
        }, {
            "to_stop_id": "S4",
            "line_id": "R2",
            "mode": "rail",
            "travel_min": 4.0,
            "peak_headway_min": None,
            "offpeak_headway_min": 10.0,
            "windows": [
                {"start_min": 0.0, "end_min": 120.0, "headway_min": 8.0},
                {"start_min": 420.0, "end_min": 600.0, "headway_min": 4.0},
                {"start_min": 450.0, "end_min": 540.0, "headway_min": 3.0},
            ],
        }],
        "S5": [{
            "to_stop_id": "S4",
            "line_id": "BRT1",
            "mode": "brt",
            "travel_min": 6.0,
            "peak_headway_min": 5.0,
            "offpeak_headway_min": None,
            "windows": [],
        }],
    }

    kwargs = {
        "t0_min": t0_min,
        "max_budget_min": 45.0,
        "period_mode": period_mode,
        "origin_stop_walks": origin_stop_walks,
        "stop_transfer_walks": stop_transfer_walks,
        "sched_adj": sched_adj,
        "hw_adj": hw_adj,
    }
    best_r, al_r = _run_time_dependent_dijkstra(**kwargs)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    best_p, al_p = _run_time_dependent_dijkstra(**kwargs)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert set(best_r.keys()) == set(best_p.keys())
    assert set(al_r.keys()) == set(al_p.keys())
    for k, v in best_p.items():
        assert math.isclose(best_r[k], v, abs_tol=1e-9)
    for k, v in al_p.items():
        assert math.isclose(al_r[k], v, abs_tol=1e-9)


def test_p2_solve_multimodal_transit_isochrone_end_to_end_parity(monkeypatch: pytest.MonkeyPatch):
    # Road grid + rail & bus network with max_walk_access_m=600 != 800m so BOTH walk & rail-800m batches run
    roads = []
    base_lon, base_lat = 116.400, 39.900
    for i in range(6):
        roads.append({
            "type": "LineString",
            "coordinates": [[base_lon, base_lat + i * 0.004], [base_lon + 0.025, base_lat + i * 0.004]],
        })
        roads.append({
            "type": "LineString",
            "coordinates": [[base_lon + i * 0.005, base_lat], [base_lon + i * 0.005, base_lat + 0.020]],
        })

    transit_network = {
        "stops": [
            {"stop_id": "M1", "name": "Metro 1", "lon": 116.401, "lat": 39.904, "mode": "rail"},
            {"stop_id": "M2", "name": "Metro 2", "lon": 116.410, "lat": 39.908, "mode": "rail"},
            {"stop_id": "M3", "name": "Metro 3", "lon": 116.420, "lat": 39.916, "mode": "rail"},
            {"stop_id": "B1", "name": "Bus 1", "lon": 116.411, "lat": 39.909, "mode": "bus"},
            {"stop_id": "B2", "name": "Bus 2", "lon": 116.415, "lat": 39.916, "mode": "bus"},
        ],
        "lines": [
            {
                "line_id": "L_METRO",
                "mode": "rail",
                "stop_sequence": ["M1", "M2", "M3"],
                "segment_minutes": [5.0, 6.0],
                "peak_headway_min": 4.0,
                "offpeak_headway_min": 12.0,
            },
            {
                "line_id": "L_BUS",
                "mode": "bus",
                "stop_sequence": ["B1", "B2"],
                "segment_minutes": [7.0],
                "peak_headway_min": 6.0,
                "offpeak_headway_min": 24.0,
            },
        ],
    }
    origins = [{"type": "Point", "coordinates": [116.4005, 39.9040]}]
    parcels = [
        {"id": "p1", "pop_total": 1200, "geometry": _make_rect_wgs(116.4002, 39.9035, 0.0015, 0.0015)},
        {"id": "p2", "pop_total": 800, "geometry": _make_rect_wgs(116.4180, 39.9150, 0.0020, 0.0020)},
    ]
    destinations = [
        {"id": "d1", "jobs": 500, "geometry": {"type": "Point", "coordinates": [116.4105, 39.9082]}},
        {"id": "d2", "jobs": 900, "geometry": {"type": "Point", "coordinates": [116.4202, 39.9161]}},
    ]

    kwargs = {
        "transit_network": transit_network,
        "origins": origins,
        "parcels": parcels,
        "destinations": destinations,
        "roads": roads,
        "max_walk_access_m": 600.0,
    }
    res_rust = solve_multimodal_transit_isochrone(**kwargs)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    res_py = solve_multimodal_transit_isochrone(**kwargs)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    assert res_rust["status"] == res_py["status"] == "ok"
    assert res_rust["network_mode"] == res_py["network_mode"] == "road_graph"
    assert res_rust["isochrone_areas_km2"] == res_py["isochrone_areas_km2"]
    assert res_rust["peak_isochrone_areas_km2"] == res_py["peak_isochrone_areas_km2"]
    assert res_rust["offpeak_isochrone_areas_km2"] == res_py["offpeak_isochrone_areas_km2"]
    assert res_rust["rail_800m_population_or_plot_coverage_pct"] == res_py["rail_800m_population_or_plot_coverage_pct"]
    assert res_rust["commute_45min_job_or_area_coverage_pct"] == res_py["commute_45min_job_or_area_coverage_pct"]
    assert res_rust["reachable_stops"] == res_py["reachable_stops"]

    # Also test origin-only rail 800m branch (parcels=None, max_walk != 800m)
    kwargs_no_parcels = {k: v for k, v in kwargs.items() if k != "parcels"}
    res_np_r = solve_multimodal_transit_isochrone(**kwargs_no_parcels)
    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    res_np_p = solve_multimodal_transit_isochrone(**kwargs_no_parcels)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert (
        res_np_r["rail_800m_population_or_plot_coverage_pct"]
        == res_np_p["rail_800m_population_or_plot_coverage_pct"]
    )
    assert res_np_r["rail_800m_weight_basis"] == "origin_points"


# ---------------------------------------------------------------------------
# 8. Performance Benchmark Suite (Rust vs Pure-Python Speedup Verification)
# ---------------------------------------------------------------------------
def test_rust_vs_python_speedup_benchmarks(monkeypatch: pytest.MonkeyPatch):
    results: list[tuple[str, float, float]] = []

    # 1) 200x200 DEM Priority-Flood + D8
    rng = np.random.default_rng(1001)
    z200 = rng.uniform(0.0, 50.0, size=(200, 200))
    m200 = np.ones((200, 200), dtype=bool)
    t0 = time.perf_counter()
    p_r = _priority_flood_pond_depth(z200, m200)
    d8_r = rust_d8_flow_routing(z200, m200, m200, 5.0, 5.0)
    rust_hydro_ms = (time.perf_counter() - t0) * 1000.0

    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    t0 = time.perf_counter()
    p_p = _priority_flood_pond_depth(z200, m200)
    d8_p = _py_d8_reference(z200, m200, m200, 5.0, 5.0)
    py_hydro_ms = (time.perf_counter() - t0) * 1000.0
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert np.allclose(p_r, p_p, atol=1e-12) and d8_r is not None and np.allclose(d8_r[2], d8_p[2], atol=1e-12)
    results.append(("P0 Hydrology 200x200 (PF+D8)", py_hydro_ms, rust_hydro_ms))

    # 2) 500 buildings 2.5D dual sunlight sweep (32 steps)
    caster_entries = []
    sample_pts: dict[int, list[Point]] = {}
    for bi in range(500):
        gx, gy = (bi % 25) * 28.0, (bi // 25) * 32.0
        poly = Polygon([(gx, gy), (gx + 16.0, gy), (gx + 16.0, gy + 12.0), (gx, gy + 12.0)])
        h = 18.0 + float((bi * 7) % 42)
        caster_entries.append((bi, bi < 100, [(poly, h, True, poly.bounds)]))
        sample_pts[bi] = [Point(gx + 4.0, gy - 0.05), Point(gx + 12.0, gy - 0.05)]
    pack500 = _prepare_vectorized_caster_pack(caster_entries, sill_h=0.9)
    sun_kw = {
        "caster_entries": caster_entries,
        "target_indices": list(range(500)),
        "sample_points_by_idx": sample_pts,
        "need_baseline_set": set(range(100)),
        "need_blockers_set": set(range(100, 500)),
        "site_lat_deg": 35.0,
        "decl_deg": -20.1,
        "start_h": 8.0,
        "end_h": 16.0,
        "step_min": 15,
        "sill_h": 0.9,
        "caster_pack": pack500,
    }
    t0 = time.perf_counter()
    post_sr, base_sr, _, _, _ = _evaluate_sunshine_window_dual(**sun_kw)
    rust_sun_ms = (time.perf_counter() - t0) * 1000.0

    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    t0 = time.perf_counter()
    post_sp, base_sp, _, _, _ = _evaluate_sunshine_window_dual(**sun_kw)
    py_sun_ms = (time.perf_counter() - t0) * 1000.0
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert post_sr == post_sp and base_sr == base_sp
    results.append(("P1 2.5D Sunlight (500 bldgs x 32 steps)", py_sun_ms, rust_sun_ms))

    # 3) 50,000 rays x 2,000 tris 3D BVH raycast
    tri_list = []
    for k in range(167):  # 167 * 12 = 2,004 triangles
        bx, by = (k % 15) * 20.0, (k // 15) * 20.0
        tri_list.append(_make_box_tris(bx, by, 0.0, bx + 10.0, by + 10.0, 15.0 + (k % 20)))
    tris_2k = np.concatenate(tri_list, axis=0)[:2000]
    n_rays_b = 50_000
    orig_b = np.column_stack([
        rng.uniform(-5.0, 305.0, n_rays_b),
        rng.uniform(-5.0, 245.0, n_rays_b),
        rng.uniform(1.0, 30.0, n_rays_b),
    ])
    dirs_b = rng.normal(size=(n_rays_b, 3))
    dirs_b /= np.linalg.norm(dirs_b, axis=1, keepdims=True)

    t0 = time.perf_counter()
    h3_r = rust_raycast_triangles_any(orig_b, dirs_b, tris_2k, max_t=500.0)
    rust_bvh_ms = (time.perf_counter() - t0) * 1000.0

    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    t0 = time.perf_counter()
    h3_p, _ = _ray_triangles_first_hit(orig_b[:2000], dirs_b[:2000], tris_2k, max_t=500.0)
    # Extrapolate linear ray cost from 2,000 rays to 50,000 rays so pytest stays fast while measuring exact rate
    py_bvh_2k_ms = (time.perf_counter() - t0) * 1000.0
    py_bvh_ms = py_bvh_2k_ms * (n_rays_b / 2000.0)
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert h3_r is not None and np.array_equal(h3_r[:2000], h3_p)
    results.append(("P1 3D BVH Raycast (50k rays x 2k tris)", py_bvh_ms, rust_bvh_ms))

    # 4) 40x40 Grid LCP Ventilation Corridors (repeated 5x to stabilize timing)
    fai40 = rng.uniform(0.05, 0.9, size=(40, 40))
    act40 = np.ones((40, 40), dtype=bool)
    up40 = np.arange(40, dtype=np.int32)
    dn40 = np.arange(39 * 40, 40 * 40, dtype=np.int32)
    t0 = time.perf_counter()
    for _ in range(5):
        lcp_r = rust_grid_lcp_corridors(fai40, act40, 25.0, 25.0, up40, dn40)
    rust_lcp_ms = (time.perf_counter() - t0) * 1000.0 / 5.0
    assert lcp_r is not None

    t0 = time.perf_counter()
    for _ in range(5):
        G40 = nx.Graph()
        cf = (0.05 + fai40 * fai40).ravel().tolist()
        dg = math.hypot(25.0, 25.0)
        es = []
        for r in range(40):
            for c in range(40):
                u = r * 40 + c
                cu = cf[u]
                if c + 1 < 40:
                    es.append((u, u + 1, 0.5 * (cu + cf[u + 1]) * 25.0))
                if r + 1 < 40:
                    d = u + 40
                    es.append((u, d, 0.5 * (cu + cf[d]) * 25.0))
                    if c > 0:
                        es.append((u, d - 1, 0.5 * (cu + cf[d - 1]) * dg))
                    if c + 1 < 40:
                        es.append((u, d + 1, 0.5 * (cu + cf[d + 1]) * dg))
        for u in range(40):
            es.append((-1, u, 0.0))
        for u in range(39 * 40, 40 * 40):
            es.append((u, -2, 0.0))
        G40.add_weighted_edges_from(es)
        p40 = [n for n in nx.dijkstra_path(G40, -1, -2, weight="weight") if n >= 0]
        ps = set(p40)
        for pn in ps:
            for nb, ed in G40[pn].items():
                ed["weight"] *= 5.0
        _ = nx.dijkstra_path(G40, -1, -2, weight="weight")
    py_lcp_ms = (time.perf_counter() - t0) * 1000.0 / 5.0
    results.append(("P2 Grid LCP Corridors (40x40)", py_lcp_ms, rust_lcp_ms))

    # 5) 300-stop interconnected multi-line GTFS network (15x20 grid: E-W rail + N-S bus + hub transfers)
    rows_t, cols_t = 15, 20  # 300 stops
    orig_w = {f"S_{r}_{c}": 2.0 + 0.5 * (r + c) for r in range(3) for c in range(3)}
    xfer_w: dict[str, list[tuple[str, float]]] = {}
    sched_a: dict[str, list[dict[str, Any]]] = {}
    hw_a: dict[str, list[dict[str, Any]]] = {}
    base_deps = [460.0 + 4.0 * k for k in range(30)]
    base_trav = [2.0] * len(base_deps)
    for r in range(rows_t):
        for c in range(cols_t):
            sid = f"S_{r}_{c}"
            # Bidirectional scheduled rail lines along every row
            if c + 1 < cols_t:
                nxt = f"S_{r}_{c + 1}"
                sched_a.setdefault(sid, []).append({
                    "to_stop_id": nxt, "line_id": f"RE_{r}", "mode": "rail",
                    "departures_min": base_deps, "travel_minutes": base_trav,
                })
                sched_a.setdefault(nxt, []).append({
                    "to_stop_id": sid, "line_id": f"RW_{r}", "mode": "rail",
                    "departures_min": base_deps, "travel_minutes": base_trav,
                })
            # Bidirectional headway bus/BRT lines along every column
            if r + 1 < rows_t:
                nxt = f"S_{r + 1}_{c}"
                hw_a.setdefault(sid, []).append({
                    "to_stop_id": nxt, "line_id": f"BS_{c}", "mode": "bus",
                    "travel_min": 2.4, "peak_headway_min": 5.0, "offpeak_headway_min": 12.0, "windows": [],
                })
                hw_a.setdefault(nxt, []).append({
                    "to_stop_id": sid, "line_id": f"BN_{c}", "mode": "bus",
                    "travel_min": 2.4, "peak_headway_min": 5.0, "offpeak_headway_min": 12.0, "windows": [],
                })
            # Diagonal walk transfers between nearby stops
            if r + 1 < rows_t and c + 1 < cols_t:
                diag_sid = f"S_{r + 1}_{c + 1}"
                xfer_w.setdefault(sid, []).append((diag_sid, 4.5))
                xfer_w.setdefault(diag_sid, []).append((sid, 4.5))

    # Measure 3 departures (primary + peak + offpeak, matching solve_multimodal_transit_isochrone!)
    departures_bench = [(480.0, "auto"), (480.0, "peak"), (1260.0, "offpeak")]
    t0 = time.perf_counter()
    td_pack = _pack_td_transit_csr(
        origin_stop_walks=orig_w, stop_transfer_walks=xfer_w, sched_adj=sched_a, hw_adj=hw_a
    )
    td_r_list = [
        _run_time_dependent_dijkstra(
            t0_min=dep_t, max_budget_min=45.0, period_mode=pm,
            origin_stop_walks=orig_w, stop_transfer_walks=xfer_w, sched_adj=sched_a, hw_adj=hw_a,
            _packed_td=td_pack,
        )
        for dep_t, pm in departures_bench
    ]
    rust_td_3_ms = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    for _ in range(5):
        _run_time_dependent_dijkstra(
            t0_min=480.0, max_budget_min=45.0, period_mode="auto",
            origin_stop_walks=orig_w, stop_transfer_walks=xfer_w, sched_adj=sched_a, hw_adj=hw_a,
            _packed_td=td_pack,
        )
    rust_td_warm_ms = (time.perf_counter() - t0) * 1000.0 / 5.0

    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    t0 = time.perf_counter()
    td_p_list = [
        _run_time_dependent_dijkstra(
            t0_min=dep_t, max_budget_min=45.0, period_mode=pm,
            origin_stop_walks=orig_w, stop_transfer_walks=xfer_w, sched_adj=sched_a, hw_adj=hw_a,
        )
        for dep_t, pm in departures_bench
    ]
    py_td_3_ms = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    for _ in range(5):
        _run_time_dependent_dijkstra(
            t0_min=480.0, max_budget_min=45.0, period_mode="auto",
            origin_stop_walks=orig_w, stop_transfer_walks=xfer_w, sched_adj=sched_a, hw_adj=hw_a,
        )
    py_td_warm_ms = (time.perf_counter() - t0) * 1000.0 / 5.0
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")

    for (td_b_r, td_a_r), (td_b_p, td_a_p) in zip(td_r_list, td_p_list, strict=True):
        assert set(td_b_r.keys()) == set(td_b_p.keys()) and set(td_a_r.keys()) == set(td_a_p.keys())
        for k, v in td_b_p.items():
            assert math.isclose(td_b_r[k], v, abs_tol=1e-9)
    results.append(("P2 Transit TD (300 stops, pack+3 deps)", py_td_3_ms, rust_td_3_ms))
    results.append(("P2 Transit TD (300 stops, warm solve)", py_td_warm_ms, rust_td_warm_ms))

    # 2,000-node road graph (40x50 grid) x 100 sources cutoff=800m
    G_road = nx.Graph()
    gr, gc = 40, 50
    for r in range(gr):
        for c in range(gc):
            u = r * gc + c
            if c + 1 < gc:
                G_road.add_edge(u, u + 1, length_m=55.0)
            if r + 1 < gr:
                G_road.add_edge(u, u + gc, length_m=60.0)
    road_srcs = list(range(0, gr * gc, 20))[:100]

    t0 = time.perf_counter()
    rd_r = _batch_road_dijkstra_cutoff(G_road, road_srcs, cutoff=800.0)
    rust_rd_ms = (time.perf_counter() - t0) * 1000.0

    monkeypatch.setenv("UD_DISABLE_RUST_KERNEL", "1")
    t0 = time.perf_counter()
    rd_p = _batch_road_dijkstra_cutoff(G_road, road_srcs, cutoff=800.0)
    py_rd_ms = (time.perf_counter() - t0) * 1000.0
    monkeypatch.delenv("UD_DISABLE_RUST_KERNEL")
    assert set(rd_r[road_srcs[0]].keys()) == set(rd_p[road_srcs[0]].keys())
    results.append(("P2 Road CSR Dijkstra (2k nodes x 100 srcs)", py_rd_ms, rust_rd_ms))

    heavy_workloads = {
        "P0 Hydrology 200x200 (PF+D8)",
        "P1 2.5D Sunlight (500 bldgs x 32 steps)",
        "P1 3D BVH Raycast (50k rays x 2k tris)",
    }
    in_ci = bool(os.environ.get("CI"))
    print("\n=== Rust C-ABI v2 vs Pure-Python Speedup Benchmark ===")
    print(f"{'Workload':<44} {'Python (ms)':>12} {'Rust (ms)':>10} {'Speedup':>10}")
    print("-" * 80)
    for name, py_ms, rs_ms in results:
        spd = py_ms / max(rs_ms, 1e-6)
        print(f"{name:<44} {py_ms:>12.2f} {rs_ms:>10.2f} {spd:>9.1f}x")
    for name, py_ms, rs_ms in results:
        if name in heavy_workloads or not in_ci:
            assert rs_ms < py_ms, f"Expected Rust faster than Python for {name}: rust={rs_ms:.2f}ms vs py={py_ms:.2f}ms"

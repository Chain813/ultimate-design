"""Shared ctypes loader and typed NumPy wrappers for Rust C-ABI v2 spatial acceleration kernels.

Loads `native/rs_building_kernel/bin/rs_building_kernel.{dll,dylib,so}` with the exact
overlay-aware search order used by `src.engines.rs_imagery_extractor` so hot-update
`workspace-patch/native/rs_building_kernel/bin/` takes precedence over older installed binaries.

Hard invariants:
- Thread-safe lazy singleton loader (`_LOAD_LOCK`) gated on `rs_kernel_abi_version() >= 2`.
- Immediately honors `UD_DISABLE_RUST_KERNEL=1` (bypassing cache) for deterministic fallback testing.
- Zero crashes on missing, older, or incompatible libraries — returns `None` so every consumer
  transparently falls back to its pure-Python implementation with 100% numerical parity.
"""
from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
import sys
import threading
from typing import Any

import numpy as np

logger = logging.getLogger("ultimateDESIGN.harness_core.rust_spatial_kernel")

_MIN_SPATIAL_ABI_VERSION = 2
_LOAD_LOCK = threading.Lock()
_LOADED: bool = False
_LIB: ctypes.CDLL | None = None
_LIB_PATH: str | None = None
_LIB_ABI_VERSION: int | None = None
_LOGGED_UNAVAILABLE: bool = False


def _is_disabled_by_env() -> bool:
    return os.environ.get("UD_DISABLE_RUST_KERNEL", "").strip().lower() in ("1", "true", "yes", "on")


def _resolve_repo_root(module_root: Path) -> Path:
    try:
        from src.config.runtime import project_root

        return project_root()
    except Exception:
        return module_root


def _candidate_rust_dll_paths() -> list[Path]:
    """Overlay-aware candidate DLL discovery matching `src/engines/rs_imagery_extractor.py`."""
    lib_name = (
        "rs_building_kernel.dll"
        if os.name == "nt"
        else ("librs_building_kernel.dylib" if sys.platform == "darwin" else "librs_building_kernel.so")
    )
    raw_cands: list[Path] = []
    env_override = os.environ.get("UD_RS_KERNEL_PATH", "").strip()
    if env_override:
        raw_cands.append(Path(env_override))

    # `desktop/backend/harness_core/rust_spatial_kernel.py` -> parents[3] is overlay/repo root
    module_root = Path(__file__).resolve().parents[3]
    repo_root = _resolve_repo_root(module_root)

    raw_cands.extend([
        module_root / "native" / "rs_building_kernel" / "bin" / lib_name,
        repo_root / "native" / "rs_building_kernel" / "bin" / lib_name,
        repo_root / "native" / "rs_building_kernel" / "target" / "release" / lib_name,
    ])

    user_data_env = os.environ.get("UD_USER_DATA_DIR", "").strip()
    if user_data_env:
        raw_cands.append(Path(user_data_env) / "native" / lib_name)
    else:
        raw_cands.append(repo_root / "data" / "native" / lib_name)

    cands: list[Path] = []
    seen: set[str] = set()
    for cand in raw_cands:
        try:
            key = os.path.normcase(str(cand.resolve()))
        except OSError:
            key = os.path.normcase(str(cand))
        if key not in seen:
            seen.add(key)
            cands.append(cand)
    return cands


def _bind_abi_v2_signatures(lib: ctypes.CDLL) -> int:
    """Verify `rs_kernel_abi_version() >= 2` and bind explicit ctypes signatures for all 9 symbols."""
    lib.rs_kernel_abi_version.argtypes = []
    lib.rs_kernel_abi_version.restype = ctypes.c_uint32
    abi_ver = int(lib.rs_kernel_abi_version())
    if abi_ver < _MIN_SPATIAL_ABI_VERSION:
        return abi_ver

    # 1. P0 Priority-Flood depression filling
    lib.rs_priority_flood_pond_depth.argtypes = [
        ctypes.c_void_p,  # z: *const f64
        ctypes.c_void_p,  # valid_mask: *const u8
        ctypes.c_size_t,  # nrows
        ctypes.c_size_t,  # ncols
        ctypes.c_void_p,  # out_pond: *mut f64
    ]
    lib.rs_priority_flood_pond_depth.restype = ctypes.c_int32

    # 2. P0 D8 steepest-descent flow routing + accumulation
    lib.rs_d8_flow_routing.argtypes = [
        ctypes.c_void_p,  # z: *const f64
        ctypes.c_void_p,  # finite_mask: *const u8
        ctypes.c_void_p,  # parcel_mask: *const u8
        ctypes.c_size_t,  # nrows
        ctypes.c_size_t,  # ncols
        ctypes.c_double,  # dx
        ctypes.c_double,  # dy
        ctypes.c_void_p,  # out_rec_r: *mut i32
        ctypes.c_void_p,  # out_rec_c: *mut i32
        ctypes.c_void_p,  # out_flow_acc: *mut f64
    ]
    lib.rs_d8_flow_routing.restype = ctypes.c_int32

    # 3. P1 3D BVH ray-triangle any-hit
    lib.rs_raycast_triangles_any.argtypes = [
        ctypes.c_void_p,  # origins: *const f64
        ctypes.c_void_p,  # dirs: *const f64
        ctypes.c_size_t,  # n_rays
        ctypes.c_void_p,  # tris: *const f64
        ctypes.c_size_t,  # n_tris
        ctypes.c_double,  # max_t
        ctypes.c_void_p,  # out_hit: *mut u8
    ]
    lib.rs_raycast_triangles_any.restype = ctypes.c_int32

    # 4. P1 3D BVH ray-triangle first-hit
    lib.rs_raycast_triangles_first_hit.argtypes = [
        ctypes.c_void_p,  # origins: *const f64
        ctypes.c_void_p,  # dirs: *const f64
        ctypes.c_size_t,  # n_rays
        ctypes.c_void_p,  # tris: *const f64
        ctypes.c_size_t,  # n_tris
        ctypes.c_double,  # max_t
        ctypes.c_void_p,  # out_hit: *mut u8
        ctypes.c_void_p,  # out_min_t: *mut f64
    ]
    lib.rs_raycast_triangles_first_hit.restype = ctypes.c_int32

    # 5. P1 2.5D dual Minkowski-sum sunlight sweep (20 args)
    lib.rs_sunlight_25d_dual_sweep.argtypes = [
        ctypes.c_size_t,  # n_parts
        ctypes.c_void_p,  # part_ring_offsets: *const u32
        ctypes.c_size_t,  # n_rings_len
        ctypes.c_void_p,  # ring_vert_offsets: *const u32
        ctypes.c_size_t,  # n_verts_len
        ctypes.c_void_p,  # ring_xy: *const f64
        ctypes.c_void_p,  # part_eff_h: *const f64
        ctypes.c_void_p,  # part_owner: *const i32
        ctypes.c_void_p,  # part_is_ctx: *const u8
        ctypes.c_size_t,  # n_pts
        ctypes.c_void_p,  # pt_xy: *const f64
        ctypes.c_void_p,  # pt_owner: *const i32
        ctypes.c_void_p,  # pt_need_blocker: *const u8
        ctypes.c_size_t,  # n_steps
        ctypes.c_void_p,  # step_ux: *const f64
        ctypes.c_void_p,  # step_uy: *const f64
        ctypes.c_uint8,   # need_baseline
        ctypes.c_void_p,  # out_post_unobstructed: *mut i32
        ctypes.c_void_p,  # out_base_unobstructed: *mut i32
        ctypes.c_void_p,  # out_first_blocker: *mut i32
    ]
    lib.rs_sunlight_25d_dual_sweep.restype = ctypes.c_int32

    # 6. P2 Grid LCP ventilation corridors
    lib.rs_grid_lcp_corridors.argtypes = [
        ctypes.c_void_p,  # fai_grid: *const f64
        ctypes.c_void_p,  # active_mask: *const u8
        ctypes.c_size_t,  # ny
        ctypes.c_size_t,  # nx
        ctypes.c_double,  # dx
        ctypes.c_double,  # dy
        ctypes.c_void_p,  # upwind_nodes: *const i32
        ctypes.c_size_t,  # n_upwind
        ctypes.c_void_p,  # downwind_nodes: *const i32
        ctypes.c_size_t,  # n_downwind
        ctypes.c_size_t,  # max_path_len
        ctypes.c_void_p,  # out_primary_nodes: *mut i32
        ctypes.c_void_p,  # out_primary_len: *mut usize
        ctypes.c_void_p,  # out_primary_cost: *mut f64
        ctypes.c_void_p,  # out_secondary_nodes: *mut i32
        ctypes.c_void_p,  # out_secondary_len: *mut usize
        ctypes.c_void_p,  # out_secondary_cost: *mut f64
    ]
    lib.rs_grid_lcp_corridors.restype = ctypes.c_int32

    # 7. P2 Parallel CSR multi-source Dijkstra with cutoff (13 args)
    lib.rs_csr_multi_source_dijkstra_cutoff.argtypes = [
        ctypes.c_size_t,  # n_nodes
        ctypes.c_void_p,  # row_ptr: *const u32
        ctypes.c_size_t,  # n_edges
        ctypes.c_void_p,  # col_idx: *const u32
        ctypes.c_void_p,  # weights: *const f64
        ctypes.c_void_p,  # sources: *const u32
        ctypes.c_size_t,  # n_sources
        ctypes.c_double,  # cutoff
        ctypes.c_size_t,  # max_out_pairs
        ctypes.c_void_p,  # out_offsets: *mut u32
        ctypes.c_void_p,  # out_nodes: *mut u32
        ctypes.c_void_p,  # out_dists: *mut f64
        ctypes.c_void_p,  # out_total_needed: *mut usize
    ]
    lib.rs_csr_multi_source_dijkstra_cutoff.restype = ctypes.c_int32

    # 8. P2 Time-dependent multi-modal transit Dijkstra (35 args)
    lib.rs_transit_td_dijkstra.argtypes = [
        ctypes.c_double,  # t0_min
        ctypes.c_double,  # max_budget_min
        ctypes.c_int32,   # period_mode
        ctypes.c_size_t,  # n_stops
        ctypes.c_void_p,  # origin_stop_ids: *const u32
        ctypes.c_void_p,  # origin_walk_mins: *const f64
        ctypes.c_size_t,  # n_origin_walks
        ctypes.c_void_p,  # xfer_row_ptr: *const u32
        ctypes.c_size_t,  # n_xfers
        ctypes.c_void_p,  # xfer_to_stop: *const u32
        ctypes.c_void_p,  # xfer_walk_min: *const f64
        ctypes.c_void_p,  # sched_row_ptr: *const u32
        ctypes.c_size_t,  # n_sched
        ctypes.c_void_p,  # sched_to_stop: *const u32
        ctypes.c_void_p,  # sched_line_id: *const u32
        ctypes.c_void_p,  # sched_mode: *const u8
        ctypes.c_void_p,  # sched_dep_offsets: *const u32
        ctypes.c_size_t,  # n_deps
        ctypes.c_void_p,  # sched_deps_min: *const f64
        ctypes.c_void_p,  # sched_trav_min: *const f64
        ctypes.c_void_p,  # hw_row_ptr: *const u32
        ctypes.c_size_t,  # n_hw
        ctypes.c_void_p,  # hw_to_stop: *const u32
        ctypes.c_void_p,  # hw_line_id: *const u32
        ctypes.c_void_p,  # hw_mode: *const u8
        ctypes.c_void_p,  # hw_travel_min: *const f64
        ctypes.c_void_p,  # hw_peak_hw: *const f64
        ctypes.c_void_p,  # hw_offpeak_hw: *const f64
        ctypes.c_void_p,  # hw_win_offsets: *const u32
        ctypes.c_size_t,  # n_wins
        ctypes.c_void_p,  # hw_win_start: *const f64
        ctypes.c_void_p,  # hw_win_end: *const f64
        ctypes.c_void_p,  # hw_win_hw: *const f64
        ctypes.c_void_p,  # out_best_stop_elapsed: *mut f64
        ctypes.c_void_p,  # out_alighted_elapsed: *mut f64
    ]
    lib.rs_transit_td_dijkstra.restype = ctypes.c_int32

    return abi_ver


def reset_rust_spatial_kernel_cache() -> None:
    """Reset the singleton loader cache (primarily for unit tests)."""
    global _LOADED, _LIB, _LIB_PATH, _LIB_ABI_VERSION, _LOGGED_UNAVAILABLE
    with _LOAD_LOCK:
        _LOADED = False
        _LIB = None
        _LIB_PATH = None
        _LIB_ABI_VERSION = None
        _LOGGED_UNAVAILABLE = False


def load_rust_spatial_kernel() -> ctypes.CDLL | None:
    """Lazily load and verify the Rust C-ABI v2 spatial acceleration library (thread-safe)."""
    global _LOADED, _LIB, _LIB_PATH, _LIB_ABI_VERSION, _LOGGED_UNAVAILABLE
    if _is_disabled_by_env():
        return None
    if _LOADED:
        return _LIB

    with _LOAD_LOCK:
        if _is_disabled_by_env():
            return None
        if _LOADED:
            return _LIB
        try:
            for dll_path in _candidate_rust_dll_paths():
                if not dll_path.is_file():
                    continue
                try:
                    lib = ctypes.CDLL(str(dll_path))
                    abi_ver = _bind_abi_v2_signatures(lib)
                    if abi_ver < _MIN_SPATIAL_ABI_VERSION:
                        logger.info(
                            "Rust spatial kernel at %s has ABI v%d (< v%d); skipping for Python fallback",
                            dll_path,
                            abi_ver,
                            _MIN_SPATIAL_ABI_VERSION,
                        )
                        continue
                    _LIB = lib
                    _LIB_PATH = str(dll_path)
                    _LIB_ABI_VERSION = abi_ver
                    logger.info(
                        "Loaded Rust spatial kernel ABI v%d from %s",
                        abi_ver,
                        dll_path,
                    )
                    return lib
                except (OSError, AttributeError) as exc:
                    logger.debug(
                        "Could not load Rust spatial kernel ABI v2 from %s (%s); continuing",
                        dll_path,
                        exc,
                    )
            if not _LOGGED_UNAVAILABLE:
                _LOGGED_UNAVAILABLE = True
                logger.info("Rust spatial kernel ABI v2 unavailable; using pure-Python fallback")
            return None
        finally:
            _LOADED = True


def is_rust_spatial_kernel_available() -> bool:
    """Return True iff the Rust C-ABI v2 spatial kernel is enabled and loaded."""
    return load_rust_spatial_kernel() is not None


def get_rust_spatial_kernel_status() -> dict[str, Any]:
    """Report availability, mode, ABI version, and resolved binary path."""
    lib = load_rust_spatial_kernel()
    return {
        "rust_available": lib is not None,
        "mode": "rust_cdylib" if lib is not None else "python_fallback",
        "disabled_by_env": _is_disabled_by_env(),
        "abi_version": _LIB_ABI_VERSION if lib is not None else None,
        "dll_path": _LIB_PATH if lib is not None else None,
    }


def _arr_ptr(arr: np.ndarray | None) -> int | None:
    if arr is None or arr.size == 0:
        return None
    return int(arr.ctypes.data)


def _validate_csr_offsets(offsets: np.ndarray | None, n_rows: int, target_len: int) -> bool:
    """Defense-in-depth CSR offset check before passing raw pointers to C."""
    if offsets is None or offsets.size != n_rows + 1:
        return False
    if int(offsets[0]) != 0 or int(offsets[-1]) > target_len:
        return False
    return True


# ---------------------------------------------------------------------------
# P0: Hydrology Kernels (Priority-Flood & D8 Flow Routing)
# ---------------------------------------------------------------------------
def rust_priority_flood_pond_depth(z: np.ndarray, valid_mask: np.ndarray) -> np.ndarray | None:
    """Exact Barnes Priority-Flood depression filling returning ponding depth (m), or None on fallback."""
    lib = load_rust_spatial_kernel()
    if lib is None:
        return None
    z_arr = np.ascontiguousarray(z, dtype=np.float64)
    m_arr = np.ascontiguousarray(valid_mask, dtype=np.uint8)
    if z_arr.ndim != 2 or m_arr.shape != z_arr.shape:
        return None
    nrows, ncols = z_arr.shape
    out = np.empty((nrows, ncols), dtype=np.float64)
    rc = int(
        lib.rs_priority_flood_pond_depth(
            _arr_ptr(z_arr),
            _arr_ptr(m_arr),
            nrows,
            ncols,
            _arr_ptr(out),
        )
    )
    if rc != 0:
        return None
    return out


def rust_d8_flow_routing(
    z: np.ndarray,
    finite_mask: np.ndarray,
    parcel_mask: np.ndarray,
    dx: float,
    dy: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Exact D8 steepest-descent receiver indices + topological flow accumulation, or None on fallback."""
    lib = load_rust_spatial_kernel()
    if lib is None:
        return None
    z_arr = np.ascontiguousarray(z, dtype=np.float64)
    fin_arr = np.ascontiguousarray(finite_mask, dtype=np.uint8)
    par_arr = np.ascontiguousarray(parcel_mask, dtype=np.uint8)
    if z_arr.ndim != 2 or fin_arr.shape != z_arr.shape or par_arr.shape != z_arr.shape:
        return None
    nrows, ncols = z_arr.shape
    out_rec_r = np.empty((nrows, ncols), dtype=np.int32)
    out_rec_c = np.empty((nrows, ncols), dtype=np.int32)
    out_flow_acc = np.empty((nrows, ncols), dtype=np.float64)
    rc = int(
        lib.rs_d8_flow_routing(
            _arr_ptr(z_arr),
            _arr_ptr(fin_arr),
            _arr_ptr(par_arr),
            nrows,
            ncols,
            float(dx),
            float(dy),
            _arr_ptr(out_rec_r),
            _arr_ptr(out_rec_c),
            _arr_ptr(out_flow_acc),
        )
    )
    if rc != 0:
        return None
    return out_rec_r, out_rec_c, out_flow_acc


# ---------------------------------------------------------------------------
# P1: 3D BVH Ray-Triangle & 2.5D Dual Sunlight Sweep Kernels
# ---------------------------------------------------------------------------
def rust_raycast_triangles_any(
    origins: np.ndarray,
    dirs: np.ndarray,
    tris: np.ndarray,
    max_t: float = 1e6,
) -> np.ndarray | None:
    """Parallel BVH-accelerated 3D ray-triangle any-hit boolean mask `(n_rays,)`, or None on fallback."""
    lib = load_rust_spatial_kernel()
    if lib is None:
        return None
    orig_arr = np.ascontiguousarray(origins, dtype=np.float64)
    dir_arr = np.ascontiguousarray(dirs, dtype=np.float64)
    tri_arr = np.ascontiguousarray(tris, dtype=np.float64)
    if orig_arr.ndim != 2 or orig_arr.shape[1] != 3 or dir_arr.shape != orig_arr.shape:
        return None
    if tri_arr.ndim != 3 or tri_arr.shape[1:] != (3, 3):
        return None
    n_rays = int(orig_arr.shape[0])
    n_tris = int(tri_arr.shape[0])
    out_u8 = np.empty(n_rays, dtype=np.uint8)
    rc = int(
        lib.rs_raycast_triangles_any(
            _arr_ptr(orig_arr),
            _arr_ptr(dir_arr),
            n_rays,
            _arr_ptr(tri_arr),
            n_tris,
            float(max_t),
            _arr_ptr(out_u8),
        )
    )
    if rc != 0:
        return None
    return out_u8.view(np.bool_)


def rust_raycast_triangles_first_hit(
    origins: np.ndarray,
    dirs: np.ndarray,
    tris: np.ndarray,
    max_t: float = 1e6,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Parallel BVH-accelerated 3D ray-triangle first-hit `(hit_mask, min_t)`, or None on fallback."""
    lib = load_rust_spatial_kernel()
    if lib is None:
        return None
    orig_arr = np.ascontiguousarray(origins, dtype=np.float64)
    dir_arr = np.ascontiguousarray(dirs, dtype=np.float64)
    tri_arr = np.ascontiguousarray(tris, dtype=np.float64)
    if orig_arr.ndim != 2 or orig_arr.shape[1] != 3 or dir_arr.shape != orig_arr.shape:
        return None
    if tri_arr.ndim != 3 or tri_arr.shape[1:] != (3, 3):
        return None
    n_rays = int(orig_arr.shape[0])
    n_tris = int(tri_arr.shape[0])
    out_u8 = np.empty(n_rays, dtype=np.uint8)
    out_min_t = np.empty(n_rays, dtype=np.float64)
    rc = int(
        lib.rs_raycast_triangles_first_hit(
            _arr_ptr(orig_arr),
            _arr_ptr(dir_arr),
            n_rays,
            _arr_ptr(tri_arr),
            n_tris,
            float(max_t),
            _arr_ptr(out_u8),
            _arr_ptr(out_min_t),
        )
    )
    if rc != 0:
        return None
    return out_u8.view(np.bool_), out_min_t


def rust_sunlight_25d_dual_sweep(
    *,
    part_ring_offsets: np.ndarray,
    ring_vert_offsets: np.ndarray,
    ring_xy: np.ndarray,
    part_eff_h: np.ndarray,
    part_owner: np.ndarray,
    part_is_ctx: np.ndarray,
    pt_xy: np.ndarray,
    pt_owner: np.ndarray,
    step_ux: np.ndarray,
    step_uy: np.ndarray,
    need_baseline: bool = False,
    pt_need_blocker: np.ndarray | None = None,
    need_blockers: bool = False,
) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None] | None:
    """Exact 2.5D Minkowski-sum dual sunlight sweep returning `(post, base_or_None, first_blocker_or_None)`."""
    lib = load_rust_spatial_kernel()
    if lib is None:
        return None

    p_eff_h = np.ascontiguousarray(part_eff_h, dtype=np.float64).ravel()
    p_owner = np.ascontiguousarray(part_owner, dtype=np.int32).ravel()
    p_ctx = np.ascontiguousarray(part_is_ctx, dtype=np.uint8).ravel()
    n_parts = int(p_eff_h.size)
    if p_owner.size != n_parts or p_ctx.size != n_parts:
        return None

    p_ring_off = np.ascontiguousarray(part_ring_offsets, dtype=np.uint32).ravel()
    r_vert_off = np.ascontiguousarray(ring_vert_offsets, dtype=np.uint32).ravel()
    r_xy = np.ascontiguousarray(ring_xy, dtype=np.float64)
    if r_xy.size > 0 and (r_xy.ndim != 2 or r_xy.shape[1] != 2):
        return None

    n_rings_len = max(0, int(r_vert_off.size) - 1) if r_vert_off.size > 0 else 0
    n_verts_len = int(r_xy.shape[0]) if r_xy.size > 0 else 0
    if n_parts > 0:
        if not _validate_csr_offsets(p_ring_off, n_parts, n_rings_len):
            return None
        if n_rings_len > 0 or int(p_ring_off[-1]) > 0:
            if not _validate_csr_offsets(r_vert_off, n_rings_len, n_verts_len):
                return None

    pts = np.ascontiguousarray(pt_xy, dtype=np.float64)
    if pts.size == 0:
        pts = np.empty((0, 2), dtype=np.float64)
    elif pts.ndim != 2 or pts.shape[1] != 2:
        return None
    n_pts = int(pts.shape[0])
    pt_own = np.ascontiguousarray(pt_owner, dtype=np.int32).ravel()
    if pt_own.size != n_pts:
        return None

    ux = np.ascontiguousarray(step_ux, dtype=np.float64).ravel()
    uy = np.ascontiguousarray(step_uy, dtype=np.float64).ravel()
    n_steps = int(ux.size)
    if uy.size != n_steps:
        return None

    need_blk_arr: np.ndarray | None = None
    if need_blockers:
        if pt_need_blocker is None:
            need_blk_arr = np.ones(n_pts, dtype=np.uint8)
        else:
            need_blk_arr = np.ascontiguousarray(pt_need_blocker, dtype=np.uint8).ravel()
            if need_blk_arr.size != n_pts:
                return None

    out_post = np.empty(n_pts, dtype=np.int32)
    out_base = np.empty(n_pts, dtype=np.int32) if need_baseline else None
    out_blk = np.empty((n_steps, n_pts), dtype=np.int32) if need_blockers else None

    rc = int(
        lib.rs_sunlight_25d_dual_sweep(
            n_parts,
            _arr_ptr(p_ring_off) if n_parts > 0 else None,
            n_rings_len if n_parts > 0 else 0,
            _arr_ptr(r_vert_off) if (n_parts > 0 and n_rings_len > 0) else None,
            n_verts_len if (n_parts > 0 and n_rings_len > 0) else 0,
            _arr_ptr(r_xy) if (n_parts > 0 and n_verts_len > 0) else None,
            _arr_ptr(p_eff_h),
            _arr_ptr(p_owner),
            _arr_ptr(p_ctx),
            n_pts,
            _arr_ptr(pts),
            _arr_ptr(pt_own),
            _arr_ptr(need_blk_arr) if need_blockers else None,
            n_steps,
            _arr_ptr(ux),
            _arr_ptr(uy),
            1 if need_baseline else 0,
            _arr_ptr(out_post),
            _arr_ptr(out_base) if need_baseline else None,
            _arr_ptr(out_blk) if need_blockers else None,
        )
    )
    if rc != 0:
        return None
    return out_post, out_base, out_blk


# ---------------------------------------------------------------------------
# P2: Routing Kernels (Grid LCP Corridors, CSR Road Dijkstra, TD Transit Dijkstra)
# ---------------------------------------------------------------------------
def rust_grid_lcp_corridors(
    fai_grid: np.ndarray,
    active_mask: np.ndarray,
    dx: float,
    dy: float,
    upwind_nodes: np.ndarray,
    downwind_nodes: np.ndarray,
) -> tuple[list[int], float, list[int], float] | None:
    """Compute primary & 5x-penalized secondary LCP corridors on an 8-connected FAI grid."""
    lib = load_rust_spatial_kernel()
    if lib is None:
        return None
    fai_arr = np.ascontiguousarray(fai_grid, dtype=np.float64)
    act_arr = np.ascontiguousarray(active_mask, dtype=np.uint8)
    if fai_arr.ndim != 2 or act_arr.shape != fai_arr.shape:
        return None
    ny, nx_c = fai_arr.shape
    up_arr = np.ascontiguousarray(upwind_nodes, dtype=np.int32).ravel()
    dn_arr = np.ascontiguousarray(downwind_nodes, dtype=np.int32).ravel()

    max_path_len = max(1, ny * nx_c)
    out_p = np.empty(max_path_len, dtype=np.int32)
    out_s = np.empty(max_path_len, dtype=np.int32)
    p_len = ctypes.c_size_t(0)
    p_cost = ctypes.c_double(0.0)
    s_len = ctypes.c_size_t(0)
    s_cost = ctypes.c_double(0.0)

    rc = int(
        lib.rs_grid_lcp_corridors(
            _arr_ptr(fai_arr),
            _arr_ptr(act_arr),
            ny,
            nx_c,
            float(dx),
            float(dy),
            _arr_ptr(up_arr),
            int(up_arr.size),
            _arr_ptr(dn_arr),
            int(dn_arr.size),
            max_path_len,
            _arr_ptr(out_p),
            ctypes.byref(p_len),
            ctypes.byref(p_cost),
            _arr_ptr(out_s),
            ctypes.byref(s_len),
            ctypes.byref(s_cost),
        )
    )
    if rc == 1:
        max_path_len = max(int(p_len.value), int(s_len.value), 1)
        out_p = np.empty(max_path_len, dtype=np.int32)
        out_s = np.empty(max_path_len, dtype=np.int32)
        rc = int(
            lib.rs_grid_lcp_corridors(
                _arr_ptr(fai_arr),
                _arr_ptr(act_arr),
                ny,
                nx_c,
                float(dx),
                float(dy),
                _arr_ptr(up_arr),
                int(up_arr.size),
                _arr_ptr(dn_arr),
                int(dn_arr.size),
                max_path_len,
                _arr_ptr(out_p),
                ctypes.byref(p_len),
                ctypes.byref(p_cost),
                _arr_ptr(out_s),
                ctypes.byref(s_len),
                ctypes.byref(s_cost),
            )
        )
    if rc != 0:
        return None
    return (
        out_p[: int(p_len.value)].tolist(),
        float(p_cost.value),
        out_s[: int(s_len.value)].tolist(),
        float(s_cost.value),
    )


def rust_csr_multi_source_dijkstra_cutoff(
    n_nodes: int,
    row_ptr: np.ndarray,
    col_idx: np.ndarray,
    weights: np.ndarray,
    sources: np.ndarray,
    cutoff: float,
    *,
    initial_capacity: int | None = None,
) -> list[tuple[np.ndarray, np.ndarray]] | None:
    """Parallel multi-source CSR Dijkstra with inclusive distance cutoff and automatic resize retry."""
    lib = load_rust_spatial_kernel()
    if lib is None or n_nodes < 0:
        return None
    rp = np.ascontiguousarray(row_ptr, dtype=np.uint32).ravel()
    ci = np.ascontiguousarray(col_idx, dtype=np.uint32).ravel()
    wt = np.ascontiguousarray(weights, dtype=np.float64).ravel()
    srcs = np.ascontiguousarray(sources, dtype=np.uint32).ravel()
    n_sources = int(srcs.size)
    if ci.size != wt.size:
        return None
    n_edges = int(ci.size)
    if (n_sources > 0 or rp.size > 0) and not _validate_csr_offsets(rp, n_nodes, n_edges):
        return None

    if initial_capacity is not None:
        cap = max(0, int(initial_capacity))
    elif n_sources == 0:
        cap = 0
    else:
        cap = min(max(1, n_sources * max(1, n_nodes)), max(n_sources * 64, 1024))

    out_offsets = np.empty(n_sources + 1, dtype=np.uint32)
    out_nodes = np.empty(cap, dtype=np.uint32)
    out_dists = np.empty(cap, dtype=np.float64)
    total_needed = ctypes.c_size_t(0)

    rc = int(
        lib.rs_csr_multi_source_dijkstra_cutoff(
            int(n_nodes),
            _arr_ptr(rp),
            n_edges,
            _arr_ptr(ci),
            _arr_ptr(wt),
            _arr_ptr(srcs),
            n_sources,
            float(cutoff),
            cap,
            _arr_ptr(out_offsets),
            _arr_ptr(out_nodes),
            _arr_ptr(out_dists),
            ctypes.byref(total_needed),
        )
    )
    if rc == 1:
        cap = int(total_needed.value)
        out_nodes = np.empty(cap, dtype=np.uint32)
        out_dists = np.empty(cap, dtype=np.float64)
        rc = int(
            lib.rs_csr_multi_source_dijkstra_cutoff(
                int(n_nodes),
                _arr_ptr(rp),
                n_edges,
                _arr_ptr(ci),
                _arr_ptr(wt),
                _arr_ptr(srcs),
                n_sources,
                float(cutoff),
                cap,
                _arr_ptr(out_offsets),
                _arr_ptr(out_nodes),
                _arr_ptr(out_dists),
                ctypes.byref(total_needed),
            )
        )
    if rc != 0:
        return None
    if n_sources == 0:
        return []
    offs = out_offsets.tolist()
    return [
        (out_nodes[offs[i] : offs[i + 1]], out_dists[offs[i] : offs[i + 1]])
        for i in range(n_sources)
    ]


def rust_transit_td_dijkstra(
    *,
    t0_min: float,
    max_budget_min: float,
    period_mode: int,
    n_stops: int,
    origin_stop_ids: np.ndarray | None = None,
    origin_walk_mins: np.ndarray | None = None,
    xfer_row_ptr: np.ndarray | None = None,
    xfer_to_stop: np.ndarray | None = None,
    xfer_walk_min: np.ndarray | None = None,
    sched_row_ptr: np.ndarray | None = None,
    sched_to_stop: np.ndarray | None = None,
    sched_line_id: np.ndarray | None = None,
    sched_mode: np.ndarray | None = None,
    sched_dep_offsets: np.ndarray | None = None,
    sched_deps_min: np.ndarray | None = None,
    sched_trav_min: np.ndarray | None = None,
    hw_row_ptr: np.ndarray | None = None,
    hw_to_stop: np.ndarray | None = None,
    hw_line_id: np.ndarray | None = None,
    hw_mode: np.ndarray | None = None,
    hw_travel_min: np.ndarray | None = None,
    hw_peak_hw: np.ndarray | None = None,
    hw_offpeak_hw: np.ndarray | None = None,
    hw_win_offsets: np.ndarray | None = None,
    hw_win_start: np.ndarray | None = None,
    hw_win_end: np.ndarray | None = None,
    hw_win_hw: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Schedule-aware + headway time-dependent multi-modal transit Dijkstra, or None on fallback."""
    lib = load_rust_spatial_kernel()
    if lib is None or n_stops < 0:
        return None

    def _opt_arr(arr: np.ndarray | None, dtype: Any) -> np.ndarray | None:
        if arr is None:
            return None
        return np.ascontiguousarray(arr, dtype=dtype).ravel()

    o_ids = _opt_arr(origin_stop_ids, np.uint32)
    o_wlk = _opt_arr(origin_walk_mins, np.float64)
    n_orig = int(o_ids.size) if o_ids is not None else 0
    if (o_wlk.size if o_wlk is not None else 0) != n_orig:
        return None

    x_rp = _opt_arr(xfer_row_ptr, np.uint32)
    x_to = _opt_arr(xfer_to_stop, np.uint32)
    x_min = _opt_arr(xfer_walk_min, np.float64)

    s_rp = _opt_arr(sched_row_ptr, np.uint32)
    s_to = _opt_arr(sched_to_stop, np.uint32)
    s_lid = _opt_arr(sched_line_id, np.uint32)
    s_mode = _opt_arr(sched_mode, np.uint8)
    s_doff = _opt_arr(sched_dep_offsets, np.uint32)
    s_deps = _opt_arr(sched_deps_min, np.float64)
    s_trav = _opt_arr(sched_trav_min, np.float64)

    h_rp = _opt_arr(hw_row_ptr, np.uint32)
    h_to = _opt_arr(hw_to_stop, np.uint32)
    h_lid = _opt_arr(hw_line_id, np.uint32)
    h_mode = _opt_arr(hw_mode, np.uint8)
    h_trav = _opt_arr(hw_travel_min, np.float64)
    h_pk = _opt_arr(hw_peak_hw, np.float64)
    h_opk = _opt_arr(hw_offpeak_hw, np.float64)
    h_woff = _opt_arr(hw_win_offsets, np.uint32)
    h_ws = _opt_arr(hw_win_start, np.float64)
    h_we = _opt_arr(hw_win_end, np.float64)
    h_whw = _opt_arr(hw_win_hw, np.float64)

    # Defense-in-depth validation of all 5 optional transit CSR blocks before C FFI
    n_xfers = 0
    if x_rp is None or x_rp.size == 0:
        x_rp = x_to = x_min = None
    elif n_stops > 0:
        len_x_to = int(x_to.size) if x_to is not None else 0
        len_x_min = int(x_min.size) if x_min is not None else 0
        if len_x_to != len_x_min:
            return None
        n_xfers = len_x_to
        if not _validate_csr_offsets(x_rp, n_stops, n_xfers):
            return None
        if n_xfers == 0:
            x_to = x_min = None

    n_sched = 0
    n_deps = 0
    if s_rp is None or s_rp.size == 0:
        s_rp = s_to = s_lid = s_mode = s_doff = s_deps = s_trav = None
    elif n_stops > 0:
        len_s_to = int(s_to.size) if s_to is not None else 0
        len_s_lid = int(s_lid.size) if s_lid is not None else 0
        len_s_mode = int(s_mode.size) if s_mode is not None else 0
        if not (len_s_to == len_s_lid == len_s_mode):
            return None
        n_sched = len_s_to
        if not _validate_csr_offsets(s_rp, n_stops, n_sched):
            return None
        if n_sched > 0:
            len_s_deps = int(s_deps.size) if s_deps is not None else 0
            len_s_trav = int(s_trav.size) if s_trav is not None else 0
            if len_s_deps != len_s_trav:
                return None
            n_deps = len_s_deps
            if not _validate_csr_offsets(s_doff, n_sched, n_deps):
                return None
            if n_deps == 0:
                s_deps = s_trav = None
        else:
            s_to = s_lid = s_mode = s_doff = s_deps = s_trav = None

    n_hw = 0
    n_wins = 0
    if h_rp is None or h_rp.size == 0:
        h_rp = h_to = h_lid = h_mode = h_trav = h_pk = h_opk = None
        h_woff = h_ws = h_we = h_whw = None
    elif n_stops > 0:
        len_h_to = int(h_to.size) if h_to is not None else 0
        len_h_lid = int(h_lid.size) if h_lid is not None else 0
        len_h_mode = int(h_mode.size) if h_mode is not None else 0
        len_h_trav = int(h_trav.size) if h_trav is not None else 0
        len_h_pk = int(h_pk.size) if h_pk is not None else 0
        len_h_opk = int(h_opk.size) if h_opk is not None else 0
        if not (len_h_to == len_h_lid == len_h_mode == len_h_trav == len_h_pk == len_h_opk):
            return None
        n_hw = len_h_to
        if not _validate_csr_offsets(h_rp, n_stops, n_hw):
            return None
        if n_hw > 0 and h_woff is not None and h_woff.size > 0:
            len_h_ws = int(h_ws.size) if h_ws is not None else 0
            len_h_we = int(h_we.size) if h_we is not None else 0
            len_h_whw = int(h_whw.size) if h_whw is not None else 0
            if not (len_h_ws == len_h_we == len_h_whw):
                return None
            n_wins = len_h_ws
            if not _validate_csr_offsets(h_woff, n_hw, n_wins):
                return None
            if n_wins == 0:
                h_ws = h_we = h_whw = None
        else:
            if n_hw == 0:
                h_to = h_lid = h_mode = h_trav = h_pk = h_opk = None
            h_woff = h_ws = h_we = h_whw = None

    if n_stops == 0:
        x_rp = x_to = x_min = None
        s_rp = s_to = s_lid = s_mode = s_doff = s_deps = s_trav = None
        h_rp = h_to = h_lid = h_mode = h_trav = h_pk = h_opk = None
        h_woff = h_ws = h_we = h_whw = None
        n_xfers = n_sched = n_deps = n_hw = n_wins = 0

    out_best = np.empty(int(n_stops), dtype=np.float64)
    out_alighted = np.empty(int(n_stops), dtype=np.float64)

    rc = int(
        lib.rs_transit_td_dijkstra(
            float(t0_min),
            float(max_budget_min),
            int(period_mode),
            int(n_stops),
            _arr_ptr(o_ids),
            _arr_ptr(o_wlk),
            n_orig,
            _arr_ptr(x_rp),
            n_xfers,
            _arr_ptr(x_to),
            _arr_ptr(x_min),
            _arr_ptr(s_rp),
            n_sched,
            _arr_ptr(s_to),
            _arr_ptr(s_lid),
            _arr_ptr(s_mode),
            _arr_ptr(s_doff),
            n_deps,
            _arr_ptr(s_deps),
            _arr_ptr(s_trav),
            _arr_ptr(h_rp),
            n_hw,
            _arr_ptr(h_to),
            _arr_ptr(h_lid),
            _arr_ptr(h_mode),
            _arr_ptr(h_trav),
            _arr_ptr(h_pk),
            _arr_ptr(h_opk),
            _arr_ptr(h_woff),
            n_wins,
            _arr_ptr(h_ws),
            _arr_ptr(h_we),
            _arr_ptr(h_whw),
            _arr_ptr(out_best),
            _arr_ptr(out_alighted),
        )
    )
    if rc != 0:
        return None
    return out_best, out_alighted

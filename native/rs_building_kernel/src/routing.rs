//! P2 LCP Ventilation Corridors & Multi-Modal Transit / Road Dijkstra Kernels.
//!
//! Pure `std`, zero external dependencies. Exports:
//!   1. `rs_grid_lcp_corridors` — 8-connected FAI least-cost-path primary & 5x-penalized secondary corridors.
//!   2. `rs_csr_multi_source_dijkstra_cutoff` — Parallel multi-source CSR Dijkstra with cutoff & exact sizing.
//!   3. `rs_transit_td_dijkstra` — Schedule-aware + headway time-dependent multi-modal transit Dijkstra.

use std::cmp::{Ordering, Reverse};
use std::collections::{BinaryHeap, HashMap};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;
use std::thread;

use crate::{checked_slice_len, ptrs_overlap, ranges_overlap, OrderedF64};

const GRID_NEIGHBORS: [(isize, isize); 8] = [
    (-1, 0),
    (-1, 1),
    (0, 1),
    (1, 1),
    (1, 0),
    (1, -1),
    (0, -1),
    (-1, -1),
];

const TRANSFER_PENALTY_RAIL_RAIL_MIN: f64 = 4.0;
const TRANSFER_PENALTY_BUS_OTHER_MIN: f64 = 6.0;
const TD_BUDGET_EPS: f64 = 1e-6;
const TD_DOM_EPS: f64 = 1e-9;

// ═══════════════════════════════════════════════════════════════════════════════
// 1. Grid LCP Ventilation Corridors (Primary + 5x Penalized Secondary)
// ═══════════════════════════════════════════════════════════════════════════════

fn run_grid_dijkstra(
    cell_cost: &[f64],
    active: &[u8],
    ny: usize,
    nx: usize,
    edge_dists: &[f64; 8],
    upwind: &[usize],
    is_downwind: &[bool],
    penalized: Option<&[bool]>,
) -> Option<Vec<usize>> {
    let total = ny * nx;
    let mut dist = vec![f64::INFINITY; total];
    let mut prev = vec![usize::MAX; total];
    let mut heap: BinaryHeap<Reverse<(OrderedF64, usize)>> = BinaryHeap::new();

    for &u in upwind {
        if active[u] != 0 && dist[u] > 0.0 {
            dist[u] = 0.0;
            heap.push(Reverse((OrderedF64::new(0.0), u)));
        }
    }

    let ny_i = ny as isize;
    let nx_i = nx as isize;

    while let Some(Reverse((OrderedF64(d), u))) = heap.pop() {
        if d > dist[u] {
            continue;
        }
        if is_downwind[u] {
            let mut path = Vec::new();
            let mut cur = u;
            while cur != usize::MAX {
                path.push(cur);
                cur = prev[cur];
            }
            path.reverse();
            return Some(path);
        }
        if active[u] == 0 {
            continue;
        }
        let r = (u / nx) as isize;
        let c = (u % nx) as isize;
        let cu = cell_cost[u];
        let pen_u = penalized.map_or(false, |p| p[u]);

        for (k, &(dr, dc)) in GRID_NEIGHBORS.iter().enumerate() {
            let nr = r + dr;
            let nc = c + dc;
            if nr < 0 || nr >= ny_i || nc < 0 || nc >= nx_i {
                continue;
            }
            let v = (nr as usize) * nx + (nc as usize);
            if active[v] == 0 {
                continue;
            }
            let mut w = 0.5 * (cu + cell_cost[v]) * edge_dists[k];
            if let Some(pen) = penalized {
                if pen_u || pen[v] {
                    w *= 5.0;
                }
            }
            let nd = d + w;
            if nd < dist[v] {
                dist[v] = nd;
                prev[v] = u;
                heap.push(Reverse((OrderedF64::new(nd), v)));
            }
        }
    }

    None
}

fn path_original_cost(path: &[usize], cell_cost: &[f64], nx: usize, dx: f64, dy: f64, diag: f64) -> f64 {
    let mut sum = 0.0f64;
    for w in path.windows(2) {
        let u = w[0];
        let v = w[1];
        let ru = u / nx;
        let cu = u % nx;
        let rv = v / nx;
        let cv = v % nx;
        let step_d = if ru == rv {
            dx
        } else if cu == cv {
            dy
        } else {
            diag
        };
        sum += 0.5 * (cell_cost[u] + cell_cost[v]) * step_d;
    }
    sum
}

/// C-ABI: Compute primary and 5x-penalized secondary LCP ventilation corridors on an 8-connected FAI grid.
/// Returns `0` on success, `1` if `max_path_len` is smaller than required (lengths are still written),
/// or `-1` on invalid arguments/alignment/overlap/panic.
#[no_mangle]
pub extern "C" fn rs_grid_lcp_corridors(
    fai_grid: *const f64,
    active_mask: *const u8,
    ny: usize,
    nx: usize,
    dx: f64,
    dy: f64,
    upwind_nodes: *const i32,
    n_upwind: usize,
    downwind_nodes: *const i32,
    n_downwind: usize,
    max_path_len: usize,
    out_primary_nodes: *mut i32,
    out_primary_len: *mut usize,
    out_primary_cost: *mut f64,
    out_secondary_nodes: *mut i32,
    out_secondary_len: *mut usize,
    out_secondary_cost: *mut f64,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if !dx.is_finite() || dx <= 0.0 || !dy.is_finite() || dy <= 0.0 {
            return -1;
        }
        if out_primary_len.is_null()
            || out_primary_cost.is_null()
            || out_secondary_len.is_null()
            || out_secondary_cost.is_null()
            || !out_primary_len.is_aligned()
            || !out_primary_cost.is_aligned()
            || !out_secondary_len.is_aligned()
            || !out_secondary_cost.is_aligned()
        {
            return -1;
        }
        if max_path_len > 0
            && (out_primary_nodes.is_null()
                || out_secondary_nodes.is_null()
                || !out_primary_nodes.is_aligned()
                || !out_secondary_nodes.is_aligned()
                || checked_slice_len::<i32>(max_path_len).is_none())
        {
            return -1;
        }

        // Verify scalar & array output buffers are mutually disjoint
        if ptrs_overlap(out_primary_len, 1, out_secondary_len, 1)
            || ptrs_overlap(out_primary_cost, 1, out_secondary_cost, 1)
            || ptrs_overlap(out_primary_len, 1, out_primary_cost, 1)
            || ptrs_overlap(out_primary_len, 1, out_secondary_cost, 1)
            || ptrs_overlap(out_secondary_len, 1, out_primary_cost, 1)
            || ptrs_overlap(out_secondary_len, 1, out_secondary_cost, 1)
            || ptrs_overlap(out_primary_nodes, max_path_len, out_secondary_nodes, max_path_len)
            || ptrs_overlap(out_primary_nodes, max_path_len, out_primary_len, 1)
            || ptrs_overlap(out_primary_nodes, max_path_len, out_primary_cost, 1)
            || ptrs_overlap(out_primary_nodes, max_path_len, out_secondary_len, 1)
            || ptrs_overlap(out_primary_nodes, max_path_len, out_secondary_cost, 1)
            || ptrs_overlap(out_secondary_nodes, max_path_len, out_primary_len, 1)
            || ptrs_overlap(out_secondary_nodes, max_path_len, out_primary_cost, 1)
            || ptrs_overlap(out_secondary_nodes, max_path_len, out_secondary_len, 1)
            || ptrs_overlap(out_secondary_nodes, max_path_len, out_secondary_cost, 1)
        {
            return -1;
        }

        if ny == 0 || nx == 0 || n_upwind == 0 || n_downwind == 0 {
            unsafe {
                *out_primary_len = 0;
                *out_primary_cost = 0.0;
                *out_secondary_len = 0;
                *out_secondary_cost = 0.0;
            }
            return 0;
        }

        let Some(total) = ny.checked_mul(nx).and_then(checked_slice_len::<f64>) else {
            return -1;
        };
        if total > (i32::MAX as usize) {
            return -1;
        }
        if fai_grid.is_null()
            || active_mask.is_null()
            || upwind_nodes.is_null()
            || downwind_nodes.is_null()
            || !fai_grid.is_aligned()
            || !upwind_nodes.is_aligned()
            || !downwind_nodes.is_aligned()
            || checked_slice_len::<i32>(n_upwind).is_none()
            || checked_slice_len::<i32>(n_downwind).is_none()
        {
            return -1;
        }

        let overlaps_outputs = |ptr: *const u8, bytes: usize| -> bool {
            if bytes == 0 || ptr.is_null() {
                return false;
            }
            let p_addr = ptr as usize;
            let node_bytes = max_path_len.saturating_mul(std::mem::size_of::<i32>());
            (node_bytes > 0
                && (ranges_overlap(p_addr, bytes, out_primary_nodes as usize, node_bytes)
                    || ranges_overlap(p_addr, bytes, out_secondary_nodes as usize, node_bytes)))
                || ranges_overlap(p_addr, bytes, out_primary_len as usize, std::mem::size_of::<usize>())
                || ranges_overlap(p_addr, bytes, out_secondary_len as usize, std::mem::size_of::<usize>())
                || ranges_overlap(p_addr, bytes, out_primary_cost as usize, std::mem::size_of::<f64>())
                || ranges_overlap(p_addr, bytes, out_secondary_cost as usize, std::mem::size_of::<f64>())
        };
        if overlaps_outputs(fai_grid as *const u8, total * 8)
            || overlaps_outputs(active_mask, total)
            || overlaps_outputs(upwind_nodes as *const u8, n_upwind * 4)
            || overlaps_outputs(downwind_nodes as *const u8, n_downwind * 4)
        {
            return -1;
        }

        let (fai_sl, act_sl, up_raw, dn_raw) = unsafe {
            (
                slice::from_raw_parts(fai_grid, total),
                slice::from_raw_parts(active_mask, total),
                slice::from_raw_parts(upwind_nodes, n_upwind),
                slice::from_raw_parts(downwind_nodes, n_downwind),
            )
        };

        let mut upwind = Vec::with_capacity(n_upwind);
        for &raw in up_raw {
            if raw < 0 || (raw as usize) >= total {
                return -1;
            }
            upwind.push(raw as usize);
        }
        let mut is_downwind = vec![false; total];
        for &raw in dn_raw {
            if raw < 0 || (raw as usize) >= total {
                return -1;
            }
            let idx = raw as usize;
            if act_sl[idx] != 0 {
                is_downwind[idx] = true;
            }
        }

        let mut cell_cost = vec![0.0f64; total];
        for i in 0..total {
            let f = fai_sl[i];
            if act_sl[i] != 0 {
                if !f.is_finite() || f < 0.0 {
                    return -1;
                }
                cell_cost[i] = 0.05 + f * f;
            } else if f < 0.0 {
                return -1;
            }
        }

        let diag = dx.hypot(dy);
        let edge_dists = [dy, diag, dx, diag, dy, diag, dx, diag];

        let primary_path = match run_grid_dijkstra(
            &cell_cost,
            act_sl,
            ny,
            nx,
            &edge_dists,
            &upwind,
            &is_downwind,
            None,
        ) {
            Some(p) if p.len() >= 2 => p,
            _ => {
                unsafe {
                    *out_primary_len = 0;
                    *out_primary_cost = 0.0;
                    *out_secondary_len = 0;
                    *out_secondary_cost = 0.0;
                }
                return 0;
            }
        };
        let primary_cost = path_original_cost(&primary_path, &cell_cost, nx, dx, dy, diag);

        let mut in_primary = vec![false; total];
        for &u in &primary_path {
            in_primary[u] = true;
        }

        let (sec_path, sec_cost) = match run_grid_dijkstra(
            &cell_cost,
            act_sl,
            ny,
            nx,
            &edge_dists,
            &upwind,
            &is_downwind,
            Some(&in_primary),
        ) {
            Some(sp) if sp.len() >= 2 => {
                let distinct = sp.iter().filter(|&&u| !in_primary[u]).count();
                let distinct_ratio = (distinct as f64) / (sp.len() as f64);
                if distinct_ratio >= 0.40 {
                    let cost = path_original_cost(&sp, &cell_cost, nx, dx, dy, diag);
                    (sp, cost)
                } else {
                    (Vec::new(), 0.0)
                }
            }
            _ => (Vec::new(), 0.0),
        };

        unsafe {
            *out_primary_len = primary_path.len();
            *out_primary_cost = primary_cost;
            *out_secondary_len = sec_path.len();
            *out_secondary_cost = sec_cost;
        }

        if primary_path.len() > max_path_len || sec_path.len() > max_path_len {
            return 1; // BUFFER_TOO_SMALL
        }

        if !primary_path.is_empty() {
            let out_p = unsafe { slice::from_raw_parts_mut(out_primary_nodes, max_path_len) };
            for (i, &u) in primary_path.iter().enumerate() {
                out_p[i] = u as i32;
            }
        }
        if !sec_path.is_empty() {
            let out_s = unsafe { slice::from_raw_parts_mut(out_secondary_nodes, max_path_len) };
            for (i, &u) in sec_path.iter().enumerate() {
                out_s[i] = u as i32;
            }
        }

        0
    }))
    .unwrap_or(-1)
}

// ═══════════════════════════════════════════════════════════════════════════════
// 2. Parallel CSR Multi-Source Cutoff Dijkstra
// ═══════════════════════════════════════════════════════════════════════════════

fn run_csr_chunk(
    n_nodes: usize,
    row_ptr: &[u32],
    col_idx: &[u32],
    weights: &[f64],
    sources: &[u32],
    cutoff: f64,
) -> Vec<Vec<(u32, f64)>> {
    let mut dist = vec![f64::INFINITY; n_nodes];
    let mut seen_stamp = vec![0u32; n_nodes];
    let mut stamp = 0u32;
    let mut touched: Vec<u32> = Vec::with_capacity(256);
    let mut heap: BinaryHeap<Reverse<(OrderedF64, u32)>> = BinaryHeap::new();
    let mut results = Vec::with_capacity(sources.len());

    for &src in sources {
        stamp = stamp.wrapping_add(1);
        if stamp == 0 {
            seen_stamp.fill(0);
            stamp = 1;
        }
        touched.clear();
        heap.clear();

        let src_u = src as usize;
        seen_stamp[src_u] = stamp;
        dist[src_u] = 0.0;
        touched.push(src);
        heap.push(Reverse((OrderedF64::new(0.0), src)));

        while let Some(Reverse((OrderedF64(d), u))) = heap.pop() {
            let uu = u as usize;
            if d > dist[uu] {
                continue;
            }
            let e_start = row_ptr[uu] as usize;
            let e_end = row_ptr[uu + 1] as usize;
            for e in e_start..e_end {
                let v = col_idx[e];
                let nd = d + weights[e];
                if nd > cutoff {
                    continue;
                }
                let vu = v as usize;
                let cur = if seen_stamp[vu] == stamp {
                    dist[vu]
                } else {
                    f64::INFINITY
                };
                if nd < cur {
                    if seen_stamp[vu] != stamp {
                        seen_stamp[vu] = stamp;
                        touched.push(v);
                    }
                    dist[vu] = nd;
                    heap.push(Reverse((OrderedF64::new(nd), v)));
                }
            }
        }

        touched.sort_unstable();
        let mut pairs = Vec::with_capacity(touched.len());
        for &node in &touched {
            pairs.push((node, dist[node as usize]));
        }
        results.push(pairs);
    }

    results
}

/// C-ABI: Parallel multi-source CSR Dijkstra with inclusive distance cutoff.
/// Always writes `*out_total_needed` and `out_offsets[0..=n_sources]`.
/// Returns `0` on success, `1` (`BUFFER_TOO_SMALL`) if `total_needed > max_out_pairs`,
/// or `-1` on invalid arguments/alignment/overlap/negative weights/panic.
#[no_mangle]
pub extern "C" fn rs_csr_multi_source_dijkstra_cutoff(
    n_nodes: usize,
    row_ptr: *const u32,
    n_edges: usize,
    col_idx: *const u32,
    weights: *const f64,
    sources: *const u32,
    n_sources: usize,
    cutoff: f64,
    max_out_pairs: usize,
    out_offsets: *mut u32,
    out_nodes: *mut u32,
    out_dists: *mut f64,
    out_total_needed: *mut usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if cutoff.is_nan() || cutoff < 0.0 {
            return -1;
        }
        if out_total_needed.is_null()
            || out_offsets.is_null()
            || !out_total_needed.is_aligned()
            || !out_offsets.is_aligned()
        {
            return -1;
        }
        let Some(off_len) = n_sources.checked_add(1).and_then(checked_slice_len::<u32>) else {
            return -1;
        };
        if max_out_pairs > 0
            && (out_nodes.is_null()
                || out_dists.is_null()
                || !out_nodes.is_aligned()
                || !out_dists.is_aligned()
                || checked_slice_len::<f64>(max_out_pairs).is_none())
        {
            return -1;
        }

        // Check outputs mutually non-overlapping
        if ptrs_overlap(out_offsets, off_len, out_total_needed, 1)
            || ptrs_overlap(out_nodes, max_out_pairs, out_dists, max_out_pairs)
            || ptrs_overlap(out_nodes, max_out_pairs, out_offsets, off_len)
            || ptrs_overlap(out_nodes, max_out_pairs, out_total_needed, 1)
            || ptrs_overlap(out_dists, max_out_pairs, out_offsets, off_len)
            || ptrs_overlap(out_dists, max_out_pairs, out_total_needed, 1)
        {
            return -1;
        }

        if n_sources == 0 {
            unsafe {
                *out_total_needed = 0;
                *out_offsets = 0;
            }
            return 0;
        }

        if n_nodes == 0 || n_nodes > (u32::MAX as usize) {
            return -1;
        }
        let Some(rp_len) = n_nodes.checked_add(1).and_then(checked_slice_len::<u32>) else {
            return -1;
        };
        if row_ptr.is_null()
            || sources.is_null()
            || !row_ptr.is_aligned()
            || !sources.is_aligned()
            || checked_slice_len::<u32>(n_sources).is_none()
        {
            return -1;
        }

        let overlaps_outputs = |ptr: *const u8, bytes: usize| -> bool {
            if bytes == 0 || ptr.is_null() {
                return false;
            }
            let a = ptr as usize;
            ranges_overlap(a, bytes, out_offsets as usize, off_len * 4)
                || ranges_overlap(a, bytes, out_total_needed as usize, std::mem::size_of::<usize>())
                || (max_out_pairs > 0
                    && (ranges_overlap(a, bytes, out_nodes as usize, max_out_pairs * 4)
                        || ranges_overlap(a, bytes, out_dists as usize, max_out_pairs * 8)))
        };
        if overlaps_outputs(row_ptr as *const u8, rp_len * 4)
            || overlaps_outputs(sources as *const u8, n_sources * 4)
        {
            return -1;
        }

        let rp_sl = unsafe { slice::from_raw_parts(row_ptr, rp_len) };
        if rp_sl[0] != 0 {
            return -1;
        }
        for i in 0..n_nodes {
            if rp_sl[i] > rp_sl[i + 1] {
                return -1;
            }
        }
        let n_edges_used = rp_sl[n_nodes] as usize;
        if n_edges_used > n_edges || checked_slice_len::<f64>(n_edges).is_none() {
            return -1;
        }

        let (col_sl, w_sl): (&[u32], &[f64]) = if n_edges_used > 0 {
            if col_idx.is_null()
                || weights.is_null()
                || !col_idx.is_aligned()
                || !weights.is_aligned()
            {
                return -1;
            }
            if overlaps_outputs(col_idx as *const u8, n_edges * 4)
                || overlaps_outputs(weights as *const u8, n_edges * 8)
            {
                return -1;
            }
            unsafe {
                (
                    slice::from_raw_parts(col_idx, n_edges_used),
                    slice::from_raw_parts(weights, n_edges_used),
                )
            }
        } else {
            (&[], &[])
        };

        let n_nodes_u32 = n_nodes as u32;
        for e in 0..n_edges_used {
            if col_sl[e] >= n_nodes_u32 || !w_sl[e].is_finite() || w_sl[e] < 0.0 {
                return -1;
            }
        }

        let src_sl = unsafe { slice::from_raw_parts(sources, n_sources) };
        for &s in src_sl {
            if s >= n_nodes_u32 {
                return -1;
            }
        }

        let all_results: Vec<Vec<(u32, f64)>> = if n_sources >= 4 {
            let n_threads = thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or(4)
                .min(16)
                .min(n_sources);
            let chunk = n_sources.div_ceil(n_threads);
            let chunks_out: Vec<Vec<Vec<(u32, f64)>>> = thread::scope(|scope| {
                let mut handles = Vec::new();
                for src_chunk in src_sl.chunks(chunk) {
                    handles.push(scope.spawn(move || {
                        run_csr_chunk(n_nodes, rp_sl, col_sl, w_sl, src_chunk, cutoff)
                    }));
                }
                let mut out = Vec::with_capacity(handles.len());
                for h in handles {
                    out.push(h.join().expect("csr worker failed"));
                }
                out
            });
            let mut flat = Vec::with_capacity(n_sources);
            for part in chunks_out {
                flat.extend(part);
            }
            flat
        } else {
            run_csr_chunk(n_nodes, rp_sl, col_sl, w_sl, src_sl, cutoff)
        };

        let mut total_needed = 0usize;
        for pairs in &all_results {
            let Some(next) = total_needed.checked_add(pairs.len()) else {
                return -1;
            };
            total_needed = next;
        }
        if total_needed > (u32::MAX as usize) {
            return -1;
        }

        let out_off_sl = unsafe { slice::from_raw_parts_mut(out_offsets, off_len) };
        out_off_sl[0] = 0;
        let mut cursor = 0usize;
        for (i, pairs) in all_results.iter().enumerate() {
            cursor += pairs.len();
            out_off_sl[i + 1] = cursor as u32;
        }
        unsafe {
            *out_total_needed = total_needed;
        }

        if total_needed > max_out_pairs {
            return 1; // BUFFER_TOO_SMALL
        }

        if total_needed > 0 {
            let out_n_sl = unsafe { slice::from_raw_parts_mut(out_nodes, max_out_pairs) };
            let out_d_sl = unsafe { slice::from_raw_parts_mut(out_dists, max_out_pairs) };
            let mut idx = 0usize;
            for pairs in &all_results {
                for &(node, d) in pairs {
                    out_n_sl[idx] = node;
                    out_d_sl[idx] = d;
                    idx += 1;
                }
            }
        }

        0
    }))
    .unwrap_or(-1)
}

// ═══════════════════════════════════════════════════════════════════════════════
// 3. Time-Dependent Multi-Modal Transit Dijkstra
// ═══════════════════════════════════════════════════════════════════════════════

#[inline]
fn is_peak_time(minutes_from_midnight: f64) -> bool {
    let mod_min = minutes_from_midnight.rem_euclid(1440.0);
    (420.0..=570.0).contains(&mod_min) || (1020.0..=1170.0).contains(&mod_min)
}

/// `prev_mode_group`: `0 = None`, `1 = rail`, `2 = other`.
/// `next_mode`: `1 = rail`, any other value (`0 = other/bus`, `2 = brt`) = non-rail.
#[inline]
fn transfer_penalty_min(prev_mode_group: u8, next_mode: u8) -> f64 {
    if prev_mode_group == 0 {
        0.0
    } else if prev_mode_group == 1 && next_mode == 1 {
        TRANSFER_PENALTY_RAIL_RAIL_MIN
    } else {
        TRANSFER_PENALTY_BUS_OTHER_MIN
    }
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, Hash)]
enum TdState {
    Walk {
        stop: u32,
        prev_group: u8,
        can_xfer: bool,
    },
    Board {
        stop: u32,
        line: u32,
        mode: u8,
    },
}

#[derive(Copy, Clone, Debug)]
struct TdHeapItem {
    arr_time: OrderedF64,
    seq: u64,
    state: TdState,
}

impl PartialEq for TdHeapItem {
    fn eq(&self, other: &Self) -> bool {
        self.arr_time == other.arr_time && self.seq == other.seq
    }
}

impl Eq for TdHeapItem {}

impl PartialOrd for TdHeapItem {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for TdHeapItem {
    fn cmp(&self, other: &Self) -> Ordering {
        // Reverse order for min-heap behavior in `BinaryHeap`
        other
            .arr_time
            .cmp(&self.arr_time)
            .then_with(|| other.seq.cmp(&self.seq))
    }
}

struct TdQueue {
    t_limit: f64,
    best_walk: Vec<f64>,
    best_board: HashMap<(u32, u32, u8), f64>,
    pq: BinaryHeap<TdHeapItem>,
    seq_counter: u64,
}

impl TdQueue {
    fn new(t_limit: f64, walk_slots: usize) -> Self {
        Self {
            t_limit,
            best_walk: vec![f64::INFINITY; walk_slots],
            best_board: HashMap::new(),
            pq: BinaryHeap::new(),
            seq_counter: 0,
        }
    }

    #[inline]
    fn push(&mut self, state: TdState, arr_time: f64) {
        if !arr_time.is_finite() || arr_time > self.t_limit + TD_BUDGET_EPS {
            return;
        }
        match state {
            TdState::Walk {
                stop,
                prev_group,
                can_xfer,
            } => {
                let slot = (stop as usize) * 6 + (prev_group as usize) * 2 + usize::from(can_xfer);
                let prev = self.best_walk[slot];
                if prev.is_finite() && arr_time >= prev - TD_DOM_EPS {
                    return;
                }
                self.best_walk[slot] = arr_time;
            }
            TdState::Board { stop, line, mode } => {
                let key = (stop, line, mode);
                if let Some(&prev) = self.best_board.get(&key) {
                    if arr_time >= prev - TD_DOM_EPS {
                        return;
                    }
                }
                self.best_board.insert(key, arr_time);
            }
        }
        self.seq_counter += 1;
        self.pq.push(TdHeapItem {
            arr_time: OrderedF64::new(arr_time),
            seq: self.seq_counter,
            state,
        });
    }

    #[inline]
    fn pop(&mut self) -> Option<TdHeapItem> {
        self.pq.pop()
    }

    #[inline]
    fn current_best(&self, state: TdState) -> f64 {
        match state {
            TdState::Walk {
                stop,
                prev_group,
                can_xfer,
            } => {
                self.best_walk
                    [(stop as usize) * 6 + (prev_group as usize) * 2 + usize::from(can_xfer)]
            }
            TdState::Board { stop, line, mode } => self
                .best_board
                .get(&(stop, line, mode))
                .copied()
                .unwrap_or(f64::INFINITY),
        }
    }
}

/// C-ABI: Schedule-aware + headway time-dependent multi-modal transit Dijkstra matching
/// `_run_time_dependent_dijkstra` in `desktop/backend/harness_health/transit_isochrone.py`.
///
/// `period_mode`: `0 = auto`, `1 = peak`, `2 = offpeak`.
/// Mode codes: `1 = rail`, `0 = other/bus` (any non-1, e.g. `2 = brt`, is treated as non-rail).
/// `hw_peak_hw` / `hw_offpeak_hw`: pass `NaN` for `None`.
/// Nullable CSR root pointers when empty: `xfer_row_ptr`, `sched_row_ptr`, `hw_row_ptr`, `hw_win_offsets`.
/// Outputs `out_best_stop_elapsed` & `out_alighted_elapsed` are `f64::NAN` for unreachable/un-alighted stops.
/// Returns `0` on success, `-1` on invalid arguments/alignment/overlap/panic.
#[no_mangle]
pub extern "C" fn rs_transit_td_dijkstra(
    t0_min: f64,
    max_budget_min: f64,
    period_mode: i32,
    n_stops: usize,
    origin_stop_ids: *const u32,
    origin_walk_mins: *const f64,
    n_origin_walks: usize,
    xfer_row_ptr: *const u32,
    n_xfers: usize,
    xfer_to_stop: *const u32,
    xfer_walk_min: *const f64,
    sched_row_ptr: *const u32,
    n_sched: usize,
    sched_to_stop: *const u32,
    sched_line_id: *const u32,
    sched_mode: *const u8,
    sched_dep_offsets: *const u32,
    n_deps: usize,
    sched_deps_min: *const f64,
    sched_trav_min: *const f64,
    hw_row_ptr: *const u32,
    n_hw: usize,
    hw_to_stop: *const u32,
    hw_line_id: *const u32,
    hw_mode: *const u8,
    hw_travel_min: *const f64,
    hw_peak_hw: *const f64,
    hw_offpeak_hw: *const f64,
    hw_win_offsets: *const u32,
    n_wins: usize,
    hw_win_start: *const f64,
    hw_win_end: *const f64,
    hw_win_hw: *const f64,
    out_best_stop_elapsed: *mut f64,
    out_alighted_elapsed: *mut f64,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if !t0_min.is_finite()
            || !max_budget_min.is_finite()
            || max_budget_min < 0.0
            || !(t0_min + max_budget_min).is_finite()
            || !(0..=2).contains(&period_mode)
        {
            return -1;
        }
        if n_stops == 0 {
            return 0;
        }
        if n_stops > (u32::MAX as usize) {
            return -1;
        }
        if out_best_stop_elapsed.is_null()
            || out_alighted_elapsed.is_null()
            || !out_best_stop_elapsed.is_aligned()
            || !out_alighted_elapsed.is_aligned()
            || checked_slice_len::<f64>(n_stops).is_none()
        {
            return -1;
        }
        let Some(stop_rp_len) = n_stops.checked_add(1).and_then(checked_slice_len::<u32>) else {
            return -1;
        };
        if ptrs_overlap(out_best_stop_elapsed, n_stops, out_alighted_elapsed, n_stops) {
            return -1;
        }

        let out_bytes = n_stops * std::mem::size_of::<f64>();
        let overlaps_out = |ptr: *const u8, bytes: usize| -> bool {
            if bytes == 0 || ptr.is_null() {
                return false;
            }
            let a = ptr as usize;
            ranges_overlap(a, bytes, out_best_stop_elapsed as usize, out_bytes)
                || ranges_overlap(a, bytes, out_alighted_elapsed as usize, out_bytes)
        };

        let n_stops_u32 = n_stops as u32;

        // 1) Origin walks
        let (orig_ids, orig_walks): (&[u32], &[f64]) = if n_origin_walks > 0 {
            if origin_stop_ids.is_null()
                || origin_walk_mins.is_null()
                || !origin_stop_ids.is_aligned()
                || !origin_walk_mins.is_aligned()
                || checked_slice_len::<f64>(n_origin_walks).is_none()
                || overlaps_out(origin_stop_ids as *const u8, n_origin_walks * 4)
                || overlaps_out(origin_walk_mins as *const u8, n_origin_walks * 8)
            {
                return -1;
            }
            unsafe {
                (
                    slice::from_raw_parts(origin_stop_ids, n_origin_walks),
                    slice::from_raw_parts(origin_walk_mins, n_origin_walks),
                )
            }
        } else {
            (&[], &[])
        };
        for i in 0..n_origin_walks {
            if orig_ids[i] >= n_stops_u32 || !orig_walks[i].is_finite() || orig_walks[i] < 0.0 {
                return -1;
            }
        }

        // 2) Transfer walks CSR (nullable if absent)
        let (xfer_rp, xfer_to, xfer_min): (&[u32], &[u32], &[f64]) = if !xfer_row_ptr.is_null() {
            if !xfer_row_ptr.is_aligned() || overlaps_out(xfer_row_ptr as *const u8, stop_rp_len * 4) {
                return -1;
            }
            let rp = unsafe { slice::from_raw_parts(xfer_row_ptr, stop_rp_len) };
            if rp[0] != 0 {
                return -1;
            }
            for i in 0..n_stops {
                if rp[i] > rp[i + 1] {
                    return -1;
                }
            }
            let n_xfers_used = rp[n_stops] as usize;
            if n_xfers_used > n_xfers || checked_slice_len::<f64>(n_xfers).is_none() {
                return -1;
            }
            if n_xfers_used > 0 {
                if xfer_to_stop.is_null()
                    || xfer_walk_min.is_null()
                    || !xfer_to_stop.is_aligned()
                    || !xfer_walk_min.is_aligned()
                    || overlaps_out(xfer_to_stop as *const u8, n_xfers * 4)
                    || overlaps_out(xfer_walk_min as *const u8, n_xfers * 8)
                {
                    return -1;
                }
                let to = unsafe { slice::from_raw_parts(xfer_to_stop, n_xfers_used) };
                let wm = unsafe { slice::from_raw_parts(xfer_walk_min, n_xfers_used) };
                for k in 0..n_xfers_used {
                    if to[k] >= n_stops_u32 || !wm[k].is_finite() || wm[k] < 0.0 {
                        return -1;
                    }
                }
                (rp, to, wm)
            } else {
                (rp, &[], &[])
            }
        } else {
            if n_xfers > 0 {
                return -1;
            }
            (&[], &[], &[])
        };

        // 3) Scheduled edges CSR (nullable if absent)
        let (sched_rp, sched_to, sched_line, sched_m, sched_dep_off, sched_deps, sched_trav): (
            &[u32],
            &[u32],
            &[u32],
            &[u8],
            &[u32],
            &[f64],
            &[f64],
        ) = if !sched_row_ptr.is_null() {
            if !sched_row_ptr.is_aligned() || overlaps_out(sched_row_ptr as *const u8, stop_rp_len * 4) {
                return -1;
            }
            let rp = unsafe { slice::from_raw_parts(sched_row_ptr, stop_rp_len) };
            if rp[0] != 0 {
                return -1;
            }
            for i in 0..n_stops {
                if rp[i] > rp[i + 1] {
                    return -1;
                }
            }
            let n_sched_used = rp[n_stops] as usize;
            if n_sched_used > n_sched || checked_slice_len::<u32>(n_sched).is_none() {
                return -1;
            }
            if n_sched_used > 0 {
                let Some(dep_off_len) = n_sched_used.checked_add(1).and_then(checked_slice_len::<u32>)
                else {
                    return -1;
                };
                if n_sched
                    .checked_add(1)
                    .and_then(checked_slice_len::<u32>)
                    .is_none()
                {
                    return -1;
                }
                if sched_to_stop.is_null()
                    || sched_line_id.is_null()
                    || sched_mode.is_null()
                    || sched_dep_offsets.is_null()
                    || !sched_to_stop.is_aligned()
                    || !sched_line_id.is_aligned()
                    || !sched_dep_offsets.is_aligned()
                    || overlaps_out(sched_to_stop as *const u8, n_sched * 4)
                    || overlaps_out(sched_line_id as *const u8, n_sched * 4)
                    || overlaps_out(sched_mode, n_sched)
                    || overlaps_out(sched_dep_offsets as *const u8, dep_off_len * 4)
                {
                    return -1;
                }
                let to = unsafe { slice::from_raw_parts(sched_to_stop, n_sched_used) };
                let lid = unsafe { slice::from_raw_parts(sched_line_id, n_sched_used) };
                let sm = unsafe { slice::from_raw_parts(sched_mode, n_sched_used) };
                let doff = unsafe { slice::from_raw_parts(sched_dep_offsets, dep_off_len) };
                if doff[0] != 0 {
                    return -1;
                }
                for e in 0..n_sched_used {
                    if to[e] >= n_stops_u32 || doff[e] > doff[e + 1] {
                        return -1;
                    }
                }
                let n_deps_used = doff[n_sched_used] as usize;
                if n_deps_used > n_deps || checked_slice_len::<f64>(n_deps).is_none() {
                    return -1;
                }
                let (deps, trav) = if n_deps_used > 0 {
                    if sched_deps_min.is_null()
                        || sched_trav_min.is_null()
                        || !sched_deps_min.is_aligned()
                        || !sched_trav_min.is_aligned()
                        || overlaps_out(sched_deps_min as *const u8, n_deps * 8)
                        || overlaps_out(sched_trav_min as *const u8, n_deps * 8)
                    {
                        return -1;
                    }
                    let d = unsafe { slice::from_raw_parts(sched_deps_min, n_deps_used) };
                    let t = unsafe { slice::from_raw_parts(sched_trav_min, n_deps_used) };
                    for k in 0..n_deps_used {
                        if !d[k].is_finite() || !t[k].is_finite() || t[k] < 0.0 {
                            return -1;
                        }
                    }
                    // Verify sorted departure schedule within every edge for exact binary search
                    for e in 0..n_sched_used {
                        let d0 = doff[e] as usize;
                        let d1 = doff[e + 1] as usize;
                        for k in (d0 + 1)..d1 {
                            if d[k - 1] > d[k] {
                                return -1;
                            }
                        }
                    }
                    (d, t)
                } else {
                    (&[][..], &[][..])
                };
                (rp, to, lid, sm, doff, deps, trav)
            } else {
                (rp, &[], &[], &[], &[], &[], &[])
            }
        } else {
            if n_sched > 0 || n_deps > 0 {
                return -1;
            }
            (&[], &[], &[], &[], &[], &[], &[])
        };

        // 4) Headway edges CSR (nullable if absent)
        let (hw_rp, hw_to, hw_line, hw_m, hw_trav, hw_pk, hw_opk, hw_woff, hw_ws, hw_we, hw_whw): (
            &[u32],
            &[u32],
            &[u32],
            &[u8],
            &[f64],
            &[f64],
            &[f64],
            &[u32],
            &[f64],
            &[f64],
            &[f64],
        ) = if !hw_row_ptr.is_null() {
            if !hw_row_ptr.is_aligned() || overlaps_out(hw_row_ptr as *const u8, stop_rp_len * 4) {
                return -1;
            }
            let rp = unsafe { slice::from_raw_parts(hw_row_ptr, stop_rp_len) };
            if rp[0] != 0 {
                return -1;
            }
            for i in 0..n_stops {
                if rp[i] > rp[i + 1] {
                    return -1;
                }
            }
            let n_hw_used = rp[n_stops] as usize;
            if n_hw_used > n_hw || checked_slice_len::<f64>(n_hw).is_none() {
                return -1;
            }
            if n_hw_used > 0 {
                if hw_to_stop.is_null()
                    || hw_line_id.is_null()
                    || hw_mode.is_null()
                    || hw_travel_min.is_null()
                    || hw_peak_hw.is_null()
                    || hw_offpeak_hw.is_null()
                    || !hw_to_stop.is_aligned()
                    || !hw_line_id.is_aligned()
                    || !hw_travel_min.is_aligned()
                    || !hw_peak_hw.is_aligned()
                    || !hw_offpeak_hw.is_aligned()
                    || overlaps_out(hw_to_stop as *const u8, n_hw * 4)
                    || overlaps_out(hw_line_id as *const u8, n_hw * 4)
                    || overlaps_out(hw_mode, n_hw)
                    || overlaps_out(hw_travel_min as *const u8, n_hw * 8)
                    || overlaps_out(hw_peak_hw as *const u8, n_hw * 8)
                    || overlaps_out(hw_offpeak_hw as *const u8, n_hw * 8)
                {
                    return -1;
                }
                let to = unsafe { slice::from_raw_parts(hw_to_stop, n_hw_used) };
                let lid = unsafe { slice::from_raw_parts(hw_line_id, n_hw_used) };
                let hm = unsafe { slice::from_raw_parts(hw_mode, n_hw_used) };
                let trav = unsafe { slice::from_raw_parts(hw_travel_min, n_hw_used) };
                let pk = unsafe { slice::from_raw_parts(hw_peak_hw, n_hw_used) };
                let opk = unsafe { slice::from_raw_parts(hw_offpeak_hw, n_hw_used) };
                for e in 0..n_hw_used {
                    if to[e] >= n_stops_u32 || !trav[e].is_finite() || trav[e] < 0.0 {
                        return -1;
                    }
                    if (!pk[e].is_nan() && (!pk[e].is_finite() || pk[e] <= 0.0))
                        || (!opk[e].is_nan() && (!opk[e].is_finite() || opk[e] <= 0.0))
                    {
                        return -1;
                    }
                }
                let (woff, ws, we, whw) = if !hw_win_offsets.is_null() {
                    let Some(woff_len) = n_hw_used.checked_add(1).and_then(checked_slice_len::<u32>)
                    else {
                        return -1;
                    };
                    if n_hw
                        .checked_add(1)
                        .and_then(checked_slice_len::<u32>)
                        .is_none()
                    {
                        return -1;
                    }
                    if !hw_win_offsets.is_aligned()
                        || overlaps_out(hw_win_offsets as *const u8, woff_len * 4)
                    {
                        return -1;
                    }
                    let wo = unsafe { slice::from_raw_parts(hw_win_offsets, woff_len) };
                    if wo[0] != 0 {
                        return -1;
                    }
                    for e in 0..n_hw_used {
                        if wo[e] > wo[e + 1] {
                            return -1;
                        }
                    }
                    let n_wins_used = wo[n_hw_used] as usize;
                    if n_wins_used > n_wins || checked_slice_len::<f64>(n_wins).is_none() {
                        return -1;
                    }
                    if n_wins_used > 0 {
                        if hw_win_start.is_null()
                            || hw_win_end.is_null()
                            || hw_win_hw.is_null()
                            || !hw_win_start.is_aligned()
                            || !hw_win_end.is_aligned()
                            || !hw_win_hw.is_aligned()
                            || overlaps_out(hw_win_start as *const u8, n_wins * 8)
                            || overlaps_out(hw_win_end as *const u8, n_wins * 8)
                            || overlaps_out(hw_win_hw as *const u8, n_wins * 8)
                        {
                            return -1;
                        }
                        let s = unsafe { slice::from_raw_parts(hw_win_start, n_wins_used) };
                        let e_sl = unsafe { slice::from_raw_parts(hw_win_end, n_wins_used) };
                        let h = unsafe { slice::from_raw_parts(hw_win_hw, n_wins_used) };
                        for k in 0..n_wins_used {
                            if !s[k].is_finite()
                                || !e_sl[k].is_finite()
                                || s[k] >= e_sl[k]
                                || !h[k].is_finite()
                                || h[k] <= 0.0
                            {
                                return -1;
                            }
                        }
                        (wo, s, e_sl, h)
                    } else {
                        (wo, &[][..], &[][..], &[][..])
                    }
                } else {
                    if n_wins > 0 {
                        return -1;
                    }
                    (&[][..], &[][..], &[][..], &[][..])
                };
                (rp, to, lid, hm, trav, pk, opk, woff, ws, we, whw)
            } else {
                (rp, &[], &[], &[], &[], &[], &[], &[], &[], &[], &[])
            }
        } else {
            if n_hw > 0 || n_wins > 0 {
                return -1;
            }
            (&[], &[], &[], &[], &[], &[], &[], &[], &[], &[], &[])
        };

        // Initialize outputs to NaN (unreachable / never alighted)
        let (out_best, out_alighted) = unsafe {
            (
                slice::from_raw_parts_mut(out_best_stop_elapsed, n_stops),
                slice::from_raw_parts_mut(out_alighted_elapsed, n_stops),
            )
        };
        out_best.fill(f64::NAN);
        out_alighted.fill(f64::NAN);

        let t_limit = t0_min + max_budget_min;
        // Flat table for Walk states: index = (stop * 6) + prev_group * 2 + can_xfer
        let Some(walk_slots) = n_stops.checked_mul(6) else {
            return -1;
        };
        let mut q = TdQueue::new(t_limit, walk_slots);

        for i in 0..n_origin_walks {
            let walk_min = orig_walks[i];
            if walk_min <= max_budget_min + TD_BUDGET_EPS {
                q.push(
                    TdState::Walk {
                        stop: orig_ids[i],
                        prev_group: 0,
                        can_xfer: false,
                    },
                    t0_min + walk_min,
                );
            }
        }

        let has_xfer = !xfer_rp.is_empty();
        let has_sched = !sched_rp.is_empty();
        let has_hw = !hw_rp.is_empty();
        let has_hw_wins = !hw_woff.is_empty();

        while let Some(item) = q.pop() {
            let cur_t = item.arr_time.0;
            let state = item.state;
            if cur_t > q.current_best(state) + TD_DOM_EPS {
                continue;
            }

            match state {
                TdState::Walk {
                    stop,
                    prev_group,
                    can_xfer,
                } => {
                    let su = stop as usize;
                    let elapsed = cur_t - t0_min;
                    if out_best[su].is_nan() || elapsed < out_best[su] {
                        out_best[su] = elapsed;
                    }

                    // 1) Exact scheduled departures from `stop`
                    if has_sched {
                        let e0 = sched_rp[su] as usize;
                        let e1 = sched_rp[su + 1] as usize;
                        for e in e0..e1 {
                            let mode = sched_m[e];
                            let penalty = transfer_penalty_min(prev_group, mode);
                            let t_ready = cur_t + penalty;
                            if t_ready > t_limit + TD_BUDGET_EPS {
                                continue;
                            }
                            let d0 = sched_dep_off[e] as usize;
                            let d1 = sched_dep_off[e + 1] as usize;
                            let deps = &sched_deps[d0..d1];
                            let idx = deps.partition_point(|&dep| dep < t_ready - TD_DOM_EPS);
                            if idx < deps.len() {
                                let arr_next = deps[idx] + sched_trav[d0 + idx];
                                q.push(
                                    TdState::Board {
                                        stop: sched_to[e],
                                        line: sched_line[e],
                                        mode,
                                    },
                                    arr_next,
                                );
                            }
                        }
                    }

                    // 2) Headway-based boarding from `stop`
                    if has_hw {
                        let e0 = hw_rp[su] as usize;
                        let e1 = hw_rp[su + 1] as usize;
                        for e in e0..e1 {
                            let mode = hw_m[e];
                            let penalty = transfer_penalty_min(prev_group, mode);
                            let t_ready = cur_t + penalty;
                            if t_ready > t_limit + TD_BUDGET_EPS {
                                continue;
                            }
                            let hw_opt = resolve_headway_min(
                                e,
                                t_ready,
                                period_mode,
                                hw_pk,
                                hw_opk,
                                has_hw_wins,
                                hw_woff,
                                hw_ws,
                                hw_we,
                                hw_whw,
                            );
                            if let Some(hw) = hw_opt {
                                let arr_next = t_ready + 0.5 * hw + hw_trav[e];
                                q.push(
                                    TdState::Board {
                                        stop: hw_to[e],
                                        line: hw_line[e],
                                        mode,
                                    },
                                    arr_next,
                                );
                            }
                        }
                    }

                    // 3) Single-hop walking transfer to nearby stops (only after alighting)
                    if prev_group != 0 && can_xfer && has_xfer {
                        let x0 = xfer_rp[su] as usize;
                        let x1 = xfer_rp[su + 1] as usize;
                        for k in x0..x1 {
                            q.push(
                                TdState::Walk {
                                    stop: xfer_to[k],
                                    prev_group,
                                    can_xfer: false,
                                },
                                cur_t + xfer_min[k],
                            );
                        }
                    }
                }
                TdState::Board { stop, line, mode } => {
                    let su = stop as usize;
                    let elapsed = cur_t - t0_min;
                    if out_best[su].is_nan() || elapsed < out_best[su] {
                        out_best[su] = elapsed;
                    }
                    if out_alighted[su].is_nan() || elapsed < out_alighted[su] {
                        out_alighted[su] = elapsed;
                    }

                    let mode_group = if mode == 1 { 1u8 } else { 2u8 };
                    // Alight at `stop` (0.0 min cost for egress or one transfer walk)
                    q.push(
                        TdState::Walk {
                            stop,
                            prev_group: mode_group,
                            can_xfer: true,
                        },
                        cur_t,
                    );

                    // Stay onboard same directed line on exact scheduled segments (0 transfer penalty)
                    if has_sched {
                        let e0 = sched_rp[su] as usize;
                        let e1 = sched_rp[su + 1] as usize;
                        for e in e0..e1 {
                            if sched_line[e] != line {
                                continue;
                            }
                            let d0 = sched_dep_off[e] as usize;
                            let d1 = sched_dep_off[e + 1] as usize;
                            let deps = &sched_deps[d0..d1];
                            let idx = deps.partition_point(|&dep| dep < cur_t - TD_DOM_EPS);
                            if idx < deps.len() {
                                let arr_next = deps[idx] + sched_trav[d0 + idx];
                                q.push(
                                    TdState::Board {
                                        stop: sched_to[e],
                                        line,
                                        mode,
                                    },
                                    arr_next,
                                );
                            }
                        }
                    }

                    // Stay onboard same directed line on headway segments (0 extra wait, 0 transfer penalty)
                    if has_hw {
                        let e0 = hw_rp[su] as usize;
                        let e1 = hw_rp[su + 1] as usize;
                        for e in e0..e1 {
                            if hw_line[e] != line {
                                continue;
                            }
                            q.push(
                                TdState::Board {
                                    stop: hw_to[e],
                                    line,
                                    mode,
                                },
                                cur_t + hw_trav[e],
                            );
                        }
                    }
                }
            }
        }

        0
    }))
    .unwrap_or(-1)
}

#[inline]
#[allow(clippy::too_many_arguments)]
fn resolve_headway_min(
    e: usize,
    t_ready: f64,
    period_mode: i32,
    hw_pk: &[f64],
    hw_opk: &[f64],
    has_wins: bool,
    hw_woff: &[u32],
    hw_ws: &[f64],
    hw_we: &[f64],
    hw_whw: &[f64],
) -> Option<f64> {
    if has_wins {
        let w0 = hw_woff[e] as usize;
        let w1 = hw_woff[e + 1] as usize;
        if w1 > w0 {
            let mut exact_min = f64::INFINITY;
            for k in w0..w1 {
                if hw_ws[k] <= t_ready && t_ready < hw_we[k] && hw_whw[k] < exact_min {
                    exact_min = hw_whw[k];
                }
            }
            if exact_min.is_finite() {
                return Some(exact_min);
            }
            let mod_t = t_ready.rem_euclid(1440.0);
            let mut wrap_min = f64::INFINITY;
            for k in w0..w1 {
                if hw_ws[k] <= mod_t && mod_t < hw_we[k] && hw_whw[k] < wrap_min {
                    wrap_min = hw_whw[k];
                }
            }
            return if wrap_min.is_finite() {
                Some(wrap_min)
            } else {
                None
            };
        }
    }

    let raw = match period_mode {
        1 => hw_pk[e],
        2 => hw_opk[e],
        _ => {
            if is_peak_time(t_ready) {
                hw_pk[e]
            } else {
                hw_opk[e]
            }
        }
    };
    if raw.is_finite() {
        Some(raw)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_grid_lcp_corridors_primary_and_secondary_unpenalized_cost() {
        // 5x5 grid, North-to-South wind: upwind = row 0, downwind = row 4.
        // Col 1 is cleanest channel (fai=0.0 -> c=0.05), Col 3 is second cleanest (fai=0.2 -> c=0.09),
        // all other columns have high resistance (fai=1.0 -> c=1.05).
        let (ny, nx) = (5, 5);
        let mut fai = vec![1.0f64; ny * nx];
        let active = vec![1u8; ny * nx];
        for r in 0..ny {
            fai[r * nx + 1] = 0.0; // primary channel
            fai[r * nx + 3] = 0.2; // secondary channel
        }
        let upwind: Vec<i32> = (0..nx as i32).collect();
        let downwind: Vec<i32> = ((4 * nx) as i32..(5 * nx) as i32).collect();

        let mut p_nodes = vec![-1i32; 25];
        let mut p_len = 0usize;
        let mut p_cost = 0.0f64;
        let mut s_nodes = vec![-1i32; 25];
        let mut s_len = 0usize;
        let mut s_cost = 0.0f64;

        let rc = rs_grid_lcp_corridors(
            fai.as_ptr(),
            active.as_ptr(),
            ny,
            nx,
            10.0,
            10.0,
            upwind.as_ptr(),
            upwind.len(),
            downwind.as_ptr(),
            downwind.len(),
            25,
            p_nodes.as_mut_ptr(),
            &mut p_len,
            &mut p_cost,
            s_nodes.as_mut_ptr(),
            &mut s_len,
            &mut s_cost,
        );
        assert_eq!(rc, 0);
        // Primary goes straight down col 1: nodes [1, 6, 11, 16, 21], cost = 4 * 0.05 * 10 = 2.0
        assert_eq!(p_len, 5);
        assert_eq!(&p_nodes[..5], &[1, 6, 11, 16, 21]);
        assert!((p_cost - 2.0).abs() < 1e-12);

        // Secondary avoids 5x-penalized col 1 and goes straight down col 3: [3, 8, 13, 18, 23]
        // Original un-multiplied cost = 4 * (0.05 + 0.04) * 10 = 3.6!
        assert_eq!(s_len, 5);
        assert_eq!(&s_nodes[..5], &[3, 8, 13, 18, 23]);
        assert!((s_cost - 3.6).abs() < 1e-12);
    }

    #[test]
    fn test_csr_multi_source_dijkstra_buffer_resize_and_parallel() {
        // 10-node undirected line graph 0-1-2-...-9 with edge weight 100.0
        let n = 10usize;
        let mut row_ptr = vec![0u32; n + 1];
        let mut col_idx = Vec::new();
        let mut weights = Vec::new();
        for u in 0..n {
            if u > 0 {
                col_idx.push((u - 1) as u32);
                weights.push(100.0);
            }
            if u + 1 < n {
                col_idx.push((u + 1) as u32);
                weights.push(100.0);
            }
            row_ptr[u + 1] = col_idx.len() as u32;
        }
        let sources: Vec<u32> = vec![0, 2, 5, 7, 9]; // >= 4 triggers parallel execution
        let cutoff = 200.0;

        // Pass 1: intentionally too small buffer (max_out_pairs = 5) -> returns 1 & exact total_needed
        let mut offsets = vec![0u32; sources.len() + 1];
        let mut total_needed = 0usize;
        let mut small_n = vec![0u32; 5];
        let mut small_d = vec![0.0f64; 5];
        let rc1 = rs_csr_multi_source_dijkstra_cutoff(
            n,
            row_ptr.as_ptr(),
            col_idx.len(),
            col_idx.as_ptr(),
            weights.as_ptr(),
            sources.as_ptr(),
            sources.len(),
            cutoff,
            5,
            offsets.as_mut_ptr(),
            small_n.as_mut_ptr(),
            small_d.as_mut_ptr(),
            &mut total_needed,
        );
        assert_eq!(rc1, 1);
        // Reachable counts with cutoff=200: src0->{0,1,2}(3), src2->{0,1,2,3,4}(5), src5->{3..7}(5), src7->{5..9}(5), src9->{7,8,9}(3) => 21
        assert_eq!(total_needed, 21);

        // Pass 2: allocate exact size -> returns 0 with exact sorted (node, dist)
        let mut out_n = vec![0u32; total_needed];
        let mut out_d = vec![0.0f64; total_needed];
        let rc2 = rs_csr_multi_source_dijkstra_cutoff(
            n,
            row_ptr.as_ptr(),
            col_idx.len(),
            col_idx.as_ptr(),
            weights.as_ptr(),
            sources.as_ptr(),
            sources.len(),
            cutoff,
            total_needed,
            offsets.as_mut_ptr(),
            out_n.as_mut_ptr(),
            out_d.as_mut_ptr(),
            &mut total_needed,
        );
        assert_eq!(rc2, 0);
        assert_eq!(offsets, vec![0, 3, 8, 13, 18, 21]);
        // Source 5 (index 2): nodes [3, 4, 5, 6, 7] with dists [200, 100, 0, 100, 200]
        assert_eq!(&out_n[8..13], &[3, 4, 5, 6, 7]);
        assert_eq!(&out_d[8..13], &[200.0, 100.0, 0.0, 100.0, 200.0]);
    }

    #[test]
    fn test_transit_td_dijkstra_schedule_headway_transfer_and_stay_onboard() {
        // 4 stops (0, 1, 2, 3):
        // - Origin walks to stop 0 in 5.0 min (t0 = 480.0 = 08:00 peak -> arrives stop 0 at 485.0).
        // - Line 10 (rail, mode=1) scheduled:
        //     stop 0 -> stop 1: departs [482.0, 490.0], travel [6.0, 6.0] -> catches 490.0, arrives stop 1 at 496.0 (elapsed 16.0)
        //     stop 1 -> stop 2: departs [496.0, 505.0], travel [5.0, 5.0] -> stays onboard at 496.0 (0 penalty!), arrives stop 2 at 501.0 (elapsed 21.0)
        // - Transfer walk from stop 1 -> stop 3 in 3.0 min (arrives stop 3 at 499.0, prev_group=rail, can_xfer=false)
        // - Line 20 (bus, mode=0) headway from stop 2 -> stop 3:
        //     travel = 4.0, peak_hw = 6.0 (half-wait = 3.0), offpeak_hw = 20.0 (half-wait = 10.0)
        //     From rail at stop 2 (t=501): rail->bus transfer penalty = 6.0 -> t_ready = 507.0 -> +3.0 + 4.0 = 514.0 (elapsed 34.0, alighted at 3!)
        //   Wait: walk transfer arrives stop 3 at 499.0 (best_stop=19.0), while bus alights at stop 3 at 514.0 (alighted=34.0)!
        let n_stops = 4usize;
        let orig_ids = [0u32];
        let orig_walks = [5.0f64];

        // Transfers: stop 1 -> stop 3 (3.0 min)
        let xfer_rp = [0u32, 0, 1, 1, 1];
        let xfer_to = [3u32];
        let xfer_min = [3.0f64];

        // Scheduled: stop 0 -> 1 (line 10, rail), stop 1 -> 2 (line 10, rail)
        let sched_rp = [0u32, 1, 2, 2, 2];
        let sched_to = [1u32, 2u32];
        let sched_line = [10u32, 10u32];
        let sched_mode = [1u8, 1u8];
        let sched_dep_off = [0u32, 2, 4];
        let sched_deps = [482.0, 490.0, 496.0, 505.0];
        let sched_trav = [6.0, 6.0, 5.0, 5.0];

        // Headway: stop 2 -> 3 (line 20, bus)
        let hw_rp = [0u32, 0, 0, 1, 1];
        let hw_to = [3u32];
        let hw_line = [20u32];
        let hw_mode = [0u8];
        let hw_trav = [4.0f64];
        let hw_pk = [6.0f64];
        let hw_opk = [20.0f64];

        let mut best_el = [0.0f64; 4];
        let mut alighted_el = [0.0f64; 4];

        let rc = rs_transit_td_dijkstra(
            480.0,
            45.0,
            0, // auto -> 08:00 is peak!
            n_stops,
            orig_ids.as_ptr(),
            orig_walks.as_ptr(),
            1,
            xfer_rp.as_ptr(),
            xfer_to.len(),
            xfer_to.as_ptr(),
            xfer_min.as_ptr(),
            sched_rp.as_ptr(),
            sched_to.len(),
            sched_to.as_ptr(),
            sched_line.as_ptr(),
            sched_mode.as_ptr(),
            sched_dep_off.as_ptr(),
            sched_deps.len(),
            sched_deps.as_ptr(),
            sched_trav.as_ptr(),
            hw_rp.as_ptr(),
            hw_to.len(),
            hw_to.as_ptr(),
            hw_line.as_ptr(),
            hw_mode.as_ptr(),
            hw_trav.as_ptr(),
            hw_pk.as_ptr(),
            hw_opk.as_ptr(),
            std::ptr::null(),
            0,
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            best_el.as_mut_ptr(),
            alighted_el.as_mut_ptr(),
        );
        assert_eq!(rc, 0);

        // Stop 0: walked only -> best=5.0, alighted=NaN
        assert!((best_el[0] - 5.0).abs() < 1e-9);
        assert!(alighted_el[0].is_nan());
        // Stop 1: rail alighted at 16.0
        assert!((best_el[1] - 16.0).abs() < 1e-9);
        assert!((alighted_el[1] - 16.0).abs() < 1e-9);
        // Stop 2: rail stayed onboard -> alighted at 21.0
        assert!((best_el[2] - 21.0).abs() < 1e-9);
        assert!((alighted_el[2] - 21.0).abs() < 1e-9);
        // Stop 3: reached by transfer walk at 19.0, alighted by bus at 34.0!
        assert!((best_el[3] - 19.0).abs() < 1e-9);
        assert!((alighted_el[3] - 34.0).abs() < 1e-9);
    }

    #[test]
    fn test_transit_td_dijkstra_headway_windows_mod1440_wrap_and_rail_rail_transfer() {
        // Test rail->rail transfer penalty (4.0 min) + headway operating window with >24:00 wrap-around
        // t0 = 1450.0 (24:10 -> mod 1440 = 10.0 min = 00:10)
        // Stop 0 -> Stop 1: rail line 1, headway window [0.0, 60.0) with hw=4.0, travel=5.0
        //   walk 0.0 -> t_ready=1450.0 -> wraps mod 1440 to 10.0 -> hw=4.0 -> arr = 1450 + 2 + 5 = 1457.0 (elapsed 7.0)
        // Stop 1 -> Stop 2: rail line 2, peak_hw=NaN, offpeak_hw=8.0, travel=3.0 (no windows)
        //   rail->rail penalty = 4.0 -> t_ready = 1461.0 (offpeak!) -> hw=8.0 -> arr = 1461 + 4 + 3 = 1468.0 (elapsed 18.0)
        let orig_ids = [0u32];
        let orig_walks = [0.0f64];
        let hw_rp = [0u32, 1, 2, 2];
        let hw_to = [1u32, 2u32];
        let hw_line = [1u32, 2u32];
        let hw_mode = [1u8, 1u8];
        let hw_trav = [5.0, 3.0];
        let hw_pk = [f64::NAN, f64::NAN];
        let hw_opk = [f64::NAN, 8.0];
        let hw_woff = [0u32, 1, 1];
        let hw_ws = [0.0];
        let hw_we = [60.0];
        let hw_whw = [4.0];

        let mut best_el = [0.0f64; 3];
        let mut alighted_el = [0.0f64; 3];
        let rc = rs_transit_td_dijkstra(
            1450.0,
            30.0,
            0, // auto
            3,
            orig_ids.as_ptr(),
            orig_walks.as_ptr(),
            1,
            std::ptr::null(),
            0,
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            0,
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            0,
            std::ptr::null(),
            std::ptr::null(),
            hw_rp.as_ptr(),
            hw_to.len(),
            hw_to.as_ptr(),
            hw_line.as_ptr(),
            hw_mode.as_ptr(),
            hw_trav.as_ptr(),
            hw_pk.as_ptr(),
            hw_opk.as_ptr(),
            hw_woff.as_ptr(),
            hw_ws.len(),
            hw_ws.as_ptr(),
            hw_we.as_ptr(),
            hw_whw.as_ptr(),
            best_el.as_mut_ptr(),
            alighted_el.as_mut_ptr(),
        );
        assert_eq!(rc, 0);
        assert!((alighted_el[1] - 7.0).abs() < 1e-9);
        assert!((alighted_el[2] - 18.0).abs() < 1e-9);
    }

    #[test]
    fn test_grid_lcp_suppresses_secondary_below_distinct_threshold_and_handles_small_buf() {
        // Narrow 1-column corridor (active only in col 1): secondary path must be identical to primary,
        // so distinct_ratio = 0.0 < 0.40 -> secondary_len == 0, secondary_cost == 0.0!
        let (ny, nx) = (4, 3);
        let fai = vec![0.1f64; ny * nx];
        let mut active = vec![0u8; ny * nx];
        for r in 0..ny {
            active[r * nx + 1] = 1;
        }
        let upwind = [1i32];
        let downwind = [10i32];
        let mut p_nodes = [0i32; 2]; // intentionally too small (path needs 4 nodes)
        let mut s_nodes = [0i32; 2];
        let mut p_len = 0usize;
        let mut p_cost = 0.0;
        let mut s_len = 99usize;
        let mut s_cost = 99.0;

        let rc_small = rs_grid_lcp_corridors(
            fai.as_ptr(),
            active.as_ptr(),
            ny,
            nx,
            10.0,
            10.0,
            upwind.as_ptr(),
            1,
            downwind.as_ptr(),
            1,
            2,
            p_nodes.as_mut_ptr(),
            &mut p_len,
            &mut p_cost,
            s_nodes.as_mut_ptr(),
            &mut s_len,
            &mut s_cost,
        );
        assert_eq!(rc_small, 1); // BUFFER_TOO_SMALL
        assert_eq!(p_len, 4);
        assert_eq!(s_len, 0);
        assert_eq!(s_cost, 0.0);

        let mut p_nodes_ok = [0i32; 8];
        let mut s_nodes_ok = [0i32; 8];
        let rc_ok = rs_grid_lcp_corridors(
            fai.as_ptr(),
            active.as_ptr(),
            ny,
            nx,
            10.0,
            10.0,
            upwind.as_ptr(),
            1,
            downwind.as_ptr(),
            1,
            8,
            p_nodes_ok.as_mut_ptr(),
            &mut p_len,
            &mut p_cost,
            s_nodes_ok.as_mut_ptr(),
            &mut s_len,
            &mut s_cost,
        );
        assert_eq!(rc_ok, 0);
        assert_eq!(p_len, 4);
        assert_eq!(&p_nodes_ok[..4], &[1, 4, 7, 10]);
        assert_eq!(s_len, 0);
        assert_eq!(s_cost, 0.0);
    }

    #[test]
    fn test_routing_ffi_rejects_negative_weights_and_invalid_period() {
        // Negative weight in CSR Dijkstra must return -1
        let rp = [0u32, 1, 1];
        let ci = [1u32];
        let w = [-1.0f64];
        let srcs = [0u32];
        let mut offs = [0u32; 2];
        let mut total = 0usize;
        assert_eq!(
            rs_csr_multi_source_dijkstra_cutoff(
                2,
                rp.as_ptr(),
                1,
                ci.as_ptr(),
                w.as_ptr(),
                srcs.as_ptr(),
                1,
                100.0,
                0,
                offs.as_mut_ptr(),
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                &mut total,
            ),
            -1
        );

        // Invalid period_mode = 99 in transit TD Dijkstra must return -1
        let mut b = [0.0f64; 1];
        let mut a = [0.0f64; 1];
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0,
                30.0,
                99,
                1,
                std::ptr::null(),
                std::ptr::null(),
                0,
                std::ptr::null(),
                0,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                0,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                0,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                0,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                0,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                b.as_mut_ptr(),
                a.as_mut_ptr(),
            ),
            -1
        );
    }

    #[test]
    fn test_transit_td_dijkstra_no_double_walk_transfer_and_brt_mode() {
        // Verify single-hop walk transfer rule:
        // Origin walks to stop 0 (2m) -> rides BRT (mode=2) to stop 1 (travel=5, hw=4 -> +2+5 = 9m) ->
        // walk transfer stop 1 -> stop 2 (3m, arr=12m, can_xfer=false) ->
        // MUST NOT walk-transfer again stop 2 -> stop 3 (2m)! Stop 3 stays unreachable (NaN)!
        let orig_ids = [0u32];
        let orig_walks = [2.0];
        let xfer_rp = [0u32, 0, 1, 2, 2];
        let xfer_to = [2u32, 3u32];
        let xfer_min = [3.0, 2.0];
        let hw_rp = [0u32, 1, 1, 1, 1];
        let hw_to = [1u32];
        let hw_line = [5u32];
        let hw_mode = [2u8]; // BRT -> treated as non-rail ("other")
        let hw_trav = [5.0];
        let hw_pk = [4.0];
        let hw_opk = [10.0];

        let mut best_el = [0.0f64; 4];
        let mut alighted_el = [0.0f64; 4];
        let rc = rs_transit_td_dijkstra(
            480.0,
            45.0,
            1, // peak
            4,
            orig_ids.as_ptr(),
            orig_walks.as_ptr(),
            1,
            xfer_rp.as_ptr(),
            xfer_to.len(),
            xfer_to.as_ptr(),
            xfer_min.as_ptr(),
            std::ptr::null(),
            0,
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            0,
            std::ptr::null(),
            std::ptr::null(),
            hw_rp.as_ptr(),
            hw_to.len(),
            hw_to.as_ptr(),
            hw_line.as_ptr(),
            hw_mode.as_ptr(),
            hw_trav.as_ptr(),
            hw_pk.as_ptr(),
            hw_opk.as_ptr(),
            std::ptr::null(),
            0,
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            best_el.as_mut_ptr(),
            alighted_el.as_mut_ptr(),
        );
        assert_eq!(rc, 0);
        assert!((best_el[0] - 2.0).abs() < 1e-9);
        assert!((alighted_el[1] - 9.0).abs() < 1e-9);
        assert!((best_el[2] - 12.0).abs() < 1e-9);
        assert!(alighted_el[2].is_nan());
        assert!(best_el[3].is_nan());
        assert!(alighted_el[3].is_nan());
    }

    #[test]
    fn test_lcp_and_csr_adversarial_b1_i1_hardening() {
        // I1: Negative fai_grid rejected (-1)
        let fai_neg = [0.1, -0.01, 0.2, 0.3];
        let act = [1u8; 4];
        let up = [0i32];
        let dn = [3i32];
        let mut pn = [0i32; 4];
        let mut sn = [0i32; 4];
        let mut pl = 0usize;
        let mut sl = 0usize;
        let mut pc = 0.0;
        let mut sc = 0.0;
        assert_eq!(
            rs_grid_lcp_corridors(
                fai_neg.as_ptr(), act.as_ptr(), 2, 2, 10.0, 10.0,
                up.as_ptr(), 1, dn.as_ptr(), 1, 4,
                pn.as_mut_ptr(), &mut pl, &mut pc,
                sn.as_mut_ptr(), &mut sl, &mut sc,
            ),
            -1
        );

        // I1: Inactive upwind or inactive downwind seed must NEVER start or finish a corridor
        let fai_ok = [0.1f64; 4];
        let act_no_up = [0u8, 1, 1, 1]; // cell 0 (only upwind seed) is inactive
        assert_eq!(
            rs_grid_lcp_corridors(
                fai_ok.as_ptr(), act_no_up.as_ptr(), 2, 2, 10.0, 10.0,
                up.as_ptr(), 1, dn.as_ptr(), 1, 4,
                pn.as_mut_ptr(), &mut pl, &mut pc,
                sn.as_mut_ptr(), &mut sl, &mut sc,
            ),
            0
        );
        assert_eq!(pl, 0);
        assert_eq!(sl, 0);

        let act_no_dn = [1u8, 1, 1, 0]; // cell 3 (only downwind seed) is inactive
        assert_eq!(
            rs_grid_lcp_corridors(
                fai_ok.as_ptr(), act_no_dn.as_ptr(), 2, 2, 10.0, 10.0,
                up.as_ptr(), 1, dn.as_ptr(), 1, 4,
                pn.as_mut_ptr(), &mut pl, &mut pc,
                sn.as_mut_ptr(), &mut sl, &mut sc,
            ),
            0
        );
        assert_eq!(pl, 0);
        assert_eq!(sl, 0);

        // B1: CSR Dijkstra rejects row_ptr[0] != 0 and row_ptr[n_nodes] > n_edges
        let rp_bad0 = [1u32, 1, 1];
        let rp_ok = [0u32, 1, 1];
        let ci = [1u32];
        let w = [10.0f64];
        let srcs = [0u32];
        let mut offs = [0u32; 2];
        let mut tot = 0usize;
        assert_eq!(
            rs_csr_multi_source_dijkstra_cutoff(
                2, rp_bad0.as_ptr(), 1, ci.as_ptr(), w.as_ptr(),
                srcs.as_ptr(), 1, 50.0, 0,
                offs.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(), &mut tot,
            ),
            -1
        );
        assert_eq!(
            rs_csr_multi_source_dijkstra_cutoff(
                2, rp_ok.as_ptr(), 0, ci.as_ptr(), w.as_ptr(),
                srcs.as_ptr(), 1, 50.0, 0,
                offs.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(), &mut tot,
            ),
            -1
        );
    }

    #[test]
    fn test_transit_td_adversarial_b1_b2_b3_minor1_hardening() {
        let orig_ids = [0u32];
        let orig_w = [1.0f64];
        let mut b = [0.0f64; 2];
        let mut a = [0.0f64; 2];

        // Minor 1: t0_min + max_budget_min overflows to infinity -> -1
        assert_eq!(
            rs_transit_td_dijkstra(
                f64::MAX, f64::MAX, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );

        // B1: xfer_row_ptr[0] != 0 and xfer_row_ptr[n] > n_xfers -> -1
        let rp_bad0 = [1u32, 1, 1];
        let rp_one = [0u32, 1, 1];
        let to1 = [1u32];
        let wm1 = [2.0f64];
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                rp_bad0.as_ptr(), 1, to1.as_ptr(), wm1.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                rp_one.as_ptr(), 0, to1.as_ptr(), wm1.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );

        // B1 + B2: sched_row_ptr, sched_dep_offsets bounds/zero-start, and unsorted sched_deps_min -> -1
        let line1 = [1u32];
        let mode1 = [1u8];
        let dep_off_ok = [0u32, 2];
        let dep_off_bad0 = [1u32, 2];
        let deps_sorted = [485.0, 495.0];
        let deps_unsorted = [495.0, 485.0];
        let trav2 = [5.0, 5.0];
        // sched_row_ptr[0] != 0
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_bad0.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                dep_off_ok.as_ptr(), 2, deps_sorted.as_ptr(), trav2.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // sched_row_ptr[n] > n_sched
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 0, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                dep_off_ok.as_ptr(), 2, deps_sorted.as_ptr(), trav2.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // sched_dep_offsets[0] != 0
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                dep_off_bad0.as_ptr(), 2, deps_sorted.as_ptr(), trav2.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // sched_dep_offsets[n_sched] > n_deps
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                dep_off_ok.as_ptr(), 1, deps_sorted.as_ptr(), trav2.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // B2: unsorted sched_deps_min -> -1
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                dep_off_ok.as_ptr(), 2, deps_unsorted.as_ptr(), trav2.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );

        // B1 + B3 + Minor 1: hw_row_ptr, hw_win_offsets, headway == 0.0, inverted window -> -1
        let trav1 = [5.0f64];
        let pk_ok = [6.0f64];
        let pk_zero = [0.0f64];
        let opk_ok = [10.0f64];
        let opk_zero = [0.0f64];
        let woff_ok = [0u32, 1];
        let woff_bad0 = [1u32, 1];
        let ws_ok = [420.0f64];
        let we_ok = [570.0f64];
        let ws_inv = [570.0f64];
        let we_inv = [420.0f64];
        let whw_ok = [5.0f64];
        let whw_zero = [0.0f64];

        // hw_row_ptr[0] != 0
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_bad0.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_ok.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // hw_row_ptr[n] > n_hw
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 0, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_ok.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // B3: peak headway == 0.0
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_zero.as_ptr(), opk_ok.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // B3: offpeak headway == 0.0
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_zero.as_ptr(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // B1: hw_win_offsets[0] != 0
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_ok.as_ptr(),
                woff_bad0.as_ptr(), 1, ws_ok.as_ptr(), we_ok.as_ptr(), whw_ok.as_ptr(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // B1: hw_win_offsets[n_hw] > n_wins
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_ok.as_ptr(),
                woff_ok.as_ptr(), 0, ws_ok.as_ptr(), we_ok.as_ptr(), whw_ok.as_ptr(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // B3: window headway == 0.0
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_ok.as_ptr(),
                woff_ok.as_ptr(), 1, ws_ok.as_ptr(), we_ok.as_ptr(), whw_zero.as_ptr(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // Minor 1: inverted operating window (start >= end)
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_ok.as_ptr(),
                woff_ok.as_ptr(), 1, ws_inv.as_ptr(), we_inv.as_ptr(), whw_ok.as_ptr(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
        // Minor 1: zero-width operating window (start == end)
        assert_eq!(
            rs_transit_td_dijkstra(
                480.0, 30.0, 0, 2, orig_ids.as_ptr(), orig_w.as_ptr(), 1,
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(), std::ptr::null(),
                std::ptr::null(), 0, std::ptr::null(), std::ptr::null(),
                rp_one.as_ptr(), 1, to1.as_ptr(), line1.as_ptr(), mode1.as_ptr(),
                trav1.as_ptr(), pk_ok.as_ptr(), opk_ok.as_ptr(),
                woff_ok.as_ptr(), 1, ws_ok.as_ptr(), ws_ok.as_ptr(), whw_ok.as_ptr(),
                b.as_mut_ptr(), a.as_mut_ptr(),
            ),
            -1
        );
    }
}

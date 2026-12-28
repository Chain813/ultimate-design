//! Pure-std, zero-dependency Rust C-ABI acceleration kernel for UltimateDESIGN Engine C.
//!
//! Exports three ABI-stable `extern "C"` entry points loaded optionally via Python `ctypes`
//! (with automatic pure-Python fallback when the compiled DLL is absent):
//!   1. `rs_compute_mbi` — O(1)-per-pixel monotone-deque 4-direction multi-scale Morphological
//!      Building Index (Huang & Zhang, 2011, IEEE JSTARS), parallelized across 4 orientations
//!      via `std::thread::scope`.
//!   2. `rs_trace_moore_contour` — Bounds-safe 8-connected Moore-neighbor outer polygon tracer.
//!   3. `rs_measure_shadows_batch` — Parallel anti-solar ray-casting shadow length + confidence
//!      photogrammetry across all extracted building components in a single FFI call.

use std::cmp::Ordering;
use std::collections::VecDeque;
use std::mem::size_of;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;
use std::thread;

pub mod hydrology;
pub mod routing;
pub mod sunlight;

pub use hydrology::{rs_d8_flow_routing, rs_priority_flood_pond_depth};
pub use routing::{
    rs_csr_multi_source_dijkstra_cutoff, rs_grid_lcp_corridors, rs_transit_td_dijkstra,
};
pub use sunlight::{
    rs_raycast_triangles_any, rs_raycast_triangles_first_hit, rs_sunlight_25d_dual_sweep,
};

pub(crate) fn ranges_overlap(a_addr: usize, a_bytes: usize, b_addr: usize, b_bytes: usize) -> bool {
    let a_end = a_addr.saturating_add(a_bytes);
    let b_end = b_addr.saturating_add(b_bytes);
    a_addr < b_end && b_addr < a_end
}

pub(crate) fn ptrs_overlap<A, B>(a: *const A, a_len: usize, b: *const B, b_len: usize) -> bool {
    if a_len == 0 || b_len == 0 || a.is_null() || b.is_null() {
        return false;
    }
    let a_bytes = a_len.saturating_mul(size_of::<A>());
    let b_bytes = b_len.saturating_mul(size_of::<B>());
    ranges_overlap(a as usize, a_bytes, b as usize, b_bytes)
}

pub(crate) fn checked_slice_len<T>(count: usize) -> Option<usize> {
    let max_elems = (isize::MAX as usize) / size_of::<T>().max(1);
    if count <= max_elems {
        Some(count)
    } else {
        None
    }
}

/// Total-ordered wrapper for `f64` normalizing `-0.0 -> +0.0` (matching Python IEEE-754 tie semantics)
/// and canonicalizing NaNs for panic-free `BinaryHeap` / `sort` ordering.
#[derive(Copy, Clone, Debug)]
pub(crate) struct OrderedF64(pub(crate) f64);

impl OrderedF64 {
    #[inline]
    pub(crate) fn new(v: f64) -> Self {
        if v == 0.0 {
            Self(0.0)
        } else if v.is_nan() {
            Self(f64::NAN)
        } else {
            Self(v)
        }
    }
}

impl PartialEq for OrderedF64 {
    #[inline]
    fn eq(&self, other: &Self) -> bool {
        self.0.total_cmp(&other.0) == Ordering::Equal
    }
}

impl Eq for OrderedF64 {}

impl PartialOrd for OrderedF64 {
    #[inline]
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for OrderedF64 {
    #[inline]
    fn cmp(&self, other: &Self) -> Ordering {
        self.0.total_cmp(&other.0)
    }
}

/// Compute exact 1D sliding-window minimum (erosion) or maximum (dilation) over `line`
/// with window width `win` (odd >= 3) using an O(1)-amortized monotone deque.
/// Boundary handling matches `scipy.ndimage.grey_opening` default `mode='reflect'` / nearest clamp.
fn morph_1d(line: &[f32], win: usize, is_max: bool, out: &mut [f32]) {
    let n = line.len();
    if n == 0 {
        return;
    }
    let half = win / 2;
    let mut dq: VecDeque<(usize, f32)> = VecDeque::with_capacity(win + 2);

    // Push element at virtual index `vi` (clamped to [0, n-1]) into monotone deque
    let push = |dq: &mut VecDeque<(usize, f32)>, vi: usize, val: f32| {
        while let Some(&(_, back_v)) = dq.back() {
            let pop = if is_max { back_v <= val } else { back_v >= val };
            if pop {
                dq.pop_back();
            } else {
                break;
            }
        }
        dq.push_back((vi, val));
    };

    // Pre-fill left halo + first `half` elements: virtual index `vi` corresponds to `i = vi - half`
    for vi in 0..half {
        push(&mut dq, vi, line[0]);
    }
    for i in 0..half.min(n) {
        push(&mut dq, i + half, line[i]);
    }

    for i in 0..n {
        let right_idx = (i + half).min(n - 1);
        let right_vi = i + 2 * half;
        push(&mut dq, right_vi, line[right_idx]);

        // Evict indices older than `i`
        while let Some(&(front_vi, _)) = dq.front() {
            if front_vi < i {
                dq.pop_front();
            } else {
                break;
            }
        }
        out[i] = dq.front().map(|&(_, v)| v).unwrap_or(line[i]);
    }
}

/// Apply exact 1D greyscale morphological opening (`dilation(erosion(line))`) along a scanline.
fn opening_1d(line: &[f32], win: usize, scratch: &mut [f32], out: &mut [f32]) {
    morph_1d(line, win, false, scratch);
    morph_1d(scratch, win, true, out);
}

/// Compute multi-scale differential white top-hat along one direction (`0=H, 1=V, 2=diag45, 3=diag135`).
fn compute_direction_mbi(
    brightness: &[f32],
    h: usize,
    w: usize,
    scales: &[usize],
    dir_code: usize,
) -> (Vec<f32>, usize) {
    let total = h * w;
    let mut acc = vec![0.0f32; total];
    let mut prev_wth: Vec<f32> = Vec::new();
    let mut cur_wth = vec![0.0f32; total];
    let max_len = h.max(w);
    let mut line_buf = vec![0.0f32; max_len];
    let mut scratch = vec![0.0f32; max_len];
    let mut open_buf = vec![0.0f32; max_len];
    let mut terms = 0usize;

    for (s_idx, &win_raw) in scales.iter().enumerate() {
        let win = (win_raw.max(3)) | 1;
        match dir_code {
            0 => {
                // Horizontal (0 deg)
                for r in 0..h {
                    let row_off = r * w;
                    let src = &brightness[row_off..row_off + w];
                    opening_1d(src, win, &mut scratch[..w], &mut open_buf[..w]);
                    for c in 0..w {
                        cur_wth[row_off + c] = (src[c] - open_buf[c]).max(0.0);
                    }
                }
            }
            1 => {
                // Vertical (90 deg)
                for c in 0..w {
                    for r in 0..h {
                        line_buf[r] = brightness[r * w + c];
                    }
                    opening_1d(&line_buf[..h], win, &mut scratch[..h], &mut open_buf[..h]);
                    for r in 0..h {
                        cur_wth[r * w + c] = (line_buf[r] - open_buf[r]).max(0.0);
                    }
                }
            }
            2 => {
                // Anti-diagonal (45 deg: r decreases, c increases -> r + c == k)
                for k in 0..(h + w - 1) {
                    let c_start = k.saturating_sub(h - 1);
                    let c_end = k.min(w - 1);
                    let len = c_end - c_start + 1;
                    for t in 0..len {
                        let c = c_start + t;
                        let r = k - c;
                        line_buf[t] = brightness[r * w + c];
                    }
                    opening_1d(&line_buf[..len], win, &mut scratch[..len], &mut open_buf[..len]);
                    for t in 0..len {
                        let c = c_start + t;
                        let r = k - c;
                        cur_wth[r * w + c] = (line_buf[t] - open_buf[t]).max(0.0);
                    }
                }
            }
            _ => {
                // Main diagonal (135 deg: r increases, c increases -> r - c == const)
                for start_r in (0..h).rev() {
                    let len = (h - start_r).min(w);
                    for t in 0..len {
                        line_buf[t] = brightness[(start_r + t) * w + t];
                    }
                    opening_1d(&line_buf[..len], win, &mut scratch[..len], &mut open_buf[..len]);
                    for t in 0..len {
                        cur_wth[(start_r + t) * w + t] = (line_buf[t] - open_buf[t]).max(0.0);
                    }
                }
                for start_c in 1..w {
                    let len = h.min(w - start_c);
                    for t in 0..len {
                        line_buf[t] = brightness[t * w + (start_c + t)];
                    }
                    opening_1d(&line_buf[..len], win, &mut scratch[..len], &mut open_buf[..len]);
                    for t in 0..len {
                        cur_wth[t * w + (start_c + t)] = (line_buf[t] - open_buf[t]).max(0.0);
                    }
                }
            }
        }

        if s_idx == 0 {
            for i in 0..total {
                acc[i] += 0.5 * cur_wth[i];
            }
            prev_wth = cur_wth.clone();
        } else {
            for i in 0..total {
                acc[i] += (cur_wth[i] - prev_wth[i]).abs();
            }
            prev_wth.copy_from_slice(&cur_wth);
        }
        terms += 1;
    }

    (acc, terms)
}

/// Safe internal MBI computation across all 4 orientations in parallel.
pub fn compute_mbi_safe(brightness: &[f32], h: usize, w: usize, scales: &[usize]) -> Vec<f32> {
    let total = match h.checked_mul(w) {
        Some(v) => v,
        None => return Vec::new(),
    };
    if total == 0 || scales.is_empty() || brightness.len() < total {
        return vec![0.0; total];
    }
    let max_win = (h.max(w).saturating_mul(2).saturating_add(1)).min(4095).max(3);
    let clamped_scales: Vec<usize> = scales.iter().map(|&s| (s.clamp(3, max_win)) | 1).collect();
    let scales_ref = clamped_scales.as_slice();
    let results: Vec<(Vec<f32>, usize)> = thread::scope(|scope| {
        let mut handles = Vec::with_capacity(4);
        let mut local_parts = Vec::new();
        for dir in 0..4usize {
            match thread::Builder::new().spawn_scoped(scope, move || {
                compute_direction_mbi(brightness, h, w, scales_ref, dir)
            }) {
                Ok(jh) => handles.push(jh),
                Err(_) => local_parts.push(compute_direction_mbi(brightness, h, w, scales_ref, dir)),
            }
        }
        for jh in handles {
            if let Ok(part) = jh.join() {
                local_parts.push(part);
            }
        }
        local_parts
    });

    let mut out = vec![0.0f32; total];
    let mut total_terms = 0usize;
    for (part, terms) in results {
        total_terms += terms;
        for i in 0..total {
            out[i] += part[i];
        }
    }
    let inv = 1.0f32 / (total_terms.max(1) as f32);
    for v in &mut out {
        *v *= inv;
    }
    out
}

/// Safe 8-connected Moore-neighbor outer boundary tracer on a component binary mask.
pub fn trace_moore_contour_safe(
    comp_mask: &[u8],
    ch: usize,
    cw: usize,
    r0: i32,
    c0: i32,
) -> Vec<(f64, f64)> {
    let total = match ch.checked_mul(cw) {
        Some(v) => v,
        None => return Vec::new(),
    };
    if total == 0 || comp_mask.len() < total {
        return Vec::new();
    }
    let ph = match ch.checked_add(2) {
        Some(v) => v,
        None => return Vec::new(),
    };
    let pw = match cw.checked_add(2) {
        Some(v) => v,
        None => return Vec::new(),
    };
    let pad_total = match ph.checked_mul(pw) {
        Some(v) => v,
        None => return Vec::new(),
    };
    let mut padded = vec![0u8; pad_total];
    let mut start: Option<(usize, usize)> = None;
    let mut fg_count = 0usize;

    for r in 0..ch {
        let src_off = r * cw;
        let dst_off = (r + 1) * pw + 1;
        for c in 0..cw {
            if comp_mask[src_off + c] != 0 {
                padded[dst_off + c] = 1;
                fg_count += 1;
                if start.is_none() {
                    start = Some((r + 1, c + 1));
                }
            }
        }
    }

    let Some(start_pt) = start else {
        return Vec::new();
    };
    if fg_count < 3 {
        return Vec::new();
    }

    const DIRS: [(isize, isize); 8] = [
        (0, -1),
        (-1, -1),
        (-1, 0),
        (-1, 1),
        (0, 1),
        (1, 1),
        (1, 0),
        (1, -1),
    ];

    let mut cur = start_pt;
    let mut back_dir = 0usize;
    let mut contour: Vec<(f64, f64)> = Vec::with_capacity(fg_count.min(2048));
    contour.push(((cur.1 as i32 - 1 + c0) as f64, (cur.0 as i32 - 1 + r0) as f64));

    // Jacob's stopping criterion: terminate when returning to `start_pt` via the exact first
    // step `(first_next)` or original entry direction, so 1-px spurs/pinches never abort early.
    let mut first_step: Option<(usize, usize)> = None;
    let max_steps = fg_count.saturating_mul(8).saturating_add(64);
    for _ in 0..max_steps {
        let prev = cur;
        let mut found = false;
        for step in 1..=8 {
            let d_idx = (back_dir + step) & 7;
            let nr = (cur.0 as isize + DIRS[d_idx].0) as usize;
            let nc = (cur.1 as isize + DIRS[d_idx].1) as usize;
            if padded[nr * pw + nc] != 0 {
                cur = (nr, nc);
                back_dir = (d_idx + 4) & 7;
                found = true;
                break;
            }
        }
        if !found {
            break;
        }
        if let Some(fs) = first_step {
            if prev == start_pt && cur == fs {
                // Remove duplicated start_pt pushed on the previous iteration
                contour.pop();
                break;
            }
        } else {
            first_step = Some(cur);
        }
        contour.push(((cur.1 as i32 - 1 + c0) as f64, (cur.0 as i32 - 1 + r0) as f64));
    }

    contour
}

/// Percentile helper (`q` in `[0.0, 1.0]`, linear interpolation matching NumPy).
fn percentile_sorted(sorted: &[f64], q: f64) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    if sorted.len() == 1 {
        return sorted[0];
    }
    let pos = q.clamp(0.0, 1.0) * ((sorted.len() - 1) as f64);
    let lo = pos.floor() as usize;
    let hi = pos.ceil() as usize;
    let frac = pos - (lo as f64);
    sorted[lo] * (1.0 - frac) + sorted[hi] * frac
}

/// Measure shadow length (px) + confidence for one labeled building component.
fn measure_single_building_shadow(
    labels: &[i32],
    shadow_mask: &[u8],
    bldg_mask: &[u8],
    h: usize,
    w: usize,
    comp_id: i32,
    r0: usize,
    r1: usize,
    c0: usize,
    c1: usize,
    dcol: f64,
    drow: f64,
    max_ray_px: i32,
) -> (f64, f64) {
    let step_c = dcol.round() as isize;
    let mut step_r = drow.round() as isize;
    if step_c == 0 && step_r == 0 {
        step_r = -1;
    }

    let mut edge_pts: Vec<(usize, usize)> = Vec::new();
    for r in r0..r1 {
        let row_off = r * w;
        for c in c0..c1 {
            if labels[row_off + c] != comp_id {
                continue;
            }
            let nr = r as isize + step_r;
            let nc = c as isize + step_c;
            let exits = nr < r0 as isize
                || nr >= r1 as isize
                || nc < c0 as isize
                || nc >= c1 as isize
                || labels[(nr as usize) * w + (nc as usize)] != comp_id;
            if exits {
                edge_pts.push((r, c));
            }
        }
    }

    if edge_pts.is_empty() {
        return (0.0, 0.0);
    }

    // Evenly subsample up to 15 rays across the shadow-casting facade
    let sample_n = edge_pts.len().min(15);
    let mut ray_lengths: Vec<f64> = Vec::with_capacity(sample_n);
    for s_idx in 0..sample_n {
        let pick = if sample_n == edge_pts.len() {
            s_idx
        } else {
            (s_idx * (edge_pts.len() - 1)) / (sample_n - 1)
        };
        let (er, ec) = edge_pts[pick];
        let mut started = false;
        let mut gap = 0i32;
        let mut last_shadow = 0i32;

        for s in 1..=max_ray_px {
            let rr = (er as f64 + drow * (s as f64)).round() as isize;
            let cc = (ec as f64 + dcol * (s as f64)).round() as isize;
            if rr < 0 || rr >= h as isize || cc < 0 || cc >= w as isize {
                break;
            }
            let flat = (rr as usize) * w + (cc as usize);
            if bldg_mask[flat] != 0 {
                break;
            }
            if shadow_mask[flat] != 0 {
                started = true;
                gap = 0;
                last_shadow = s;
            } else {
                gap += 1;
                if (!started && gap > 2) || (started && gap > 1) {
                    break;
                }
            }
        }
        if last_shadow >= 2 {
            ray_lengths.push(last_shadow as f64);
        }
    }

    if ray_lengths.is_empty() {
        return (0.0, 0.0);
    }

    ray_lengths.sort_by(|a, b| a.total_cmp(b));
    let hit_ratio = (ray_lengths.len() as f64) / (sample_n as f64);
    let est_px = percentile_sorted(&ray_lengths, 0.75);
    let iqr = if ray_lengths.len() >= 3 {
        est_px - percentile_sorted(&ray_lengths, 0.25)
    } else {
        0.0
    };
    let consistency = (1.0 - iqr / est_px.max(3.0)).max(0.0);
    let conf = (0.35 + 0.35 * hit_ratio + 0.25 * consistency).clamp(0.30, 0.92);
    (est_px, (conf * 1000.0).round() / 1000.0)
}

// ═══════════════════════════════════════════════════════════════════════════════
// C-ABI FFI Entry Points (loaded dynamically by Python ctypes)
// ═══════════════════════════════════════════════════════════════════════════════

/// Return kernel version integer (`100` = v1.0.0) for runtime health check.
#[no_mangle]
pub extern "C" fn rs_kernel_version() -> i32 {
    100
}

/// Return kernel ABI version (`2` = v2 extending MBI/Moore/Shadows with Hydrology, 3D BVH, 2.5D Sunlight & Routing).
#[no_mangle]
pub extern "C" fn rs_kernel_abi_version() -> u32 {
    2
}

/// C-ABI: Compute 4-direction multi-scale MBI on a `(h, w)` contiguous f32 brightness array.
/// Returns `0` on success, `-1` on invalid pointer/dimensions/alignment/overlap/panic.
#[no_mangle]
pub extern "C" fn rs_compute_mbi(
    brightness_ptr: *const f32,
    h: usize,
    w: usize,
    scales_ptr: *const i32,
    num_scales: usize,
    out_ptr: *mut f32,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if brightness_ptr.is_null()
            || scales_ptr.is_null()
            || out_ptr.is_null()
            || !brightness_ptr.is_aligned()
            || !scales_ptr.is_aligned()
            || !out_ptr.is_aligned()
            || h == 0
            || w == 0
            || num_scales == 0
        {
            return -1;
        }
        let Some(total) = h.checked_mul(w).and_then(checked_slice_len::<f32>) else {
            return -1;
        };
        if checked_slice_len::<i32>(num_scales).is_none() {
            return -1;
        }
        let byte_len = total * size_of::<f32>();
        if ranges_overlap(brightness_ptr as usize, byte_len, out_ptr as usize, byte_len) {
            return -1;
        }
        let (brightness, raw_scales) = unsafe {
            (
                slice::from_raw_parts(brightness_ptr, total),
                slice::from_raw_parts(scales_ptr, num_scales),
            )
        };
        let scales: Vec<usize> = raw_scales.iter().map(|&s| (s.clamp(3, 4095) as usize) | 1).collect();
        let result = compute_mbi_safe(brightness, h, w, &scales);
        if result.len() != total {
            return -1;
        }
        let out_slice = unsafe { slice::from_raw_parts_mut(out_ptr, total) };
        out_slice.copy_from_slice(&result);
        0
    }))
    .unwrap_or(-1)
}

/// C-ABI: Trace 8-connected Moore-neighbor outer boundary for a `(ch, cw)` u8 binary component mask.
/// Writes interleaved `(x0, y0, x1, y1, ...)` into `out_xy` (capacity `max_pts * 2` f64s).
/// Returns number of traced vertices (`>= 0`), `-2` if `out_xy` buffer is too small, or `-1` on error.
#[no_mangle]
pub extern "C" fn rs_trace_moore_contour(
    comp_mask_ptr: *const u8,
    ch: usize,
    cw: usize,
    r0: i32,
    c0: i32,
    out_xy_ptr: *mut f64,
    max_pts: usize,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if comp_mask_ptr.is_null()
            || out_xy_ptr.is_null()
            || !out_xy_ptr.is_aligned()
            || ch == 0
            || cw == 0
            || max_pts == 0
        {
            return -1;
        }
        let Some(total) = ch.checked_mul(cw).and_then(checked_slice_len::<u8>) else {
            return -1;
        };
        let Some(out_f64_len) = max_pts.checked_mul(2).and_then(checked_slice_len::<f64>) else {
            return -1;
        };
        let mask = unsafe { slice::from_raw_parts(comp_mask_ptr, total) };
        let pts = trace_moore_contour_safe(mask, ch, cw, r0, c0);
        if pts.len() > max_pts || pts.len() > (i32::MAX as usize) {
            return -2;
        }
        let out_xy = unsafe { slice::from_raw_parts_mut(out_xy_ptr, out_f64_len) };
        for (i, &(x, y)) in pts.iter().enumerate() {
            out_xy[i * 2] = x;
            out_xy[i * 2 + 1] = y;
        }
        pts.len() as i32
    }))
    .unwrap_or(-1)
}

/// C-ABI: Parallel batch shadow-length photogrammetry for `n_comps` building components.
/// `comp_ids`: length `n_comps` (i32 label IDs).
/// `bboxes`: length `n_comps * 4` (`[r0, r1, c0, c1]` per component).
/// Writes `out_len_px` and `out_conf` (each length `n_comps` f64).
/// Returns `0` on success, `-1` on invalid arguments/alignment/overlap/panic.
#[no_mangle]
pub extern "C" fn rs_measure_shadows_batch(
    labels_ptr: *const i32,
    shadow_ptr: *const u8,
    bldg_ptr: *const u8,
    h: usize,
    w: usize,
    comp_ids_ptr: *const i32,
    bboxes_ptr: *const i32,
    n_comps: usize,
    dcol: f64,
    drow: f64,
    max_ray_px: i32,
    out_len_ptr: *mut f64,
    out_conf_ptr: *mut f64,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if labels_ptr.is_null()
            || shadow_ptr.is_null()
            || bldg_ptr.is_null()
            || comp_ids_ptr.is_null()
            || bboxes_ptr.is_null()
            || out_len_ptr.is_null()
            || out_conf_ptr.is_null()
            || !labels_ptr.is_aligned()
            || !comp_ids_ptr.is_aligned()
            || !bboxes_ptr.is_aligned()
            || !out_len_ptr.is_aligned()
            || !out_conf_ptr.is_aligned()
            || !dcol.is_finite()
            || !drow.is_finite()
            || max_ray_px < 0
            || h == 0
            || w == 0
        {
            return -1;
        }
        if n_comps == 0 {
            return 0;
        }
        let Some(total) = h.checked_mul(w).and_then(checked_slice_len::<i32>) else {
            return -1;
        };
        let Some(bbox_len) = n_comps.checked_mul(4).and_then(checked_slice_len::<i32>) else {
            return -1;
        };
        if checked_slice_len::<f64>(n_comps).is_none() {
            return -1;
        }
        let out_bytes = n_comps * size_of::<f64>();
        if ranges_overlap(out_len_ptr as usize, out_bytes, out_conf_ptr as usize, out_bytes) {
            return -1;
        }
        let (labels, shadow, bldg, comp_ids, bboxes, out_len, out_conf) = unsafe {
            (
                slice::from_raw_parts(labels_ptr, total),
                slice::from_raw_parts(shadow_ptr, total),
                slice::from_raw_parts(bldg_ptr, total),
                slice::from_raw_parts(comp_ids_ptr, n_comps),
                slice::from_raw_parts(bboxes_ptr, bbox_len),
                slice::from_raw_parts_mut(out_len_ptr, n_comps),
                slice::from_raw_parts_mut(out_conf_ptr, n_comps),
            )
        };

        let n_threads = thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(4)
            .min(8)
            .min(n_comps);
        let chunk = n_comps.div_ceil(n_threads);

        let chunk_outputs: Vec<(usize, Vec<(f64, f64)>)> = thread::scope(|scope| {
            let mut handles = Vec::new();
            let mut local_out = Vec::new();
            let mut start = 0usize;
            while start < n_comps {
                let take = chunk.min(n_comps - start);
                let ids_slice = &comp_ids[start..start + take];
                let box_slice = &bboxes[start * 4..(start + take) * 4];
                let offset = start;
                let run_chunk = move || {
                    let mut out = Vec::with_capacity(take);
                    for i in 0..take {
                        let r0 = (box_slice[i * 4].max(0) as usize).min(h);
                        let r1 = (box_slice[i * 4 + 1].max(0) as usize).min(h);
                        let c0 = (box_slice[i * 4 + 2].max(0) as usize).min(w);
                        let c1 = (box_slice[i * 4 + 3].max(0) as usize).min(w);
                        out.push(measure_single_building_shadow(
                            labels,
                            shadow,
                            bldg,
                            h,
                            w,
                            ids_slice[i],
                            r0,
                            r1,
                            c0,
                            c1,
                            dcol,
                            drow,
                            max_ray_px,
                        ));
                    }
                    (offset, out)
                };
                match thread::Builder::new().spawn_scoped(scope, run_chunk) {
                    Ok(jh) => handles.push(jh),
                    Err(_) => {
                        let mut out = Vec::with_capacity(take);
                        for i in 0..take {
                            let r0 = (box_slice[i * 4].max(0) as usize).min(h);
                            let r1 = (box_slice[i * 4 + 1].max(0) as usize).min(h);
                            let c0 = (box_slice[i * 4 + 2].max(0) as usize).min(w);
                            let c1 = (box_slice[i * 4 + 3].max(0) as usize).min(w);
                            out.push(measure_single_building_shadow(
                                labels,
                                shadow,
                                bldg,
                                h,
                                w,
                                ids_slice[i],
                                r0,
                                r1,
                                c0,
                                c1,
                                dcol,
                                drow,
                                max_ray_px,
                            ));
                        }
                        local_out.push((offset, out));
                    }
                }
                start += take;
            }
            for jh in handles {
                if let Ok(item) = jh.join() {
                    local_out.push(item);
                }
            }
            local_out
        });

        for (offset, pairs) in chunk_outputs {
            for (i, (l_px, cf)) in pairs.into_iter().enumerate() {
                out_len[offset + i] = l_px;
                out_conf[offset + i] = cf;
            }
        }

        0
    }))
    .unwrap_or(-1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_opening_1d_matches_bruteforce() {
        let line: Vec<f32> = vec![0.1, 0.2, 0.9, 0.9, 0.9, 0.2, 0.1, 0.8, 0.1, 0.1];
        let mut scratch = vec![0.0; line.len()];
        let mut out = vec![0.0; line.len()];
        opening_1d(&line, 3, &mut scratch, &mut out);
        // 3-wide plateau at [2..5] survives opening; 1-px spike at [7] is removed!
        assert!((out[3] - 0.9).abs() < 1e-6);
        assert!(out[7] < 0.25);
    }

    #[test]
    fn test_mbi_highlights_bright_building_over_background() {
        let (h, w) = (64, 64);
        let mut img = vec![0.25f32; h * w];
        for r in 20..36 {
            for c in 22..38 {
                img[r * w + c] = 0.85;
            }
        }
        let mbi = compute_mbi_safe(&img, h, w, &[5, 11, 19, 27]);
        let bldg_val = mbi[28 * w + 30];
        let bg_val = mbi[5 * w + 5];
        assert!(bldg_val > bg_val + 0.1, "building MBI ({bldg_val}) must strongly exceed bg ({bg_val})");
    }

    #[test]
    fn test_moore_contour_rectangle() {
        let mask = vec![1u8; 5 * 7];
        let pts = trace_moore_contour_safe(&mask, 5, 7, 10, 20);
        // Perimeter of 5x7 solid rectangle has 2*(5+7) - 4 = 20 boundary pixels
        assert_eq!(pts.len(), 20);
        assert_eq!(pts[0], (20.0, 10.0));
    }

    #[test]
    fn test_shadow_measurement_exact_length() {
        let (h, w) = (80, 80);
        let mut labels = vec![0i32; h * w];
        let mut bldg = vec![0u8; h * w];
        let mut shadow = vec![0u8; h * w];
        // Building at rows 40..55, cols 30..50
        for r in 40..55 {
            for c in 30..50 {
                labels[r * w + c] = 1;
                bldg[r * w + c] = 1;
            }
        }
        // Cast shadow directly North (drow = -1, dcol = 0) of exact length 18 px: rows 22..40, cols 30..50
        for r in 22..40 {
            for c in 30..50 {
                shadow[r * w + c] = 1;
            }
        }
        let (len_px, conf) = measure_single_building_shadow(&labels, &shadow, &bldg, h, w, 1, 40, 55, 30, 50, 0.0, -1.0, 60);
        assert!((len_px - 18.0).abs() <= 0.5, "expected ~18 px, got {len_px}");
        assert!(conf >= 0.85, "expected high confidence, got {conf}");
    }

    #[test]
    fn test_kernel_version_and_abi_version() {
        assert_eq!(rs_kernel_version(), 100);
        assert_eq!(rs_kernel_abi_version(), 2);
    }
}

//! P1 3D BVH Ray-Triangle Intersection + 2.5D Minkowski-Sum Sunlight Sweep Kernels.
//!
//! Pure `std`, zero external dependencies. Exports:
//!   1. `rs_raycast_triangles_any` — Parallel BVH-accelerated shadow ray any-hit test.
//!   2. `rs_raycast_triangles_first_hit` — Parallel BVH-accelerated first-hit Möller–Trumbore raycast.
//!   3. `rs_sunlight_25d_dual_sweep` — Exact 2.5D Minkowski-sum dual (post + baseline) sunlight sweep
//!      with deterministic `first_blocker` tracking and 2D AABB BVH acceleration.

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;
use std::thread;

use crate::{checked_slice_len, ptrs_overlap};

const BVH_LEAF_SIZE: usize = 8;
const MT_DET_EPS: f64 = 1e-9;
const MT_BARY_EPS: f64 = 1e-6;
const MT_T_MIN: f64 = 1e-4;
const GEOM_EPS: f64 = 1e-9;
const GEOM_EPS_SQ: f64 = GEOM_EPS * GEOM_EPS;

#[inline]
fn sub3(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

#[inline]
fn dot3(a: [f64; 3], b: [f64; 3]) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

#[inline]
fn cross3(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

#[derive(Clone, Copy)]
struct Tri3 {
    v0: [f64; 3],
    e1: [f64; 3],
    e2: [f64; 3],
    bmin: [f64; 3],
    bmax: [f64; 3],
    centroid: [f64; 3],
}

#[derive(Clone, Copy)]
struct BvhNode3 {
    bmin: [f64; 3],
    bmax: [f64; 3],
    first: u32, // leaf: first tri index; internal: left child node index
    right: u32, // internal: right child node index
    count: u32, // leaf: >0; internal: 0
}

struct Bvh3 {
    nodes: Vec<BvhNode3>,
    tris: Vec<Tri3>,
}

impl Bvh3 {
    fn build(raw_tris: &[f64], n_tris: usize) -> Self {
        let mut tris = Vec::with_capacity(n_tris);
        for i in 0..n_tris {
            let base = i * 9;
            let v0 = [raw_tris[base], raw_tris[base + 1], raw_tris[base + 2]];
            let v1 = [raw_tris[base + 3], raw_tris[base + 4], raw_tris[base + 5]];
            let v2 = [raw_tris[base + 6], raw_tris[base + 7], raw_tris[base + 8]];
            if !(v0[0].is_finite()
                && v0[1].is_finite()
                && v0[2].is_finite()
                && v1[0].is_finite()
                && v1[1].is_finite()
                && v1[2].is_finite()
                && v2[0].is_finite()
                && v2[1].is_finite()
                && v2[2].is_finite())
            {
                continue;
            }
            let e1 = sub3(v1, v0);
            let e2 = sub3(v2, v0);
            let cr = cross3(e1, e2);
            if cr[0] == 0.0 && cr[1] == 0.0 && cr[2] == 0.0 {
                // Strictly degenerate (zero area) triangle cannot satisfy |det| > 1e-9
                continue;
            }
            // Pad AABB slightly so barycentric epsilon 1e-6 never suffers false BVH misses
            let mut bmin = [0.0f64; 3];
            let mut bmax = [0.0f64; 3];
            let mut centroid = [0.0f64; 3];
            for k in 0..3 {
                let lo = v0[k].min(v1[k]).min(v2[k]);
                let hi = v0[k].max(v1[k]).max(v2[k]);
                let pad = (hi - lo) * 1e-5 + 1e-6;
                bmin[k] = lo - pad;
                bmax[k] = hi + pad;
                centroid[k] = (v0[k] + v1[k] + v2[k]) * (1.0 / 3.0);
            }
            tris.push(Tri3 {
                v0,
                e1,
                e2,
                bmin,
                bmax,
                centroid,
            });
        }

        if tris.is_empty() {
            return Self {
                nodes: Vec::new(),
                tris,
            };
        }

        let n = tris.len();
        let mut nodes = Vec::with_capacity((2 * n / BVH_LEAF_SIZE).max(4));
        nodes.push(BvhNode3 {
            bmin: [0.0; 3],
            bmax: [0.0; 3],
            first: 0,
            right: 0,
            count: 0,
        });

        let mut work: Vec<(usize, usize, usize)> = Vec::with_capacity(64);
        work.push((0, 0, n));

        while let Some((node_idx, start, end)) = work.pop() {
            let mut bmin = [f64::INFINITY; 3];
            let mut bmax = [f64::NEG_INFINITY; 3];
            let mut cmin = [f64::INFINITY; 3];
            let mut cmax = [f64::NEG_INFINITY; 3];
            for t in &tris[start..end] {
                for k in 0..3 {
                    if t.bmin[k] < bmin[k] {
                        bmin[k] = t.bmin[k];
                    }
                    if t.bmax[k] > bmax[k] {
                        bmax[k] = t.bmax[k];
                    }
                    if t.centroid[k] < cmin[k] {
                        cmin[k] = t.centroid[k];
                    }
                    if t.centroid[k] > cmax[k] {
                        cmax[k] = t.centroid[k];
                    }
                }
            }
            let count = end - start;
            if count <= BVH_LEAF_SIZE {
                nodes[node_idx] = BvhNode3 {
                    bmin,
                    bmax,
                    first: start as u32,
                    right: 0,
                    count: count as u32,
                };
                continue;
            }

            let ex = cmax[0] - cmin[0];
            let ey = cmax[1] - cmin[1];
            let ez = cmax[2] - cmin[2];
            let axis = if ex >= ey && ex >= ez {
                0
            } else if ey >= ez {
                1
            } else {
                2
            };

            let mid_rel = count / 2;
            tris[start..end]
                .select_nth_unstable_by(mid_rel, |a, b| a.centroid[axis].total_cmp(&b.centroid[axis]));
            let mid = start + mid_rel;

            let left_idx = nodes.len();
            nodes.push(BvhNode3 {
                bmin: [0.0; 3],
                bmax: [0.0; 3],
                first: 0,
                right: 0,
                count: 0,
            });
            let right_idx = nodes.len();
            nodes.push(BvhNode3 {
                bmin: [0.0; 3],
                bmax: [0.0; 3],
                first: 0,
                right: 0,
                count: 0,
            });

            nodes[node_idx] = BvhNode3 {
                bmin,
                bmax,
                first: left_idx as u32,
                right: right_idx as u32,
                count: 0,
            };
            work.push((right_idx, mid, end));
            work.push((left_idx, start, mid));
        }

        Self { nodes, tris }
    }

    #[inline]
    fn ray_aabb_slab(
        ro: [f64; 3],
        rd: [f64; 3],
        bmin: [f64; 3],
        bmax: [f64; 3],
        cur_max_t: f64,
    ) -> Option<f64> {
        let mut tmin = MT_T_MIN;
        let mut tmax = cur_max_t;
        for k in 0..3 {
            let d = rd[k];
            if d.abs() < 1e-300 {
                if ro[k] < bmin[k] || ro[k] > bmax[k] {
                    return None;
                }
            } else {
                let inv = 1.0 / d;
                let mut t1 = (bmin[k] - ro[k]) * inv;
                let mut t2 = (bmax[k] - ro[k]) * inv;
                if t1 > t2 {
                    std::mem::swap(&mut t1, &mut t2);
                }
                if t1 > tmin {
                    tmin = t1;
                }
                if t2 < tmax {
                    tmax = t2;
                }
                if tmax < tmin {
                    return None;
                }
            }
        }
        Some(tmin)
    }

    #[inline]
    fn intersect_tri(ro: [f64; 3], rd: [f64; 3], tri: &Tri3, cur_max_t: f64) -> Option<f64> {
        let h = cross3(rd, tri.e2);
        let a = dot3(tri.e1, h);
        if a.abs() <= MT_DET_EPS {
            return None;
        }
        let f = 1.0 / a;
        let s = sub3(ro, tri.v0);
        let u = f * dot3(s, h);
        if !(-MT_BARY_EPS..=1.0 + MT_BARY_EPS).contains(&u) {
            return None;
        }
        let q = cross3(s, tri.e1);
        let v = f * dot3(rd, q);
        if v < -MT_BARY_EPS || (u + v) > 1.0 + MT_BARY_EPS {
            return None;
        }
        let t = f * dot3(tri.e2, q);
        if t > MT_T_MIN && t < cur_max_t {
            Some(t)
        } else {
            None
        }
    }

    #[inline]
    fn trace_any(&self, ro: [f64; 3], rd: [f64; 3], max_t: f64) -> bool {
        if self.nodes.is_empty()
            || !(ro[0].is_finite()
                && ro[1].is_finite()
                && ro[2].is_finite()
                && rd[0].is_finite()
                && rd[1].is_finite()
                && rd[2].is_finite())
        {
            return false;
        }
        let root = &self.nodes[0];
        if Self::ray_aabb_slab(ro, rd, root.bmin, root.bmax, max_t).is_none() {
            return false;
        }
        let mut stack = [0u32; 64];
        let mut sp = 1usize;
        stack[0] = 0;

        while sp > 0 {
            sp -= 1;
            let node = &self.nodes[stack[sp] as usize];
            if node.count > 0 {
                let start = node.first as usize;
                let end = start + node.count as usize;
                for tri in &self.tris[start..end] {
                    if Self::intersect_tri(ro, rd, tri, max_t).is_some() {
                        return true;
                    }
                }
            } else {
                let l_idx = node.first as usize;
                let r_idx = node.right as usize;
                let hit_l =
                    Self::ray_aabb_slab(ro, rd, self.nodes[l_idx].bmin, self.nodes[l_idx].bmax, max_t);
                let hit_r =
                    Self::ray_aabb_slab(ro, rd, self.nodes[r_idx].bmin, self.nodes[r_idx].bmax, max_t);
                match (hit_l, hit_r) {
                    (Some(tl), Some(tr)) => {
                        if sp + 2 <= 64 {
                            if tl <= tr {
                                stack[sp] = r_idx as u32;
                                stack[sp + 1] = l_idx as u32;
                            } else {
                                stack[sp] = l_idx as u32;
                                stack[sp + 1] = r_idx as u32;
                            }
                            sp += 2;
                        }
                    }
                    (Some(_), None) => {
                        if sp < 64 {
                            stack[sp] = l_idx as u32;
                            sp += 1;
                        }
                    }
                    (None, Some(_)) => {
                        if sp < 64 {
                            stack[sp] = r_idx as u32;
                            sp += 1;
                        }
                    }
                    (None, None) => {}
                }
            }
        }
        false
    }

    #[inline]
    fn trace_first_hit(&self, ro: [f64; 3], rd: [f64; 3], max_t: f64) -> Option<f64> {
        if self.nodes.is_empty()
            || !(ro[0].is_finite()
                && ro[1].is_finite()
                && ro[2].is_finite()
                && rd[0].is_finite()
                && rd[1].is_finite()
                && rd[2].is_finite())
        {
            return None;
        }
        let root = &self.nodes[0];
        if Self::ray_aabb_slab(ro, rd, root.bmin, root.bmax, max_t).is_none() {
            return None;
        }

        let mut cur_max_t = max_t;
        let mut hit_any = false;
        let mut stack = [(0u32, 0.0f64); 64];
        let mut sp = 1usize;
        stack[0] = (0, MT_T_MIN);

        while sp > 0 {
            sp -= 1;
            let (idx, node_tmin) = stack[sp];
            if node_tmin >= cur_max_t {
                continue;
            }
            let node = &self.nodes[idx as usize];
            if node.count > 0 {
                let start = node.first as usize;
                let end = start + node.count as usize;
                for tri in &self.tris[start..end] {
                    if let Some(t) = Self::intersect_tri(ro, rd, tri, cur_max_t) {
                        cur_max_t = t;
                        hit_any = true;
                    }
                }
            } else {
                let l_idx = node.first as usize;
                let r_idx = node.right as usize;
                let hit_l = Self::ray_aabb_slab(
                    ro,
                    rd,
                    self.nodes[l_idx].bmin,
                    self.nodes[l_idx].bmax,
                    cur_max_t,
                );
                let hit_r = Self::ray_aabb_slab(
                    ro,
                    rd,
                    self.nodes[r_idx].bmin,
                    self.nodes[r_idx].bmax,
                    cur_max_t,
                );
                match (hit_l, hit_r) {
                    (Some(tl), Some(tr)) => {
                        if sp + 2 <= 64 {
                            if tl <= tr {
                                stack[sp] = (r_idx as u32, tr);
                                stack[sp + 1] = (l_idx as u32, tl);
                            } else {
                                stack[sp] = (l_idx as u32, tl);
                                stack[sp + 1] = (r_idx as u32, tr);
                            }
                            sp += 2;
                        }
                    }
                    (Some(tl), None) => {
                        if sp < 64 {
                            stack[sp] = (l_idx as u32, tl);
                            sp += 1;
                        }
                    }
                    (None, Some(tr)) => {
                        if sp < 64 {
                            stack[sp] = (r_idx as u32, tr);
                            sp += 1;
                        }
                    }
                    (None, None) => {}
                }
            }
        }
        if hit_any {
            Some(cur_max_t)
        } else {
            None
        }
    }
}

/// C-ABI: Parallel BVH-accelerated 3D Möller–Trumbore ray-triangle any-hit test.
/// Returns `0` on success, `-1` on invalid pointers/alignment/overlap/NaN max_t/panic.
#[no_mangle]
pub extern "C" fn rs_raycast_triangles_any(
    origins: *const f64,
    dirs: *const f64,
    n_rays: usize,
    tris: *const f64,
    n_tris: usize,
    max_t: f64,
    out_hit: *mut u8,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if max_t.is_nan() || n_tris > (u32::MAX as usize) / 2 {
            return -1;
        }
        if n_rays == 0 {
            return 0;
        }
        if origins.is_null()
            || dirs.is_null()
            || out_hit.is_null()
            || !origins.is_aligned()
            || !dirs.is_aligned()
        {
            return -1;
        }
        let Some(ray_f64_len) = n_rays.checked_mul(3).and_then(checked_slice_len::<f64>) else {
            return -1;
        };
        if checked_slice_len::<u8>(n_rays).is_none() {
            return -1;
        }
        if ptrs_overlap(origins, ray_f64_len, out_hit, n_rays)
            || ptrs_overlap(dirs, ray_f64_len, out_hit, n_rays)
        {
            return -1;
        }
        if n_tris > 0 {
            if tris.is_null() || !tris.is_aligned() {
                return -1;
            }
            let Some(tri_f64_len) = n_tris.checked_mul(9).and_then(checked_slice_len::<f64>) else {
                return -1;
            };
            if ptrs_overlap(tris, tri_f64_len, out_hit, n_rays) {
                return -1;
            }
        }

        let out_sl = unsafe { slice::from_raw_parts_mut(out_hit, n_rays) };
        if n_tris == 0 || max_t <= MT_T_MIN {
            out_sl.fill(0);
            return 0;
        }

        let (orig_sl, dir_sl, tri_sl) = unsafe {
            (
                slice::from_raw_parts(origins, ray_f64_len),
                slice::from_raw_parts(dirs, ray_f64_len),
                slice::from_raw_parts(tris, n_tris * 9),
            )
        };

        let bvh = Bvh3::build(tri_sl, n_tris);
        if bvh.nodes.is_empty() {
            out_sl.fill(0);
            return 0;
        }

        let bvh_ref = &bvh;
        if n_rays >= 512 {
            let n_threads = thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or(4)
                .min(16)
                .min(n_rays);
            let chunk = n_rays.div_ceil(n_threads);
            thread::scope(|scope| {
                let mut handles = Vec::new();
                for (c_idx, out_chunk) in out_sl.chunks_mut(chunk).enumerate() {
                    let start = c_idx * chunk;
                    let len = out_chunk.len();
                    let orig_chunk = &orig_sl[start * 3..(start + len) * 3];
                    let dir_chunk = &dir_sl[start * 3..(start + len) * 3];
                    handles.push(scope.spawn(move || {
                        for i in 0..len {
                            let ro = [orig_chunk[i * 3], orig_chunk[i * 3 + 1], orig_chunk[i * 3 + 2]];
                            let rd = [dir_chunk[i * 3], dir_chunk[i * 3 + 1], dir_chunk[i * 3 + 2]];
                            out_chunk[i] = u8::from(bvh_ref.trace_any(ro, rd, max_t));
                        }
                    }));
                }
                for h in handles {
                    h.join().expect("raycast_any worker failed");
                }
            });
        } else {
            for i in 0..n_rays {
                let ro = [orig_sl[i * 3], orig_sl[i * 3 + 1], orig_sl[i * 3 + 2]];
                let rd = [dir_sl[i * 3], dir_sl[i * 3 + 1], dir_sl[i * 3 + 2]];
                out_sl[i] = u8::from(bvh_ref.trace_any(ro, rd, max_t));
            }
        }
        0
    }))
    .unwrap_or(-1)
}

/// C-ABI: Parallel BVH-accelerated 3D Möller–Trumbore ray-triangle first-hit test.
/// Writes `out_hit[i]` (`0` or `1`) and `out_min_t[i]` (`f64::INFINITY` on miss).
/// Returns `0` on success, `-1` on invalid pointers/alignment/overlap/NaN max_t/panic.
#[no_mangle]
pub extern "C" fn rs_raycast_triangles_first_hit(
    origins: *const f64,
    dirs: *const f64,
    n_rays: usize,
    tris: *const f64,
    n_tris: usize,
    max_t: f64,
    out_hit: *mut u8,
    out_min_t: *mut f64,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if max_t.is_nan() || n_tris > (u32::MAX as usize) / 2 {
            return -1;
        }
        if n_rays == 0 {
            return 0;
        }
        if origins.is_null()
            || dirs.is_null()
            || out_hit.is_null()
            || out_min_t.is_null()
            || !origins.is_aligned()
            || !dirs.is_aligned()
            || !out_min_t.is_aligned()
        {
            return -1;
        }
        let Some(ray_f64_len) = n_rays.checked_mul(3).and_then(checked_slice_len::<f64>) else {
            return -1;
        };
        if checked_slice_len::<f64>(n_rays).is_none() {
            return -1;
        }
        if ptrs_overlap(out_hit, n_rays, out_min_t, n_rays)
            || ptrs_overlap(origins, ray_f64_len, out_hit, n_rays)
            || ptrs_overlap(origins, ray_f64_len, out_min_t, n_rays)
            || ptrs_overlap(dirs, ray_f64_len, out_hit, n_rays)
            || ptrs_overlap(dirs, ray_f64_len, out_min_t, n_rays)
        {
            return -1;
        }
        if n_tris > 0 {
            if tris.is_null() || !tris.is_aligned() {
                return -1;
            }
            let Some(tri_f64_len) = n_tris.checked_mul(9).and_then(checked_slice_len::<f64>) else {
                return -1;
            };
            if ptrs_overlap(tris, tri_f64_len, out_hit, n_rays)
                || ptrs_overlap(tris, tri_f64_len, out_min_t, n_rays)
            {
                return -1;
            }
        }

        let (out_hit_sl, out_t_sl) = unsafe {
            (
                slice::from_raw_parts_mut(out_hit, n_rays),
                slice::from_raw_parts_mut(out_min_t, n_rays),
            )
        };
        if n_tris == 0 || max_t <= MT_T_MIN {
            out_hit_sl.fill(0);
            out_t_sl.fill(f64::INFINITY);
            return 0;
        }

        let (orig_sl, dir_sl, tri_sl) = unsafe {
            (
                slice::from_raw_parts(origins, ray_f64_len),
                slice::from_raw_parts(dirs, ray_f64_len),
                slice::from_raw_parts(tris, n_tris * 9),
            )
        };

        let bvh = Bvh3::build(tri_sl, n_tris);
        if bvh.nodes.is_empty() {
            out_hit_sl.fill(0);
            out_t_sl.fill(f64::INFINITY);
            return 0;
        }

        let bvh_ref = &bvh;
        if n_rays >= 512 {
            let n_threads = thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or(4)
                .min(16)
                .min(n_rays);
            let chunk = n_rays.div_ceil(n_threads);
            thread::scope(|scope| {
                let mut handles = Vec::new();
                for (c_idx, (hit_chunk, t_chunk)) in out_hit_sl
                    .chunks_mut(chunk)
                    .zip(out_t_sl.chunks_mut(chunk))
                    .enumerate()
                {
                    let start = c_idx * chunk;
                    let len = hit_chunk.len();
                    let orig_chunk = &orig_sl[start * 3..(start + len) * 3];
                    let dir_chunk = &dir_sl[start * 3..(start + len) * 3];
                    handles.push(scope.spawn(move || {
                        for i in 0..len {
                            let ro = [orig_chunk[i * 3], orig_chunk[i * 3 + 1], orig_chunk[i * 3 + 2]];
                            let rd = [dir_chunk[i * 3], dir_chunk[i * 3 + 1], dir_chunk[i * 3 + 2]];
                            if let Some(t) = bvh_ref.trace_first_hit(ro, rd, max_t) {
                                hit_chunk[i] = 1;
                                t_chunk[i] = t;
                            } else {
                                hit_chunk[i] = 0;
                                t_chunk[i] = f64::INFINITY;
                            }
                        }
                    }));
                }
                for h in handles {
                    h.join().expect("raycast_first_hit worker failed");
                }
            });
        } else {
            for i in 0..n_rays {
                let ro = [orig_sl[i * 3], orig_sl[i * 3 + 1], orig_sl[i * 3 + 2]];
                let rd = [dir_sl[i * 3], dir_sl[i * 3 + 1], dir_sl[i * 3 + 2]];
                if let Some(t) = bvh_ref.trace_first_hit(ro, rd, max_t) {
                    out_hit_sl[i] = 1;
                    out_t_sl[i] = t;
                } else {
                    out_hit_sl[i] = 0;
                    out_t_sl[i] = f64::INFINITY;
                }
            }
        }
        0
    }))
    .unwrap_or(-1)
}

// ═══════════════════════════════════════════════════════════════════════════════
// 2.5D Exact Minkowski-Sum Sunlight Sweep
// ═══════════════════════════════════════════════════════════════════════════════

#[inline]
fn point_to_segment_dist_sq(px: f64, py: f64, ax: f64, ay: f64, bx: f64, by: f64) -> f64 {
    let abx = bx - ax;
    let aby = by - ay;
    let apx = px - ax;
    let apy = py - ay;
    let ab_len_sq = abx * abx + aby * aby;
    if ab_len_sq <= 0.0 {
        return apx * apx + apy * apy;
    }
    let t = ((apx * abx + apy * aby) / ab_len_sq).clamp(0.0, 1.0);
    let dx = ax + t * abx - px;
    let dy = ay + t * aby - py;
    dx * dx + dy * dy
}

#[inline]
fn orient2d(ax: f64, ay: f64, bx: f64, by: f64, cx: f64, cy: f64) -> f64 {
    (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
}

/// Robust inclusive 2D segment-segment intersection (proper crossing, collinear overlap,
/// or endpoint-to-segment distance <= `1e-9` meters).
#[inline]
fn segments_intersect_inclusive(
    ax: f64,
    ay: f64,
    bx: f64,
    by: f64,
    cx: f64,
    cy: f64,
    dx: f64,
    dy: f64,
) -> bool {
    if ax.max(bx) + GEOM_EPS < cx.min(dx)
        || cx.max(dx) + GEOM_EPS < ax.min(bx)
        || ay.max(by) + GEOM_EPS < cy.min(dy)
        || cy.max(dy) + GEOM_EPS < ay.min(by)
    {
        return false;
    }

    let o1 = orient2d(ax, ay, bx, by, cx, cy);
    let o2 = orient2d(ax, ay, bx, by, dx, dy);
    let o3 = orient2d(cx, cy, dx, dy, ax, ay);
    let o4 = orient2d(cx, cy, dx, dy, bx, by);

    if ((o1 > 0.0 && o2 < 0.0) || (o1 < 0.0 && o2 > 0.0))
        && ((o3 > 0.0 && o4 < 0.0) || (o3 < 0.0 && o4 > 0.0))
    {
        return true;
    }

    // Scale-invariant distance check handles collinear overlap, T-junctions & grazing within 1e-9
    point_to_segment_dist_sq(cx, cy, ax, ay, bx, by) <= GEOM_EPS_SQ
        || point_to_segment_dist_sq(dx, dy, ax, ay, bx, by) <= GEOM_EPS_SQ
        || point_to_segment_dist_sq(ax, ay, cx, cy, dx, dy) <= GEOM_EPS_SQ
        || point_to_segment_dist_sq(bx, by, cx, cy, dx, dy) <= GEOM_EPS_SQ
}

#[inline]
fn point_on_ring_boundary(px: f64, py: f64, ring: &[(f64, f64)]) -> bool {
    let n = ring.len();
    if n == 0 {
        return false;
    }
    let mut j = n - 1;
    for i in 0..n {
        let (ax, ay) = ring[j];
        let (bx, by) = ring[i];
        if point_to_segment_dist_sq(px, py, ax, ay, bx, by) <= GEOM_EPS_SQ {
            return true;
        }
        j = i;
    }
    false
}

#[inline]
fn point_in_ring_even_odd(px: f64, py: f64, ring: &[(f64, f64)]) -> bool {
    let n = ring.len();
    if n < 3 {
        return false;
    }
    let mut inside = false;
    let mut j = n - 1;
    for i in 0..n {
        let (xi, yi) = ring[i];
        let (xj, yj) = ring[j];
        if (yi > py) != (yj > py) {
            let x_inter = xi + (py - yi) * (xj - xi) / (yj - yi);
            if px < x_inter {
                inside = !inside;
            }
        }
        j = i;
    }
    inside
}

struct Part2D {
    orig_idx: usize,
    owner: i32,
    is_ctx: bool,
    eff_h: f64,
    bminx: f64,
    bminy: f64,
    bmaxx: f64,
    bmaxy: f64,
    cx: f64,
    cy: f64,
    /// Open rings: rings[0] = exterior, rings[1..] = holes.
    rings: Vec<Vec<(f64, f64)>>,
}

impl Part2D {
    #[inline]
    fn contains_point_inclusive(&self, px: f64, py: f64) -> bool {
        if px < self.bminx - GEOM_EPS
            || px > self.bmaxx + GEOM_EPS
            || py < self.bminy - GEOM_EPS
            || py > self.bmaxy + GEOM_EPS
        {
            return false;
        }
        // Boundary of exterior or any hole is covered (matching Shapely `covered_by`)
        for ring in &self.rings {
            if point_on_ring_boundary(px, py, ring) {
                return true;
            }
        }
        if !point_in_ring_even_odd(px, py, &self.rings[0]) {
            return false;
        }
        for hole in &self.rings[1..] {
            if point_in_ring_even_odd(px, py, hole) {
                return false;
            }
        }
        true
    }

    #[inline]
    fn segment_intersects_any_edge(&self, ax: f64, ay: f64, bx: f64, by: f64) -> bool {
        if ax.max(bx) + GEOM_EPS < self.bminx
            || self.bmaxx + GEOM_EPS < ax.min(bx)
            || ay.max(by) + GEOM_EPS < self.bminy
            || self.bmaxy + GEOM_EPS < ay.min(by)
        {
            return false;
        }
        for ring in &self.rings {
            let n = ring.len();
            if n < 2 {
                continue;
            }
            let mut j = n - 1;
            for i in 0..n {
                let (cx, cy) = ring[j];
                let (dx, dy) = ring[i];
                if segments_intersect_inclusive(ax, ay, bx, by, cx, cy, dx, dy) {
                    return true;
                }
                j = i;
            }
        }
        false
    }

    #[inline]
    fn shadow_contains(&self, qx: f64, qy: f64, ux: f64, uy: f64) -> bool {
        let dx = self.eff_h * ux;
        let dy = self.eff_h * uy;
        let s_minx = self.bminx + dx.min(0.0) - GEOM_EPS;
        let s_maxx = self.bmaxx + dx.max(0.0) + GEOM_EPS;
        let s_miny = self.bminy + dy.min(0.0) - GEOM_EPS;
        let s_maxy = self.bmaxy + dy.max(0.0) + GEOM_EPS;
        if qx < s_minx || qx > s_maxx || qy < s_miny || qy > s_maxy {
            return false;
        }
        if dx.abs() < 1e-6 && dy.abs() < 1e-6 {
            return self.contains_point_inclusive(qx, qy);
        }
        let bx = qx - dx;
        let by = qy - dy;
        self.contains_point_inclusive(qx, qy)
            || self.contains_point_inclusive(bx, by)
            || self.segment_intersects_any_edge(qx, qy, bx, by)
    }
}

#[derive(Clone, Copy)]
struct BvhNode2D {
    bminx: f64,
    bminy: f64,
    bmaxx: f64,
    bmaxy: f64,
    min_h: f64,
    max_h: f64,
    min_part_idx: usize,
    has_ctx: bool,
    first: u32,
    right: u32,
    count: u32,
}

struct Bvh2D {
    nodes: Vec<BvhNode2D>,
    parts: Vec<Part2D>,
}

impl Bvh2D {
    fn build(mut parts: Vec<Part2D>) -> Self {
        if parts.is_empty() {
            return Self {
                nodes: Vec::new(),
                parts,
            };
        }
        let n = parts.len();
        let mut nodes = Vec::with_capacity((2 * n / BVH_LEAF_SIZE).max(4));
        nodes.push(BvhNode2D {
            bminx: 0.0,
            bminy: 0.0,
            bmaxx: 0.0,
            bmaxy: 0.0,
            min_h: 0.0,
            max_h: 0.0,
            min_part_idx: usize::MAX,
            has_ctx: false,
            first: 0,
            right: 0,
            count: 0,
        });

        let mut work: Vec<(usize, usize, usize)> = Vec::with_capacity(64);
        work.push((0, 0, n));

        while let Some((node_idx, start, end)) = work.pop() {
            let mut bminx = f64::INFINITY;
            let mut bminy = f64::INFINITY;
            let mut bmaxx = f64::NEG_INFINITY;
            let mut bmaxy = f64::NEG_INFINITY;
            let mut cminx = f64::INFINITY;
            let mut cminy = f64::INFINITY;
            let mut cmaxx = f64::NEG_INFINITY;
            let mut cmaxy = f64::NEG_INFINITY;
            let mut min_h = f64::INFINITY;
            let mut max_h = f64::NEG_INFINITY;
            let mut min_part_idx = usize::MAX;
            let mut has_ctx = false;

            for p in &parts[start..end] {
                if p.bminx < bminx {
                    bminx = p.bminx;
                }
                if p.bminy < bminy {
                    bminy = p.bminy;
                }
                if p.bmaxx > bmaxx {
                    bmaxx = p.bmaxx;
                }
                if p.bmaxy > bmaxy {
                    bmaxy = p.bmaxy;
                }
                if p.cx < cminx {
                    cminx = p.cx;
                }
                if p.cy < cminy {
                    cminy = p.cy;
                }
                if p.cx > cmaxx {
                    cmaxx = p.cx;
                }
                if p.cy > cmaxy {
                    cmaxy = p.cy;
                }
                if p.eff_h < min_h {
                    min_h = p.eff_h;
                }
                if p.eff_h > max_h {
                    max_h = p.eff_h;
                }
                if p.orig_idx < min_part_idx {
                    min_part_idx = p.orig_idx;
                }
                if p.is_ctx {
                    has_ctx = true;
                }
            }

            let count = end - start;
            if count <= BVH_LEAF_SIZE {
                // Sort leaf parts by ascending orig_idx for fastest first_blocker convergence
                parts[start..end].sort_unstable_by_key(|p| p.orig_idx);
                nodes[node_idx] = BvhNode2D {
                    bminx,
                    bminy,
                    bmaxx,
                    bmaxy,
                    min_h,
                    max_h,
                    min_part_idx,
                    has_ctx,
                    first: start as u32,
                    right: 0,
                    count: count as u32,
                };
                continue;
            }

            let split_x = (cmaxx - cminx) >= (cmaxy - cminy);
            let mid_rel = count / 2;
            if split_x {
                parts[start..end]
                    .select_nth_unstable_by(mid_rel, |a, b| a.cx.total_cmp(&b.cx));
            } else {
                parts[start..end]
                    .select_nth_unstable_by(mid_rel, |a, b| a.cy.total_cmp(&b.cy));
            }
            let mid = start + mid_rel;

            let left_idx = nodes.len();
            nodes.push(BvhNode2D {
                bminx: 0.0,
                bminy: 0.0,
                bmaxx: 0.0,
                bmaxy: 0.0,
                min_h: 0.0,
                max_h: 0.0,
                min_part_idx: usize::MAX,
                has_ctx: false,
                first: 0,
                right: 0,
                count: 0,
            });
            let right_idx = nodes.len();
            nodes.push(BvhNode2D {
                bminx: 0.0,
                bminy: 0.0,
                bmaxx: 0.0,
                bmaxy: 0.0,
                min_h: 0.0,
                max_h: 0.0,
                min_part_idx: usize::MAX,
                has_ctx: false,
                first: 0,
                right: 0,
                count: 0,
            });

            nodes[node_idx] = BvhNode2D {
                bminx,
                bminy,
                bmaxx,
                bmaxy,
                min_h,
                max_h,
                min_part_idx,
                has_ctx,
                first: left_idx as u32,
                right: right_idx as u32,
                count: 0,
            };
            work.push((right_idx, mid, end));
            work.push((left_idx, start, mid));
        }

        Self { nodes, parts }
    }

    /// Evaluate `(blocked_any, blocked_ctx, first_blocker_owner)` for point `(qx, qy)` at step `(ux, uy)`.
    #[inline]
    fn query_point(
        &self,
        qx: f64,
        qy: f64,
        pt_owner: i32,
        ux: f64,
        uy: f64,
        need_baseline: bool,
        need_blocker: bool,
    ) -> (bool, bool, i32) {
        if self.nodes.is_empty() || !qx.is_finite() || !qy.is_finite() {
            return (false, false, -1);
        }
        let mut blocked_any = false;
        let mut blocked_ctx = false;
        let mut best_part_idx = usize::MAX;
        let mut best_owner = -1i32;

        let mut stack = [0u32; 64];
        let mut sp = 1usize;
        stack[0] = 0;

        while sp > 0 {
            sp -= 1;
            let node = &self.nodes[stack[sp] as usize];

            let want_any = !blocked_any;
            let want_ctx = need_baseline && !blocked_ctx && node.has_ctx;
            let want_blk = need_blocker && node.min_part_idx < best_part_idx;
            if !(want_any || want_ctx || want_blk) {
                continue;
            }

            let dx0 = node.min_h * ux;
            let dx1 = node.max_h * ux;
            let dy0 = node.min_h * uy;
            let dy1 = node.max_h * uy;
            let s_minx = node.bminx + dx0.min(dx1).min(0.0) - GEOM_EPS;
            let s_maxx = node.bmaxx + dx0.max(dx1).max(0.0) + GEOM_EPS;
            let s_miny = node.bminy + dy0.min(dy1).min(0.0) - GEOM_EPS;
            let s_maxy = node.bmaxy + dy0.max(dy1).max(0.0) + GEOM_EPS;
            if qx < s_minx || qx > s_maxx || qy < s_miny || qy > s_maxy {
                continue;
            }

            if node.count > 0 {
                let start = node.first as usize;
                let end = start + node.count as usize;
                for part in &self.parts[start..end] {
                    if part.owner == pt_owner {
                        continue;
                    }
                    let p_want_any = !blocked_any;
                    let p_want_ctx = need_baseline && !blocked_ctx && part.is_ctx;
                    let p_want_blk = need_blocker && part.orig_idx < best_part_idx;
                    if !(p_want_any || p_want_ctx || p_want_blk) {
                        continue;
                    }
                    if part.shadow_contains(qx, qy, ux, uy) {
                        blocked_any = true;
                        if part.is_ctx {
                            blocked_ctx = true;
                        }
                        if need_blocker && part.orig_idx < best_part_idx {
                            best_part_idx = part.orig_idx;
                            best_owner = part.owner;
                        }
                        if blocked_any && (!need_baseline || blocked_ctx) && !need_blocker {
                            return (true, blocked_ctx, -1);
                        }
                    }
                }
            } else {
                let l_idx = node.first as usize;
                let r_idx = node.right as usize;
                // Push higher min_part_idx first so lower min_part_idx pops first
                if sp + 2 <= 64 {
                    if self.nodes[l_idx].min_part_idx <= self.nodes[r_idx].min_part_idx {
                        stack[sp] = r_idx as u32;
                        stack[sp + 1] = l_idx as u32;
                    } else {
                        stack[sp] = l_idx as u32;
                        stack[sp + 1] = r_idx as u32;
                    }
                    sp += 2;
                }
            }
        }

        (blocked_any, blocked_ctx, best_owner)
    }
}

/// Clean ring vertices into an open ring (stripping closing duplicate & consecutive duplicates).
fn parse_clean_ring(ring_xy: &[f64], v_start: usize, v_end: usize) -> Option<Vec<(f64, f64)>> {
    if v_end <= v_start {
        return None;
    }
    let mut pts: Vec<(f64, f64)> = Vec::with_capacity(v_end - v_start);
    for v in v_start..v_end {
        let x = ring_xy[v * 2];
        let y = ring_xy[v * 2 + 1];
        if !x.is_finite() || !y.is_finite() {
            return None;
        }
        if let Some(&(px, py)) = pts.last() {
            if (x - px).abs() == 0.0 && (y - py).abs() == 0.0 {
                continue;
            }
        }
        pts.push((x, y));
    }
    while pts.len() > 1 {
        let first = pts[0];
        let last = *pts.last().unwrap();
        if (first.0 - last.0).abs() == 0.0 && (first.1 - last.1).abs() == 0.0 {
            pts.pop();
        } else {
            break;
        }
    }
    if pts.len() >= 3 {
        Some(pts)
    } else {
        None
    }
}

/// C-ABI: Exact 2.5D Minkowski-sum dual sunlight sweep (post + optional baseline + optional first_blocker).
/// Returns `0` on success, `-1` on invalid arguments/alignment/overlap/panic.
#[no_mangle]
pub extern "C" fn rs_sunlight_25d_dual_sweep(
    n_parts: usize,
    part_ring_offsets: *const u32,
    n_rings_len: usize,
    ring_vert_offsets: *const u32,
    n_verts_len: usize,
    ring_xy: *const f64,
    part_eff_h: *const f64,
    part_owner: *const i32,
    part_is_ctx: *const u8,
    n_pts: usize,
    pt_xy: *const f64,
    pt_owner: *const i32,
    pt_need_blocker: *const u8,
    n_steps: usize,
    step_ux: *const f64,
    step_uy: *const f64,
    need_baseline: u8,
    out_post_unobstructed: *mut i32,
    out_base_unobstructed: *mut i32,
    out_first_blocker: *mut i32,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if n_steps > (i32::MAX as usize) || n_parts > (u32::MAX as usize) / 2 {
            return -1;
        }
        if n_pts == 0 {
            return 0;
        }
        let want_base = need_baseline != 0;
        let want_blk_buf = !out_first_blocker.is_null();

        if pt_xy.is_null()
            || pt_owner.is_null()
            || out_post_unobstructed.is_null()
            || !pt_xy.is_aligned()
            || !pt_owner.is_aligned()
            || !out_post_unobstructed.is_aligned()
        {
            return -1;
        }
        if want_base && (out_base_unobstructed.is_null() || !out_base_unobstructed.is_aligned()) {
            return -1;
        }
        if want_blk_buf && (!out_first_blocker.is_aligned() || pt_need_blocker.is_null()) {
            return -1;
        }
        let Some(pt_f64_len) = n_pts.checked_mul(2).and_then(checked_slice_len::<f64>) else {
            return -1;
        };
        if checked_slice_len::<i32>(n_pts).is_none() {
            return -1;
        }
        let Some(blk_len) = n_steps.checked_mul(n_pts).and_then(checked_slice_len::<i32>) else {
            return -1;
        };
        if n_steps > 0
            && (step_ux.is_null()
                || step_uy.is_null()
                || !step_ux.is_aligned()
                || !step_uy.is_aligned()
                || checked_slice_len::<f64>(n_steps).is_none())
        {
            return -1;
        }

        // Validate output non-overlap against each other and point/step inputs
        if want_base && ptrs_overlap(out_post_unobstructed, n_pts, out_base_unobstructed, n_pts) {
            return -1;
        }
        if want_blk_buf && blk_len > 0 {
            if ptrs_overlap(out_post_unobstructed, n_pts, out_first_blocker, blk_len)
                || (want_base && ptrs_overlap(out_base_unobstructed, n_pts, out_first_blocker, blk_len))
            {
                return -1;
            }
        }
        let check_out_overlap = |ptr: *const u8, bytes: usize| -> bool {
            if bytes == 0 || ptr.is_null() {
                return false;
            }
            let p_bytes = n_pts * std::mem::size_of::<i32>();
            if crate::ranges_overlap(ptr as usize, bytes, out_post_unobstructed as usize, p_bytes) {
                return true;
            }
            if want_base
                && crate::ranges_overlap(
                    ptr as usize,
                    bytes,
                    out_base_unobstructed as usize,
                    p_bytes,
                )
            {
                return true;
            }
            if want_blk_buf && blk_len > 0 {
                let b_bytes = blk_len * std::mem::size_of::<i32>();
                if crate::ranges_overlap(ptr as usize, bytes, out_first_blocker as usize, b_bytes) {
                    return true;
                }
            }
            false
        };

        if check_out_overlap(pt_xy as *const u8, pt_f64_len * 8)
            || check_out_overlap(pt_owner as *const u8, n_pts * 4)
            || (!pt_need_blocker.is_null() && check_out_overlap(pt_need_blocker, n_pts))
            || (n_steps > 0
                && (check_out_overlap(step_ux as *const u8, n_steps * 8)
                    || check_out_overlap(step_uy as *const u8, n_steps * 8)))
        {
            return -1;
        }

        // Fast empty-steps exit
        if n_steps == 0 {
            let post_sl = unsafe { slice::from_raw_parts_mut(out_post_unobstructed, n_pts) };
            post_sl.fill(0);
            if want_base {
                let base_sl = unsafe { slice::from_raw_parts_mut(out_base_unobstructed, n_pts) };
                base_sl.fill(0);
            }
            return 0;
        }

        let (ux_sl, uy_sl) = unsafe {
            (
                slice::from_raw_parts(step_ux, n_steps),
                slice::from_raw_parts(step_uy, n_steps),
            )
        };
        for s in 0..n_steps {
            if !ux_sl[s].is_finite() || !uy_sl[s].is_finite() {
                return -1;
            }
        }

        // Fast empty-parts exit
        if n_parts == 0 {
            let post_sl = unsafe { slice::from_raw_parts_mut(out_post_unobstructed, n_pts) };
            post_sl.fill(n_steps as i32);
            if want_base {
                let base_sl = unsafe { slice::from_raw_parts_mut(out_base_unobstructed, n_pts) };
                base_sl.fill(n_steps as i32);
            }
            if want_blk_buf && blk_len > 0 {
                let blk_sl = unsafe { slice::from_raw_parts_mut(out_first_blocker, blk_len) };
                blk_sl.fill(-1);
            }
            return 0;
        }

        // Validate part buffers
        let Some(p_off_len) = n_parts.checked_add(1).and_then(checked_slice_len::<u32>) else {
            return -1;
        };
        if part_ring_offsets.is_null()
            || part_eff_h.is_null()
            || part_owner.is_null()
            || part_is_ctx.is_null()
            || !part_ring_offsets.is_aligned()
            || !part_eff_h.is_aligned()
            || !part_owner.is_aligned()
            || checked_slice_len::<f64>(n_parts).is_none()
        {
            return -1;
        }
        if check_out_overlap(part_ring_offsets as *const u8, p_off_len * 4)
            || check_out_overlap(part_eff_h as *const u8, n_parts * 8)
            || check_out_overlap(part_owner as *const u8, n_parts * 4)
            || check_out_overlap(part_is_ctx, n_parts)
        {
            return -1;
        }

        let p_ring_off = unsafe { slice::from_raw_parts(part_ring_offsets, p_off_len) };
        if p_ring_off[0] != 0 {
            return -1;
        }
        for p in 0..n_parts {
            if p_ring_off[p] > p_ring_off[p + 1] {
                return -1;
            }
        }
        let n_rings_used = p_ring_off[n_parts] as usize;
        if n_rings_used > n_rings_len {
            return -1;
        }

        let r_vert_off: &[u32] = if n_rings_used > 0 {
            let Some(r_off_len) = n_rings_used.checked_add(1).and_then(checked_slice_len::<u32>) else {
                return -1;
            };
            if n_rings_len
                .checked_add(1)
                .and_then(checked_slice_len::<u32>)
                .is_none()
            {
                return -1;
            }
            if ring_vert_offsets.is_null()
                || !ring_vert_offsets.is_aligned()
                || check_out_overlap(ring_vert_offsets as *const u8, r_off_len * 4)
            {
                return -1;
            }
            let sl = unsafe { slice::from_raw_parts(ring_vert_offsets, r_off_len) };
            if sl[0] != 0 {
                return -1;
            }
            for r in 0..n_rings_used {
                if sl[r] > sl[r + 1] {
                    return -1;
                }
            }
            sl
        } else {
            &[]
        };

        let n_verts_used = if n_rings_used > 0 {
            r_vert_off[n_rings_used] as usize
        } else {
            0
        };
        if n_verts_used > n_verts_len {
            return -1;
        }
        let ring_xy_sl: &[f64] = if n_verts_used > 0 {
            let Some(v_total_f64) = n_verts_len.checked_mul(2).and_then(checked_slice_len::<f64>) else {
                return -1;
            };
            let v_used_f64 = n_verts_used * 2;
            if ring_xy.is_null()
                || !ring_xy.is_aligned()
                || check_out_overlap(ring_xy as *const u8, v_total_f64 * 8)
            {
                return -1;
            }
            unsafe { slice::from_raw_parts(ring_xy, v_used_f64) }
        } else {
            &[]
        };

        let (eff_h_sl, p_owner_sl, p_ctx_sl) = unsafe {
            (
                slice::from_raw_parts(part_eff_h, n_parts),
                slice::from_raw_parts(part_owner, n_parts),
                slice::from_raw_parts(part_is_ctx, n_parts),
            )
        };
        for &h in eff_h_sl {
            if !h.is_finite() || h < 0.0 {
                return -1;
            }
        }
        if want_blk_buf {
            for &own in p_owner_sl {
                if own < 0 {
                    return -1;
                }
            }
        }
        let (pt_xy_sl, pt_owner_sl) = unsafe {
            (
                slice::from_raw_parts(pt_xy, pt_f64_len),
                slice::from_raw_parts(pt_owner, n_pts),
            )
        };
        let pt_need_blk_sl: &[u8] = if want_blk_buf {
            unsafe { slice::from_raw_parts(pt_need_blocker, n_pts) }
        } else {
            &[]
        };

        // Parse building parts into cleaned open-ring polygons
        let mut parts: Vec<Part2D> = Vec::with_capacity(n_parts);
        for p in 0..n_parts {
            let eff_h = eff_h_sl[p];
            let r0 = p_ring_off[p] as usize;
            let r1 = p_ring_off[p + 1] as usize;
            if r1 <= r0 {
                continue;
            }
            let ext_v0 = r_vert_off[r0] as usize;
            let ext_v1 = r_vert_off[r0 + 1] as usize;
            let Some(ext_ring) = parse_clean_ring(ring_xy_sl, ext_v0, ext_v1) else {
                continue;
            };
            let mut bminx = f64::INFINITY;
            let mut bminy = f64::INFINITY;
            let mut bmaxx = f64::NEG_INFINITY;
            let mut bmaxy = f64::NEG_INFINITY;
            for &(x, y) in &ext_ring {
                if x < bminx {
                    bminx = x;
                }
                if x > bmaxx {
                    bmaxx = x;
                }
                if y < bminy {
                    bminy = y;
                }
                if y > bmaxy {
                    bmaxy = y;
                }
            }
            let mut rings = Vec::with_capacity(r1 - r0);
            rings.push(ext_ring);
            for r in (r0 + 1)..r1 {
                let hv0 = r_vert_off[r] as usize;
                let hv1 = r_vert_off[r + 1] as usize;
                if let Some(hole) = parse_clean_ring(ring_xy_sl, hv0, hv1) {
                    rings.push(hole);
                }
            }
            parts.push(Part2D {
                orig_idx: p,
                owner: p_owner_sl[p],
                is_ctx: p_ctx_sl[p] != 0,
                eff_h,
                bminx,
                bminy,
                bmaxx,
                bmaxy,
                cx: 0.5 * (bminx + bmaxx),
                cy: 0.5 * (bminy + bmaxy),
                rings,
            });
        }

        let bvh = Bvh2D::build(parts);
        let post_sl = unsafe { slice::from_raw_parts_mut(out_post_unobstructed, n_pts) };
        post_sl.fill(0);
        let mut base_sl_opt: Option<&mut [i32]> = if want_base {
            let sl = unsafe { slice::from_raw_parts_mut(out_base_unobstructed, n_pts) };
            sl.fill(0);
            Some(sl)
        } else {
            None
        };
        let mut blk_sl_opt: Option<&mut [i32]> = if want_blk_buf {
            Some(unsafe { slice::from_raw_parts_mut(out_first_blocker, blk_len) })
        } else {
            None
        };

        if bvh.nodes.is_empty() {
            post_sl.fill(n_steps as i32);
            if let Some(base_sl) = base_sl_opt.as_deref_mut() {
                base_sl.fill(n_steps as i32);
            }
            if let Some(blk_sl) = blk_sl_opt.as_deref_mut() {
                blk_sl.fill(-1);
            }
            return 0;
        }

        let bvh_ref = &bvh;
        let total_work = n_steps.saturating_mul(n_pts);

        if n_steps >= 2 && total_work >= 1024 {
            // Parallelize across solar steps: each thread owns a disjoint contiguous block of
            // `out_first_blocker` rows and accumulates local `(post, base)` counts.
            let n_threads = thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or(4)
                .min(16)
                .min(n_steps);
            let step_chunk = n_steps.div_ceil(n_threads);

            let partials: Vec<(Vec<i32>, Vec<i32>)> = thread::scope(|scope| {
                let mut handles = Vec::new();
                let mut local_res = Vec::new();
                let mut blk_rem = blk_sl_opt.take();

                let mut s0 = 0usize;
                while s0 < n_steps {
                    let take = step_chunk.min(n_steps - s0);
                    let s1 = s0 + take;
                    let blk_slice: Option<&mut [i32]> = blk_rem.take().map(|sl| {
                        let (head, tail) = sl.split_at_mut(take * n_pts);
                        blk_rem = Some(tail);
                        head
                    });
                    let ux_sub = &ux_sl[s0..s1];
                    let uy_sub = &uy_sl[s0..s1];

                    let run_steps = move || {
                        let mut p_cnt = vec![0i32; n_pts];
                        let mut b_cnt = if want_base { vec![0i32; n_pts] } else { Vec::new() };
                        let mut blk_opt = blk_slice;
                        for local_s in 0..take {
                            let ux = ux_sub[local_s];
                            let uy = uy_sub[local_s];
                            let row_off = local_s * n_pts;
                            for i in 0..n_pts {
                                let qx = pt_xy_sl[i * 2];
                                let qy = pt_xy_sl[i * 2 + 1];
                                let need_k = want_blk_buf && pt_need_blk_sl[i] != 0;
                                let (b_any, b_ctx, blk_own) = bvh_ref.query_point(
                                    qx,
                                    qy,
                                    pt_owner_sl[i],
                                    ux,
                                    uy,
                                    want_base,
                                    need_k,
                                );
                                if !b_any {
                                    p_cnt[i] += 1;
                                }
                                if want_base && !b_ctx {
                                    b_cnt[i] += 1;
                                }
                                if let Some(ref mut blk_buf) = blk_opt {
                                    blk_buf[row_off + i] = if need_k { blk_own } else { -1 };
                                }
                            }
                        }
                        (p_cnt, b_cnt)
                    };

                    handles.push(scope.spawn(run_steps));
                    s0 = s1;
                }
                for jh in handles {
                    local_res.push(jh.join().expect("sunlight step worker failed"));
                }
                local_res
            });

            for (p_cnt, b_cnt) in partials {
                for i in 0..n_pts {
                    post_sl[i] += p_cnt[i];
                }
                if let Some(base_sl) = base_sl_opt.as_deref_mut() {
                    for i in 0..n_pts {
                        base_sl[i] += b_cnt[i];
                    }
                }
            }
        } else if n_steps == 1 && n_pts >= 256 {
            // Single-step, many-points parallelization across contiguous slices of `n_pts`
            let ux = ux_sl[0];
            let uy = uy_sl[0];
            let n_threads = thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or(4)
                .min(16)
                .min(n_pts);
            let pt_chunk = n_pts.div_ceil(n_threads);

            thread::scope(|scope| {
                let mut handles = Vec::new();
                let mut base_rem = base_sl_opt.take();
                let mut blk_rem = blk_sl_opt.take();
                for (c_idx, post_chunk) in post_sl.chunks_mut(pt_chunk).enumerate() {
                    let start = c_idx * pt_chunk;
                    let len = post_chunk.len();
                    let base_chunk = base_rem.take().map(|sl| {
                        let (h, t) = sl.split_at_mut(len);
                        base_rem = Some(t);
                        h
                    });
                    let blk_chunk = blk_rem.take().map(|sl| {
                        let (h, t) = sl.split_at_mut(len);
                        blk_rem = Some(t);
                        h
                    });
                    handles.push(scope.spawn(move || {
                        let mut b_opt = base_chunk;
                        let mut k_opt = blk_chunk;
                        for j in 0..len {
                            let i = start + j;
                            let qx = pt_xy_sl[i * 2];
                            let qy = pt_xy_sl[i * 2 + 1];
                            let need_k = want_blk_buf && pt_need_blk_sl[i] != 0;
                            let (b_any, b_ctx, blk_own) = bvh_ref.query_point(
                                qx,
                                qy,
                                pt_owner_sl[i],
                                ux,
                                uy,
                                want_base,
                                need_k,
                            );
                            post_chunk[j] = i32::from(!b_any);
                            if let Some(ref mut b_sl) = b_opt {
                                b_sl[j] = i32::from(!b_ctx);
                            }
                            if let Some(ref mut k_sl) = k_opt {
                                k_sl[j] = if need_k { blk_own } else { -1 };
                            }
                        }
                    }));
                }
                for h in handles {
                    h.join().expect("sunlight point worker failed");
                }
            });
        } else {
            // Single-threaded fast path
            for s in 0..n_steps {
                let ux = ux_sl[s];
                let uy = uy_sl[s];
                let row_off = s * n_pts;
                for i in 0..n_pts {
                    let qx = pt_xy_sl[i * 2];
                    let qy = pt_xy_sl[i * 2 + 1];
                    let need_k = want_blk_buf && pt_need_blk_sl[i] != 0;
                    let (b_any, b_ctx, blk_own) = bvh_ref.query_point(
                        qx,
                        qy,
                        pt_owner_sl[i],
                        ux,
                        uy,
                        want_base,
                        need_k,
                    );
                    if !b_any {
                        post_sl[i] += 1;
                    }
                    if let Some(base_sl) = base_sl_opt.as_deref_mut() {
                        if !b_ctx {
                            base_sl[i] += 1;
                        }
                    }
                    if let Some(blk_sl) = blk_sl_opt.as_deref_mut() {
                        blk_sl[row_off + i] = if need_k { blk_own } else { -1 };
                    }
                }
            }
        }

        0
    }))
    .unwrap_or(-1)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_box_tris(x0: f64, y0: f64, z0: f64, x1: f64, y1: f64, z1: f64) -> Vec<f64> {
        let v = [
            [x0, y0, z0], // 0
            [x1, y0, z0], // 1
            [x1, y1, z0], // 2
            [x0, y1, z0], // 3
            [x0, y0, z1], // 4
            [x1, y0, z1], // 5
            [x1, y1, z1], // 6
            [x0, y1, z1], // 7
        ];
        let faces = [
            (0, 1, 2), (0, 2, 3), // bottom
            (4, 5, 6), (4, 6, 7), // top
            (0, 1, 5), (0, 5, 4), // south
            (2, 3, 7), (2, 7, 6), // north
            (1, 2, 6), (1, 6, 5), // east
            (3, 0, 4), (3, 4, 7), // west
        ];
        let mut out = Vec::with_capacity(faces.len() * 9);
        for (a, b, c) in faces {
            out.extend_from_slice(&v[a]);
            out.extend_from_slice(&v[b]);
            out.extend_from_slice(&v[c]);
        }
        out
    }

    #[test]
    fn test_raycast_bvh_matches_bruteforce_first_hit_and_any_parallel() {
        // Build 30 boxes (360 triangles) + 1 degenerate + 1 NaN triangle
        let mut tris = Vec::new();
        for ix in 0..6 {
            for iy in 0..5 {
                let x0 = (ix as f64) * 15.0;
                let y0 = (iy as f64) * 15.0;
                let h = 10.0 + ((ix * 7 + iy * 3) % 25) as f64;
                tris.extend(make_box_tris(x0, y0, 0.0, x0 + 8.0, y0 + 8.0, h));
            }
        }
        // Append degenerate & NaN triangles to ensure safe skipping
        tris.extend_from_slice(&[1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 2.0, 2.0, 2.0]);
        tris.extend_from_slice(&[f64::NAN, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0]);
        let n_tris = tris.len() / 9;

        // 600 rays (triggers multi-threaded >= 512 path!)
        let n_rays = 600usize;
        let mut origins = Vec::with_capacity(n_rays * 3);
        let mut dirs = Vec::with_capacity(n_rays * 3);
        for i in 0..n_rays {
            let fi = i as f64;
            origins.extend_from_slice(&[
                (fi * 0.37).sin() * 40.0 + 40.0,
                -20.0 + (fi % 17.0) * 5.0,
                1.5 + (fi % 11.0) * 2.0,
            ]);
            let dx = (fi * 0.13).cos() * 0.4;
            let dy = 0.85;
            let dz = 0.1 + (fi % 5.0) * 0.08;
            let norm = (dx * dx + dy * dy + dz * dz).sqrt();
            dirs.extend_from_slice(&[dx / norm, dy / norm, dz / norm]);
        }

        let max_t = 1e6;
        let mut out_any = vec![0u8; n_rays];
        let mut out_hit = vec![0u8; n_rays];
        let mut out_t = vec![0.0f64; n_rays];

        assert_eq!(
            rs_raycast_triangles_any(
                origins.as_ptr(),
                dirs.as_ptr(),
                n_rays,
                tris.as_ptr(),
                n_tris,
                max_t,
                out_any.as_mut_ptr(),
            ),
            0
        );
        assert_eq!(
            rs_raycast_triangles_first_hit(
                origins.as_ptr(),
                dirs.as_ptr(),
                n_rays,
                tris.as_ptr(),
                n_tris,
                max_t,
                out_hit.as_mut_ptr(),
                out_t.as_mut_ptr(),
            ),
            0
        );

        // Compare EVERY ray against direct brute-force Möller-Trumbore
        let mut hit_count = 0usize;
        for r in 0..n_rays {
            let ro = [origins[r * 3], origins[r * 3 + 1], origins[r * 3 + 2]];
            let rd = [dirs[r * 3], dirs[r * 3 + 1], dirs[r * 3 + 2]];
            let mut bf_t = f64::INFINITY;
            for t_idx in 0..n_tris {
                let b = t_idx * 9;
                let v0 = [tris[b], tris[b + 1], tris[b + 2]];
                let v1 = [tris[b + 3], tris[b + 4], tris[b + 5]];
                let v2 = [tris[b + 6], tris[b + 7], tris[b + 8]];
                if !(v0[0].is_finite() && v1[0].is_finite() && v2[0].is_finite()) {
                    continue;
                }
                let tri = Tri3 {
                    v0,
                    e1: sub3(v1, v0),
                    e2: sub3(v2, v0),
                    bmin: [0.0; 3],
                    bmax: [0.0; 3],
                    centroid: [0.0; 3],
                };
                if let Some(t) = Bvh3::intersect_tri(ro, rd, &tri, max_t) {
                    if t < bf_t {
                        bf_t = t;
                    }
                }
            }
            let bf_hit = u8::from(bf_t.is_finite());
            if bf_hit == 1 {
                hit_count += 1;
            }
            assert_eq!(out_any[r], bf_hit, "any-hit mismatch on ray {r}");
            assert_eq!(out_hit[r], bf_hit, "first-hit mismatch on ray {r}");
            if bf_hit == 1 {
                assert!(
                    (out_t[r] - bf_t).abs() < 1e-10,
                    "min_t mismatch on ray {r}: got {}, expected {}",
                    out_t[r],
                    bf_t
                );
            } else {
                assert!(out_t[r].is_infinite());
            }
        }
        assert!(hit_count > 50, "expected substantial hits, got {hit_count}");
    }

    #[test]
    fn test_raycast_empty_tris_and_grazing_axis_aligned_plane() {
        let ro = [0.0, 0.0, 5.0];
        let rd = [1.0, 0.0, 0.0];
        let mut hit = [9u8; 1];
        let mut min_t = [0.0f64; 1];
        // n_tris == 0 with null tris pointer must cleanly output miss
        assert_eq!(
            rs_raycast_triangles_first_hit(
                ro.as_ptr(),
                rd.as_ptr(),
                1,
                std::ptr::null(),
                0,
                100.0,
                hit.as_mut_ptr(),
                min_t.as_mut_ptr(),
            ),
            0
        );
        assert_eq!(hit[0], 0);
        assert!(min_t[0].is_infinite());

        // Axis-aligned wall in plane x = 10.0 (zero X thickness!) with rd = (1, 0, 0)
        let wall = [
            10.0, -5.0, 0.0,
            10.0, 5.0, 0.0,
            10.0, 5.0, 10.0,
        ];
        assert_eq!(
            rs_raycast_triangles_first_hit(
                ro.as_ptr(),
                rd.as_ptr(),
                1,
                wall.as_ptr(),
                1,
                100.0,
                hit.as_mut_ptr(),
                min_t.as_mut_ptr(),
            ),
            0
        );
        assert_eq!(hit[0], 1);
        assert!((min_t[0] - 10.0).abs() < 1e-12);
    }

    #[test]
    fn test_sunlight_25d_minkowski_courtyard_hole_and_dual_baseline_blocker() {
        // Part 0 (owner=10, proposed, is_ctx=0): hollow courtyard [0,20]x[0,20] with hole [6,14]x[6,14], eff_h=10
        // Part 1 (owner=20, context, is_ctx=1): solid box [30,40]x[0,10], eff_h=20
        let part_ring_offsets: [u32; 3] = [0, 2, 3];
        let ring_vert_offsets: [u32; 4] = [0, 5, 10, 14]; // closed rings for part 0, open ring for part 1
        let ring_xy: Vec<f64> = vec![
            // Ring 0 (part 0 exterior, closed)
            0.0, 0.0, 20.0, 0.0, 20.0, 20.0, 0.0, 20.0, 0.0, 0.0,
            // Ring 1 (part 0 hole, closed)
            6.0, 6.0, 14.0, 6.0, 14.0, 14.0, 6.0, 14.0, 6.0, 6.0,
            // Ring 2 (part 1 exterior, open)
            30.0, 0.0, 40.0, 0.0, 40.0, 10.0, 30.0, 10.0,
        ];
        let part_eff_h = [10.0, 20.0];
        let part_owner = [10i32, 20i32];
        let part_is_ctx = [0u8, 1u8];

        // 4 test points:
        // Pt 0 (owner=99): (10.0, 10.0) center of courtyard hole!
        //   Step 0 (ux=0, uy=0.2 -> dy=2.0): q-v=(10,8) stays strictly inside hole [6,14] -> UNOBSTRUCTED!
        //   Step 1 (ux=0, uy=1.0 -> dy=10.0): q-v=(10,0) crosses south wall of courtyard -> BLOCKED by part 0 (owner 10)!
        // Pt 1 (owner=10): (10.0, 25.0) self-owned by part 0 -> MUST ignore part 0 -> UNOBSTRUCTED in both steps!
        // Pt 2 (owner=99): (35.0, 25.0) north of part 1 (eff_h=20):
        //   Step 0 (uy=0.2 -> dy=4.0 -> shadow y in [0,14]): UNOBSTRUCTED!
        //   Step 1 (uy=1.0 -> dy=20.0 -> shadow y in [0,30]): BLOCKED by ctx part 1 (owner 20) in BOTH post & baseline!
        // Pt 3 (owner=99): (10.0, 25.0) north of part 0 (eff_h=10):
        //   Step 0 (dy=2 -> shadow y in [0,22]): UNOBSTRUCTED!
        //   Step 1 (dy=10 -> shadow y in [0,30]): BLOCKED by proposed part 0 in post, UNOBSTRUCTED in baseline!
        let pt_xy = [10.0, 10.0, 10.0, 25.0, 35.0, 25.0, 10.0, 25.0];
        let pt_owner = [99i32, 10, 99, 99];
        let pt_need_blk = [1u8, 1, 1, 0];
        let step_ux = [0.0, 0.0];
        let step_uy = [0.2, 1.0];

        let mut out_post = [0i32; 4];
        let mut out_base = [0i32; 4];
        let mut out_blk = [0i32; 8];

        let rc = rs_sunlight_25d_dual_sweep(
            2,
            part_ring_offsets.as_ptr(),
            3,
            ring_vert_offsets.as_ptr(),
            14,
            ring_xy.as_ptr(),
            part_eff_h.as_ptr(),
            part_owner.as_ptr(),
            part_is_ctx.as_ptr(),
            4,
            pt_xy.as_ptr(),
            pt_owner.as_ptr(),
            pt_need_blk.as_ptr(),
            2,
            step_ux.as_ptr(),
            step_uy.as_ptr(),
            1,
            out_post.as_mut_ptr(),
            out_base.as_mut_ptr(),
            out_blk.as_mut_ptr(),
        );
        assert_eq!(rc, 0);

        assert_eq!(out_post, [1, 2, 1, 1]);
        assert_eq!(out_base, [2, 2, 1, 2]);
        // Step 0: none blocked
        assert_eq!(&out_blk[0..4], &[-1, -1, -1, -1]);
        // Step 1: pt 0 blocked by owner 10, pt 1 self-ignored (-1), pt 2 blocked by owner 20, pt 3 need_blk=0 (-1)
        assert_eq!(&out_blk[4..8], &[10, -1, 20, -1]);
    }

    #[test]
    fn test_sunlight_25d_parallel_matches_serial_and_deterministic_first_blocker() {
        // Two overlapping parts at identical footprint: part 0 (owner 101) and part 1 (owner 202).
        // `first_blocker` MUST deterministically report owner 101 (smallest part index)!
        let part_ring_offsets: [u32; 3] = [0, 1, 2];
        let ring_vert_offsets: [u32; 3] = [0, 4, 8];
        let ring_xy: Vec<f64> = vec![
            0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0,
            0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0,
        ];
        let part_eff_h = [15.0, 15.0];
        let part_owner = [101i32, 202i32];
        let part_is_ctx = [0u8, 1u8];

        // 32 points x 40 steps = 1280 work items -> triggers parallel step path!
        let n_pts = 32usize;
        let n_steps = 40usize;
        let mut pt_xy = Vec::with_capacity(n_pts * 2);
        for i in 0..n_pts {
            pt_xy.push(5.0);
            pt_xy.push(11.0 + (i as f64) * 0.5);
        }
        let pt_owner = vec![999i32; n_pts];
        let pt_need_blk = vec![1u8; n_pts];
        let step_ux = vec![0.0; n_steps];
        let step_uy: Vec<f64> = (0..n_steps).map(|s| 0.05 * (s as f64 + 1.0)).collect();

        let mut out_post = vec![0i32; n_pts];
        let mut out_base = vec![0i32; n_pts];
        let mut out_blk = vec![0i32; n_steps * n_pts];

        let rc = rs_sunlight_25d_dual_sweep(
            2,
            part_ring_offsets.as_ptr(),
            2,
            ring_vert_offsets.as_ptr(),
            8,
            ring_xy.as_ptr(),
            part_eff_h.as_ptr(),
            part_owner.as_ptr(),
            part_is_ctx.as_ptr(),
            n_pts,
            pt_xy.as_ptr(),
            pt_owner.as_ptr(),
            pt_need_blk.as_ptr(),
            n_steps,
            step_ux.as_ptr(),
            step_uy.as_ptr(),
            1,
            out_post.as_mut_ptr(),
            out_base.as_mut_ptr(),
            out_blk.as_mut_ptr(),
        );
        assert_eq!(rc, 0);
        // Since part 0 and part 1 have identical shadow and part 1 is ctx, post == base for all pts,
        // and whenever blocked, first_blocker MUST be 101 (part 0's owner)!
        assert_eq!(out_post, out_base);
        for s in 0..n_steps {
            let max_y = 10.0 + 15.0 * step_uy[s];
            for i in 0..n_pts {
                let qy = pt_xy[i * 2 + 1];
                let expected = if qy <= max_y + 1e-9 { 101 } else { -1 };
                assert_eq!(out_blk[s * n_pts + i], expected, "step {s}, pt {i}");
            }
        }
    }

    #[test]
    fn test_sunlight_25d_concave_l_shape_zero_eff_h_and_single_step_parallel() {
        // Concave L-shaped building: [0,20]x[0,20] minus upper-right notch [10,20]x[10,20]
        // Plus a zero-height footprint part [50,60]x[0,10] (eff_h = 0.0 -> still covers its own base!)
        let part_ring_offsets: [u32; 3] = [0, 1, 2];
        let ring_vert_offsets: [u32; 3] = [0, 6, 10];
        let ring_xy: Vec<f64> = vec![
            // L-shape exterior
            0.0, 0.0, 20.0, 0.0, 20.0, 10.0, 10.0, 10.0, 10.0, 20.0, 0.0, 20.0,
            // Zero-height square
            50.0, 0.0, 60.0, 0.0, 60.0, 10.0, 50.0, 10.0,
        ];
        let part_eff_h = [10.0, 0.0];
        let part_owner = [1i32, 2i32];
        let part_is_ctx = [1u8, 1u8];

        // 300 points in 1 step -> triggers single-step parallel (`n_steps == 1 && n_pts >= 256`)
        // with null `out_base_unobstructed` and null `out_first_blocker` (need_baseline = 0).
        // Shadow direction: ux = 0.0, uy = 0.3 -> L-shape dy = 3.0.
        //   At x=15.0: L-shape extends up to y=10.0 -> shadow covers y in [0, 13.0]; notch at (15.0, 16.0) is UNOBSTRUCTED!
        //   At (55.0, 5.0): inside zero-height square -> BLOCKED even though eff_h == 0!
        //   At (55.0, 10.0 + 1e-10): within 1e-9 boundary tolerance of square -> BLOCKED!
        //   At (55.0, 11.0): outside zero-height square -> UNOBSTRUCTED!
        let n_pts = 300usize;
        let mut pt_xy = vec![0.0f64; n_pts * 2];
        pt_xy[0] = 15.0;
        pt_xy[1] = 16.0; // in concave notch above swept lower arm (y > 13) -> unobstructed
        pt_xy[2] = 15.0;
        pt_xy[3] = 12.5; // swept over by lower arm -> blocked
        pt_xy[4] = 55.0;
        pt_xy[5] = 5.0; // inside eff_h=0 footprint -> blocked
        pt_xy[6] = 55.0;
        pt_xy[7] = 10.0 + 1e-10; // boundary-inclusive within 1e-9 -> blocked
        pt_xy[8] = 55.0;
        pt_xy[9] = 11.0; // outside eff_h=0 footprint -> unobstructed
        for i in 5..n_pts {
            pt_xy[i * 2] = 100.0 + (i as f64);
            pt_xy[i * 2 + 1] = 100.0;
        }
        let pt_owner = vec![99i32; n_pts];
        let step_ux = [0.0];
        let step_uy = [0.3];
        let mut out_post = vec![-1i32; n_pts];

        let rc = rs_sunlight_25d_dual_sweep(
            2,
            part_ring_offsets.as_ptr(),
            2,
            ring_vert_offsets.as_ptr(),
            10,
            ring_xy.as_ptr(),
            part_eff_h.as_ptr(),
            part_owner.as_ptr(),
            part_is_ctx.as_ptr(),
            n_pts,
            pt_xy.as_ptr(),
            pt_owner.as_ptr(),
            std::ptr::null(),
            1,
            step_ux.as_ptr(),
            step_uy.as_ptr(),
            0,
            out_post.as_mut_ptr(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        );
        assert_eq!(rc, 0);
        assert_eq!(out_post[0], 1);
        assert_eq!(out_post[1], 0);
        assert_eq!(out_post[2], 0);
        assert_eq!(out_post[3], 0);
        assert_eq!(out_post[4], 1);
        assert!(out_post[5..].iter().all(|&v| v == 1));
    }

    #[test]
    fn test_sunlight_ffi_rejects_invalid_args() {
        let ro = [0.0, 0.0, 0.0];
        let rd = [1.0, 0.0, 0.0];
        let mut hit = [0u8; 1];
        // NaN max_t
        assert_eq!(
            rs_raycast_triangles_any(
                ro.as_ptr(),
                rd.as_ptr(),
                1,
                std::ptr::null(),
                0,
                f64::NAN,
                hit.as_mut_ptr(),
            ),
            -1
        );
        // Non-finite solar step in 2.5D sweep
        let pt_xy = [0.0, 0.0];
        let pt_own = [0i32];
        let ux = [f64::NAN];
        let uy = [1.0];
        let mut out_p = [0i32; 1];
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                0,
                std::ptr::null(),
                0,
                std::ptr::null(),
                0,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                1,
                pt_xy.as_ptr(),
                pt_own.as_ptr(),
                std::ptr::null(),
                1,
                ux.as_ptr(),
                uy.as_ptr(),
                0,
                out_p.as_mut_ptr(),
                std::ptr::null_mut(),
                std::ptr::null_mut(),
            ),
            -1
        );
    }

    #[test]
    fn test_sunlight_adversarial_b1_i2_minor2_hardening() {
        let pro_ok: [u32; 2] = [0, 1];
        let rvo_ok: [u32; 2] = [0, 4];
        let rxy_ok: [f64; 8] = [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0];
        let eff_h_ok = [10.0f64];
        let owner_ok = [1i32];
        let is_ctx_ok = [0u8];
        let pt_xy = [5.0, 12.0];
        let pt_own = [99i32];
        let pt_nb = [1u8];
        let ux = [0.0];
        let uy = [1.0];
        let mut out_p = [0i32; 1];
        let mut out_blk = [0i32; 1];

        // 1. B1: part_ring_offsets[0] != 0 -> -1
        let pro_bad0: [u32; 2] = [1, 1];
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                1, pro_bad0.as_ptr(), 1, rvo_ok.as_ptr(), 4, rxy_ok.as_ptr(),
                eff_h_ok.as_ptr(), owner_ok.as_ptr(), is_ctx_ok.as_ptr(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), std::ptr::null(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
            ),
            -1
        );

        // 2. B1: part_ring_offsets[n_parts] > n_rings_len -> -1
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                1, pro_ok.as_ptr(), 0, rvo_ok.as_ptr(), 4, rxy_ok.as_ptr(),
                eff_h_ok.as_ptr(), owner_ok.as_ptr(), is_ctx_ok.as_ptr(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), std::ptr::null(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
            ),
            -1
        );

        // 3. B1: ring_vert_offsets[0] != 0 -> -1
        let rvo_bad0: [u32; 2] = [1, 4];
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                1, pro_ok.as_ptr(), 1, rvo_bad0.as_ptr(), 4, rxy_ok.as_ptr(),
                eff_h_ok.as_ptr(), owner_ok.as_ptr(), is_ctx_ok.as_ptr(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), std::ptr::null(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
            ),
            -1
        );

        // 4. B1: ring_vert_offsets[n_rings_used] > n_verts_len -> -1
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                1, pro_ok.as_ptr(), 1, rvo_ok.as_ptr(), 3, rxy_ok.as_ptr(),
                eff_h_ok.as_ptr(), owner_ok.as_ptr(), is_ctx_ok.as_ptr(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), std::ptr::null(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
            ),
            -1
        );

        // 5. I2: negative part_eff_h -> -1
        let eff_h_neg = [-0.5f64];
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                1, pro_ok.as_ptr(), 1, rvo_ok.as_ptr(), 4, rxy_ok.as_ptr(),
                eff_h_neg.as_ptr(), owner_ok.as_ptr(), is_ctx_ok.as_ptr(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), std::ptr::null(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
            ),
            -1
        );

        // 6. I2: NaN part_eff_h -> -1 (must reject, NOT silently skip)
        let eff_h_nan = [f64::NAN];
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                1, pro_ok.as_ptr(), 1, rvo_ok.as_ptr(), 4, rxy_ok.as_ptr(),
                eff_h_nan.as_ptr(), owner_ok.as_ptr(), is_ctx_ok.as_ptr(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), std::ptr::null(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
            ),
            -1
        );

        // 7. Minor 2: negative part_owner when out_first_blocker is non-null -> -1
        let owner_neg = [-1i32];
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                1, pro_ok.as_ptr(), 1, rvo_ok.as_ptr(), 4, rxy_ok.as_ptr(),
                eff_h_ok.as_ptr(), owner_neg.as_ptr(), is_ctx_ok.as_ptr(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), pt_nb.as_ptr(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), out_blk.as_mut_ptr(),
            ),
            -1
        );

        // 8. Minor 2: n_tris > u32::MAX / 2 and n_parts > u32::MAX / 2 -> -1
        let too_many = (u32::MAX as usize) / 2 + 1;
        let ro = [0.0, 0.0, 0.0];
        let rd = [1.0, 0.0, 0.0];
        let mut hit = [0u8; 1];
        let mut min_t = [0.0f64; 1];
        assert_eq!(
            rs_raycast_triangles_any(
                ro.as_ptr(), rd.as_ptr(), 1, std::ptr::null(), too_many, 100.0, hit.as_mut_ptr()
            ),
            -1
        );
        assert_eq!(
            rs_raycast_triangles_first_hit(
                ro.as_ptr(), rd.as_ptr(), 1, std::ptr::null(), too_many, 100.0,
                hit.as_mut_ptr(), min_t.as_mut_ptr()
            ),
            -1
        );
        assert_eq!(
            rs_sunlight_25d_dual_sweep(
                too_many, std::ptr::null(), 0, std::ptr::null(), 0, std::ptr::null(),
                std::ptr::null(), std::ptr::null(), std::ptr::null(),
                1, pt_xy.as_ptr(), pt_own.as_ptr(), std::ptr::null(),
                1, ux.as_ptr(), uy.as_ptr(), 0,
                out_p.as_mut_ptr(), std::ptr::null_mut(), std::ptr::null_mut(),
            ),
            -1
        );
    }
}

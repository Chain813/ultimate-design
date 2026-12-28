//! P0 Hydrology Acceleration Kernels (pure `std`, zero dependencies).
//!
//! Exports:
//!   1. `rs_priority_flood_pond_depth` — Exact Barnes Priority-Flood depression filling.
//!   2. `rs_d8_flow_routing` — Exact D8 steepest-descent routing + topological flow accumulation.

use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;

use crate::{checked_slice_len, ptrs_overlap, OrderedF64};

/// Exact `_D8_OFFSETS` order from `desktop/backend/harness_engineering/spatial_fields.py`.
const D8_OFFSETS: [(isize, isize); 8] = [
    (-1, 0),
    (-1, 1),
    (0, 1),
    (1, 1),
    (1, 0),
    (1, -1),
    (0, -1),
    (-1, -1),
];

/// Safe internal Barnes Priority-Flood depression filling matching `_priority_flood_pond_depth`.
pub fn priority_flood_pond_depth_safe(
    z: &[f64],
    valid_mask: &[u8],
    nrows: usize,
    ncols: usize,
    out_pond: &mut [f64],
) {
    let total = nrows * ncols;
    if total == 0 {
        return;
    }

    let mut filled = vec![f64::NAN; total];
    let mut visited = vec![0u8; total];
    let mut heap: BinaryHeap<Reverse<(OrderedF64, usize, usize)>> = BinaryHeap::new();

    for r in 0..nrows {
        let row_off = r * ncols;
        for c in 0..ncols {
            let idx = row_off + c;
            if valid_mask[idx] == 0 {
                continue;
            }
            let mut on_border = r == 0 || r + 1 == nrows || c == 0 || c + 1 == ncols;
            if !on_border {
                for &(dr, dc) in &D8_OFFSETS {
                    let nr = (r as isize + dr) as usize;
                    let nc = (c as isize + dc) as usize;
                    if valid_mask[nr * ncols + nc] == 0 {
                        on_border = true;
                        break;
                    }
                }
            }
            if on_border {
                let elev = z[idx];
                filled[idx] = elev;
                visited[idx] = 1;
                heap.push(Reverse((OrderedF64::new(elev), r, c)));
            }
        }
    }

    let nrows_i = nrows as isize;
    let ncols_i = ncols as isize;
    while let Some(Reverse((OrderedF64(elev), r, c))) = heap.pop() {
        let ri = r as isize;
        let ci = c as isize;
        for &(dr, dc) in &D8_OFFSETS {
            let nr_i = ri + dr;
            let nc_i = ci + dc;
            if nr_i < 0 || nr_i >= nrows_i || nc_i < 0 || nc_i >= ncols_i {
                continue;
            }
            let nr = nr_i as usize;
            let nc = nc_i as usize;
            let nidx = nr * ncols + nc;
            if valid_mask[nidx] != 0 && visited[nidx] == 0 {
                visited[nidx] = 1;
                let zn = z[nidx];
                // Matches Python `max(float(z[nr, nc]), elev)`
                let n_elev = if elev > zn { elev } else { zn };
                filled[nidx] = n_elev;
                heap.push(Reverse((OrderedF64::new(n_elev), nr, nc)));
            }
        }
    }

    for i in 0..total {
        let f = filled[i];
        let zi = z[i];
        out_pond[i] = if valid_mask[i] != 0 && f.is_finite() && zi.is_finite() {
            let diff = f - zi;
            if diff > 0.0 {
                diff
            } else {
                0.0
            }
        } else {
            0.0
        };
    }
}

/// Safe internal D8 steepest-descent flow routing and topological flow accumulation.
pub fn d8_flow_routing_safe(
    z: &[f64],
    finite_mask: &[u8],
    parcel_mask: &[u8],
    nrows: usize,
    ncols: usize,
    dx: f64,
    dy: f64,
    out_rec_r: &mut [i32],
    out_rec_c: &mut [i32],
    out_flow_acc: &mut [f64],
) {
    let total = nrows * ncols;
    if total == 0 {
        return;
    }

    let mut step_dists = [0.0f64; 8];
    for (k, &(dr, dc)) in D8_OFFSETS.iter().enumerate() {
        step_dists[k] = ((dr as f64) * dy).hypot((dc as f64) * dx);
    }

    let nrows_i = nrows as isize;
    let ncols_i = ncols as isize;

    for r in 0..nrows {
        let row_off = r * ncols;
        let ri = r as isize;
        for c in 0..ncols {
            let idx = row_off + c;
            if finite_mask[idx] == 0 || !z[idx].is_finite() {
                out_rec_r[idx] = -1;
                out_rec_c[idx] = -1;
                continue;
            }
            let zc = z[idx];
            let ci = c as isize;
            let mut best_slope = 0.0f64;
            let mut br = -1i32;
            let mut bc = -1i32;

            for (k, &(dr, dc)) in D8_OFFSETS.iter().enumerate() {
                let nr_i = ri + dr;
                let nc_i = ci + dc;
                if nr_i < 0 || nr_i >= nrows_i || nc_i < 0 || nc_i >= ncols_i {
                    continue;
                }
                let nidx = (nr_i as usize) * ncols + (nc_i as usize);
                if finite_mask[nidx] != 0 && z[nidx].is_finite() {
                    let dz = zc - z[nidx];
                    if dz > 1e-9 {
                        let slp = dz / step_dists[k];
                        if slp > best_slope {
                            best_slope = slp;
                            br = nr_i as i32;
                            bc = nc_i as i32;
                        }
                    }
                }
            }
            out_rec_r[idx] = br;
            out_rec_c[idx] = bc;
        }
    }

    // Collect parcel cells (that are finite) and sort descending by z, ascending by (r, c)
    let mut active_coords: Vec<(OrderedF64, usize, usize)> = Vec::new();
    for r in 0..nrows {
        let row_off = r * ncols;
        for c in 0..ncols {
            let idx = row_off + c;
            if parcel_mask[idx] != 0 {
                out_flow_acc[idx] = 1.0;
                if finite_mask[idx] != 0 && z[idx].is_finite() {
                    active_coords.push((OrderedF64::new(-z[idx]), r, c));
                }
            } else {
                out_flow_acc[idx] = 0.0;
            }
        }
    }

    active_coords.sort_unstable();

    for &(_, r, c) in &active_coords {
        let idx = r * ncols + c;
        let nr = out_rec_r[idx];
        let nc = out_rec_c[idx];
        if nr >= 0 && nc >= 0 {
            let nidx = (nr as usize) * ncols + (nc as usize);
            out_flow_acc[nidx] += out_flow_acc[idx];
        }
    }
}

/// C-ABI: Exact Barnes Priority-Flood depression filling returning ponding depth (m) per cell.
/// Returns `0` on success, `-1` on invalid pointers/alignment/dimensions/overlap/panic.
#[no_mangle]
pub extern "C" fn rs_priority_flood_pond_depth(
    z: *const f64,
    valid_mask: *const u8,
    nrows: usize,
    ncols: usize,
    out_pond: *mut f64,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if nrows == 0 || ncols == 0 {
            return 0;
        }
        if z.is_null()
            || valid_mask.is_null()
            || out_pond.is_null()
            || !z.is_aligned()
            || !out_pond.is_aligned()
        {
            return -1;
        }
        let Some(total) = nrows.checked_mul(ncols).and_then(checked_slice_len::<f64>) else {
            return -1;
        };
        if ptrs_overlap(z, total, out_pond, total)
            || ptrs_overlap(valid_mask, total, out_pond, total)
        {
            return -1;
        }
        let (z_sl, mask_sl, out_sl) = unsafe {
            (
                slice::from_raw_parts(z, total),
                slice::from_raw_parts(valid_mask, total),
                slice::from_raw_parts_mut(out_pond, total),
            )
        };
        priority_flood_pond_depth_safe(z_sl, mask_sl, nrows, ncols, out_sl);
        0
    }))
    .unwrap_or(-1)
}

/// C-ABI: Exact D8 steepest-descent routing and topological O(N log N) flow accumulation.
/// Returns `0` on success, `-1` on invalid arguments/alignment/overlap/panic.
#[no_mangle]
pub extern "C" fn rs_d8_flow_routing(
    z: *const f64,
    finite_mask: *const u8,
    parcel_mask: *const u8,
    nrows: usize,
    ncols: usize,
    dx: f64,
    dy: f64,
    out_rec_r: *mut i32,
    out_rec_c: *mut i32,
    out_flow_acc: *mut f64,
) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        if !dx.is_finite() || dx <= 0.0 || !dy.is_finite() || dy <= 0.0 {
            return -1;
        }
        if nrows == 0 || ncols == 0 {
            return 0;
        }
        if nrows > (i32::MAX as usize) || ncols > (i32::MAX as usize) {
            return -1;
        }
        if z.is_null()
            || finite_mask.is_null()
            || parcel_mask.is_null()
            || out_rec_r.is_null()
            || out_rec_c.is_null()
            || out_flow_acc.is_null()
            || !z.is_aligned()
            || !out_rec_r.is_aligned()
            || !out_rec_c.is_aligned()
            || !out_flow_acc.is_aligned()
        {
            return -1;
        }
        let Some(total) = nrows.checked_mul(ncols).and_then(checked_slice_len::<f64>) else {
            return -1;
        };
        // Check zero overlap between outputs and inputs, and among outputs themselves
        if ptrs_overlap(out_rec_r, total, out_rec_c, total)
            || ptrs_overlap(out_rec_r, total, out_flow_acc, total)
            || ptrs_overlap(out_rec_c, total, out_flow_acc, total)
            || ptrs_overlap(z, total, out_rec_r, total)
            || ptrs_overlap(z, total, out_rec_c, total)
            || ptrs_overlap(z, total, out_flow_acc, total)
            || ptrs_overlap(finite_mask, total, out_rec_r, total)
            || ptrs_overlap(finite_mask, total, out_rec_c, total)
            || ptrs_overlap(finite_mask, total, out_flow_acc, total)
            || ptrs_overlap(parcel_mask, total, out_rec_r, total)
            || ptrs_overlap(parcel_mask, total, out_rec_c, total)
            || ptrs_overlap(parcel_mask, total, out_flow_acc, total)
        {
            return -1;
        }

        let (z_sl, fin_sl, par_sl, rec_r_sl, rec_c_sl, acc_sl) = unsafe {
            (
                slice::from_raw_parts(z, total),
                slice::from_raw_parts(finite_mask, total),
                slice::from_raw_parts(parcel_mask, total),
                slice::from_raw_parts_mut(out_rec_r, total),
                slice::from_raw_parts_mut(out_rec_c, total),
                slice::from_raw_parts_mut(out_flow_acc, total),
            )
        };

        d8_flow_routing_safe(
            z_sl, fin_sl, par_sl, nrows, ncols, dx, dy, rec_r_sl, rec_c_sl, acc_sl,
        );
        0
    }))
    .unwrap_or(-1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_priority_flood_single_depression_and_nodata_spill() {
        // 5x5 rim at 10.0, interior bowl at 5.0 with center pit at 2.0,
        // and one spillway on the rim at 7.5 -> filled interior must equal 7.5!
        let (nr, nc) = (5, 5);
        let mut z = vec![10.0f64; nr * nc];
        let mask = vec![1u8; nr * nc];
        for r in 1..4 {
            for c in 1..4 {
                z[r * nc + c] = 5.0;
            }
        }
        z[2 * nc + 2] = 2.0;
        z[0 * nc + 2] = 7.5; // spillway on North border

        let mut pond = vec![0.0f64; nr * nc];
        let rc = rs_priority_flood_pond_depth(z.as_ptr(), mask.as_ptr(), nr, nc, pond.as_mut_ptr());
        assert_eq!(rc, 0);

        // Border cells have 0 pond depth
        for c in 0..nc {
            assert_eq!(pond[c], 0.0);
            assert_eq!(pond[(nr - 1) * nc + c], 0.0);
        }
        // Center pit fills to 7.5 -> depth = 5.5; surrounding bowl fills to 7.5 -> depth = 2.5
        assert!((pond[2 * nc + 2] - 5.5).abs() < 1e-12);
        assert!((pond[1 * nc + 1] - 2.5).abs() < 1e-12);
        assert!((pond[3 * nc + 3] - 2.5).abs() < 1e-12);
    }

    #[test]
    fn test_priority_flood_internal_nodata_drains_adjacent() {
        // If an internal cell has valid_mask == 0, its D8 neighbors act as border outlets
        let (nr, nc) = (5, 5);
        let mut z = vec![10.0f64; nr * nc];
        let mut mask = vec![1u8; nr * nc];
        for r in 1..4 {
            for c in 1..4 {
                z[r * nc + c] = 4.0;
            }
        }
        z[2 * nc + 2] = 1.0;
        mask[2 * nc + 2] = 0; // NoData hole in center -> neighbors at z=4.0 become outlets

        let mut pond = vec![0.0f64; nr * nc];
        priority_flood_pond_depth_safe(&z, &mask, nr, nc, &mut pond);
        assert_eq!(pond[2 * nc + 2], 0.0);
        assert_eq!(pond[1 * nc + 2], 0.0);
        assert_eq!(pond[3 * nc + 2], 0.0);
    }

    #[test]
    fn test_d8_flow_routing_steepest_tiebreak_and_accumulation() {
        // 3x3 inclined plane sloping strictly East (dx=10, dy=10):
        // col 0: z=30, col 1: z=20, col 2: z=10
        // Tie check: from (1,0) at z=30, East (1,1) has dz=10/10=1.0, NE/SE have dz=10/14.14=0.707 -> must pick East (1,1).
        let (nr, nc) = (3, 3);
        let z = vec![
            30.0, 20.0, 10.0,
            30.0, 20.0, 10.0,
            30.0, 20.0, 10.0,
        ];
        let fin = vec![1u8; 9];
        let par = vec![1u8; 9];
        let mut rec_r = vec![0i32; 9];
        let mut rec_c = vec![0i32; 9];
        let mut acc = vec![0.0f64; 9];

        let rc = rs_d8_flow_routing(
            z.as_ptr(),
            fin.as_ptr(),
            par.as_ptr(),
            nr,
            nc,
            10.0,
            10.0,
            rec_r.as_mut_ptr(),
            rec_c.as_mut_ptr(),
            acc.as_mut_ptr(),
        );
        assert_eq!(rc, 0);

        for r in 0..3 {
            assert_eq!((rec_r[r * 3 + 0], rec_c[r * 3 + 0]), (r as i32, 1));
            assert_eq!((rec_r[r * 3 + 1], rec_c[r * 3 + 1]), (r as i32, 2));
            assert_eq!((rec_r[r * 3 + 2], rec_c[r * 3 + 2]), (-1, -1));
            assert!((acc[r * 3 + 0] - 1.0).abs() < 1e-12);
            assert!((acc[r * 3 + 1] - 2.0).abs() < 1e-12);
            assert!((acc[r * 3 + 2] - 3.0).abs() < 1e-12);
        }
    }

    #[test]
    fn test_d8_exact_tie_follows_d8_offsets_order() {
        // Center cell (1,1) at z=10, all 4 cardinal neighbors at z=5 (equal slope when dx==dy).
        // D8_OFFSETS order: N(-1,0), NE(-1,1), E(0,1), SE(1,1), S(1,0), SW(1,-1), W(0,-1), NW(-1,-1).
        //   (1,1) -> N (0,1)
        //   (0,0) -> E (0,1) [beats S (1,0)]
        //   (0,2) -> S (1,2) [beats W (0,1)]
        //   (2,0) -> N (1,0) [beats E (2,1)]
        //   (2,2) -> N (1,2) [beats W (2,1)]
        let z = vec![
            10.0, 5.0, 10.0,
            5.0, 10.0, 5.0,
            10.0, 5.0, 10.0,
        ];
        let fin = vec![1u8; 9];
        let par = vec![1u8; 9];
        let mut rec_r = vec![0i32; 9];
        let mut rec_c = vec![0i32; 9];
        let mut acc = vec![0.0f64; 9];
        d8_flow_routing_safe(&z, &fin, &par, 3, 3, 5.0, 5.0, &mut rec_r, &mut rec_c, &mut acc);
        assert_eq!((rec_r[4], rec_c[4]), (0, 1));
        assert_eq!((rec_r[0], rec_c[0]), (0, 1));
        assert_eq!((rec_r[2], rec_c[2]), (1, 2));
        assert_eq!((rec_r[6], rec_c[6]), (1, 0));
        assert_eq!((rec_r[8], rec_c[8]), (1, 2));
        assert!((acc[1] - 3.0).abs() < 1e-12); // (0,1) receives self + (0,0) + (1,1)
        assert!((acc[5] - 3.0).abs() < 1e-12); // (1,2) receives self + (0,2) + (2,2)
        assert!((acc[3] - 2.0).abs() < 1e-12); // (1,0) receives self + (2,0)
        assert!((acc[7] - 1.0).abs() < 1e-12); // (2,1) receives self only
    }

    #[test]
    fn test_d8_dz_threshold_and_partial_parcel_mask() {
        // dz = 5e-10 <= 1e-9 must NOT route; dz = 2e-9 > 1e-9 MUST route.
        // Only parcel cells contribute initial flow_acc = 1.0 and accumulate downstream.
        let z = vec![10.0, 10.0 - 5e-10, 10.0 - 5e-9];
        let fin = vec![1u8, 1, 1];
        let par = vec![0u8, 1, 1];
        let mut rr = vec![0i32; 3];
        let mut rc = vec![0i32; 3];
        let mut acc = vec![0.0f64; 3];
        d8_flow_routing_safe(&z, &fin, &par, 1, 3, 1.0, 1.0, &mut rr, &mut rc, &mut acc);
        assert_eq!((rr[0], rc[0]), (-1, -1)); // dz=5e-10 ignored
        assert_eq!((rr[1], rc[1]), (0, 2));   // dz=4.5e-9 > 1e-9 routed East
        assert_eq!((rr[2], rc[2]), (-1, -1));
        assert_eq!(acc[0], 0.0);
        assert_eq!(acc[1], 1.0);
        assert_eq!(acc[2], 2.0);
    }

    #[test]
    fn test_hydrology_ffi_rejects_null_and_overlap() {
        let mut buf = vec![1.0f64; 4];
        let mask = vec![1u8; 4];
        assert_eq!(
            rs_priority_flood_pond_depth(std::ptr::null(), mask.as_ptr(), 2, 2, buf.as_mut_ptr()),
            -1
        );
        // Overlapping z and out_pond must fail safely
        assert_eq!(
            rs_priority_flood_pond_depth(buf.as_ptr(), mask.as_ptr(), 2, 2, buf.as_mut_ptr()),
            -1
        );
        // Invalid dx <= 0
        let mut rr = vec![0i32; 4];
        let mut rc_buf = vec![0i32; 4];
        let mut acc = vec![0.0f64; 4];
        assert_eq!(
            rs_d8_flow_routing(
                buf.as_ptr(),
                mask.as_ptr(),
                mask.as_ptr(),
                2,
                2,
                0.0,
                1.0,
                rr.as_mut_ptr(),
                rc_buf.as_mut_ptr(),
                acc.as_mut_ptr(),
            ),
            -1
        );
    }
}

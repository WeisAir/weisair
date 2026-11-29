#!/usr/bin/env python3
"""
map_flightdata_to_runway_profile-v6.py

Maps an X-Plane 12 flight CSV log onto the destination airport's runway elevation
profile and top-down runway centerline view.

Features:
  - Extracts destination ICAO from flight filename (e.g., 20261026_1045_B738_EDDC_EDDF.csv -> EDDF).
  - Creates ./<ICAO>/ output subdirectory and invokes runway_profile-v14.py --csv.
  - Identifies approached runway end over the final approach window (default 3 NM).
  - Computes true geometric main-gear wheel altitude from CG__ftMSL & gear__ftagl
    (immune to QNH pressure-altitude errors, with fallback to p-alt__ftMSL).
  - Aligns DEM elevation profile with X-Plane's in-sim runway mesh surface.
  - Marks exact touchdown point, distance from threshold, elevation, and vertical speed (fpm).
  - Renders a realistic top-down runway plan-view (pavement width from apt.dat, threshold
    piano keys, dashed centerline, runway designators) with --no-runway-visual toggle.
"""

import argparse
import csv
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np

M_TO_FT = 3.280839895
FT_TO_M = 1.0 / M_TO_FT
NM_TO_M = 1852.0


# ==============================================================================
# 1. FILENAME & SCENERY HELPERS
# ==============================================================================
def extract_dest_icao(flight_path: Path) -> str:
    """Extracts destination ICAO from naming pattern like 20261026_1045_B738_EDDC_EDDF.csv."""
    stem = flight_path.stem
    parts = [p.strip().upper() for p in stem.split("_") if p.strip()]
    if parts and re.fullmatch(r"[A-Z0-9]{4}", parts[-1]):
        return parts[-1]
    raise ValueError(
        f"Could not extract 4-character destination ICAO from '{flight_path.name}'. "
        "Expected pattern ending in _<ICAO>.csv (e.g. 20261026_1045_B738_EDDC_EDDF.csv)."
    )


def find_profile_exporter_script(start_dir: Path) -> Path:
    """Locates runway_profile-v14.py (or latest available version) near the script."""
    candidates = [
        start_dir / "runway_profile-v14.py",
        start_dir / "runway_profile_v14.py",
        start_dir.parent / "RunwayProfileExporter" / "runway_profile-v14.py",
        start_dir.parent / "RunwayProfileExporter" / "runway_profile_v14.py",
        Path.cwd() / "runway_profile-v14.py",
        Path.cwd() / "runway_profile_v14.py",
    ]
    for c in candidates:
        if c.exists():
            return c.resolve()

    for search_dir in [start_dir, start_dir.parent / "RunwayProfileExporter", Path.cwd()]:
        if search_dir.exists():
            matches = sorted(search_dir.glob("runway_profile*.py"))
            if matches:
                return matches[-1].resolve()

    raise FileNotFoundError(
        "Could not locate runway_profile-v14.py. Place it in the same directory or "
        "in ../RunwayProfileExporter/."
    )


def get_scenery_folders() -> list[Path]:
    """Finds X-Plane 12 scenery folders in priority order for apt.dat runway width lookup."""
    possible_roots = [
        Path("/home/stephan/X-Plane 12"),
        Path("/home/stephan/X-Plane-12-Assets"),
        Path.home() / "X-Plane 12",
        Path.home() / "X-Plane-12-Assets",
    ]
    folders = []
    seen = set()

    for root in possible_roots:
        ini_path = root / "Custom Scenery" / "scenery_packs.ini"
        if ini_path.exists():
            with ini_path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("SCENERY_PACK "):
                        rel = line.replace("SCENERY_PACK ", "", 1).strip().replace("\\", "/")
                        p = Path(rel) if os.path.isabs(rel) else (root / rel)
                        try:
                            rp = p.resolve()
                        except Exception:
                            rp = p
                        if rp.exists() and rp not in seen:
                            seen.add(rp)
                            folders.append(rp)

    for root in possible_roots:
        for sub in ["Global Scenery/Global Airports", "Custom Scenery/Global Airports"]:
            ga = root / sub
            if ga.exists() and ga.resolve() not in seen:
                seen.add(ga.resolve())
                folders.append(ga.resolve())

    return folders


def lookup_runway_width_m(icao: str, rwy_pair: str) -> float:
    """Looks up runway physical width in meters from apt.dat (defaults to 45.0 m)."""
    target_ids = set(rwy_pair.upper().split("/"))
    for folder in get_scenery_folders():
        apt_file = folder / "Earth nav data" / "apt.dat"
        if not apt_file.exists():
            continue
        in_airport = False
        try:
            with apt_file.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    parts = line.strip().split()
                    if not parts:
                        continue
                    code = parts[0]
                    if code in ("1", "16", "17") and len(parts) >= 5:
                        if in_airport:
                            break
                        if parts[4].upper() == icao.upper():
                            in_airport = True
                    elif in_airport and code == "100" and len(parts) >= 20:
                        width_m = float(parts[1])
                        id1, id2 = parts[8].upper(), parts[17].upper()
                        if target_ids & {id1, id2}:
                            return width_m
        except Exception:
            continue
    return 45.0


# ==============================================================================
# 2. GEOMETRY & PROJECTION
# ==============================================================================
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def project_to_runway_frame(
    lats: np.ndarray,
    lons: np.ndarray,
    thr_lat: float,
    thr_lon: float,
    end_lat: float,
    end_lon: float,
) -> tuple[np.ndarray, np.ndarray, float]:
    """
    Projects (lats, lons) onto a local tangent plane centered at the landing threshold.
    Returns:
      along_m: distance along runway centerline (0 = landing threshold, + = down runway)
      cross_m: lateral offset (+ = right of centerline, - = left of centerline)
      rwy_len_m: total runway length in meters
    """
    r = 6371000.0
    lat0 = math.radians(thr_lat)
    lon0 = math.radians(thr_lon)
    cos_lat0 = math.cos(lat0)

    end_x = (math.radians(end_lon) - lon0) * cos_lat0 * r
    end_y = (math.radians(end_lat) - lat0) * r
    rwy_len_m = math.hypot(end_x, end_y)
    if rwy_len_m < 1.0:
        raise ValueError("Degenerate runway geometry (length < 1 m).")

    ux, uy = end_x / rwy_len_m, end_y / rwy_len_m
    rx, ry = uy, -ux

    px = (np.radians(lons) - lon0) * cos_lat0 * r
    py = (np.radians(lats) - lat0) * r

    along_m = px * ux + py * uy
    cross_m = px * rx + py * ry
    return along_m, cross_m, rwy_len_m


# ==============================================================================
# 3. RUNWAY PROFILE CSV LOADER
# ==============================================================================
def load_runway_profile_csvs(dest_dir: Path, icao: str) -> list[dict]:
    """Loads exported runway profile CSVs and constructs both landing directions."""
    csv_files = sorted(dest_dir.glob(f"{icao}_RWY_*_profile.csv"))
    if not csv_files:
        raise FileNotFoundError(
            f"No runway profile CSVs found in {dest_dir} matching {icao}_RWY_*_profile.csv"
        )

    candidates = []
    for csv_path in csv_files:
        rows = []
        with csv_path.open("r", encoding="utf-8", errors="ignore") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append({
                    "icao": row["icao"].strip(),
                    "runway": row["runway"].strip(),
                    "distance_m": float(row["distance_m"]),
                    "latitude": float(row["latitude"]),
                    "longitude": float(row["longitude"]),
                    "elevation_ft": float(row["elevation_ft"]),
                    "slope_pct": float(row["slope_pct"]),
                })

        if len(rows) < 2:
            continue

        rwy_pair = rows[0]["runway"]
        if "/" in rwy_pair:
            id1, id2 = [x.strip() for x in rwy_pair.split("/", 1)]
        else:
            id1, id2 = rwy_pair, "END"

        dist_fwd = np.array([r["distance_m"] for r in rows], dtype=float)
        lats_fwd = np.array([r["latitude"] for r in rows], dtype=float)
        lons_fwd = np.array([r["longitude"] for r in rows], dtype=float)
        elev_fwd = np.array([r["elevation_ft"] for r in rows], dtype=float)
        slope_fwd = np.array([r["slope_pct"] for r in rows], dtype=float)
        total_len = float(dist_fwd[-1])

        # Direction 1: Landing on id1 -> rolling toward id2
        candidates.append({
            "csv_path": csv_path,
            "rwy_pair": rwy_pair,
            "landing_id": id1,
            "opposite_id": id2,
            "dist_m": dist_fwd,
            "lats": lats_fwd,
            "lons": lons_fwd,
            "elev_ft": elev_fwd,
            "slope_pct": slope_fwd,
            "thr_lat": float(lats_fwd[0]),
            "thr_lon": float(lons_fwd[0]),
            "end_lat": float(lats_fwd[-1]),
            "end_lon": float(lons_fwd[-1]),
            "length_m": total_len,
        })

        # Direction 2: Landing on id2 -> rolling toward id1
        dist_rev = total_len - dist_fwd[::-1]
        candidates.append({
            "csv_path": csv_path,
            "rwy_pair": rwy_pair,
            "landing_id": id2,
            "opposite_id": id1,
            "dist_m": dist_rev,
            "lats": lats_fwd[::-1].copy(),
            "lons": lons_fwd[::-1].copy(),
            "elev_ft": elev_fwd[::-1].copy(),
            "slope_pct": -slope_fwd[::-1].copy(),
            "thr_lat": float(lats_fwd[-1]),
            "thr_lon": float(lons_fwd[-1]),
            "end_lat": float(lats_fwd[0]),
            "end_lon": float(lons_fwd[0]),
            "length_m": total_len,
        })

    return candidates


# ==============================================================================
# 4. FLIGHT CSV PARSER & APPROACH DETECTOR
# ==============================================================================
def normalize_col_name(name: str) -> str:
    """Normalizes X-Plane CSV column headers (collapsing multiple underscores/spaces)."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return cleaned


def find_column(col_map: dict[str, int], candidates: list[str]) -> int | None:
    for cand in candidates:
        norm = normalize_col_name(cand)
        if norm in col_map:
            return col_map[norm]
    return None


def load_flight_csv(flight_path: Path) -> dict:
    """Loads telemetry columns from an X-Plane 12 CSV flight log."""
    with flight_path.open("r", encoding="utf-8", errors="ignore") as f:
        sample_lines = [f.readline() for _ in range(5)]
        f.seek(0)
        if "," not in sample_lines[0]:
            raise ValueError(f"Unsupported delimiter in {flight_path.name}; expected comma-separated CSV.")

        reader = csv.reader(f)
        raw_headers = next(reader)
        headers = [h.strip() for h in raw_headers]
        col_map = {normalize_col_name(h): idx for idx, h in enumerate(headers) if h}

        lat_idx = find_column(col_map, ["lat_deg", "lat__deg", "latitude"])
        lon_idx = find_column(col_map, ["lon_deg", "lon__deg", "longitude"])
        cg_idx = find_column(col_map, ["CG_ftMSL", "CG__ftMSL", "cg_msl"])
        gear_idx = find_column(col_map, ["gear_ftagl", "gear__ftagl", "agl_ft", "h_agl"])
        terrn_idx = find_column(col_map, ["terrn_ftMSL", "terrn__ftMSL", "terrain_ft"])
        palt_idx = find_column(col_map, ["p-alt_ftMSL", "p_alt_ftMSL", "p_alt__ftMSL", "alt_ftmsl"])
        time_idx = find_column(col_map, ["totl_time", "real_time", "missn_time", "time", "_totl_time"])
        gs_idx = find_column(col_map, ["Vtrue_ktgs", "Vind_kias", "groundspeed", "gs_kt"])

        if lat_idx is None or lon_idx is None:
            raise ValueError(f"Required lat/lon columns not found in {flight_path.name}. Headers: {headers[:15]}")

        lats, lons, cg_ft, gear_ft, terrn_ft, palt_ft, times, gs_kt = [], [], [], [], [], [], [], []
        for row in reader:
            if len(row) <= max(lat_idx, lon_idx):
                continue
            try:
                lat_v = float(row[lat_idx])
                lon_v = float(row[lon_idx])
                if math.isnan(lat_v) or math.isnan(lon_v) or (abs(lat_v) < 1e-6 and abs(lon_v) < 1e-6):
                    continue
                lats.append(lat_v)
                lons.append(lon_v)
                cg_ft.append(float(row[cg_idx]) if cg_idx is not None and row[cg_idx].strip() else np.nan)
                gear_ft.append(float(row[gear_idx]) if gear_idx is not None and row[gear_idx].strip() else np.nan)
                terrn_ft.append(float(row[terrn_idx]) if terrn_idx is not None and row[terrn_idx].strip() else np.nan)
                palt_ft.append(float(row[palt_idx]) if palt_idx is not None and row[palt_idx].strip() else np.nan)
                times.append(float(row[time_idx]) if time_idx is not None and row[time_idx].strip() else float(len(times)))
                gs_kt.append(float(row[gs_idx]) if gs_idx is not None and row[gs_idx].strip() else np.nan)
            except ValueError:
                continue

    if len(lats) < 10:
        raise ValueError(f"Too few valid telemetry rows ({len(lats)}) in {flight_path.name}.")

    return {
        "lats": np.array(lats, dtype=float),
        "lons": np.array(lons, dtype=float),
        "cg_ft": np.array(cg_ft, dtype=float),
        "gear_ft": np.array(gear_ft, dtype=float),
        "terrn_ft": np.array(terrn_ft, dtype=float),
        "palt_ft": np.array(palt_ft, dtype=float),
        "times": np.array(times, dtype=float),
        "gs_kt": np.array(gs_kt, dtype=float),
    }


def identify_approached_runway(
    flight: dict, candidates: list[dict], approach_nm: float = 3.0
) -> tuple[dict, np.ndarray, np.ndarray, slice]:
    """
    Scans the final arrival phase of the flight and selects the runway end whose
    extended centerline matches the aircraft's approach & landing path.
    """
    lats = flight["lats"]
    lons = flight["lons"]
    n = len(lats)

    tail_start = max(0, min(n - 200, int(n * 0.65)))
    tail_lats = lats[tail_start:]
    tail_lons = lons[tail_start:]

    approach_m = approach_nm * NM_TO_M
    best_score = float("inf")
    best_result = None

    for cand in candidates:
        along_tail, cross_tail, rwy_len = project_to_runway_frame(
            tail_lats, tail_lons,
            cand["thr_lat"], cand["thr_lon"],
            cand["end_lat"], cand["end_lon"],
        )

        in_corridor = (along_tail >= -approach_m) & (along_tail <= rwy_len + 200.0) & (np.abs(cross_tail) <= 350.0)
        if np.sum(in_corridor) < 8:
            continue

        near_thr = (along_tail >= -500.0) & (along_tail <= min(rwy_len, 1800.0)) & (np.abs(cross_tail) <= 120.0)
        if np.sum(near_thr) < 3:
            continue

        corridor_indices = np.where(in_corridor)[0]
        splits = np.where(np.diff(corridor_indices) > 15)[0]
        if len(splits) > 0:
            seg_indices = corridor_indices[splits[-1] + 1:]
        else:
            seg_indices = corridor_indices

        if len(seg_indices) < 8:
            continue

        seg_along = along_tail[seg_indices]
        seg_cross = cross_tail[seg_indices]

        net_progress = float(seg_along[-1] - seg_along[0])
        if net_progress < 400.0:
            continue

        rms_cross = float(np.sqrt(np.mean(seg_cross ** 2)))
        thr_cross_penalty = 0.0 if (seg_along.min() <= 150.0 and seg_along.max() >= 200.0) else 80.0
        score = rms_cross + thr_cross_penalty

        if score < best_score:
            best_score = score
            global_start = tail_start + int(seg_indices[0])
            global_end = tail_start + int(seg_indices[-1]) + 1
            best_result = (cand, global_start, global_end)

    if best_result is None:
        raise RuntimeError(
            "Could not match the arrival trajectory to any runway at the destination airport. "
            "Check that the flight log includes the final approach and landing."
        )

    chosen_cand, g_start, g_end = best_result
    along_all, cross_all, _ = project_to_runway_frame(
        lats[g_start:g_end], lons[g_start:g_end],
        chosen_cand["thr_lat"], chosen_cand["thr_lon"],
        chosen_cand["end_lat"], chosen_cand["end_lon"],
    )
    return chosen_cand, along_all, cross_all, slice(g_start, g_end)


# ==============================================================================
# 5. WHEEL ALTITUDE, SURFACE CALIBRATION & TOUCHDOWN DETECTION
# ==============================================================================
def compute_wheel_altitude_and_touchdown(
    flight: dict,
    sl: slice,
    along_m: np.ndarray,
    cross_m: np.ndarray,
    rwy: dict,
    align_surface: bool = True,
) -> dict:
    """
    Computes true geometric main-gear wheel altitude (ft MSL), calibrates the DEM
    runway surface against X-Plane's in-sim terrain mesh, and locates exact touchdown.
    """
    cg = flight["cg_ft"][sl]
    gear = flight["gear_ft"][sl]
    terrn = flight["terrn_ft"][sl]
    palt = flight["palt_ft"][sl]
    times = flight["times"][sl]

    has_cg = np.sum(~np.isnan(cg)) >= 5
    has_gear = np.sum(~np.isnan(gear)) >= 5
    has_terrn = np.sum(~np.isnan(terrn)) >= 5

    on_rwy_xy = (along_m >= -20.0) & (along_m <= rwy["length_m"] + 20.0) & (np.abs(cross_m) <= 60.0)

    static_gear_ft = 0.0
    if has_gear:
        valid_gear_rwy = gear[on_rwy_xy & ~np.isnan(gear)]
        if len(valid_gear_rwy) >= 5:
            static_gear_ft = float(np.percentile(valid_gear_rwy, 25))
        else:
            valid_gear = gear[~np.isnan(gear)]
            if len(valid_gear) > 0:
                static_gear_ft = float(np.min(valid_gear))

    if has_cg:
        wheel_alt_ft = cg - static_gear_ft
        alt_source_label = "Main Gear Geometric Altitude (CG_ftMSL)"
    elif has_terrn and has_gear:
        wheel_alt_ft = terrn + (gear - static_gear_ft)
        alt_source_label = "Main Gear Geometric Altitude (terrn + gear)"
    else:
        wheel_alt_ft = palt.copy()
        rwy_interp_elev = np.interp(along_m, rwy["dist_m"], rwy["elev_ft"])
        rollout_mask = (along_m >= 300.0) & (along_m <= rwy["length_m"]) & ~np.isnan(wheel_alt_ft)
        if np.sum(rollout_mask) >= 3:
            qnh_offset = float(np.median(rwy_interp_elev[rollout_mask] - wheel_alt_ft[rollout_mask]))
            wheel_alt_ft = wheel_alt_ft + qnh_offset
        alt_source_label = "QNH-Corrected Pressure Altitude (p-alt_ftMSL)"

    rwy_elev_ft = rwy["elev_ft"].copy()
    surface_shift_ft = 0.0
    if align_surface:
        if has_terrn and np.sum(on_rwy_xy & ~np.isnan(terrn)) >= 5:
            mask = on_rwy_xy & ~np.isnan(terrn)
            dem_at_pts = np.interp(along_m[mask], rwy["dist_m"], rwy_elev_ft)
            surface_shift_ft = float(np.median(terrn[mask] - dem_at_pts))
            rwy_elev_ft = rwy_elev_ft + surface_shift_ft
        elif has_gear:
            grounded_mask = on_rwy_xy & ~np.isnan(gear) & ((gear - static_gear_ft) <= 0.6)
            if np.sum(grounded_mask) >= 5:
                dem_at_pts = np.interp(along_m[grounded_mask], rwy["dist_m"], rwy_elev_ft)
                surface_shift_ft = float(np.median(wheel_alt_ft[grounded_mask] - dem_at_pts))
                rwy_elev_ft = rwy_elev_ft + surface_shift_ft

    rwy_surface_under_ac = np.interp(along_m, rwy["dist_m"], rwy_elev_ft)
    wheel_agl_ft = (gear - static_gear_ft) if has_gear else (wheel_alt_ft - rwy_surface_under_ac)

    td_idx = None
    for i in range(1, len(along_m)):
        if along_m[i] < -10.0:
            continue
        if not math.isnan(wheel_agl_ft[i]) and wheel_agl_ft[i] <= 0.5:
            lookahead = wheel_agl_ft[i : min(len(along_m), i + 8)]
            valid_la = lookahead[~np.isnan(lookahead)]
            if len(valid_la) > 0 and np.median(valid_la) <= 1.2:
                td_idx = i
                break

    if td_idx is None:
        rwy_idxs = np.where((along_m >= 0.0) & (along_m <= rwy["length_m"]))[0]
        if len(rwy_idxs) > 0:
            td_idx = int(rwy_idxs[np.nanargmin(wheel_agl_ft[rwy_idxs])])

    td_vs_fpm = None
    if td_idx is not None and td_idx >= 2:
        t_td = times[td_idx]
        pre_idxs = np.where((times >= t_td - 1.5) & (times < t_td))[0]
        if len(pre_idxs) == 0:
            pre_idxs = np.array([max(0, td_idx - 2)])
        i0 = int(pre_idxs[0])
        dt_sec = times[td_idx] - times[i0]
        if dt_sec > 0.05:
            dh_ft = wheel_alt_ft[td_idx] - wheel_alt_ft[i0]
            td_vs_fpm = (dh_ft / dt_sec) * 60.0

    tch_ft = None
    if along_m[0] <= 0.0 and along_m[-1] >= 0.0:
        wheel_at_thr = float(np.interp(0.0, along_m, wheel_alt_ft))
        tch_ft = wheel_at_thr - float(rwy_elev_ft[0])

    return {
        "wheel_alt_ft": wheel_alt_ft,
        "rwy_elev_ft": rwy_elev_ft,
        "surface_shift_ft": surface_shift_ft,
        "alt_source_label": alt_source_label,
        "td_idx": td_idx,
        "td_vs_fpm": td_vs_fpm,
        "tch_ft": tch_ft,
    }


# ==============================================================================
# 6. PLOTTING (VERTICAL PROFILE + OPTIONAL TOP-DOWN RUNWAY VISUALIZATION)
# ==============================================================================
def draw_topdown_runway(
    ax: plt.Axes,
    rwy: dict,
    rwy_width_m: float,
    x_min: float,
    x_max: float,
):
    """Draws a realistic ICAO/FAA top-down runway plan-view on the lateral offset subplot."""
    rwy_len = rwy["length_m"]
    half_w = rwy_width_m / 2.0

    ax.set_facecolor("#dfe8d8")

    ax.plot([x_min, 0.0], [0.0, 0.0], color="#889988", linestyle="--", linewidth=1.0, zorder=1)
    ax.plot([rwy_len, x_max], [0.0, 0.0], color="#889988", linestyle="--", linewidth=1.0, zorder=1)

    rwy_rect = patches.Rectangle(
        (0.0, -half_w),
        rwy_len,
        rwy_width_m,
        facecolor="#3a3d42",
        edgecolor="#ffffff",
        linewidth=1.2,
        zorder=2,
    )
    ax.add_patch(rwy_rect)

    edge_inset = min(1.8, rwy_width_m * 0.04)
    ax.plot([0.0, rwy_len], [half_w - edge_inset, half_w - edge_inset], color="#f0f0f0", lw=0.9, zorder=3)
    ax.plot([0.0, rwy_len], [-(half_w - edge_inset), -(half_w - edge_inset)], color="#f0f0f0", lw=0.9, zorder=3)

    num_stripes = 12 if rwy_width_m >= 45.0 else 8
    stripe_len = min(36.0, rwy_len * 0.025)
    stripe_margin = edge_inset + 1.5
    usable_w = rwy_width_m - 2.0 * stripe_margin
    pitch = usable_w / num_stripes
    stripe_w = pitch * 0.52

    for end_x in (6.0, rwy_len - 6.0 - stripe_len):
        for s in range(num_stripes):
            y_bot = -half_w + stripe_margin + s * pitch + (pitch - stripe_w) * 0.5
            if abs(y_bot + stripe_w * 0.5) < 1.2:
                continue
            key = patches.Rectangle(
                (end_x, y_bot),
                stripe_len,
                stripe_w,
                facecolor="#f7f7f7",
                edgecolor="none",
                zorder=3,
            )
            ax.add_patch(key)

    num_offset = max(65.0, rwy_len * 0.032)
    if rwy_len > 350.0:
        ax.text(
            num_offset,
            0.0,
            rwy["landing_id"],
            color="#f5f5f5",
            fontsize=9.5,
            fontweight="bold",
            ha="center",
            va="center",
            rotation=-90,
            bbox=dict(boxstyle="square,pad=0.15", fc="#3a3d42", ec="none", alpha=0.85),
            zorder=4,
        )
        ax.text(
            rwy_len - num_offset,
            0.0,
            rwy["opposite_id"],
            color="#f5f5f5",
            fontsize=9.5,
            fontweight="bold",
            ha="center",
            va="center",
            rotation=90,
            bbox=dict(boxstyle="square,pad=0.15", fc="#3a3d42", ec="none", alpha=0.85),
            zorder=4,
        )

    cl_start = num_offset + 55.0
    cl_end = rwy_len - num_offset - 55.0
    if cl_end > cl_start:
        ax.plot(
            [cl_start, cl_end],
            [0.0, 0.0],
            color="#ffffff",
            linestyle=(0, (10, 8)),
            linewidth=1.4,
            zorder=3,
        )

    if rwy_len > 900.0:
        aim_x = 305.0
        aim_len = 45.0
        aim_w = min(6.0, rwy_width_m * 0.13)
        aim_offset = min(9.0, rwy_width_m * 0.22)
        for sign in (-1.0, 1.0):
            aim_rect = patches.Rectangle(
                (aim_x, sign * aim_offset - aim_w * 0.5),
                aim_len,
                aim_w,
                facecolor="#f5f5f5",
                edgecolor="none",
                zorder=3,
            )
            ax.add_patch(aim_rect)


def plot_flight_on_runway(
    icao: str,
    flight_name: str,
    rwy: dict,
    rwy_width_m: float,
    along_m: np.ndarray,
    cross_m: np.ndarray,
    analysis: dict,
    out_path: Path,
    show_runway_visual: bool = True,
):
    """Generates the combined vertical arrival/runway profile and lateral tracking figure."""
    wheel_alt_ft = analysis["wheel_alt_ft"]
    rwy_elev_ft = analysis["rwy_elev_ft"]
    td_idx = analysis["td_idx"]
    td_vs_fpm = analysis["td_vs_fpm"]
    tch_ft = analysis["tch_ft"]
    shift_ft = analysis["surface_shift_ft"]

    rwy_len_m = rwy["length_m"]
    rwy_len_ft = rwy_len_m * M_TO_FT

    fig, (ax_vert, ax_lat) = plt.subplots(
        2,
        1,
        figsize=(12.5, 6.8),
        dpi=160,
        sharex=True,
        gridspec_kw={"height_ratios": [3.2, 1.15], "hspace": 0.10},
    )

    x_min = min(-400.0, float(along_m.min()) - 150.0)
    x_max = max(rwy_len_m + 250.0, float(along_m.max()) + 200.0)

    all_elevs = np.concatenate([rwy_elev_ft, wheel_alt_ft[~np.isnan(wheel_alt_ft)]])
    y_min = math.floor((float(np.min(all_elevs)) - 35.0) / 25.0) * 25.0
    y_max = math.ceil((float(np.max(all_elevs)) + 60.0) / 25.0) * 25.0

    ax_vert.fill_between([x_min, 0.0], y_min, rwy_elev_ft[0], color="#f2efe9", alpha=0.55, zorder=1)
    ax_vert.fill_between(rwy["dist_m"], y_min, rwy_elev_ft, color="#d8cfc2", alpha=0.90, zorder=2)

    surf_label = f"RWY {rwy['rwy_pair']} Surface Profile"
    if abs(shift_ft) >= 0.5:
        surf_label += f" (in-sim mesh {shift_ft:+.1f} ft)"
    ax_vert.plot(rwy["dist_m"], rwy_elev_ft, color="#222222", linewidth=3.0, zorder=4, label=surf_label)

    gs_x = np.linspace(x_min, 0.0, 100)
    gs_y = (rwy_elev_ft[0] + 50.0) + (-gs_x) * math.tan(math.radians(3.0)) * M_TO_FT
    ax_vert.plot(
        gs_x,
        gs_y,
        color="#4a86b8",
        linestyle="--",
        linewidth=1.2,
        zorder=3,
        label="3.0° Reference Glideslope (50 ft TCH)",
    )

    ax_vert.plot(
        along_m,
        wheel_alt_ft,
        color="#c0392b",
        linewidth=2.2,
        zorder=5,
        label=f"Aircraft Path ({analysis['alt_source_label']})",
    )

    ax_vert.axvline(0.0, color="#666666", linestyle=":", linewidth=1.1, zorder=3)
    ax_vert.axvline(rwy_len_m, color="#666666", linestyle=":", linewidth=1.1, zorder=3)
    ax_vert.scatter([0.0, rwy_len_m], [rwy_elev_ft[0], rwy_elev_ft[-1]], color="#1f618d", s=40, zorder=6)

    ax_vert.annotate(
        f"THR {rwy['landing_id']}\n{rwy_elev_ft[0]:.0f} ft ({rwy_elev_ft[0] * FT_TO_M:.1f} m)",
        xy=(0.0, rwy_elev_ft[0]),
        xytext=(-14, 24),
        textcoords="offset points",
        ha="right",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#1f618d", lw=1.0),
        arrowprops=dict(arrowstyle="->", color="#1f618d", lw=1.0),
        zorder=7,
    )
    ax_vert.annotate(
        f"END {rwy['opposite_id']}\n{rwy_elev_ft[-1]:.0f} ft ({rwy_elev_ft[-1] * FT_TO_M:.1f} m)",
        xy=(rwy_len_m, rwy_elev_ft[-1]),
        xytext=(12, 18),
        textcoords="offset points",
        ha="left",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#1f618d", lw=1.0),
        arrowprops=dict(arrowstyle="->", color="#1f618d", lw=1.0),
        zorder=7,
    )

    if td_idx is not None:
        td_x = float(along_m[td_idx])
        td_y = float(wheel_alt_ft[td_idx])
        td_ft_dist = td_x * M_TO_FT

        ax_vert.axvline(td_x, color="#1e8449", linestyle="--", linewidth=1.2, alpha=0.85, zorder=4)
        ax_vert.scatter(
            [td_x],
            [td_y],
            marker="v",
            s=95,
            color="#27ae60",
            edgecolors="#145a32",
            linewidths=1.2,
            zorder=8,
            label="Touchdown Point",
        )

        td_lines = [f"Touchdown: +{td_x:.0f} m (+{td_ft_dist:.0f} ft)"]
        td_lines.append(f"Elev: {td_y:.0f} ft MSL")
        if td_vs_fpm is not None:
            td_lines.append(f"Rate: {td_vs_fpm:.0f} fpm")

        ax_vert.annotate(
            "\n".join(td_lines),
            xy=(td_x, td_y),
            xytext=(18, 34),
            textcoords="offset points",
            ha="left",
            fontsize=8.5,
            fontweight="bold",
            color="#145a32",
            bbox=dict(boxstyle="round,pad=0.35", fc="#eafaf1", ec="#27ae60", lw=1.1),
            arrowprops=dict(arrowstyle="->", color="#27ae60", lw=1.2),
            zorder=9,
        )

    ax_vert.set_xlim(x_min, x_max)
    ax_vert.set_ylim(y_min, y_max)
    ax_vert.set_ylabel("Altitude / Elevation (ft MSL)", fontsize=9.5, fontweight="bold")
    ax_vert.grid(True, linestyle="--", alpha=0.4, zorder=1)
    ax_vert.spines["top"].set_visible(False)
    ax_vert.spines["right"].set_visible(False)
    ax_vert.legend(loc="upper right", fontsize=8.3, framealpha=0.92)

    ax_nm = ax_vert.twiny()
    ax_nm.set_xlim(x_min / NM_TO_M, x_max / NM_TO_M)
    ax_nm.set_xlabel("Distance relative to landing threshold (NM)", fontsize=9, fontweight="bold", labelpad=6)
    ax_nm.spines["right"].set_visible(False)

    title_stats = [f"Runway Length: {rwy_len_m:.0f} m ({rwy_len_ft:.0f} ft)"]
    if tch_ft is not None:
        title_stats.append(f"TCH: {tch_ft:.0f} ft")
    if td_idx is not None:
        title_stats.append(f"TDZ: +{along_m[td_idx]:.0f} m")
    fig.suptitle(
        f"{icao} — RWY {rwy['landing_id']} Arrival Profile ({flight_name})\n" + " | ".join(title_stats),
        fontsize=11,
        fontweight="bold",
        y=0.98,
    )

    lat_lim = max(35.0, rwy_width_m * 0.72, float(np.max(np.abs(cross_m))) + 12.0)

    if show_runway_visual:
        draw_topdown_runway(ax_lat, rwy, rwy_width_m, x_min, x_max)
        track_color = "#ff5252"
        ylabel = f"Lateral Offset (m)\n(RWY width: {rwy_width_m:.0f} m)"
    else:
        ax_lat.axhline(0.0, color="#777777", linestyle="--", linewidth=1.0, zorder=2)
        ax_lat.axvline(0.0, color="#666666", linestyle=":", linewidth=1.1, zorder=2)
        ax_lat.axvline(rwy_len_m, color="#666666", linestyle=":", linewidth=1.1, zorder=2)
        ax_lat.grid(True, linestyle="--", alpha=0.4, zorder=1)
        track_color = "#8e44ad"
        ylabel = "Lateral Offset (m)\n(L / R)"

    ax_lat.plot(along_m, cross_m, color=track_color, linewidth=2.1, zorder=5, label="Ground Track")

    if td_idx is not None:
        td_x = float(along_m[td_idx])
        td_lat = float(cross_m[td_idx])
        ax_lat.axvline(td_x, color="#27ae60", linestyle="--", linewidth=1.2, alpha=0.9, zorder=4)
        ax_lat.scatter(
            [td_x],
            [td_lat],
            marker="o",
            s=45,
            color="#27ae60",
            edgecolors="#ffffff" if show_runway_visual else "#145a32",
            linewidths=1.0,
            zorder=6,
        )

    ax_lat.set_ylim(-lat_lim, lat_lim)
    ax_lat.set_ylabel(ylabel, fontsize=8.8, fontweight="bold")
    ax_lat.set_xlabel("Distance along runway axis from landing threshold (m)", fontsize=9.5, fontweight="bold")
    ax_lat.spines["top"].set_visible(False)
    ax_lat.spines["right"].set_visible(False)

    plt.subplots_adjust(top=0.86, bottom=0.09, left=0.08, right=0.97)
    plt.savefig(out_path)
    plt.close(fig)
    print(f"Saved arrival runway profile chart to: {out_path}")


# ==============================================================================
# MAIN CLI ENTRYPOINT
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Map an X-Plane 12 flight CSV log onto the destination runway elevation profile."
    )
    parser.add_argument(
        "--flight",
        required=True,
        help="Path to X-Plane 12 flight CSV (e.g. 20261026_1045_B738_EDDC_EDDF.csv).",
    )
    parser.add_argument(
        "--approach-nm",
        type=float,
        default=3.0,
        help="Final approach distance before landing threshold to plot in NM (default: 3.0).",
    )
    parser.add_argument(
        "--scenery-package",
        choices=["global", "custom", "all"],
        default=None,
        help="Optional scenery layer filter passed through to runway_profile-v14.py.",
    )
    parser.add_argument(
        "--no-surface-align",
        action="store_true",
        help="Disable calibrating the DEM runway profile to X-Plane's in-sim terrn_ftMSL surface.",
    )
    parser.add_argument(
        "--no-runway-visual",
        action="store_true",
        help="Use the minimal grid view instead of top-down runway markings in the lateral subplot.",
    )
    args = parser.parse_args()

    flight_path = Path(args.flight).resolve()
    if not flight_path.exists():
        raise FileNotFoundError(f"Flight CSV not found: {flight_path}")

    dest_icao = extract_dest_icao(flight_path)
    dest_dir = Path.cwd() / dest_icao
    dest_dir.mkdir(parents=True, exist_ok=True)
    print(f"Destination ICAO: {dest_icao} | Output directory: {dest_dir}")

    script_dir = Path(__file__).resolve().parent
    exporter_script = find_profile_exporter_script(script_dir)
    cmd = [sys.executable, str(exporter_script), dest_icao, "--csv"]
    if args.scenery_package:
        cmd.extend(["--scenery-package", args.scenery_package])

    print(f"Running runway profile exporter: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(dest_dir), check=True)

    candidates = load_runway_profile_csvs(dest_dir, dest_icao)
    flight = load_flight_csv(flight_path)

    chosen_rwy, along_m, cross_m, sl = identify_approached_runway(
        flight, candidates, approach_nm=args.approach_nm
    )
    print(
        f"Identified approached runway: RWY {chosen_rwy['landing_id']} "
        f"(pair {chosen_rwy['rwy_pair']}, length {chosen_rwy['length_m']:.0f} m)"
    )

    analysis = compute_wheel_altitude_and_touchdown(
        flight,
        sl,
        along_m,
        cross_m,
        chosen_rwy,
        align_surface=not args.no_surface_align,
    )
    if analysis["td_idx"] is not None:
        td_idx = analysis["td_idx"]
        vs_str = f" | VS: {analysis['td_vs_fpm']:.0f} fpm" if analysis["td_vs_fpm"] is not None else ""
        print(
            f"Touchdown detected at +{along_m[td_idx]:.1f} m (+{along_m[td_idx] * M_TO_FT:.0f} ft) "
            f"| Lateral offset: {cross_m[td_idx]:+.1f} m{vs_str}"
        )

    rwy_width_m = lookup_runway_width_m(dest_icao, chosen_rwy["rwy_pair"])
    out_png = dest_dir / f"{flight_path.stem}_{dest_icao}_RWY_{chosen_rwy['landing_id']}_flight_profile.png"
    plot_flight_on_runway(
        icao=dest_icao,
        flight_name=flight_path.name,
        rwy=chosen_rwy,
        rwy_width_m=rwy_width_m,
        along_m=along_m,
        cross_m=cross_m,
        analysis=analysis,
        out_path=out_png,
        show_runway_visual=not args.no_runway_visual,
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
map_flightdata_to_runway_profile-v8.py

Maps X-Plane 12 flight telemetry CSV data onto the destination airport's
longitudinal runway elevation profile and top-down runway centerline plan-view.

Features:
- Parses destination ICAO from flight CSV filename (e.g., 20261028_2156_BE58_ENRM_ENBN.csv -> ENBN)
- Creates ./<ICAO>/ output directory and invokes runway_profile-v14.py with --csv
- Automatically detects the approached/landed runway end over the final approach
- Computes true geometric main-gear wheel altitude from CG__ftMSL & gear__ftagl
  (with automatic QNH fallback when only p-alt__ftMSL is available)
- Identifies exact wheel-contact touchdown point, distance past threshold, and touchdown fpm
- Renders realistic top-down runway markings (pavement width from apt.dat, piano-key
  threshold stripes, centerline, runway numbers) with --no-runway-visual toggle
- Locks lateral offset y-axis to +/-(runway_width / 2 + lateral_margin_m) so steep turns
  do not squash narrow runways (configurable via --lateral-margin-m or --lateral-auto)
- Configurable distance before threshold via --distance-before-thr-nm (alias --approach-nm), default 3.0 NM
"""

import argparse
import csv
import importlib.util
import json
import math
import re
import subprocess
import sys
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patches as patches

M_TO_FT = 3.280839895
FT_TO_M = 1.0 / M_TO_FT
NM_TO_M = 1852.0


# ==============================================================================
# 1. GEOMETRY HELPERS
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
    Projects (lats, lons) onto a local tangent plane aligned with the runway axis
    from threshold (0, 0) toward opposite end (rwy_len_m, 0).

    Returns:
      along_m: distance along runway centerline from threshold (negative = before THR)
      cross_m: lateral offset from centerline (positive = right of centerline, negative = left)
      rwy_len_m: runway length in meters
    """
    mean_lat_rad = math.radians(0.5 * (thr_lat + end_lat))
    m_per_deg_lat = 111132.92 - 559.82 * math.cos(2 * mean_lat_rad) + 1.175 * math.cos(4 * mean_lat_rad)
    m_per_deg_lon = 111412.84 * math.cos(mean_lat_rad) - 93.5 * math.cos(3 * mean_lat_rad)

    end_north = (end_lat - thr_lat) * m_per_deg_lat
    end_east = (end_lon - thr_lon) * m_per_deg_lon
    rwy_len_m = math.hypot(end_north, end_east)

    u_along_n = end_north / rwy_len_m
    u_along_e = end_east / rwy_len_m
    u_right_n = -u_along_e
    u_right_e = u_along_n

    pt_north = (lats - thr_lat) * m_per_deg_lat
    pt_east = (lons - thr_lon) * m_per_deg_lon

    along_m = pt_north * u_along_n + pt_east * u_along_e
    cross_m = pt_north * u_right_n + pt_east * u_right_e
    return along_m, cross_m, rwy_len_m


def initial_bearing_deg(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
) -> float:
    """Return the initial true bearing from the runway threshold toward its far end."""
    start_lat_rad = math.radians(start_lat)
    end_lat_rad = math.radians(end_lat)
    delta_lon_rad = math.radians(end_lon - start_lon)
    east = math.sin(delta_lon_rad) * math.cos(end_lat_rad)
    north = (
        math.cos(start_lat_rad) * math.sin(end_lat_rad)
        - math.sin(start_lat_rad) * math.cos(end_lat_rad) * math.cos(delta_lon_rad)
    )
    return (math.degrees(math.atan2(east, north)) + 360.0) % 360.0


# ==============================================================================
# 2. SCENERY / RUNWAY METADATA LOOKUP (FOR WIDTH & EXACT THRESHOLDS)
# ==============================================================================
def get_runway_width_from_scenery(icao: str, rwy1: str, rwy2: str) -> float:
    """Attempts to read exact runway width (m) from X-Plane apt.dat; defaults to 45 m."""
    xp_candidates = [
        Path("/home/stephan/X-Plane 12"),
        Path("/home/stephan/X-Plane-12-Assets"),
    ]
    apt_paths = []
    for root in xp_candidates:
        ini = root / "Custom Scenery" / "scenery_packs.ini"
        if ini.exists():
            with ini.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.strip().startswith("SCENERY_PACK "):
                        rel = line.strip().replace("SCENERY_PACK ", "", 1).strip().replace("\\", "/")
                        p = Path(rel) if rel.startswith("/") else (root / rel)
                        apt = p / "Earth nav data" / "apt.dat"
                        if apt.exists():
                            apt_paths.append(apt)
        ga = root / "Global Scenery" / "Global Airports" / "Earth nav data" / "apt.dat"
        if ga.exists():
            apt_paths.append(ga)

    targets = {rwy1.upper(), rwy2.upper()}
    for apt in apt_paths:
        try:
            with apt.open("r", encoding="utf-8", errors="ignore") as f:
                in_apt = False
                for line in f:
                    parts = line.strip().split()
                    if not parts:
                        continue
                    if parts[0] in ("1", "16", "17") and len(parts) >= 5:
                        if in_apt:
                            break
                        if parts[4].upper() == icao.upper():
                            in_apt = True
                    elif in_apt and parts[0] == "100" and len(parts) >= 26:
                        width_m = float(parts[1])
                        id1, id2 = parts[8].upper(), parts[17].upper()
                        if {id1, id2} == targets or id1 in targets or id2 in targets:
                            return width_m
        except OSError:
            continue
    return 45.0


# ==============================================================================
# 3. FLIGHT CSV PARSER & ALTITUDE RECONSTRUCTION
# ==============================================================================
def normalize_col_name(name: str) -> str:
    """Normalizes X-Plane Data.txt / CSV headers (e.g. 'CG__ftMSL' -> 'cg_ftmsl')."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return cleaned


def load_flight_csv(csv_path: Path) -> dict:
    """Loads X-Plane 12 flight telemetry CSV with flexible header matching."""
    with csv_path.open("r", encoding="utf-8", errors="ignore") as f:
        reader = csv.reader(f)
        raw_headers = next(reader)
        norm_map = {normalize_col_name(h): idx for idx, h in enumerate(raw_headers)}

        def find_col(*candidates: str) -> int | None:
            for cand in candidates:
                c_norm = normalize_col_name(cand)
                if c_norm in norm_map:
                    return norm_map[c_norm]
            for cand in candidates:
                c_norm = normalize_col_name(cand)
                for k, idx in norm_map.items():
                    if c_norm in k:
                        return idx
            return None

        idx_lat = find_col("lat_deg", "lat__deg", "latitude")
        idx_lon = find_col("lon_deg", "lon__deg", "longitude")
        if idx_lat is None or idx_lon is None:
            raise ValueError(f"Could not find lat_deg/lon_deg columns in {csv_path}")

        idx_cg = find_col("cg_ftmsl", "cg__ftmsl")
        idx_gear = find_col("gear_ftagl", "gear__ftagl")
        idx_terrn = find_col("terrn_ftmsl", "terrn__ftmsl")
        idx_palt = find_col("p_alt_ftmsl", "p-alt_ftmsl", "p-alt__ftmsl", "alt_ftmsl")
        idx_time = find_col("real_time", "totl_time", "missn_time", "time")
        idx_vvi = find_col("vvi_fpm", "vvi__fpm")
        idx_speed = find_col("vind_kias")
        idx_heading = find_col("hdg_true")
        idx_wind_speed = find_col("weather_wind_kts")
        idx_wind_direction = find_col("weather_wind_dir")

        lats, lons, cg_msl, gear_agl, terrn_msl, p_alt, times, vvi = [], [], [], [], [], [], [], []
        speed_kias, heading_true_deg, wind_speed_kts, wind_from_true_deg = [], [], [], []

        def optional_float(row: list[str], index: int | None) -> float:
            if index is None or index >= len(row) or not row[index].strip():
                return np.nan
            try:
                value = float(row[index])
            except ValueError:
                return np.nan
            return value if np.isfinite(value) and value != -999.0 else np.nan

        for row in reader:
            if len(row) <= max(idx_lat, idx_lon):
                continue
            try:
                lat = float(row[idx_lat])
                lon = float(row[idx_lon])
            except ValueError:
                continue
            lats.append(lat)
            lons.append(lon)
            cg_msl.append(float(row[idx_cg]) if idx_cg is not None and row[idx_cg].strip() else np.nan)
            gear_agl.append(float(row[idx_gear]) if idx_gear is not None and row[idx_gear].strip() else np.nan)
            terrn_msl.append(float(row[idx_terrn]) if idx_terrn is not None and row[idx_terrn].strip() else np.nan)
            p_alt.append(float(row[idx_palt]) if idx_palt is not None and row[idx_palt].strip() else np.nan)
            times.append(float(row[idx_time]) if idx_time is not None and row[idx_time].strip() else float(len(times)))
            vvi.append(optional_float(row, idx_vvi))
            speed_kias.append(optional_float(row, idx_speed))
            heading_true_deg.append(optional_float(row, idx_heading))
            wind_speed_kts.append(optional_float(row, idx_wind_speed))
            wind_from_true_deg.append(optional_float(row, idx_wind_direction))

    return {
        "lat": np.array(lats),
        "lon": np.array(lons),
        "cg_msl": np.array(cg_msl),
        "gear_agl": np.array(gear_agl),
        "terrn_msl": np.array(terrn_msl),
        "p_alt": np.array(p_alt),
        "time": np.array(times),
        "vvi": np.array(vvi),
        "speed_kias": np.array(speed_kias),
        "heading_true_deg": np.array(heading_true_deg),
        "wind_speed_kts": np.array(wind_speed_kts),
        "wind_from_true_deg": np.array(wind_from_true_deg),
    }


def compute_wheel_altitude_ft(flight: dict, on_ground_mask: np.ndarray) -> tuple[np.ndarray, str]:
    """
    Computes main landing gear tire-bottom geometric elevation (ft MSL).
    - Primary: CG__ftMSL minus static ground gear__ftagl (true geometric altitude, QNH-immune)
    - Secondary: terrn__ftMSL + gear__ftagl minus static ground gear__ftagl
    - Fallback: p-alt__ftMSL shifted by median QNH offset during rollout
    """
    cg = flight["cg_msl"]
    gear = flight["gear_agl"]
    terrn = flight["terrn_msl"]
    palt = flight["p_alt"]

    static_gear_ft = 0.0
    if np.any(~np.isnan(gear)):
        ground_gear = gear[on_ground_mask & ~np.isnan(gear)]
        if len(ground_gear) > 0:
            static_gear_ft = float(np.median(ground_gear))
        else:
            static_gear_ft = float(np.nanmin(gear))

    if np.any(~np.isnan(cg)):
        wheel_alt = cg - static_gear_ft
        return wheel_alt, "Main Gear Geometric Altitude (CG__ftMSL)"

    if np.any(~np.isnan(terrn)) and np.any(~np.isnan(gear)):
        wheel_alt = (terrn + gear) - static_gear_ft
        return wheel_alt, "Main Gear Geometric Altitude (terrn + gear)"

    if np.any(~np.isnan(palt)):
        offset = 0.0
        if np.any(~np.isnan(terrn)):
            valid = on_ground_mask & ~np.isnan(palt) & ~np.isnan(terrn)
            if np.any(valid):
                offset = float(np.median(terrn[valid] - palt[valid]))
        return palt + offset, f"QNH-Adjusted Pressure Altitude (p-alt {offset:+.1f} ft)"

    raise RuntimeError("No valid altitude columns found in flight CSV.")


def derive_vertical_speed_fpm(times: np.ndarray, altitudes_ft: np.ndarray) -> np.ndarray:
    """Derive a smoothed vertical speed from neighboring altitude samples."""
    vertical_speed = np.full(len(times), np.nan)
    for index in range(len(times)):
        start = max(0, index - 2)
        end = min(len(times), index + 3)
        sample_times = times[start:end]
        sample_altitudes = altitudes_ft[start:end]
        valid = np.isfinite(sample_times) & np.isfinite(sample_altitudes)
        if np.count_nonzero(valid) < 2:
            continue
        sample_times = sample_times[valid]
        sample_altitudes = sample_altitudes[valid]
        centered_times = sample_times - np.mean(sample_times)
        denominator = float(np.sum(centered_times**2))
        if denominator <= 0.0:
            continue
        centered_altitudes = sample_altitudes - np.mean(sample_altitudes)
        vertical_speed[index] = (
            float(np.sum(centered_times * centered_altitudes)) / denominator * 60.0
        )
    return vertical_speed


# ==============================================================================
# 4. RUNWAY PROFILE GENERATOR & MATCHER
# ==============================================================================
def find_runway_profile_script(script_dir: Path) -> Path:
    candidates = [
        script_dir / "runway_profile-v14.py",
        script_dir / "runway_profile_v14.py",
        script_dir.parent / "RunwayProfileExporter" / "runway_profile-v14.py",
        script_dir.parent / "RunwayProfileExporter" / "runway_profile_v14.py",
    ]
    for c in candidates:
        if c.exists():
            return c
    raise FileNotFoundError(
        "Could not find runway_profile-v14.py in current directory or ../RunwayProfileExporter/."
    )


def generate_runway_profiles(
    icao: str, out_dir: Path, profile_script: Path
) -> tuple[list[Path], bool]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(profile_script), icao, "--csv"]
    print(f"Running runway profile generator for {icao} in {out_dir}...")
    try:
        subprocess.run(cmd, cwd=str(out_dir), check=True)
    except subprocess.CalledProcessError as error:
        print(
            f"WARNING: Sloped runway profile extraction failed for {icao} "
            f"(exit status {error.returncode}); using flat runway elevations from apt.dat.",
            file=sys.stderr,
        )
        return generate_flat_runway_profiles(icao, out_dir, profile_script), False

    csv_files = sorted(out_dir.glob(f"{icao}_RWY_*_profile.csv"))
    if not csv_files:
        print(
            f"WARNING: No sloped runway profiles were generated for {icao}; "
            "using flat runway elevations from apt.dat.",
            file=sys.stderr,
        )
        return generate_flat_runway_profiles(icao, out_dir, profile_script), False
    return csv_files, True


def generate_flat_runway_profiles(
    icao: str, out_dir: Path, profile_script: Path
) -> list[Path]:
    """Write flat runway CSVs from apt.dat geometry when terrain extraction fails."""
    spec = importlib.util.spec_from_file_location("runway_profile_exporter", profile_script)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load runway metadata from {profile_script}")
    runway_exporter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runway_exporter)

    custom_folders, global_folders = runway_exporter.get_scenery_layers(
        runway_exporter.DEFAULT_XPLANE_ROOT,
        runway_exporter.DEFAULT_ASSETS_ROOT,
    )
    airport = runway_exporter.find_airport_runways(
        icao, custom_folders + global_folders, "DEFAULT"
    )
    if airport is None:
        raise FileNotFoundError(
            f"Airport {icao} with land runways was not found in X-Plane scenery."
        )

    profile_paths = []
    for runway in airport["runways"]:
        runway_id = f"{runway['rwy1_id']}_{runway['rwy2_id']}"
        profile_path = out_dir / f"{icao}_RWY_{runway_id}_profile.csv"
        runway_length_m = haversine_m(
            runway["lat1"],
            runway["lon1"],
            runway["lat2"],
            runway["lon2"],
        )
        sample_count = max(
            25,
            int(runway_length_m // 5) + 1,
        )
        with profile_path.open("w", newline="", encoding="utf-8") as profile_file:
            writer = csv.writer(profile_file)
            writer.writerow(
                [
                    "icao",
                    "runway",
                    "distance_m",
                    "latitude",
                    "longitude",
                    "elevation_ft",
                    "slope_pct",
                ]
            )
            for index in range(sample_count):
                fraction = index / (sample_count - 1)
                writer.writerow(
                    [
                        icao,
                        f"{runway['rwy1_id']}/{runway['rwy2_id']}",
                        f"{runway_length_m * fraction:.2f}",
                        f"{runway['lat1'] + (runway['lat2'] - runway['lat1']) * fraction:.7f}",
                        f"{runway['lon1'] + (runway['lon2'] - runway['lon1']) * fraction:.7f}",
                        f"{airport['elev_ft']:.2f}",
                        "0.000",
                    ]
                )
        profile_paths.append(profile_path)

    if not profile_paths:
        raise FileNotFoundError(f"No runway metadata found for {icao} in apt.dat.")
    print(f"Created {len(profile_paths)} flat runway references for {icao} from apt.dat.")
    return profile_paths


def load_runway_profile_csv(csv_path: Path) -> dict:
    dists, lats, lons, elevs, slopes = [], [], [], [], []
    icao, rwy_pair = "", ""
    with csv_path.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            icao = row["icao"].strip()
            rwy_pair = row["runway"].strip()
            dists.append(float(row["distance_m"]))
            lats.append(float(row["latitude"]))
            lons.append(float(row["longitude"]))
            elevs.append(float(row["elevation_ft"]))
            slopes.append(float(row["slope_pct"]))

    parts = rwy_pair.split("/")
    rwy1 = parts[0] if len(parts) >= 1 else "RWY1"
    rwy2 = parts[1] if len(parts) >= 2 else "RWY2"
    return {
        "csv_path": csv_path,
        "icao": icao,
        "rwy_pair": rwy_pair,
        "rwy1": rwy1,
        "rwy2": rwy2,
        "dist_m": np.array(dists),
        "lat": np.array(lats),
        "lon": np.array(lons),
        "elev_ft": np.array(elevs),
        "slope_pct": np.array(slopes),
    }


def detect_approached_runway(flight: dict, profiles: list[dict], distance_before_thr_nm: float) -> dict:
    """
    Evaluates both runway directions (rwy1->rwy2 and rwy2->rwy1) for every runway at the
    destination airport and selects the one best aligned with the final approach & rollout.
    """
    n_total = len(flight["lat"])
    start_scan = max(0, int(n_total * 0.50))
    lats = flight["lat"][start_scan:]
    lons = flight["lon"][start_scan:]

    best_match = None
    best_score = float("inf")
    search_nm = max(3.0, distance_before_thr_nm)
    approach_m = search_nm * NM_TO_M

    for prof in profiles:
        for reversed_dir in (False, True):
            if not reversed_dir:
                thr_id, end_id = prof["rwy1"], prof["rwy2"]
                thr_lat, thr_lon = float(prof["lat"][0]), float(prof["lon"][0])
                end_lat, end_lon = float(prof["lat"][-1]), float(prof["lon"][-1])
                rwy_dist_m = prof["dist_m"].copy()
                rwy_elev_ft = prof["elev_ft"].copy()
            else:
                thr_id, end_id = prof["rwy2"], prof["rwy1"]
                thr_lat, thr_lon = float(prof["lat"][-1]), float(prof["lon"][-1])
                end_lat, end_lon = float(prof["lat"][0]), float(prof["lon"][0])
                rwy_dist_m = prof["dist_m"][-1] - prof["dist_m"][::-1]
                rwy_elev_ft = prof["elev_ft"][::-1].copy()

            along_m, cross_m, rwy_len_m = project_to_runway_frame(
                lats, lons, thr_lat, thr_lon, end_lat, end_lon
            )

            in_corridor = (along_m >= -approach_m) & (along_m <= rwy_len_m + 200.0) & (np.abs(cross_m) < 800.0)
            on_rwy = (along_m >= -50.0) & (along_m <= rwy_len_m + 50.0) & (np.abs(cross_m) < 100.0)

            if np.sum(in_corridor) < 5 or np.sum(on_rwy) < 3:
                continue

            corr_along = along_m[in_corridor]
            if corr_along[-1] <= corr_along[0]:
                continue

            mean_abs_cross = float(np.mean(np.abs(cross_m[on_rwy])))
            score = mean_abs_cross - 0.5 * np.sum(on_rwy)
            if score < best_score:
                best_score = score
                best_match = {
                    "prof": prof,
                    "reversed": reversed_dir,
                    "thr_id": thr_id,
                    "end_id": end_id,
                    "thr_lat": thr_lat,
                    "thr_lon": thr_lon,
                    "end_lat": end_lat,
                    "end_lon": end_lon,
                    "rwy_dist_m": rwy_dist_m,
                    "rwy_elev_ft": rwy_elev_ft,
                    "rwy_len_m": rwy_len_m,
                }

    if best_match is None:
        raise RuntimeError("Could not match the flight CSV arrival trajectory to any runway at destination.")
    return best_match


# ==============================================================================
# 5. TOUCHDOWN DETECTION & TOP-DOWN RUNWAY RENDERER
# ==============================================================================
def detect_touchdown(
    along_m: np.ndarray,
    cross_m: np.ndarray,
    wheel_alt_ft: np.ndarray,
    rwy_dist_m: np.ndarray,
    rwy_elev_ft: np.ndarray,
    flight_sub: dict,
) -> dict | None:
    """Finds the exact main-gear touchdown index, position, and vertical rate."""
    rwy_surface_at_ac = np.interp(along_m, rwy_dist_m, rwy_elev_ft)
    agl_ft = wheel_alt_ft - rwy_surface_at_ac
    gear = flight_sub["gear_agl"]

    td_idx = None
    if np.any(~np.isnan(gear)):
        on_rwy_mask = (along_m >= -50.0) & (along_m <= rwy_dist_m[-1])
        valid_gear = gear[on_rwy_mask & ~np.isnan(gear)]
        if len(valid_gear) > 0:
            ground_gear = float(np.median(valid_gear[valid_gear <= np.percentile(valid_gear, 40)]))
            airborne_seen = False
            for i in range(len(gear)):
                if np.isnan(gear[i]):
                    continue
                if along_m[i] < -200.0 and gear[i] > ground_gear + 5.0:
                    airborne_seen = True
                if airborne_seen and along_m[i] >= -30.0 and gear[i] <= ground_gear + 0.35:
                    td_idx = i
                    break

    if td_idx is None:
        for i in range(1, len(agl_ft)):
            if along_m[i] >= -30.0 and agl_ft[i - 1] > 1.5 and agl_ft[i] <= 1.5:
                td_idx = i
                break

    if td_idx is None:
        return None

    td_fpm = float("nan")
    vvi = flight_sub["vvi"]
    if not np.isnan(vvi[td_idx]):
        pre_start = max(0, td_idx - 5)
        pre_vvi = vvi[pre_start : td_idx + 1]
        pre_vvi = pre_vvi[~np.isnan(pre_vvi)]
        if len(pre_vvi) > 0:
            td_fpm = float(np.median(pre_vvi))
    if np.isnan(td_fpm) and td_idx >= 2:
        dt = flight_sub["time"][td_idx] - flight_sub["time"][max(0, td_idx - 3)]
        dz = wheel_alt_ft[td_idx] - wheel_alt_ft[max(0, td_idx - 3)]
        if dt > 0.05:
            td_fpm = (dz / dt) * 60.0

    return {
        "idx": td_idx,
        "along_m": float(along_m[td_idx]),
        "cross_m": float(cross_m[td_idx]),
        "elev_ft": float(wheel_alt_ft[td_idx]),
        "fpm": td_fpm,
    }


def draw_topdown_runway(ax, rwy_len_m: float, rwy_width_m: float, thr_id: str, end_id: str):
    """Draws an ICAO/FAA-style top-down runway plan-view inside the lateral subplot."""
    half_w = rwy_width_m / 2.0

    ax.set_facecolor("#dfe5d8")

    pavement = patches.Rectangle(
        (0.0, -half_w),
        rwy_len_m,
        rwy_width_m,
        facecolor="#383c42",
        edgecolor="#ffffff",
        linewidth=1.1,
        zorder=2,
    )
    ax.add_patch(pavement)

    stripe_len = min(30.0, rwy_len_m * 0.025)
    stripe_margin_x = 6.0
    n_stripes = max(4, int(round(rwy_width_m / 3.75)) // 2 * 2)
    ys = np.linspace(-half_w * 0.84, half_w * 0.84, n_stripes)
    stripe_w = (half_w * 1.68) / (n_stripes * 1.65)

    for y_c in ys:
        ax.add_patch(
            patches.Rectangle(
                (stripe_margin_x, y_c - stripe_w / 2.0),
                stripe_len,
                stripe_w,
                facecolor="#f5f5f5",
                edgecolor="none",
                zorder=3,
            )
        )
        ax.add_patch(
            patches.Rectangle(
                (rwy_len_m - stripe_margin_x - stripe_len, y_c - stripe_w / 2.0),
                stripe_len,
                stripe_w,
                facecolor="#f5f5f5",
                edgecolor="none",
                zorder=3,
            )
        )

    font_sz = max(7.5, min(10.5, rwy_width_m * 0.24))
    text_offset = stripe_margin_x + stripe_len + min(55.0, rwy_len_m * 0.045)
    ax.text(
        text_offset,
        0.0,
        thr_id,
        color="#f5f5f5",
        fontsize=font_sz,
        fontweight="bold",
        ha="center",
        va="center",
        rotation=-90,
        zorder=4,
    )
    ax.text(
        rwy_len_m - text_offset,
        0.0,
        end_id,
        color="#f5f5f5",
        fontsize=font_sz,
        fontweight="bold",
        ha="center",
        va="center",
        rotation=90,
        zorder=4,
    )

    if rwy_len_m > 900.0:
        aim_x = min(300.0, rwy_len_m * 0.18)
        aim_len = min(45.0, rwy_len_m * 0.03)
        aim_w = half_w * 0.24
        for x_pos in (aim_x, rwy_len_m - aim_x - aim_len):
            for sign in (-1.0, 1.0):
                ax.add_patch(
                    patches.Rectangle(
                        (x_pos, sign * half_w * 0.48 - aim_w / 2.0),
                        aim_len,
                        aim_w,
                        facecolor="#f5f5f5",
                        edgecolor="none",
                        zorder=3,
                    )
                )

    c_start = text_offset + min(45.0, rwy_len_m * 0.035)
    c_end = rwy_len_m - c_start
    if c_end > c_start:
        ax.plot(
            [c_start, c_end],
            [0.0, 0.0],
            color="#f5f5f5",
            linestyle=(0, (12, 10)),
            linewidth=1.1,
            zorder=3,
        )


# ==============================================================================
# 6. COMBINED ARRIVAL & RUNWAY PROFILE PLOTTER
# ==============================================================================
def plot_flight_on_runway(
    flight_csv: Path,
    match: dict,
    flight: dict,
    rwy_width_m: float,
    distance_before_thr_nm: float,
    show_runway_visual: bool,
    lateral_margin_m: float,
    lateral_auto: bool,
    runway_profile_available: bool,
    out_png: Path,
    out_json: Path,
):
    thr_id = match["thr_id"]
    end_id = match["end_id"]
    rwy_dist_m = match["rwy_dist_m"]
    rwy_elev_ft = match["rwy_elev_ft"]
    rwy_len_m = match["rwy_len_m"]
    icao = match["prof"]["icao"]

    # Keep enough trailing samples to cover longer configurable approach distances
    n_total = len(flight["lat"])
    start_scan = max(0, int(n_total * 0.35))
    sub = {k: v[start_scan:] for k, v in flight.items()}

    along_m, cross_m, _ = project_to_runway_frame(
        sub["lat"], sub["lon"], match["thr_lat"], match["thr_lon"], match["end_lat"], match["end_lon"]
    )

    on_ground = (along_m >= -20.0) & (along_m <= rwy_len_m + 20.0) & (np.abs(cross_m) < rwy_width_m)
    wheel_alt_ft, alt_label = compute_wheel_altitude_ft(sub, on_ground)

    # Trim trajectory strictly to [ -distance_before_thr_nm .. rollout stop ]
    min_x_m = -abs(distance_before_thr_nm) * NM_TO_M
    in_window = (along_m >= min_x_m) & (along_m <= rwy_len_m + 300.0)
    if not np.any(in_window):
        raise RuntimeError(
            f"No flight samples found within {distance_before_thr_nm} NM before the landing threshold."
        )

    idx_candidates = np.where(in_window)[0]
    segment_starts = np.flatnonzero(np.diff(idx_candidates) > 1) + 1
    first_idx = (
        int(idx_candidates[segment_starts[-1]])
        if segment_starts.size
        else int(idx_candidates[0])
    )
    last_idx = int(idx_candidates[-1])
    # Ignore earlier overflights that only happen to share the runway's along-track window.
    for i in idx_candidates[idx_candidates >= first_idx]:
        if along_m[i] > 100.0 and abs(cross_m[i]) > rwy_width_m * 0.85:
            last_idx = int(i)
            break

    along_w = along_m[first_idx : last_idx + 1]
    cross_w = cross_m[first_idx : last_idx + 1]
    alt_w = wheel_alt_ft[first_idx : last_idx + 1]
    sub_w = {k: v[first_idx : last_idx + 1] for k, v in sub.items()}

    # Align runway DEM slightly if grounded rollout terrain differs from raw DEM
    ground_mask_w = (along_w >= 0.0) & (along_w <= rwy_len_m) & (np.abs(cross_w) <= rwy_width_m * 0.6)
    if np.any(~np.isnan(sub_w["gear_agl"])):
        g_vals = sub_w["gear_agl"][ground_mask_w & ~np.isnan(sub_w["gear_agl"])]
        if len(g_vals) > 0:
            min_g = float(np.median(g_vals[g_vals <= np.percentile(g_vals, 35)]))
            grounded_pts = ground_mask_w & (sub_w["gear_agl"] <= min_g + 0.35)
            if np.sum(grounded_pts) >= 3:
                dem_at_pts = np.interp(along_w[grounded_pts], rwy_dist_m, rwy_elev_ft)
                mesh_shift = float(np.median(alt_w[grounded_pts] - dem_at_pts))
                if abs(mesh_shift) < 40.0:
                    rwy_elev_ft = rwy_elev_ft + mesh_shift

    thr_idx = int(np.argmin(np.abs(along_w)))
    tch_ft = float(alt_w[thr_idx] - rwy_elev_ft[0])

    td = detect_touchdown(along_w, cross_w, alt_w, rwy_dist_m, rwy_elev_ft, sub_w)
    derived_vertical_speed = derive_vertical_speed_fpm(sub_w["time"], alt_w)

    filename_parts = flight_csv.stem.split("_")
    landing_data = {
        "version": 1,
        "airport": icao,
        "runway": thr_id,
        "oppositeRunway": end_id,
        "runwayHeadingTrueDeg": initial_bearing_deg(
            match["thr_lat"], match["thr_lon"], match["end_lat"], match["end_lon"]
        ),
        "flight": flight_csv.stem,
        "date": filename_parts[0] if len(filename_parts) >= 5 else None,
        "time": filename_parts[1] if len(filename_parts) >= 5 else None,
        "aircraft": filename_parts[2] if len(filename_parts) >= 5 else "Unknown",
        "departure": filename_parts[-2] if len(filename_parts) >= 5 else None,
        "windowNm": distance_before_thr_nm,
        "runwayProfileSource": "terrain" if runway_profile_available else "flat",
        "runwayProfile": {
            "lengthM": float(rwy_len_m),
            "widthM": float(rwy_width_m),
            "distanceM": [float(value) for value in rwy_dist_m],
            "elevationFtMsl": [float(value) for value in rwy_elev_ft],
        },
        "touchdown": None
        if td is None
        else {
            "distanceM": float(td["along_m"]),
            "lateralOffsetM": float(td["cross_m"]),
            "altitudeFtMsl": float(td["elev_ft"]),
            "verticalSpeedFpm": float(td["fpm"]) if np.isfinite(td["fpm"]) else None,
        },
        "samples": [
            {
                "timeSeconds": float(sub_w["time"][index]),
                "distanceM": float(along_w[index]),
                "lateralOffsetM": float(cross_w[index]),
                "altitudeFtMsl": float(alt_w[index])
                if np.isfinite(alt_w[index])
                else None,
                "speedKias": float(sub_w["speed_kias"][index])
                if np.isfinite(sub_w["speed_kias"][index])
                else None,
                "verticalSpeedFpm": float(sub_w["vvi"][index])
                if np.isfinite(sub_w["vvi"][index])
                else (
                    float(derived_vertical_speed[index])
                    if np.isfinite(derived_vertical_speed[index])
                    else None
                ),
                "headingTrueDeg": float(sub_w["heading_true_deg"][index]) % 360.0
                if np.isfinite(sub_w["heading_true_deg"][index])
                else None,
                "windSpeedKts": float(sub_w["wind_speed_kts"][index])
                if np.isfinite(sub_w["wind_speed_kts"][index])
                else None,
                "windFromTrueDeg": float(sub_w["wind_from_true_deg"][index]) % 360.0
                if np.isfinite(sub_w["wind_from_true_deg"][index])
                else None,
            }
            for index in range(len(along_w))
        ],
    }

    fig, (ax_vert, ax_lat) = plt.subplots(
        2,
        1,
        figsize=(12.5, 6.6),
        dpi=150,
        sharex=True,
        gridspec_kw={"height_ratios": [3.1, 1.0], "hspace": 0.12},
    )

    # --- TOP SUBPLOT: VERTICAL ELEVATION PROFILE ---
    x_left_pad = min(min_x_m - 120.0, -250.0) if distance_before_thr_nm > 0 else -250.0
    x_right_pad = rwy_len_m + max(220.0, rwy_len_m * 0.06)

    y_all = np.concatenate([rwy_elev_ft, alt_w])
    min_y = math.floor((np.nanmin(y_all) - 25.0) / 25.0) * 25.0
    max_y = math.ceil((np.nanmax(y_all) + 45.0) / 25.0) * 25.0

    ax_vert.fill_between(rwy_dist_m, min_y, rwy_elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)
    ax_vert.plot(
        rwy_dist_m,
        rwy_elev_ft,
        color="#222222",
        linewidth=2.8,
        zorder=4,
        label=f"RWY {thr_id}/{end_id} Surface Profile",
    )

    if distance_before_thr_nm > 0:
        gs_x = np.linspace(x_left_pad, 0.0, 100)
        gs_y = (rwy_elev_ft[0] + 50.0) + (-gs_x) * math.tan(math.radians(3.0)) * M_TO_FT
        ax_vert.plot(
            gs_x,
            gs_y,
            color="#4a779d",
            linestyle="--",
            linewidth=1.1,
            zorder=3,
            label="3.0° Reference Glideslope (50 ft TCH)",
        )

    ax_vert.plot(
        along_w,
        alt_w,
        color="#c0392b",
        linewidth=2.1,
        zorder=5,
        label=f"Aircraft Path ({alt_label})",
    )

    ax_vert.vlines([0.0, rwy_len_m], min_y, [rwy_elev_ft[0], rwy_elev_ft[-1]], colors="#777777", linestyles=":", lw=1.0)
    ax_vert.scatter([0.0, rwy_len_m], [rwy_elev_ft[0], rwy_elev_ft[-1]], color="#1f618d", s=35, zorder=6)

    ax_vert.annotate(
        f"THR {thr_id}\n{rwy_elev_ft[0]:.0f} ft ({rwy_elev_ft[0] * FT_TO_M:.1f} m)",
        xy=(0.0, rwy_elev_ft[0]),
        xytext=(-14, 18),
        textcoords="offset points",
        ha="right",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.28", fc="white", ec="#1f618d", lw=1),
        arrowprops=dict(arrowstyle="->", color="#1f618d"),
        zorder=8,
    )
    ax_vert.annotate(
        f"END {end_id}\n{rwy_elev_ft[-1]:.0f} ft ({rwy_elev_ft[-1] * FT_TO_M:.1f} m)",
        xy=(rwy_len_m, rwy_elev_ft[-1]),
        xytext=(-10, 18),
        textcoords="offset points",
        ha="right",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.28", fc="white", ec="#1f618d", lw=1),
        arrowprops=dict(arrowstyle="->", color="#1f618d"),
        zorder=8,
    )

    td_summary = ""
    if td is not None:
        td_ft = td["along_m"] * M_TO_FT
        td_summary = f" | TDZ: {td['along_m']:+.0f} m"
        ax_vert.axvline(td["along_m"], color="#1e8449", linestyle="--", linewidth=1.1, alpha=0.85, zorder=6)
        ax_vert.scatter(
            [td["along_m"]],
            [td["elev_ft"]],
            marker="v",
            s=85,
            color="#27ae60",
            edgecolor="#145a32",
            linewidth=1.1,
            zorder=9,
            label="Touchdown Point",
        )
        fpm_str = f"\nRate: {td['fpm']:.0f} fpm" if not np.isnan(td["fpm"]) else ""
        ax_vert.annotate(
            f"Touchdown: {td['along_m']:+.0f} m ({td_ft:+.0f} ft)\nElev: {td['elev_ft']:.0f} ft MSL{fpm_str}",
            xy=(td["along_m"], td["elev_ft"]),
            xytext=(14, 28),
            textcoords="offset points",
            ha="left",
            fontsize=8.5,
            fontweight="bold",
            color="#145a32",
            bbox=dict(boxstyle="round,pad=0.3", fc="#eafaf1", ec="#27ae60", lw=1.1),
            arrowprops=dict(arrowstyle="->", color="#27ae60", lw=1.1),
            zorder=9,
        )

    ax_vert.set_xlim(x_left_pad, x_right_pad)
    ax_vert.set_ylim(min_y, max_y)
    ax_vert.set_ylabel("Altitude / Elevation (ft MSL)", fontsize=9.5, fontweight="bold")
    ax_vert.grid(True, linestyle="--", alpha=0.4, zorder=1)
    ax_vert.legend(loc="upper right", fontsize=8.5, framealpha=0.92)

    ax_nm = ax_vert.twiny()
    ax_nm.set_xlim(x_left_pad / NM_TO_M, x_right_pad / NM_TO_M)
    ax_nm.set_xlabel("Distance relative to landing threshold (NM)", fontsize=9, fontweight="bold")

    fig.suptitle(
        f"{icao} — RWY {thr_id} Arrival Profile ({flight_csv.name})\n"
        f"Runway Length: {rwy_len_m:.0f} m ({rwy_len_m * M_TO_FT:.0f} ft) | "
        f"Window: {distance_before_thr_nm:g} NM | TCH: {tch_ft:.0f} ft{td_summary}",
        fontsize=11,
        fontweight="bold",
        y=0.98,
    )

    # --- BOTTOM SUBPLOT: LATERAL OFFSET / TOP-DOWN RUNWAY VIEW ---
    if show_runway_visual:
        draw_topdown_runway(ax_lat, rwy_len_m, rwy_width_m, thr_id, end_id)
        ax_lat.grid(True, linestyle=":", color="#8a9485", alpha=0.45, zorder=1)
    else:
        ax_lat.axhline(0.0, color="#666666", linestyle="--", linewidth=1.0, zorder=2)
        ax_lat.axhspan(-rwy_width_m / 2.0, rwy_width_m / 2.0, color="#e0e0e0", alpha=0.5, zorder=1)
        ax_lat.grid(True, linestyle="--", alpha=0.4, zorder=1)

    ax_lat.plot(along_w, cross_w, color="#e74c3c" if show_runway_visual else "#8e44ad", linewidth=1.8, zorder=5)

    if td is not None:
        ax_lat.axvline(td["along_m"], color="#1e8449", linestyle="--", linewidth=1.1, alpha=0.85, zorder=6)
        ax_lat.scatter(
            [td["along_m"]],
            [td["cross_m"]],
            color="#27ae60",
            edgecolor="white",
            linewidth=0.9,
            s=40,
            zorder=7,
        )

    if not lateral_auto:
        half_span = (rwy_width_m / 2.0) + max(0.0, lateral_margin_m)
        ax_lat.set_ylim(-half_span, half_span)

    ax_lat.set_xlabel("Distance along runway axis from landing threshold (m)", fontsize=9.5, fontweight="bold")
    ax_lat.set_ylabel(f"Lateral Offset (m)\n(RWY width: {rwy_width_m:.0f} m)", fontsize=8.5, fontweight="bold")

    fig.subplots_adjust(top=0.84, bottom=0.09, left=0.08, right=0.97)
    plt.savefig(out_png)
    print(f"Saved flight-to-runway profile chart to: {out_png}")
    temporary_path = out_json.with_name(f".{out_json.name}.tmp")
    try:
        with temporary_path.open("w", encoding="utf-8") as data_file:
            json.dump(landing_data, data_file, ensure_ascii=False, allow_nan=False)
            data_file.write("\n")
        temporary_path.replace(out_json)
    finally:
        temporary_path.unlink(missing_ok=True)
    print(f"Saved interactive landing data to: {out_json}")


# ==============================================================================
# MAIN ENTRY POINT
# ==============================================================================
def extract_destination_icao(flight_csv: Path) -> str:
    stem_parts = flight_csv.stem.split("_")
    dest = stem_parts[-1].upper().strip()
    if not re.match(r"^[A-Z0-9]{4}$", dest):
        raise ValueError(
            f"Could not extract 4-letter destination ICAO code from '{flight_csv.name}'. "
            "Expected naming pattern like YYYYMMDD_HHMM_TYPE_ORIG_DEST.csv"
        )
    return dest


def main():
    parser = argparse.ArgumentParser(
        description="Map an X-Plane 12 flight CSV onto its destination runway profile."
    )
    parser.add_argument("--flight", required=True, help="Path to X-Plane 12 flight CSV file.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path.cwd(),
        help="Parent directory for per-airport landing profiles (default: current directory).",
    )
    parser.add_argument(
        "--distance-before-thr-nm",
        "--approach-nm",
        dest="distance_before_thr_nm",
        type=float,
        default=3.0,
        help="Distance before landing threshold to display in NM (default: 3.0).",
    )
    parser.add_argument(
        "--no-runway-visual",
        action="store_true",
        help="Disable top-down runway markings and show the simple lateral grid view.",
    )
    parser.add_argument(
        "--lateral-margin-m",
        type=float,
        default=15.0,
        help="Extra lateral margin (m) beyond each runway edge in bottom view (default: 15.0).",
    )
    parser.add_argument(
        "--lateral-auto",
        action="store_true",
        help="Auto-scale lateral offset axis to fit the entire approach turn.",
    )
    args = parser.parse_args()

    if args.distance_before_thr_nm < 0:
        raise ValueError("--distance-before-thr-nm must be >= 0.")

    flight_csv = Path(args.flight).resolve()
    if not flight_csv.exists():
        raise FileNotFoundError(f"Flight CSV not found: {flight_csv}")

    dest_icao = extract_destination_icao(flight_csv)
    out_dir = args.output_dir.resolve() / dest_icao
    script_dir = Path(__file__).resolve().parent

    profile_script = find_runway_profile_script(script_dir)
    profile_csvs, runway_profile_available = generate_runway_profiles(
        dest_icao, out_dir, profile_script
    )

    profiles = [load_runway_profile_csv(p) for p in profile_csvs]
    flight = load_flight_csv(flight_csv)
    match = detect_approached_runway(flight, profiles, args.distance_before_thr_nm)

    rwy_width_m = get_runway_width_from_scenery(dest_icao, match["thr_id"], match["end_id"])
    out_png = out_dir / f"{flight_csv.stem}_{dest_icao}_RWY_{match['thr_id']}_flight_profile.png"
    out_json = out_dir / f"{flight_csv.stem}_{dest_icao}_RWY_{match['thr_id']}_landing_data.json"

    print(
        f"Matched approach to {dest_icao} RWY {match['thr_id']} "
        f"(length {match['rwy_len_m']:.0f} m, width {rwy_width_m:.0f} m)"
    )
    plot_flight_on_runway(
        flight_csv=flight_csv,
        match=match,
        flight=flight,
        rwy_width_m=rwy_width_m,
        distance_before_thr_nm=args.distance_before_thr_nm,
        show_runway_visual=not args.no_runway_visual,
        lateral_margin_m=args.lateral_margin_m,
        lateral_auto=args.lateral_auto,
        runway_profile_available=runway_profile_available,
        out_png=out_png,
        out_json=out_json,
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Map X-Plane 12 Flight Data CSV onto Runway Longitudinal Slope Profile

Automates:
1. Extracting destination ICAO code from the flight CSV filename
   (e.g., 20261026_1045_B738_EDDC_EDDF.csv -> EDDF).
2. Creating a subdirectory named after the destination ICAO code (./EDDF/).
3. Running runway_profile-v14.py for that ICAO code with --csv so all
   runway profile PNGs and CSVs land inside ./EDDF/.
4. Scanning the final approach phase (last N nautical miles before the runway)
   using lat_deg, lon_deg, and true geometric altitude (CG_ftMSL - gear_ftagl,
   with fallbacks to CG_ftMSL, terrn_ftMSL, and QNH-corrected p-alt_ftMSL) to
   automatically identify the approached runway end.
5. Aligning the runway elevation profile to the actual in-sim runway surface
   (via terrn_ftMSL / wheel rollout height) when desired so the main gear
   contact patch touches the runway surface cleanly at 0 ft AGL.
6. Generating an approach & rollout overlay chart inside ./EDDF/.
"""

import argparse
import csv
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import matplotlib.pyplot as plt

M_TO_FT = 3.280839895
FT_TO_M = 1.0 / M_TO_FT
NM_TO_M = 1852.0


# ==============================================================================
# 1. FILENAME & SCRIPT DISCOVERY
# ==============================================================================
def extract_destination_icao(flight_csv: Path) -> str:
    """
    Extracts destination ICAO code from filenames like:
      20261026_1045_B738_EDDC_EDDF.csv -> EDDF
    """
    stem = flight_csv.stem.strip()
    parts = [p for p in re.split(r"[_\-\s]+", stem) if p]
    if parts and re.fullmatch(r"[A-Za-z0-9]{4}", parts[-1]):
        return parts[-1].upper()

    matches = re.findall(r"(?<![A-Za-z0-9])([A-Za-z]{4})(?![A-Za-z0-9])", stem)
    if matches:
        return matches[-1].upper()

    raise ValueError(
        f"Could not extract destination ICAO code from flight filename '{flight_csv.name}'. "
        "Expected pattern like YYYYMMDD_HHMM_TYPE_ORIG_DEST.csv (or pass --icao)."
    )


def find_runway_profile_script(explicit_path: str | None = None) -> Path:
    """Locates runway_profile-v14.py (or runway_profile_v14.py) in common directories."""
    if explicit_path:
        p = Path(explicit_path).expanduser().resolve()
        if p.exists():
            return p
        raise FileNotFoundError(f"Specified runway profile script not found: {p}")

    script_dir = Path(__file__).resolve().parent
    cwd = Path.cwd()
    candidate_names = [
        "runway_profile-v14.py",
        "runway_profile_v14.py",
        "runway_profile-v13.py",
        "runway_profile.py",
    ]
    search_dirs = [
        script_dir,
        cwd,
        script_dir.parent / "RunwayProfileExporter",
        cwd.parent / "RunwayProfileExporter",
    ]

    for d in search_dirs:
        if not d.exists():
            continue
        for name in candidate_names:
            candidate = d / name
            if candidate.exists():
                return candidate.resolve()

    raise FileNotFoundError(
        "Could not find 'runway_profile-v14.py' in the current directory, script directory, "
        "or '../RunwayProfileExporter'. Pass its location via --profile-script."
    )


# ==============================================================================
# 2. FLIGHT CSV PARSER (TRUE GEOMETRIC WHEEL/CG ALTITUDE)
# ==============================================================================
def _find_col(headers: list[str], candidates: list[str]) -> str | None:
    norm_map = {re.sub(r"[^a-z0-9]", "", h.lower()): h for h in headers}
    for cand in candidates:
        key = re.sub(r"[^a-z0-9]", "", cand.lower())
        if key in norm_map:
            return norm_map[key]
    return None


def load_flight_csv(flight_csv: Path) -> dict[str, np.ndarray | str]:
    """
    Loads lat_deg, lon_deg, and altitude columns from X-Plane 12 CSV.
    Prefers true geometric wheel altitude (CG_ftMSL - gear_ftagl) or CG_ftMSL,
    falling back to QNH-corrected p-alt_ftMSL if needed.
    """
    if not flight_csv.exists():
        raise FileNotFoundError(f"Flight CSV not found: {flight_csv}")

    with flight_csv.open("r", encoding="utf-8", errors="ignore", newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.DictReader(f, delimiter=delimiter)
        if not reader.fieldnames:
            raise ValueError(f"Flight CSV '{flight_csv}' has no header row.")

        headers = [h.strip() for h in reader.fieldnames if h is not None]
        lat_col = _find_col(headers, ["lat_deg", "lat", "latitude"])
        lon_col = _find_col(headers, ["lon_deg", "lon", "longitude"])
        cg_col = _find_col(headers, ["CG_ftMSL", "cg_ftmsl", "cg_msl"])
        gear_col = _find_col(headers, ["gear_ftagl", "gear_agl", "gear_ft"])
        terrn_col = _find_col(headers, ["terrn_ftMSL", "terrn_ftmsl", "terrain_ftmsl"])
        palt_col = _find_col(headers, ["p-alt_ftMSL", "p_alt_ftmsl", "palt_ftmsl", "alt_ftmsl", "elevation_ft"])

        if not lat_col or not lon_col:
            raise ValueError(
                f"Missing required coordinate columns in '{flight_csv.name}'. "
                f"Found headers: {headers}"
            )
        if not any([cg_col, palt_col]):
            raise ValueError(
                f"Missing altitude columns (CG_ftMSL or p-alt_ftMSL) in '{flight_csv.name}'. "
                f"Found headers: {headers}"
            )

        lats, lons = [], []
        cgs, gears, terrns, palts = [], [], [], []

        for row in reader:
            try:
                lat = float(row[lat_col].strip())
                lon = float(row[lon_col].strip())
                if not (math.isfinite(lat) and math.isfinite(lon)):
                    continue
                if abs(lat) < 1e-6 and abs(lon) < 1e-6:
                    continue

                cg_val = float(row[cg_col].strip()) if (cg_col and row.get(cg_col, "").strip()) else np.nan
                gear_val = float(row[gear_col].strip()) if (gear_col and row.get(gear_col, "").strip()) else np.nan
                terrn_val = float(row[terrn_col].strip()) if (terrn_col and row.get(terrn_col, "").strip()) else np.nan
                palt_val = float(row[palt_col].strip()) if (palt_col and row.get(palt_col, "").strip()) else np.nan

                lats.append(lat)
                lons.append(lon)
                cgs.append(cg_val)
                gears.append(gear_val)
                terrns.append(terrn_val)
                palts.append(palt_val)
            except (ValueError, KeyError, AttributeError):
                continue

    if len(lats) < 10:
        raise ValueError(f"Insufficient valid telemetry rows ({len(lats)}) in '{flight_csv.name}'.")

    lat_arr = np.array(lats, dtype=float)
    lon_arr = np.array(lons, dtype=float)
    cg_arr = np.array(cgs, dtype=float)
    gear_arr = np.array(gears, dtype=float)
    terrn_arr = np.array(terrns, dtype=float)
    palt_arr = np.array(palts, dtype=float)

    # Determine the best geometric altitude series
    has_cg = np.count_nonzero(np.isfinite(cg_arr)) > len(lat_arr) * 0.5
    has_gear = np.count_nonzero(np.isfinite(gear_arr)) > len(lat_arr) * 0.5
    has_terrn = np.count_nonzero(np.isfinite(terrn_arr)) > len(lat_arr) * 0.5
    has_palt = np.count_nonzero(np.isfinite(palt_arr)) > len(lat_arr) * 0.5

    if has_cg and has_gear:
        # True geometric altitude of main landing gear contact patch (0 ft AGL on ground!)
        alt_arr = cg_arr - np.maximum(0.0, gear_arr)
        alt_source = "Main Gear Geometric Altitude (CG_ftMSL - gear_ftagl)"
    elif has_cg:
        alt_arr = cg_arr
        alt_source = "Aircraft CG Geometric Altitude (CG_ftMSL)"
    elif has_palt and has_terrn and has_gear:
        # Compute exact QNH pressure-altitude bias from valid samples:
        # true_alt = terrn_ftMSL + gear_ftagl; bias = median(true_alt - p-alt_ftMSL)
        valid = np.isfinite(palt_arr) & np.isfinite(terrn_arr) & np.isfinite(gear_arr)
        qnh_bias_ft = float(np.median((terrn_arr[valid] + gear_arr[valid]) - palt_arr[valid]))
        alt_arr = palt_arr + qnh_bias_ft - np.maximum(0.0, gear_arr)
        alt_source = f"QNH-Corrected Wheel Altitude (p-alt_ftMSL {qnh_bias_ft:+.1f} ft - gear_ftagl)"
    elif has_palt:
        alt_arr = palt_arr
        alt_source = "Pressure Altitude (p-alt_ftMSL)"
    else:
        raise ValueError("No valid numeric altitude samples found in flight CSV.")

    # Filter out any residual NaNs
    valid_mask = np.isfinite(lat_arr) & np.isfinite(lon_arr) & np.isfinite(alt_arr)
    return {
        "lat": lat_arr[valid_mask],
        "lon": lon_arr[valid_mask],
        "alt_ft": alt_arr[valid_mask],
        "cg_ft": cg_arr[valid_mask],
        "gear_ft": gear_arr[valid_mask],
        "terrn_ft": terrn_arr[valid_mask],
        "palt_ft": palt_arr[valid_mask],
        "has_gear": bool(has_gear),
        "has_terrn": bool(has_terrn),
        "alt_source": alt_source,
    }


# ==============================================================================
# 3. RUNWAY PROFILE CSV LOADER
# ==============================================================================
def load_generated_runway_csvs(output_dir: Path, icao: str) -> list[dict]:
    """Loads all runway profile CSVs generated in output_dir for the ICAO."""
    csv_files = sorted(output_dir.glob(f"{icao}_*_profile.csv"))
    if not csv_files:
        csv_files = sorted(output_dir.glob("*.csv"))

    profiles = []
    for csv_path in csv_files:
        with csv_path.open("r", encoding="utf-8", errors="ignore", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or "distance_m" not in reader.fieldnames:
                continue

            dists, lats, lons, elevs, slopes = [], [], [], [], []
            rwy_label = ""
            for row in reader:
                try:
                    rwy_label = row.get("runway", rwy_label).strip()
                    dists.append(float(row["distance_m"]))
                    lats.append(float(row["latitude"]))
                    lons.append(float(row["longitude"]))
                    elevs.append(float(row["elevation_ft"]))
                    slopes.append(float(row.get("slope_pct", 0.0)))
                except (ValueError, KeyError):
                    continue

            if len(dists) >= 2:
                profiles.append({
                    "csv_path": csv_path,
                    "icao": icao,
                    "runway": rwy_label or csv_path.stem,
                    "distance_m": np.array(dists, dtype=float),
                    "latitude": np.array(lats, dtype=float),
                    "longitude": np.array(lons, dtype=float),
                    "elevation_ft": np.array(elevs, dtype=float),
                    "slope_pct": np.array(slopes, dtype=float),
                })

    if not profiles:
        raise RuntimeError(
            f"No valid runway profile CSVs found in '{output_dir}' for {icao}."
        )
    return profiles


# ==============================================================================
# 4. GEOMETRY & APPROACHED RUNWAY DETECTION
# ==============================================================================
def project_flight_onto_runway(
    lat: np.ndarray,
    lon: np.ndarray,
    alt_ft: np.ndarray,
    rwy_profile: dict,
    reverse_direction: bool = False,
) -> dict:
    """
    Projects flight track coordinates onto a runway's local centerline coordinate frame:
      - along_m = 0 at the landing threshold
      - along_m < 0 on final approach before threshold
      - along_m > 0 along the runway toward the departure end
      - cross_m = signed lateral offset in meters (+ right, - left)
    """
    r_lat = rwy_profile["latitude"]
    r_lon = rwy_profile["longitude"]
    r_elev = rwy_profile["elevation_ft"]
    r_dist = rwy_profile["distance_m"]

    parts = [p.strip() for p in rwy_profile["runway"].split("/")]
    if len(parts) == 2:
        rwy_start_id, rwy_end_id = parts[0], parts[1]
    else:
        rwy_start_id, rwy_end_id = rwy_profile["runway"], "END"

    if reverse_direction:
        r_lat = r_lat[::-1]
        r_lon = r_lon[::-1]
        r_elev = r_elev[::-1]
        r_dist = r_dist[-1] - r_dist[::-1]
        rwy_start_id, rwy_end_id = rwy_end_id, rwy_start_id

    thr_lat, thr_lon = float(r_lat[0]), float(r_lon[0])
    end_lat, end_lon = float(r_lat[-1]), float(r_lon[-1])

    mean_lat_rad = math.radians(0.5 * (thr_lat + end_lat))
    m_per_deg_lat = 111132.92 - 559.82 * math.cos(2 * mean_lat_rad)
    m_per_deg_lon = 111412.84 * math.cos(mean_lat_rad)

    dx_rwy = (end_lon - thr_lon) * m_per_deg_lon
    dy_rwy = (end_lat - thr_lat) * m_per_deg_lat
    rwy_len_m = math.hypot(dx_rwy, dy_rwy)
    ux, uy = dx_rwy / rwy_len_m, dy_rwy / rwy_len_m

    # Right-hand perpendicular unit vector
    rx, ry = uy, -ux

    px = (lon - thr_lon) * m_per_deg_lon
    py = (lat - thr_lat) * m_per_deg_lat

    along_m = px * ux + py * uy
    cross_m = px * rx + py * ry

    return {
        "landing_rwy": rwy_start_id,
        "opposite_rwy": rwy_end_id,
        "pair_label": f"{rwy_start_id}/{rwy_end_id}",
        "rwy_len_m": rwy_len_m,
        "rwy_dist_m": r_dist,
        "rwy_elev_ft": r_elev,
        "along_m": along_m,
        "cross_m": cross_m,
        "alt_ft": alt_ft,
    }


def detect_approached_runway(
    flight: dict,
    profiles: list[dict],
    approach_nm: float = 3.0,
) -> tuple[dict, np.ndarray]:
    """
    Scans the flight data for the arrival phase (last `approach_nm` before the runway
    through rollout) and selects the runway end with the best geometric & vertical match.
    """
    lat = flight["lat"]
    lon = flight["lon"]
    alt_ft = flight["alt_ft"]
    approach_m = approach_nm * NM_TO_M

    best_score = float("inf")
    best_proj = None
    best_mask = None

    for prof in profiles:
        for reverse in (False, True):
            proj = project_flight_onto_runway(lat, lon, alt_ft, prof, reverse_direction=reverse)
            along_m = proj["along_m"]
            cross_m = proj["cross_m"]
            rwy_len = proj["rwy_len_m"]
            thr_elev = float(proj["rwy_elev_ft"][0])

            # Candidate window: from -approach_nm before threshold to +500m past departure end
            in_corridor = (
                (along_m >= -approach_m)
                & (along_m <= rwy_len + 500.0)
                & (np.abs(cross_m) <= 600.0)
            )
            if np.count_nonzero(in_corridor) < 8:
                continue

            # Focus on the last contiguous arrival segment (in case of touch-and-go or taxi)
            idx = np.where(in_corridor)[0]
            splits = np.where(np.diff(idx) > 10)[0]
            if len(splits) > 0:
                idx = idx[splits[-1] + 1 :]
            if len(idx) < 8:
                continue

            seg_along = along_m[idx]
            seg_cross = cross_m[idx]
            seg_alt = alt_ft[idx]

            # Check progression toward the runway (along_m should generally increase)
            delta_along = seg_along[-1] - seg_along[0]
            if delta_along < 300.0:
                continue

            # Must have points on approach before threshold AND near/on the runway
            has_approach = np.any((seg_along >= -approach_m) & (seg_along < 0.0))
            has_runway = np.any((seg_along >= -100.0) & (seg_along <= rwy_len))
            if not (has_approach and has_runway):
                continue

            # Check altitude near threshold / runway (within 1000 ft of runway elevation)
            near_rwy = (seg_along >= -500.0) & (seg_along <= rwy_len)
            if not np.any(near_rwy):
                continue
            min_agl = float(np.min(seg_alt[near_rwy]) - thr_elev)
            if min_agl > 800.0 or min_agl < -250.0:
                continue

            # Score by lateral alignment near threshold + minimum height above runway
            final_mask = (seg_along >= -1500.0) & (seg_along <= rwy_len * 0.75)
            rms_cross = float(np.sqrt(np.mean(seg_cross[final_mask] ** 2))) if np.any(final_mask) else 500.0
            score = rms_cross + abs(min_agl) * 1.5

            if score < best_score:
                best_score = score
                best_proj = proj
                mask = np.zeros(len(lat), dtype=bool)
                mask[idx] = True
                best_mask = mask

    if best_proj is None or best_mask is None:
        raise RuntimeError(
            f"Could not match an arrival within {approach_nm:.1f} NM of any runway in the flight CSV."
        )

    return best_proj, best_mask


# ==============================================================================
# 5. ALIGN RUNWAY PROFILE TO IN-SIM SURFACE & PLOT OVERLAY
# ==============================================================================
def calibrate_runway_elevation_if_available(
    proj: dict,
    flight: dict,
    arr_mask: np.ndarray,
    align_to_sim_surface: bool = True,
) -> tuple[np.ndarray, float]:
    """
    If X-Plane's in-sim terrain elevation (terrn_ftMSL) or main-gear ground contact
    (gear_ftagl <= 0.15 ft) is present on the runway, computes the vertical offset
    between the raw DSF DEM profile and X-Plane's smoothed airport mesh so the
    runway surface matches the exact in-sim runway height.
    """
    rwy_dist = proj["rwy_dist_m"]
    rwy_elev = proj["rwy_elev_ft"].copy()
    if not align_to_sim_surface:
        return rwy_elev, 0.0

    along = proj["along_m"][arr_mask]
    cross = proj["cross_m"][arr_mask]
    on_rwy = (along >= 0.0) & (along <= proj["rwy_len_m"]) & (np.abs(cross) <= 45.0)
    if not np.any(on_rwy):
        return rwy_elev, 0.0

    dem_at_pts = np.interp(along[on_rwy], rwy_dist, rwy_elev)

    # Prefer ground wheel contact points (gear_ftagl <= 0.25 ft), else terrn_ftMSL
    if flight["has_gear"]:
        gear_on_rwy = flight["gear_ft"][arr_mask][on_rwy]
        alt_on_rwy = flight["alt_ft"][arr_mask][on_rwy]
        grounded = gear_on_rwy <= 0.25
        if np.count_nonzero(grounded) >= 3:
            bias_ft = float(np.median(alt_on_rwy[grounded] - dem_at_pts[grounded]))
            return rwy_elev + bias_ft, bias_ft

    if flight["has_terrn"]:
        terrn_on_rwy = flight["terrn_ft"][arr_mask][on_rwy]
        valid = np.isfinite(terrn_on_rwy)
        if np.count_nonzero(valid) >= 3:
            bias_ft = float(np.median(terrn_on_rwy[valid] - dem_at_pts[valid]))
            return rwy_elev + bias_ft, bias_ft

    return rwy_elev, 0.0


def plot_flight_on_runway_profile(
    icao: str,
    flight_csv: Path,
    flight: dict,
    proj: dict,
    arr_mask: np.ndarray,
    output_png: Path,
    approach_nm: float = 3.0,
    align_to_sim_surface: bool = True,
) -> None:
    """Renders the final approach + rollout onto the runway's longitudinal slope profile."""
    rwy_dist = proj["rwy_dist_m"]
    rwy_elev, surface_bias_ft = calibrate_runway_elevation_if_available(
        proj, flight, arr_mask, align_to_sim_surface=align_to_sim_surface
    )
    rwy_len = proj["rwy_len_m"]
    landing_rwy = proj["landing_rwy"]
    opposite_rwy = proj["opposite_rwy"]

    along = proj["along_m"][arr_mask]
    cross = proj["cross_m"][arr_mask]
    alt = proj["alt_ft"][arr_mask]

    # Trim plotted flight track to [-approach_nm, rwy_len + 150m]
    x_min = -approach_nm * NM_TO_M
    x_max = rwy_len + 150.0
    vis = (along >= x_min) & (along <= x_max)
    along = along[vis]
    cross = cross[vis]
    alt = alt[vis]

    # Compute Threshold Crossing Height (TCH) at along == 0
    thr_elev = float(rwy_elev[0])
    end_elev = float(rwy_elev[-1])
    tch_ft = None
    if along[0] <= 0.0 <= along[-1]:
        crossing_alt = float(np.interp(0.0, along, alt))
        tch_ft = crossing_alt - thr_elev

    # Estimate Touchdown Zone (TDZ) point where wheel height above runway reaches <= 1.0 ft
    tdz_x, tdz_y = None, None
    on_rwy_mask = (along >= -50.0) & (along <= rwy_len)
    if np.any(on_rwy_mask):
        rwy_along = along[on_rwy_mask]
        rwy_alt = alt[on_rwy_mask]
        rwy_surf = np.interp(rwy_along, rwy_dist, rwy_elev)
        agl = rwy_alt - rwy_surf
        touch_candidates = np.where(agl <= 1.0)[0]
        if len(touch_candidates) > 0:
            ti = int(touch_candidates[0])
            tdz_x = float(rwy_along[ti])
            tdz_y = float(rwy_alt[ti])

    # 3.0-degree reference glideslope passing 50 ft TCH at threshold
    gs_x = np.linspace(x_min, 0.0, 100)
    gs_y = (thr_elev + 50.0) + (-gs_x) * math.tan(math.radians(3.0)) * M_TO_FT

    fig, (ax_prof, ax_lat) = plt.subplots(
        2,
        1,
        figsize=(12.5, 6.8),
        dpi=150,
        gridspec_kw={"height_ratios": [3.2, 1.0]},
        sharex=True,
    )

    # Vertical bounds
    y_low = math.floor((min(rwy_elev.min(), alt.min()) - 40.0) / 20.0) * 20.0
    y_high = math.ceil((max(rwy_elev.max() + 150.0, alt.max() + 60.0)) / 50.0) * 50.0

    # Shaded approach terrain extension & runway ground block
    ax_prof.fill_between([x_min, 0.0], y_low, thr_elev, color="#ece7df", alpha=0.55, zorder=1)
    ax_prof.fill_between(rwy_dist, y_low, rwy_elev, color="#d9cfc1", alpha=0.9, zorder=2)
    surface_label = (
        f"RWY {proj['pair_label']} Surface Profile"
        + (f" (in-sim mesh {surface_bias_ft:+.1f} ft)" if abs(surface_bias_ft) >= 0.5 else "")
    )
    ax_prof.plot(rwy_dist, rwy_elev, color="#222222", linewidth=3.4, zorder=4, label=surface_label)

    # 3.0 deg reference glideslope
    ax_prof.plot(
        gs_x,
        gs_y,
        color="#2980b9",
        linestyle="--",
        linewidth=1.3,
        alpha=0.85,
        zorder=3,
        label="3.0° Reference Glideslope (50 ft TCH)",
    )

    # Actual flight path
    ax_prof.plot(
        along,
        alt,
        color="#c0392b",
        linewidth=2.2,
        zorder=5,
        label=f"Aircraft Path ({flight['alt_source']})",
    )

    # Threshold & departure end markers
    ax_prof.axvline(0.0, color="#555555", linestyle=":", linewidth=1.1, zorder=3)
    ax_prof.axvline(rwy_len, color="#555555", linestyle=":", linewidth=1.1, zorder=3)
    ax_prof.scatter([0.0, rwy_len], [thr_elev, end_elev], color="#1f618d", s=45, zorder=6)

    ax_prof.annotate(
        f"THR {landing_rwy}\n{thr_elev:.0f} ft ({thr_elev * FT_TO_M:.1f} m)",
        xy=(0.0, thr_elev),
        xytext=(-14, 18),
        textcoords="offset points",
        ha="right",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#1f618d", lw=1),
        arrowprops=dict(arrowstyle="->", color="#1f618d"),
        zorder=7,
    )
    ax_prof.annotate(
        f"END {opposite_rwy}\n{end_elev:.0f} ft ({end_elev * FT_TO_M:.1f} m)",
        xy=(rwy_len, end_elev),
        xytext=(10, 14),
        textcoords="offset points",
        ha="left",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#1f618d", lw=1),
        arrowprops=dict(arrowstyle="->", color="#1f618d"),
        zorder=7,
    )

    # Touchdown callout
    if tdz_x is not None and tdz_y is not None:
        ax_prof.scatter([tdz_x], [tdz_y], color="#1e8449", s=55, zorder=7)
        ax_prof.annotate(
            f"Touchdown\n{tdz_x:+.0f} m ({tdz_x * M_TO_FT:+.0f} ft)",
            xy=(tdz_x, tdz_y),
            xytext=(16, 26),
            textcoords="offset points",
            ha="left",
            fontsize=8.5,
            fontweight="bold",
            color="#145a32",
            bbox=dict(boxstyle="round,pad=0.25", fc="#eafaf1", ec="#1e8449", lw=1),
            arrowprops=dict(arrowstyle="->", color="#1e8449"),
            zorder=8,
        )

    ax_prof.set_xlim(x_min, x_max)
    ax_prof.set_ylim(y_low, y_high)
    ax_prof.set_ylabel("Altitude / Elevation (ft MSL)", fontsize=10, fontweight="bold")
    ax_prof.grid(True, linestyle="--", alpha=0.45, zorder=1)
    ax_prof.spines["top"].set_visible(False)
    ax_prof.spines["right"].set_visible(False)
    ax_prof.legend(loc="upper right", fontsize=8.5, framealpha=0.95)

    # Secondary top X-axis in Nautical Miles from threshold
    ax_nm = ax_prof.twiny()
    ax_nm.set_xlim(x_min / NM_TO_M, x_max / NM_TO_M)
    ax_nm.set_xlabel("Distance relative to landing threshold (NM)", fontsize=9.5, fontweight="bold", labelpad=6)
    ax_nm.spines["right"].set_visible(False)

    tch_str = f" | TCH: {tch_ft:.0f} ft" if tch_ft is not None else ""
    tdz_str = f" | TDZ: {tdz_x:+.0f} m" if tdz_x is not None else ""
    fig.suptitle(
        f"{icao} — RWY {landing_rwy} Arrival Profile ({flight_csv.name})\n"
        f"Runway Length: {rwy_len:.0f} m ({rwy_len * M_TO_FT:.0f} ft){tch_str}{tdz_str}",
        fontsize=11.5,
        fontweight="bold",
        y=0.98,
    )

    # Bottom subplot: Lateral centerline deviation (m)
    ax_lat.axhline(0.0, color="#222222", linewidth=1.0, linestyle="-")
    ax_lat.axhspan(-22.5, 22.5, color="#d9cfc1", alpha=0.45, label="Typical 45m Runway Width")
    ax_lat.plot(along, cross, color="#8e44ad", linewidth=1.8)
    ax_lat.axvline(0.0, color="#555555", linestyle=":", linewidth=1.1)
    ax_lat.axvline(rwy_len, color="#555555", linestyle=":", linewidth=1.1)

    max_lat_dev = max(30.0, float(np.ceil(np.max(np.abs(cross)) / 10.0) * 10.0))
    ax_lat.set_ylim(-max_lat_dev, max_lat_dev)
    ax_lat.set_ylabel("Lateral Offset (m)\n(L / R)", fontsize=9, fontweight="bold")
    ax_lat.set_xlabel("Distance along runway axis from landing threshold (m)", fontsize=10, fontweight="bold")
    ax_lat.grid(True, linestyle="--", alpha=0.45)
    ax_lat.spines["top"].set_visible(False)
    ax_lat.spines["right"].set_visible(False)

    plt.tight_layout(rect=[0, 0, 1, 0.92])
    plt.savefig(output_png)
    plt.close(fig)


# ==============================================================================
# MAIN CLI
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Generate destination runway profile & map X-Plane 12 flight approach data onto it."
    )
    parser.add_argument(
        "--flight",
        required=True,
        help="Path to X-Plane 12 flight CSV (e.g. 20261026_1045_B738_EDDC_EDDF.csv).",
    )
    parser.add_argument(
        "--icao",
        default=None,
        help="Override destination ICAO code (default: parsed from --flight filename).",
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
        help="Optional --scenery-package flag forwarded to runway_profile-v14.py.",
    )
    parser.add_argument(
        "--no-surface-align",
        action="store_true",
        help="Do not shift the DEM runway profile to match in-sim terrn_ftMSL/wheel rollout elevation.",
    )
    parser.add_argument(
        "--profile-script",
        default=None,
        help="Explicit path to runway_profile-v14.py (auto-detected if omitted).",
    )
    args = parser.parse_args()

    flight_csv = Path(args.flight).expanduser().resolve()
    icao = args.icao.upper().strip() if args.icao else extract_destination_icao(flight_csv)
    profile_script = find_runway_profile_script(args.profile_script)

    # Create destination ICAO subdirectory in current working directory
    out_dir = Path.cwd() / icao
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Destination airport: {icao}")
    print(f"Output directory:    {out_dir}")

    # Step 1: Run runway_profile-v14.py inside ./<ICAO>/ with --csv
    cmd = [sys.executable, str(profile_script), icao, "--csv"]
    if args.scenery_package:
        cmd.extend(["--scenery-package", args.scenery_package])

    print(f"Running runway profile generator: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(out_dir), check=True)

    # Step 2: Load generated runway CSVs & flight telemetry CSV
    profiles = load_generated_runway_csvs(out_dir, icao)
    flight = load_flight_csv(flight_csv)
    print(f"Loaded {len(flight['lat'])} flight telemetry points ({flight['alt_source']}).")

    # Step 3: Identify approached runway over final N NM
    proj, arr_mask = detect_approached_runway(flight, profiles, approach_nm=args.approach_nm)
    print(
        f"Identified approached runway: RWY {proj['landing_rwy']} "
        f"(pair {proj['pair_label']}, length {proj['rwy_len_m']:.0f} m)"
    )

    # Step 4: Map flight path onto runway profile & save image inside ./<ICAO>/
    out_png = out_dir / f"{flight_csv.stem}_{icao}_RWY_{proj['landing_rwy']}_flight_profile.png"
    plot_flight_on_runway_profile(
        icao=icao,
        flight_csv=flight_csv,
        flight=flight,
        proj=proj,
        arr_mask=arr_mask,
        output_png=out_png,
        approach_nm=args.approach_nm,
        align_to_sim_surface=not args.no_surface_align,
    )
    print(f"Saved flight-to-runway profile chart to: {out_png}")


if __name__ == "__main__":
    main()

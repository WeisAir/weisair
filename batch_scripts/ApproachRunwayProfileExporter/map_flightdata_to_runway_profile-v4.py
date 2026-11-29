#!/usr/bin/env python3
"""
Map X-Plane 12 flight telemetry CSV onto a destination airport's runway longitudinal profile.

Usage:
    python3 map_flightdata_to_runway_profile-v4.py --flight 20261026_1045_B738_EDDC_EDDF.csv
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


def parse_destination_icao(flight_csv: Path) -> str:
    """Extracts destination ICAO code from filename like 20261026_1045_B738_EDDC_EDDF.csv."""
    stem = flight_csv.stem
    parts = [p.strip().upper() for p in stem.split("_") if p.strip()]
    if parts and re.fullmatch(r"[A-Z0-9]{3,4}", parts[-1]):
        return parts[-1]
    raise ValueError(
        f"Could not extract destination ICAO code from filename '{flight_csv.name}'. "
        "Expected format like '20261026_1045_B738_EDDC_EDDF.csv'."
    )


def find_runway_profile_script(search_dir: Path) -> Path:
    """Locates runway_profile-v14.py (or compatible version) in current or sibling folders."""
    candidates = [
        "runway_profile-v14.py",
        "runway_profile_v14.py",
        "export_runway_profile.py",
        "runway_profile.py",
    ]
    search_roots = [
        search_dir,
        Path.cwd(),
        search_dir.parent / "RunwayProfileExporter",
        Path.cwd().parent / "RunwayProfileExporter",
    ]
    for root in search_roots:
        if not root.exists():
            continue
        for name in candidates:
            p = root / name
            if p.exists():
                return p.resolve()
        versioned = sorted(root.glob("runway_profile-v*.py"))
        if versioned:
            return versioned[-1].resolve()
    raise FileNotFoundError(
        "Could not locate 'runway_profile-v14.py'. Place it in the same directory "
        "or in '../RunwayProfileExporter/'."
    )


def run_runway_profile_exporter(
    exporter_script: Path, icao: str, out_dir: Path, extra_args: list[str]
) -> list[Path]:
    """Executes runway_profile-v14.py inside out_dir with --csv enabled."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(exporter_script), icao, "--csv", *extra_args]
    print(f"Generating runway profiles for {icao} into: {out_dir}")
    subprocess.run(cmd, cwd=str(out_dir), check=True)

    csv_files = sorted(out_dir.glob(f"{icao}_*_profile.csv"))
    if not csv_files:
        csv_files = sorted(out_dir.glob("*.csv"))
    if not csv_files:
        raise RuntimeError(f"No runway profile CSV files were generated in {out_dir}.")
    return csv_files


def load_runway_profile_csv(csv_path: Path) -> dict:
    """Loads a runway profile CSV exported by runway_profile-v14.py."""
    icao = ""
    runway = ""
    dist_m, lats, lons, elev_ft, slopes = [], [], [], [], []
    with csv_path.open("r", encoding="utf-8", errors="ignore") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not icao:
                icao = row.get("icao", "").strip()
            if not runway:
                runway = row.get("runway", "").strip()
            dist_m.append(float(row["distance_m"]))
            lats.append(float(row["latitude"]))
            lons.append(float(row["longitude"]))
            elev_ft.append(float(row["elevation_ft"]))
            slopes.append(float(row["slope_pct"]))

    return {
        "csv_path": csv_path,
        "icao": icao,
        "runway": runway,
        "dist_m": np.array(dist_m, dtype=float),
        "lats": np.array(lats, dtype=float),
        "lons": np.array(lons, dtype=float),
        "elev_ft": np.array(elev_ft, dtype=float),
        "slopes": np.array(slopes, dtype=float),
    }


def _norm_col(name: str) -> str:
    """Normalizes column names by collapsing underscores/spaces/hyphens and lowercasing."""
    return re.sub(r"[^a-z0-9]+", "", name.strip().lower())


def _find_col(headers: list[str], candidates: list[str]) -> str | None:
    norm_map = {_norm_col(h): h for h in headers}
    for cand in candidates:
        key = _norm_col(cand)
        if key in norm_map:
            return norm_map[key]
    return None


def load_flight_csv(flight_csv: Path) -> dict:
    """Loads X-Plane 12 flight telemetry CSV with fuzzy header matching (e.g. CG__ftMSL)."""
    with flight_csv.open("r", encoding="utf-8", errors="ignore") as f:
        sample = f.read(4096)
        f.seek(0)
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.DictReader(f, delimiter=delimiter)
        if not reader.fieldnames:
            raise ValueError(f"Flight CSV '{flight_csv}' has no header row.")

        headers = list(reader.fieldnames)
        lat_col = _find_col(headers, ["lat_deg", "lat__deg", "latitude", "lat"])
        lon_col = _find_col(headers, ["lon_deg", "lon__deg", "longitude", "lon"])
        cg_col = _find_col(headers, ["CG__ftMSL", "CG_ftMSL", "cg_ftmsl", "cg__ftmsl"])
        gear_col = _find_col(headers, ["gear__ftagl", "gear_ftagl", "gear_ft_agl"])
        terrn_col = _find_col(headers, ["terrn__ftMSL", "terrn_ftMSL", "terrn_ft_msl"])
        palt_col = _find_col(headers, ["p-alt__ftMSL", "p-alt_ftMSL", "palt_ftmsl", "alt_ftmsl"])

        if not lat_col or not lon_col:
            raise ValueError(
                f"Could not find latitude/longitude columns in {flight_csv.name}. "
                f"Found headers: {headers}"
            )
        if not any([cg_col, terrn_col, palt_col]):
            raise ValueError(
                f"Could not find any altitude column (CG__ftMSL, terrn__ftMSL, p-alt__ftMSL) "
                f"in {flight_csv.name}. Found headers: {headers}"
            )

        lats, lons, cg_ft, gear_ft, terrn_ft, palt_ft = [], [], [], [], [], []
        for row in reader:
            try:
                lat_val = float(row[lat_col].strip())
                lon_val = float(row[lon_col].strip())
                if math.isnan(lat_val) or math.isnan(lon_val):
                    continue
                lats.append(lat_val)
                lons.append(lon_val)
                cg_ft.append(float(row[cg_col].strip()) if cg_col and row.get(cg_col, "").strip() else np.nan)
                gear_ft.append(float(row[gear_col].strip()) if gear_col and row.get(gear_col, "").strip() else np.nan)
                terrn_ft.append(float(row[terrn_col].strip()) if terrn_col and row.get(terrn_col, "").strip() else np.nan)
                palt_ft.append(float(row[palt_col].strip()) if palt_col and row.get(palt_col, "").strip() else np.nan)
            except (ValueError, KeyError):
                continue

    if len(lats) < 5:
        raise ValueError(f"Insufficient valid telemetry rows parsed from {flight_csv.name}.")

    print(
        "Detected telemetry columns: "
        f"lat={lat_col}, lon={lon_col}, "
        f"CG={cg_col or 'N/A'}, gear={gear_col or 'N/A'}, "
        f"terrn={terrn_col or 'N/A'}, p-alt={palt_col or 'N/A'}"
    )

    return {
        "lats": np.array(lats, dtype=float),
        "lons": np.array(lons, dtype=float),
        "cg_ft": np.array(cg_ft, dtype=float),
        "gear_ft": np.array(gear_ft, dtype=float),
        "terrn_ft": np.array(terrn_ft, dtype=float),
        "palt_ft": np.array(palt_ft, dtype=float),
    }


def project_onto_runway(
    lats: np.ndarray, lons: np.ndarray, lat1: float, lon1: float, lat2: float, lon2: float
) -> tuple[np.ndarray, np.ndarray, float]:
    """
    Projects (lats, lons) onto the local tangent plane defined by threshold 1 -> threshold 2.
    Returns:
      along_m: distance in meters from threshold 1 along runway centerline (+ toward threshold 2)
      cross_m: signed lateral offset in meters (+ right of centerline, - left of centerline)
      rwy_len_m: total runway length in meters
    """
    lat0 = math.radians(0.5 * (lat1 + lat2))
    m_per_deg_lat = 111132.92 - 559.82 * math.cos(2 * lat0) + 1.175 * math.cos(4 * lat0)
    m_per_deg_lon = 111412.84 * math.cos(lat0) - 93.5 * math.cos(3 * lat0)

    dx_rwy = (lon2 - lon1) * m_per_deg_lon
    dy_rwy = (lat2 - lat1) * m_per_deg_lat
    rwy_len_m = math.hypot(dx_rwy, dy_rwy)
    ux, uy = dx_rwy / rwy_len_m, dy_rwy / rwy_len_m

    dx = (lons - lon1) * m_per_deg_lon
    dy = (lats - lat1) * m_per_deg_lat

    along_m = dx * ux + dy * uy
    cross_m = dx * uy - dy * ux
    return along_m, cross_m, rwy_len_m


def build_candidate_directions(profiles: list[dict]) -> list[dict]:
    """Expands each runway profile CSV into both landing directions (e.g. 07C and 25C)."""
    candidates = []
    for prof in profiles:
        rwy_pair = prof["runway"]
        parts = rwy_pair.split("/")
        id1 = parts[0].strip() if len(parts) >= 1 else "RWY1"
        id2 = parts[1].strip() if len(parts) >= 2 else "RWY2"

        candidates.append({
            "profile": prof,
            "landing_id": id1,
            "opposite_id": id2,
            "lat1": float(prof["lats"][0]),
            "lon1": float(prof["lons"][0]),
            "lat2": float(prof["lats"][-1]),
            "lon2": float(prof["lons"][-1]),
            "dist_m": prof["dist_m"].copy(),
            "elev_ft": prof["elev_ft"].copy(),
            "slopes": prof["slopes"].copy(),
        })

        total_d = float(prof["dist_m"][-1])
        candidates.append({
            "profile": prof,
            "landing_id": id2,
            "opposite_id": id1,
            "lat1": float(prof["lats"][-1]),
            "lon1": float(prof["lons"][-1]),
            "lat2": float(prof["lats"][0]),
            "lon2": float(prof["lons"][0]),
            "dist_m": total_d - prof["dist_m"][::-1],
            "elev_ft": prof["elev_ft"][::-1].copy(),
            "slopes": -prof["slopes"][::-1].copy(),
        })
    return candidates


def detect_approached_runway(
    flight: dict, candidates: list[dict], approach_nm: float
) -> tuple[dict, np.ndarray, np.ndarray, np.ndarray]:
    """
    Identifies which runway end was approached and landed on during the final approach window.
    Returns (best_candidate, window_indices, along_m_window, cross_m_window).
    """
    approach_m = approach_nm * NM_TO_M
    n_pts = len(flight["lats"])
    start_search = max(0, n_pts // 3)
    lats_arr = flight["lats"][start_search:]
    lons_arr = flight["lons"][start_search:]

    best_score = float("inf")
    best_result = None

    for cand in candidates:
        along_m, cross_m, rwy_len_m = project_onto_runway(
            lats_arr, lons_arr, cand["lat1"], cand["lon1"], cand["lat2"], cand["lon2"]
        )

        corridor_mask = (along_m >= -approach_m) & (along_m <= rwy_len_m + 300.0) & (np.abs(cross_m) <= 600.0)
        if np.sum(corridor_mask) < 8:
            continue

        corridor_indices = np.where(corridor_mask)[0]
        splits = np.where(np.diff(corridor_indices) > 15)[0]
        if len(splits) > 0:
            corridor_indices = corridor_indices[splits[-1] + 1 :]
        if len(corridor_indices) < 8:
            continue

        along_seg = along_m[corridor_indices]
        cross_seg = cross_m[corridor_indices]

        net_advance = along_seg[-1] - along_seg[0]
        if net_advance < 400.0:
            continue

        near_rwy = (along_seg >= -1500.0) & (along_seg <= rwy_len_m)
        if np.sum(near_rwy) < 3:
            continue

        rms_cross = float(np.sqrt(np.mean(cross_seg[near_rwy] ** 2)))
        min_abs_thr = float(np.min(np.abs(along_seg)))
        score = rms_cross + 0.05 * min_abs_thr

        if score < best_score:
            best_score = score
            global_indices = corridor_indices + start_search
            best_result = (cand, global_indices, along_seg, cross_seg)

    if best_result is None:
        raise RuntimeError(
            f"Could not match the final {approach_nm} NM of flight telemetry to any runway at the destination airport."
        )

    return best_result


def compute_wheel_altitude_ft(
    flight: dict,
    win_idx: np.ndarray,
    along_m: np.ndarray,
    rwy_dist_m: np.ndarray,
    rwy_elev_ft: np.ndarray,
    align_surface: bool = True,
) -> tuple[np.ndarray, np.ndarray, float, str]:
    """
    Computes true geometric main-gear wheel altitude (ft MSL) for the approach & rollout window.
    """
    cg = flight["cg_ft"][win_idx].copy()
    gear = flight["gear_ft"][win_idx].copy()
    terrn = flight["terrn_ft"][win_idx].copy()
    palt = flight["palt_ft"][win_idx].copy()

    on_rwy = (along_m >= 0.0) & (along_m <= float(rwy_dist_m[-1]))

    static_cg_height_ft = 0.0
    if not np.all(np.isnan(gear)):
        valid_gear_rwy = gear[on_rwy & ~np.isnan(gear)]
        if len(valid_gear_rwy) >= 3:
            static_cg_height_ft = float(np.percentile(valid_gear_rwy, 25))
        else:
            min_g = float(np.nanmin(gear))
            if 0.0 < min_g < 25.0:
                static_cg_height_ft = min_g

    if not np.all(np.isnan(cg)):
        if np.any(np.isnan(cg)):
            nans = np.isnan(cg)
            cg[nans] = np.interp(np.flatnonzero(nans), np.flatnonzero(~nans), cg[~nans])
        wheel_alt_ft = cg - static_cg_height_ft
        alt_label = f"Main Gear Geometric Altitude (CG__ftMSL - {static_cg_height_ft:.1f} ft gear)"

    elif not np.all(np.isnan(terrn)) and not np.all(np.isnan(gear)):
        geom_cg = terrn + gear
        wheel_alt_ft = geom_cg - static_cg_height_ft
        alt_label = f"Main Gear Geometric Altitude (terrn + gear - {static_cg_height_ft:.1f} ft)"

    elif not np.all(np.isnan(palt)):
        rwy_interp_at_flight = np.interp(along_m, rwy_dist_m, rwy_elev_ft)
        if np.sum(on_rwy) >= 3:
            rollout_idx = np.where(on_rwy)[0]
            tail = rollout_idx[max(0, len(rollout_idx) // 2) :]
            if not np.all(np.isnan(terrn[tail])):
                qnh_offset = float(np.nanmedian(terrn[tail] - palt[tail]))
            else:
                qnh_offset = float(np.nanmedian(rwy_interp_at_flight[tail] - palt[tail]))
        else:
            qnh_offset = 0.0
        wheel_alt_ft = palt + qnh_offset
        alt_label = f"QNH-Corrected Pressure Altitude (p-alt {qnh_offset:+.1f} ft)"
    else:
        raise RuntimeError("No usable altitude data found in flight CSV.")

    surface_offset_ft = 0.0
    calibrated_rwy_elev_ft = rwy_elev_ft.copy()
    if align_surface and np.sum(on_rwy) >= 3:
        rwy_dem_at_flight = np.interp(along_m[on_rwy], rwy_dist_m, rwy_elev_ft)
        if not np.all(np.isnan(terrn[on_rwy])):
            in_sim_surface = terrn[on_rwy]
            surface_offset_ft = float(np.nanmedian(in_sim_surface - rwy_dem_at_flight))
        elif not np.all(np.isnan(cg)):
            rollout_wheels = wheel_alt_ft[on_rwy]
            tail_w = rollout_wheels[max(0, len(rollout_wheels) // 2) :]
            tail_dem = rwy_dem_at_flight[max(0, len(rwy_dem_at_flight) // 2) :]
            surface_offset_ft = float(np.nanmedian(tail_w - tail_dem))

        if abs(surface_offset_ft) > 0.2:
            calibrated_rwy_elev_ft = rwy_elev_ft + surface_offset_ft

    return wheel_alt_ft, calibrated_rwy_elev_ft, surface_offset_ft, alt_label


def plot_flight_runway_profile(
    flight_csv: Path,
    cand: dict,
    along_m: np.ndarray,
    cross_m: np.ndarray,
    wheel_alt_ft: np.ndarray,
    rwy_elev_ft: np.ndarray,
    surface_offset_ft: float,
    alt_label: str,
    out_png: Path,
):
    """Plots the aircraft's arrival and rollout profile overlaid onto the runway profile."""
    prof = cand["profile"]
    icao = prof["icao"]
    rwy_pair = prof["runway"]
    landing_id = cand["landing_id"]
    opposite_id = cand["opposite_id"]
    rwy_dist_m = cand["dist_m"]
    rwy_len_m = float(rwy_dist_m[-1])
    thr_elev_ft = float(rwy_elev_ft[0])
    end_elev_ft = float(rwy_elev_ft[-1])

    tch_ft = float(np.interp(0.0, along_m, wheel_alt_ft)) - thr_elev_ft

    rwy_elev_under_flight = np.interp(along_m, rwy_dist_m, rwy_elev_ft)
    wheel_agl_ft = wheel_alt_ft - rwy_elev_under_flight
    tdz_candidates = np.where((along_m >= 0.0) & (along_m <= rwy_len_m) & (wheel_agl_ft <= 1.0))[0]
    tdz_idx = int(tdz_candidates[0]) if len(tdz_candidates) > 0 else None

    fig, (ax_main, ax_lat) = plt.subplots(
        2, 1, figsize=(12, 6.6), dpi=150, gridspec_kw={"height_ratios": [3.4, 1.0]}, sharex=True
    )

    x_min = min(float(along_m.min()), -300.0)
    x_max = max(rwy_len_m * 1.03, float(along_m.max()) + 150.0)

    y_all = np.concatenate([wheel_alt_ft, rwy_elev_ft])
    y_span = max(80.0, float(y_all.max() - y_all.min()))
    min_y = math.floor((float(rwy_elev_ft.min()) - max(25.0, y_span * 0.06)) / 10.0) * 10.0
    max_y = math.ceil((float(y_all.max()) + max(35.0, y_span * 0.08)) / 10.0) * 10.0

    ax_main.fill_between(rwy_dist_m, min_y, rwy_elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)
    ax_main.fill_between([x_min, 0.0], min_y, thr_elev_ft, color="#ece7df", alpha=0.45, zorder=1)
    rwy_legend = f"RWY {rwy_pair} Surface Profile"
    if abs(surface_offset_ft) > 0.2:
        rwy_legend += f" (in-sim mesh {surface_offset_ft:+.1f} ft)"
    ax_main.plot(rwy_dist_m, rwy_elev_ft, color="#222222", linewidth=3.0, zorder=4, label=rwy_legend)

    gs_x = np.linspace(x_min, 0.0, 100)
    gs_y = (thr_elev_ft + 50.0) + (-gs_x) * math.tan(math.radians(3.0)) * M_TO_FT
    ax_main.plot(
        gs_x,
        gs_y,
        color="#4a7fb5",
        linestyle="--",
        linewidth=1.2,
        alpha=0.85,
        zorder=3,
        label="3.0° Reference Glideslope (50 ft TCH)",
    )

    ax_main.plot(along_m, wheel_alt_ft, color="#c0392b", linewidth=2.2, zorder=5, label=alt_label)

    ax_main.axvline(0.0, color="#666666", linestyle=":", linewidth=1.0, zorder=3)
    ax_main.axvline(rwy_len_m, color="#666666", linestyle=":", linewidth=1.0, zorder=3)
    ax_main.scatter([0.0, rwy_len_m], [thr_elev_ft, end_elev_ft], color="#1f4e78", s=40, zorder=6)

    ax_main.annotate(
        f"THR {landing_id}\n{thr_elev_ft:.0f} ft ({thr_elev_ft * FT_TO_M:.1f} m)",
        xy=(0.0, thr_elev_ft),
        xytext=(-12, 16),
        textcoords="offset points",
        ha="right",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#1f4e78", lw=1),
        arrowprops=dict(arrowstyle="->", color="#1f4e78"),
        zorder=7,
    )
    ax_main.annotate(
        f"END {opposite_id}\n{end_elev_ft:.0f} ft ({end_elev_ft * FT_TO_M:.1f} m)",
        xy=(rwy_len_m, end_elev_ft),
        xytext=(10, 14),
        textcoords="offset points",
        ha="left",
        fontsize=8.5,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#1f4e78", lw=1),
        arrowprops=dict(arrowstyle="->", color="#1f4e78"),
        zorder=7,
    )

    tdz_summary = ""
    if tdz_idx is not None:
        tdz_m = float(along_m[tdz_idx])
        tdz_alt = float(wheel_alt_ft[tdz_idx])
        tdz_summary = f" | TDZ: +{tdz_m:.0f} m ({tdz_m * M_TO_FT:.0f} ft)"
        ax_main.scatter([tdz_m], [tdz_alt], color="#1e8449", s=55, zorder=8)
        ax_main.annotate(
            f"Touchdown\n+{tdz_m:.0f} m ({tdz_m * M_TO_FT:.0f} ft)",
            xy=(tdz_m, tdz_alt),
            xytext=(18, 22),
            textcoords="offset points",
            fontsize=8.5,
            fontweight="bold",
            color="#145a32",
            bbox=dict(boxstyle="round,pad=0.3", fc="#eafaf1", ec="#1e8449", lw=1),
            arrowprops=dict(arrowstyle="->", color="#1e8449"),
            zorder=8,
        )

    ax_main.set_xlim(x_min, x_max)
    ax_main.set_ylim(min_y, max_y)
    ax_main.set_ylabel("Altitude / Elevation (ft MSL)", fontsize=9.5, fontweight="bold")
    ax_main.grid(True, linestyle="--", alpha=0.45, zorder=1)
    ax_main.legend(loc="upper right", fontsize=8.5, framealpha=0.92)
    ax_main.spines["top"].set_visible(False)
    ax_main.spines["right"].set_visible(False)

    ax_nm = ax_main.secondary_xaxis("top", functions=(lambda m: m / NM_TO_M, lambda nm: nm * NM_TO_M))
    ax_nm.set_xlabel("Distance relative to landing threshold (NM)", fontsize=9, fontweight="bold")

    ax_main.set_title(
        f"{icao} — RWY {landing_id} Arrival Profile ({flight_csv.name})\n"
        f"Runway Length: {rwy_len_m:.0f} m ({rwy_len_m * M_TO_FT:.0f} ft) | TCH: {tch_ft:.0f} ft{tdz_summary}",
        fontsize=11,
        fontweight="bold",
        pad=14,
    )

    ax_lat.axhline(0.0, color="#222222", linewidth=1.0, linestyle="-", alpha=0.7)
    ax_lat.axvline(0.0, color="#666666", linestyle=":", linewidth=1.0)
    ax_lat.axvline(rwy_len_m, color="#666666", linestyle=":", linewidth=1.0)
    ax_lat.plot(along_m, cross_m, color="#8e44ad", linewidth=1.8)
    lat_lim = max(30.0, float(np.ceil(np.max(np.abs(cross_m)) / 10.0) * 10.0))
    ax_lat.set_ylim(-lat_lim, lat_lim)
    ax_lat.set_ylabel("Lateral Offset (m)\n(L / R)", fontsize=8.5, fontweight="bold")
    ax_lat.set_xlabel("Distance along runway axis from landing threshold (m)", fontsize=9.5, fontweight="bold")
    ax_lat.grid(True, linestyle="--", alpha=0.45)
    ax_lat.spines["top"].set_visible(False)
    ax_lat.spines["right"].set_visible(False)

    plt.tight_layout()
    plt.savefig(out_png)
    plt.close(fig)
    print(f"Saved flight arrival profile chart to: {out_png}")


def main():
    parser = argparse.ArgumentParser(
        description="Derive destination runway profile and overlay X-Plane 12 arrival telemetry."
    )
    parser.add_argument(
        "--flight",
        required=True,
        help="Path to X-Plane 12 flight CSV (e.g. 20261026_1045_B738_EDDC_EDDF.csv)",
    )
    parser.add_argument(
        "--approach-nm",
        type=float,
        default=3.0,
        help="Final approach distance before landing threshold to plot in NM (default: 3.0)",
    )
    parser.add_argument(
        "--no-surface-align",
        action="store_true",
        help="Disable shifting raw DSF DEM runway profile to match in-sim terrn__ftMSL",
    )
    parser.add_argument(
        "--scenery-package",
        choices=["global", "custom", "all"],
        default=None,
        help="Optional scenery layer override passed to runway_profile-v14.py",
    )
    args = parser.parse_args()

    flight_csv = Path(args.flight).expanduser().resolve()
    if not flight_csv.exists():
        raise FileNotFoundError(f"Flight CSV not found: {flight_csv}")

    dest_icao = parse_destination_icao(flight_csv)
    out_dir = Path.cwd() / dest_icao
    exporter_script = find_runway_profile_script(Path(__file__).resolve().parent)

    extra_args = []
    if args.scenery_package:
        extra_args.extend(["--scenery-package", args.scenery_package])

    profile_csvs = run_runway_profile_exporter(exporter_script, dest_icao, out_dir, extra_args)
    profiles = [load_runway_profile_csv(p) for p in profile_csvs]
    candidates = build_candidate_directions(profiles)

    flight = load_flight_csv(flight_csv)
    best_cand, win_idx, along_m, cross_m = detect_approached_runway(
        flight, candidates, approach_nm=args.approach_nm
    )
    print(f"Detected approached runway: {dest_icao} RWY {best_cand['landing_id']}")

    wheel_alt_ft, cal_rwy_elev_ft, surface_offset_ft, alt_label = compute_wheel_altitude_ft(
        flight=flight,
        win_idx=win_idx,
        along_m=along_m,
        rwy_dist_m=best_cand["dist_m"],
        rwy_elev_ft=best_cand["elev_ft"],
        align_surface=not args.no_surface_align,
    )

    out_png = out_dir / f"{flight_csv.stem}_{dest_icao}_RWY_{best_cand['landing_id']}_flight_profile.png"
    plot_flight_runway_profile(
        flight_csv=flight_csv,
        cand=best_cand,
        along_m=along_m,
        cross_m=cross_m,
        wheel_alt_ft=wheel_alt_ft,
        rwy_elev_ft=cal_rwy_elev_ft,
        surface_offset_ft=surface_offset_ft,
        alt_label=alt_label,
        out_png=out_png,
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
X-Plane 12 Longitudinal Runway Slope Profile Generator (v12)
Generates SKYbrary-style runway elevation & gradient diagrams from X-Plane 12
apt.dat and .dsf mesh/DEM data, with --scenery-package comparison support.
"""

import argparse
import math
import os
import subprocess
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
from scipy.ndimage import median_filter, uniform_filter1d

# ==============================================================================
# CONFIGURATION (Ubuntu Linux Defaults)
# ==============================================================================
XPLANE_CANDIDATES = [
    Path("/home/stephan/X-Plane 12"),
    Path("/home/stephan/X-Plane-12-Assets"),
]

DSFTOOL_CANDIDATES = [
    Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5/tools/DSFTool"),
    Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5/DSFTool"),
]

M_TO_FT = 3.280839895

OVERLAY_KEYWORDS = (
    "global airports",
    "simheaven",
    "x-world",
    "landmarks",
    "vfr-objects",
    "forests",
    "network",
    "footprints",
    "3d_c_",
    "3d_o_",
)


# ==============================================================================
# 1. PATHS, SCENERY PRIORITY & APT.DAT PARSER
# ==============================================================================
def find_dsftool() -> Path:
    for cand in DSFTOOL_CANDIDATES:
        if cand.exists() and os.access(cand, os.X_OK):
            return cand
    base = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")
    if base.exists():
        for p in base.rglob("DSFTool"):
            if p.is_file():
                return p
    raise FileNotFoundError(
        "Could not locate DSFTool binary in /home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5"
    )


def get_scenery_folders(xp_candidates: list[Path]) -> tuple[list[Path], list[Path]]:
    """
    Returns (custom_folders, global_folders) in X-Plane priority order.
    """
    custom_folders: list[Path] = []
    global_folders: list[Path] = []
    seen: set[Path] = set()

    def add_folder(p: Path, target: list[Path]):
        try:
            rp = p.resolve()
        except Exception:
            rp = p
        if rp.exists() and rp not in seen:
            seen.add(rp)
            target.append(rp)

    for root in xp_candidates:
        ini_path = root / "Custom Scenery" / "scenery_packs.ini"
        if ini_path.exists():
            with ini_path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line.startswith("SCENERY_PACK "):
                        continue
                    raw_rel = line.replace("SCENERY_PACK ", "", 1).strip()
                    norm_rel = raw_rel.replace("\\", "/")
                    rel_path = Path(norm_rel)

                    if rel_path.is_absolute():
                        if "global airports" in str(rel_path).lower():
                            add_folder(rel_path, global_folders)
                        else:
                            add_folder(rel_path, custom_folders)
                    else:
                        for cand_root in xp_candidates:
                            candidate = cand_root / rel_path
                            if candidate.exists():
                                if "global airports" in str(candidate).lower():
                                    add_folder(candidate, global_folders)
                                else:
                                    add_folder(candidate, custom_folders)
                                break

    for root in xp_candidates:
        add_folder(root / "Global Scenery" / "Global Airports", global_folders)
        add_folder(root / "Global Scenery" / "X-Plane 12 Global Scenery", global_folders)

    return custom_folders, global_folders


def find_airport_runways(icao: str, scenery_folders: list[Path]) -> dict | None:
    """Finds the highest-priority apt.dat entry for the ICAO and extracts land runways."""
    icao = icao.upper().strip()
    apt_files = []
    for folder in scenery_folders:
        candidate = folder / "Earth nav data" / "apt.dat"
        if candidate.exists():
            apt_files.append((folder, candidate))

    for folder, apt_file in apt_files:
        with apt_file.open("r", encoding="utf-8", errors="ignore") as f:
            in_target_airport = False
            airport_name = icao
            airport_elev_ft = 0.0
            runways = []

            for line in f:
                parts = line.strip().split()
                if not parts:
                    continue
                code = parts[0]

                if code in ("1", "16", "17") and len(parts) >= 5:
                    if in_target_airport:
                        break
                    if parts[4].upper() == icao:
                        in_target_airport = True
                        airport_elev_ft = float(parts[1])
                        airport_name = " ".join(parts[5:]) if len(parts) > 5 else icao

                elif in_target_airport and code == "100" and len(parts) >= 26:
                    width_m = float(parts[1])
                    rwy1_id = parts[8]
                    lat1, lon1 = float(parts[9]), float(parts[10])
                    disp1_m = float(parts[11])

                    rwy2_id = parts[17]
                    lat2, lon2 = float(parts[18]), float(parts[19])
                    disp2_m = float(parts[20])

                    runways.append({
                        "rwy1_id": rwy1_id,
                        "lat1": lat1,
                        "lon1": lon1,
                        "disp1_m": disp1_m,
                        "rwy2_id": rwy2_id,
                        "lat2": lat2,
                        "lon2": lon2,
                        "disp2_m": disp2_m,
                        "width_m": width_m,
                    })

            if in_target_airport and runways:
                return {
                    "icao": icao,
                    "name": airport_name,
                    "elev_ft": airport_elev_ft,
                    "source": str(apt_file),
                    "package_name": folder.name,
                    "runways": runways,
                }

    return None


# ==============================================================================
# 2. DSF MESH & RASTER DEM EXTRACTION
# ==============================================================================
def get_dsf_tile_name(lat: float, lon: float) -> str:
    lat_floor = math.floor(lat)
    lon_floor = math.floor(lon)
    lat_10 = math.floor(lat_floor / 10.0) * 10
    lon_10 = math.floor(lon_floor / 10.0) * 10
    dir_name = f"{lat_10:+03d}{lon_10:+04d}"
    file_name = f"{lat_floor:+03d}{lon_floor:+04d}.dsf"
    return f"{dir_name}/{file_name}"


def is_likely_overlay_folder(folder: Path) -> bool:
    name_low = folder.name.lower()
    return any(kw in name_low for kw in OVERLAY_KEYWORDS)


def parse_raster_data_line(tokens: list[str], raster_layers: list[str], tmpdir: Path) -> dict | None:
    kv = {}
    positional = []
    for tok in tokens[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv[k.lower()] = v
        else:
            positional.append(tok)

    if not positional:
        return None

    raw_path = Path(positional[-1])
    if not raw_path.is_absolute():
        raw_path = tmpdir / raw_path

    is_elevation = "elevation" in raw_path.name.lower()
    if "layer" in kv and kv["layer"].isdigit():
        idx = int(kv["layer"])
        if 0 <= idx < len(raster_layers) and raster_layers[idx] == "elevation":
            is_elevation = True
    elif not is_elevation and raster_layers == ["elevation"]:
        is_elevation = True

    if not is_elevation:
        return None

    return {
        "width": int(kv.get("width", 1201)),
        "height": int(kv.get("height", 1201)),
        "bpp": int(kv.get("bpp", 2)),
        "flags": int(kv.get("flags", 1)),
        "scale": float(kv.get("scale", 1.0)),
        "offset": float(kv.get("offset", 0.0)),
        "dem_file": raw_path,
    }


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    min_lat, max_lat = sample_lats.min() - 0.03, sample_lats.max() + 0.03
    min_lon, max_lon = sample_lons.min() - 0.03, sample_lons.max() + 0.03

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir_path = Path(tmpdir)
        txt_path = tmpdir_path / "tile.txt"
        proc = subprocess.run(
            [str(dsftool_path), "--dsf2text", str(dsf_path), str(txt_path)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if proc.returncode != 0 or not txt_path.exists():
            return None

        pts_lon, pts_lat, pts_elev = [], [], []
        raster_layers: list[str] = []
        elev_raster: dict | None = None

        with txt_path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("PROPERTY sim/overlay 1"):
                    return None
                elif line.startswith("PATCH_VERTEX "):
                    parts = line.split()
                    if len(parts) >= 4:
                        lon = float(parts[1])
                        lat = float(parts[2])
                        elev = float(parts[3])
                        if min_lon <= lon <= max_lon and min_lat <= lat <= max_lat:
                            if elev > -32000.0:
                                pts_lon.append(lon)
                                pts_lat.append(lat)
                                pts_elev.append(elev)
                elif line.startswith("RASTER_DEF "):
                    parts = line.split()
                    if len(parts) >= 2:
                        raster_layers.append(parts[1].lower())
                elif line.startswith("RASTER_DATA "):
                    parsed = parse_raster_data_line(line.split(), raster_layers, tmpdir_path)
                    if parsed is not None:
                        elev_raster = parsed

        # 1. Prefer explicit 3D TIN mesh vertices (e.g., custom airport mesh / Ortho4XP)
        if len(pts_elev) >= 3:
            points = np.column_stack((pts_lon, pts_lat))
            values = np.array(pts_elev)
            interp = LinearNDInterpolator(points, values)
            nn_interp = NearestNDInterpolator(points, values)

            query = np.column_stack((sample_lons, sample_lats))
            elevs_m = interp(query)
            nan_mask = np.isnan(elevs_m)
            if np.any(nan_mask):
                elevs_m[nan_mask] = nn_interp(query[nan_mask])
            return elevs_m

        # 2. Fallback to embedded raster DEM layer (standard XP12 Global Scenery)
        if elev_raster and elev_raster["dem_file"].exists():
            w, h = elev_raster["width"], elev_raster["height"]
            bpp = elev_raster["bpp"]
            flags = elev_raster["flags"]
            dem_path = elev_raster["dem_file"]
            file_bytes = dem_path.stat().st_size
            expected_pixels = w * h

            if file_bytes == expected_pixels * 4 or bpp == 4 or (flags & 4):
                dtype = np.float32
            elif file_bytes == expected_pixels * 2 or bpp == 2:
                dtype = np.int16 if (flags & 1) else np.uint16
            elif file_bytes == expected_pixels:
                dtype = np.int8 if (flags & 1) else np.uint8
            else:
                return None

            raw = np.fromfile(dem_path, dtype=dtype).reshape((h, w))
            raw = raw.astype(np.float64) * elev_raster["scale"] + elev_raster["offset"]

            lat_floor = math.floor(float(sample_lats[0]))
            lon_floor = math.floor(float(sample_lons[0]))

            elevs_m = []
            for slat, slon in zip(sample_lats, sample_lons):
                r_idx = np.clip((slat - lat_floor) * (h - 1), 0, h - 1.0001)
                c_idx = np.clip((slon - lon_floor) * (w - 1), 0, w - 1.0001)
                r0, c0 = int(r_idx), int(c_idx)
                dr, dc = r_idx - r0, c_idx - c0
                val = (
                    raw[r0, c0] * (1 - dr) * (1 - dc)
                    + raw[r0, c0 + 1] * (1 - dr) * dc
                    + raw[r0 + 1, c0] * dr * (1 - dc)
                    + raw[r0 + 1, c0 + 1] * dr * dc
                )
                elevs_m.append(val)
            return np.array(elevs_m)

    return None


def extract_elevations_from_dsf_stack(
    lat: float,
    lon: float,
    scenery_folders: list[Path],
    dsftool_path: Path,
    sample_lats: np.ndarray,
    sample_lons: np.ndarray,
) -> tuple[np.ndarray, Path]:
    rel_dsf = get_dsf_tile_name(lat, lon)
    for folder in scenery_folders:
        if is_likely_overlay_folder(folder):
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if not candidate.exists():
            continue
        elev_m = try_extract_from_single_dsf(candidate, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, candidate
        print(f"  Skipping non-mesh DSF: {candidate}")

    raise RuntimeError(f"No terrain mesh or elevation DEM found for tile {rel_dsf}.")


# ==============================================================================
# 3. ANOMALY FILTERING, GEOMETRY & SKYBRARY-STYLE PROFILE PLOT
# ==============================================================================
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def clean_mesh_anomalies(
    dist_m: np.ndarray,
    elev_m: np.ndarray,
    max_grade_pct: float = 4.5,
    filter_window_m: float = 250.0,
    step_blend_m: float = 200.0,
) -> tuple[np.ndarray, int]:
    """
    Removes viaduct cutouts, positive DEM bumps, and softens DEM stair-steps
    while keeping both runway thresholds pinned.
    """
    if max_grade_pct <= 0.0 or len(dist_m) < 5:
        return elev_m.copy(), 0

    step_m = float(np.median(np.diff(dist_m)))
    win_samples = max(5, int(round(filter_window_m / max(step_m, 1.0))))
    if win_samples % 2 == 0:
        win_samples += 1

    baseline = median_filter(elev_m, size=win_samples, mode="nearest")
    residual = np.abs(elev_m - baseline)

    local_grade_pct = np.zeros_like(elev_m)
    local_grade_pct[1:] = np.abs(np.diff(elev_m) / np.maximum(np.diff(dist_m), 1e-3)) * 100.0
    local_grade_pct[:-1] = np.maximum(local_grade_pct[:-1], local_grade_pct[1:])

    outliers = (residual > 0.75) | (local_grade_pct > max_grade_pct)

    pad = max(1, int(round(20.0 / max(step_m, 1.0))))
    padded_outliers = outliers.copy()
    for shift in range(1, pad + 1):
        padded_outliers[shift:] |= outliers[:-shift]
        padded_outliers[:-shift] |= outliers[shift:]

    padded_outliers[0] = False
    padded_outliers[-1] = False

    n_replaced = int(np.sum(padded_outliers))
    cleaned = elev_m.copy()
    if n_replaced > 0 and np.sum(~padded_outliers) >= 2:
        cleaned[padded_outliers] = np.interp(
            dist_m[padded_outliers], dist_m[~padded_outliers], elev_m[~padded_outliers]
        )

    if step_blend_m > 0.0:
        blend_samples = max(3, int(round(step_blend_m / max(step_m, 1.0))))
        if blend_samples % 2 == 0:
            blend_samples += 1
        t0, t1 = cleaned[0], cleaned[-1]
        cleaned = uniform_filter1d(cleaned, size=blend_samples, mode="nearest")
        cleaned[0], cleaned[-1] = t0, t1

    return cleaned, n_replaced


def detect_slope_segments(dist_m: np.ndarray, elev_m: np.ndarray, tol_m: float = 0.35):
    def dp_indices(start: int, end: int) -> list[int]:
        if end - start <= 1:
            return [start, end]
        x0, y0 = dist_m[start], elev_m[start]
        x1, y1 = dist_m[end], elev_m[end]
        dx, dy = x1 - x0, y1 - y0
        norm = math.hypot(dx, dy)
        dists = np.abs(dy * (dist_m[start + 1 : end] - x0) - dx * (elev_m[start + 1 : end] - y0)) / norm
        max_idx = int(np.argmax(dists)) + start + 1
        if dists[max_idx - start - 1] > tol_m:
            left = dp_indices(start, max_idx)
            right = dp_indices(max_idx, end)
            return left[:-1] + right
        return [start, end]

    idxs = dp_indices(0, len(dist_m) - 1)
    segments = []
    for i in range(len(idxs) - 1):
        a, b = idxs[i], idxs[i + 1]
        seg_len = dist_m[b] - dist_m[a]
        if seg_len < 10.0:
            continue
        slope_pct = ((elev_m[b] - elev_m[a]) / seg_len) * 100.0
        segments.append((dist_m[a], dist_m[b], elev_m[a] * M_TO_FT, elev_m[b] * M_TO_FT, slope_pct))
    return segments


def orient_runway(rwy: dict, requested_end: str | None) -> dict:
    rwy = dict(rwy)
    if requested_end:
        req = requested_end.upper().strip()
        if "/" not in req and req == rwy["rwy2_id"].upper():
            rwy["rwy1_id"], rwy["rwy2_id"] = rwy["rwy2_id"], rwy["rwy1_id"]
            rwy["lat1"], rwy["lat2"] = rwy["lat2"], rwy["lat1"]
            rwy["lon1"], rwy["lon2"] = rwy["lon2"], rwy["lon1"]
            rwy["disp1_m"], rwy["disp2_m"] = rwy["disp2_m"], rwy["disp1_m"]
    return rwy


def render_profile_axes(ax, profile_data: dict, show_raw: bool = False):
    """Draws a single SKYbrary-style longitudinal profile onto a matplotlib Axes."""
    airport = profile_data["airport"]
    rwy = profile_data["rwy"]
    dist_m = profile_data["dist_m"]
    elev_m = profile_data["elev_m"]
    raw_elev_m = profile_data["raw_elev_m"]
    label_prefix = profile_data.get("label_prefix", "")
    dsf_pkg = profile_data.get("dsf_pkg", "")

    elev_ft = elev_m * M_TO_FT
    raw_elev_ft = raw_elev_m * M_TO_FT
    total_len_m = dist_m[-1]
    avg_slope_pct = ((elev_m[-1] - elev_m[0]) / total_len_m) * 100.0
    segments = detect_slope_segments(dist_m, elev_m)

    all_y = np.concatenate([elev_ft, raw_elev_ft]) if show_raw else elev_ft
    min_y = math.floor((all_y.min() - 25) / 10) * 10
    max_y = math.ceil((all_y.max() + 35) / 10) * 10

    ax.fill_between(dist_m, min_y, elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)

    if show_raw:
        ax.plot(
            dist_m,
            raw_elev_ft,
            color="#c0392b",
            linestyle="--",
            linewidth=1.1,
            alpha=0.65,
            zorder=3,
            label="Raw Unfiltered Mesh",
        )

    ax.plot(dist_m, elev_ft, color="#2b2b2b", linewidth=3.2, zorder=4, label="Runway Centerline")

    for x0, x1, y0, y1, slope in segments:
        ax.vlines(x0, min_y, y0, colors="#7a7a7a", linestyles=":", linewidth=0.9, zorder=3)
        seg_len = x1 - x0
        mid_x = 0.5 * (x0 + x1)
        mid_y = 0.5 * (y0 + y1)

        if seg_len < 160.0 or mid_x < total_len_m * 0.14 or mid_x > total_len_m * 0.86:
            continue

        angle_deg = math.degrees(math.atan2((y1 - y0) / (max_y - min_y), seg_len / total_len_m)) * 0.45
        sign = "+" if slope > 0.05 else ""
        ax.text(
            mid_x,
            mid_y + (max_y - min_y) * 0.035,
            f"{sign}{slope:.1f}%",
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
            color="#1a3a5c",
            rotation=angle_deg,
            zorder=5,
        )

    ax.scatter([dist_m[0], dist_m[-1]], [elev_ft[0], elev_ft[-1]], color="#c0392b", s=45, zorder=6)
    ax.annotate(
        f"RWY {rwy['rwy1_id']}\n{elev_ft[0]:.0f} ft ({elev_m[0]:.1f} m)",
        xy=(dist_m[0], elev_ft[0]),
        xytext=(12, 16),
        textcoords="offset points",
        fontsize=9,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#c0392b", lw=1),
        arrowprops=dict(arrowstyle="->", color="#c0392b"),
        zorder=7,
    )
    ax.annotate(
        f"RWY {rwy['rwy2_id']}\n{elev_ft[-1]:.0f} ft ({elev_m[-1]:.1f} m)",
        xy=(dist_m[-1], elev_ft[-1]),
        xytext=(-12, -34),
        textcoords="offset points",
        ha="right",
        fontsize=9,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#c0392b", lw=1),
        arrowprops=dict(arrowstyle="->", color="#c0392b"),
        zorder=7,
    )

    ax.set_xlim(-total_len_m * 0.04, total_len_m * 1.04)
    ax.set_ylim(min_y, max_y)
    ax.set_xlabel("Distance along runway centerline (m)", fontsize=10, fontweight="bold")
    ax.set_ylabel("Elevation (ft AMSL)", fontsize=10, fontweight="bold")

    source_tag = f"[{label_prefix}: {airport['package_name']} | Mesh: {dsf_pkg}]  " if label_prefix else ""
    ax.set_title(
        f"{source_tag}{airport['icao']} ({airport['name']}) — RWY {rwy['rwy1_id']}/{rwy['rwy2_id']} "
        f"| Length: {total_len_m:.0f} m | Avg Slope: {avg_slope_pct:+.2f}%",
        fontsize=10.5,
        fontweight="bold",
        pad=10,
    )
    if show_raw:
        ax.legend(loc="upper left", fontsize=8.5, framealpha=0.9)
    ax.grid(True, linestyle="--", alpha=0.45, zorder=1)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def save_profiles_figure(profiles: list[dict], out_file: Path, show_raw: bool = False):
    n = len(profiles)
    fig, axes = plt.subplots(n, 1, figsize=(11.5, 4.7 * n), dpi=150, squeeze=False)
    for idx, prof in enumerate(profiles):
        render_profile_axes(axes[idx, 0], prof, show_raw=show_raw)
    plt.tight_layout(h_pad=2.4)
    plt.savefig(out_file)
    plt.close(fig)
    print(f"Saved runway profile chart to: {out_file}")


# ==============================================================================
# 4. PROFILE COMPUTATION HELPER
# ==============================================================================
def compute_runway_profile(
    airport: dict,
    rwy: dict,
    mesh_folders: list[Path],
    dsftool_path: Path,
    max_grade: float,
    filter_window: float,
    step_blend: float,
    label_prefix: str = "",
) -> dict:
    total_len_m = haversine_m(rwy["lat1"], rwy["lon1"], rwy["lat2"], rwy["lon2"])
    num_samples = max(25, int(total_len_m // 5) + 1)
    sample_lats = np.linspace(rwy["lat1"], rwy["lat2"], num_samples)
    sample_lons = np.linspace(rwy["lon1"], rwy["lon2"], num_samples)
    dist_m = np.linspace(0.0, total_len_m, num_samples)

    mid_lat, mid_lon = float(np.mean(sample_lats)), float(np.mean(sample_lons))
    raw_elev_m, used_dsf = extract_elevations_from_dsf_stack(
        mid_lat, mid_lon, mesh_folders, dsftool_path, sample_lats, sample_lons
    )
    elev_m, n_cleaned = clean_mesh_anomalies(
        dist_m,
        raw_elev_m,
        max_grade_pct=max_grade,
        filter_window_m=filter_window,
        step_blend_m=step_blend,
    )
    dsf_pkg = used_dsf.parent.parent.parent.name
    print(f"  [{label_prefix or 'SELECTED'}] apt: {airport['package_name']} | mesh: {dsf_pkg} ({n_cleaned} points smoothed)")
    return {
        "airport": airport,
        "rwy": rwy,
        "dist_m": dist_m,
        "elev_m": elev_m,
        "raw_elev_m": raw_elev_m,
        "dsf_pkg": dsf_pkg,
        "label_prefix": label_prefix,
    }


def select_matching_runways(airport: dict, runway_arg: str | None) -> list[dict]:
    if not runway_arg:
        return [orient_runway(r, None) for r in airport["runways"]]
    req = runway_arg.upper().strip()
    matched = []
    for r in airport["runways"]:
        pair1 = f"{r['rwy1_id']}/{r['rwy2_id']}".upper()
        pair2 = f"{r['rwy2_id']}/{r['rwy1_id']}".upper()
        if req in (r["rwy1_id"].upper(), r["rwy2_id"].upper(), pair1, pair2):
            matched.append(orient_runway(r, req))
    if not matched:
        avail = ", ".join(f"{r['rwy1_id']}/{r['rwy2_id']}" for r in airport["runways"])
        raise ValueError(f"Runway '{runway_arg}' not found at {airport['icao']}. Available: {avail}")
    return matched


# ==============================================================================
# MAIN EXECUTION
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Generate SKYbrary-style runway longitudinal slope profiles from X-Plane 12 scenery."
    )
    parser.add_argument("icao", help="Airport ICAO code (e.g., LFLJ, EDDC, LPMA, EGLC)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway ID (e.g., 04, 22, or 04/22). Omit to export all runways.",
    )
    parser.add_argument("-o", "--output", default=None, help="Optional output PNG path")
    parser.add_argument(
        "--scenery-package",
        choices=["global", "custom", "all"],
        default=None,
        help=(
            "Scenery source selection: 'global' (default XP12 global scenery only), "
            "'custom' (highest-priority custom scenery with fallback to global), "
            "'all' (vertical comparison of Custom + Global). Omit for default priority stack."
        ),
    )
    parser.add_argument(
        "--max-grade",
        type=float,
        default=4.5,
        help="Max allowed local grade %% before anomaly interpolation (default: 4.5; 0 disables).",
    )
    parser.add_argument(
        "--filter-window",
        type=float,
        default=250.0,
        help="Rolling median baseline window in meters (default: 250.0).",
    )
    parser.add_argument(
        "--step-blend-m",
        type=float,
        default=200.0,
        help="Transition smoothing window in meters for DEM stair-steps (default: 200.0; 0 disables).",
    )
    parser.add_argument(
        "--show-raw",
        action="store_true",
        help="Overlay the unfiltered terrain mesh profile as a dashed red line.",
    )
    args = parser.parse_args()

    dsftool_path = find_dsftool()
    custom_folders, global_folders = get_scenery_folders(XPLANE_CANDIDATES)
    all_folders = custom_folders + global_folders
    icao = args.icao.upper().strip()
    mode = args.scenery_package

    if mode == "global":
        apt_global = find_airport_runways(icao, global_folders)
        if not apt_global:
            raise ValueError(f"Airport {icao} not found in X-Plane 12 Global Scenery.")
        rwys = select_matching_runways(apt_global, args.runway)
        for rwy in rwys:
            prof = compute_runway_profile(
                apt_global, rwy, global_folders, dsftool_path,
                args.max_grade, args.filter_window, args.step_blend_m, label_prefix="GLOBAL"
            )
            rwy_tag = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}"
            out_path = Path(args.output) if (args.output and len(rwys) == 1) else Path(f"{icao}_RWY_{rwy_tag}_global_profile.png")
            save_profiles_figure([prof], out_path, show_raw=args.show_raw)

    elif mode == "all":
        apt_custom = find_airport_runways(icao, custom_folders)
        apt_global = find_airport_runways(icao, global_folders)
        if not apt_custom and not apt_global:
            raise ValueError(f"Airport {icao} not found in Custom or Global Scenery.")

        base_apt = apt_custom or apt_global
        rwys = select_matching_runways(base_apt, args.runway)

        for rwy in rwys:
            profiles_to_plot = []
            rwy_pair_arg = f"{rwy['rwy1_id']}/{rwy['rwy2_id']}"

            if apt_custom:
                prof_c = compute_runway_profile(
                    apt_custom, rwy, all_folders, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m, label_prefix="CUSTOM"
                )
                profiles_to_plot.append(prof_c)
            else:
                print(f"  No custom airport apt.dat found for {icao}; showing Global Scenery only.")

            if apt_global:
                global_rwys = select_matching_runways(apt_global, rwy_pair_arg)
                prof_g = compute_runway_profile(
                    apt_global, global_rwys[0], global_folders, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m, label_prefix="GLOBAL"
                )
                profiles_to_plot.append(prof_g)

            rwy_tag = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}"
            out_path = Path(args.output) if (args.output and len(rwys) == 1) else Path(f"{icao}_RWY_{rwy_tag}_all_profile.png")
            save_profiles_figure(profiles_to_plot, out_path, show_raw=args.show_raw)

    else:
        apt = find_airport_runways(icao, all_folders)
        if not apt:
            raise ValueError(f"Airport {icao} not found in X-Plane 12 scenery.")
        rwys = select_matching_runways(apt, args.runway)
        prefix = "CUSTOM" if (mode == "custom" and "global airports" not in apt["source"].lower()) else ("GLOBAL" if mode == "custom" else "")
        for rwy in rwys:
            prof = compute_runway_profile(
                apt, rwy, all_folders, dsftool_path,
                args.max_grade, args.filter_window, args.step_blend_m, label_prefix=prefix
            )
            rwy_tag = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}"
            suffix = f"_{mode}" if mode else ""
            out_path = Path(args.output) if (args.output and len(rwys) == 1) else Path(f"{icao}_RWY_{rwy_tag}{suffix}_profile.png")
            save_profiles_figure([prof], out_path, show_raw=args.show_raw)


if __name__ == "__main__":
    main()

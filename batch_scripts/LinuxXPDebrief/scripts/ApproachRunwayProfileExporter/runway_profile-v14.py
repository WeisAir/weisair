#!/usr/bin/env python3
"""
X-Plane 12 Longitudinal Runway Slope Profile & CSV Exporter
Generates SKYbrary-style longitudinal runway elevation/grade diagrams and optional
point-by-point CSV datasets from X-Plane 12 Global Scenery and/or Custom Scenery.
"""

import argparse
import csv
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
# DEFAULT CONFIGURATION (LINUX UBUNTU)
# ==============================================================================
DEFAULT_XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
DEFAULT_ASSETS_ROOT = Path("/home/stephan/X-Plane-12-Assets")
DEFAULT_XPTOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895

OVERLAY_KEYWORDS = (
    "global airports",
    "simheaven",
    "x-world",
    "landmarks",
    "vfr-objects",
    "treelines",
    "forests",
    "sam_library",
    "opensceneryx",
)


# ==============================================================================
# PATH & BINARY DISCOVERY
# ==============================================================================
def find_dsftool(xptools_dir: Path) -> Path:
    candidates = [
        xptools_dir / "DSFTool",
        xptools_dir / "tools" / "DSFTool",
        xptools_dir / "bin" / "DSFTool",
        xptools_dir / "DSFTool.exe",
    ]
    for c in candidates:
        if c.exists() and c.is_file():
            return c
    for found in xptools_dir.rglob("DSFTool*"):
        if found.is_file() and os.access(found, os.X_OK):
            return found
    raise FileNotFoundError(f"Could not find DSFTool binary inside: {xptools_dir}")


def get_scenery_layers(
    xp_root: Path, assets_root: Path
) -> tuple[list[Path], list[Path]]:
    """
    Returns (custom_folders, global_folders) in X-Plane priority order.
    custom_folders contains enabled packages from scenery_packs.ini (excluding Global Airports).
    global_folders contains Global Airports and X-Plane 12 Global Scenery.
    """
    custom_folders: list[Path] = []
    global_folders: list[Path] = []
    seen: set[Path] = set()

    def add_unique(target_list: list[Path], p: Path):
        resolved = p.resolve()
        if resolved.exists() and resolved not in seen:
            seen.add(resolved)
            target_list.append(resolved)

    ini_candidates = [
        xp_root / "Custom Scenery" / "scenery_packs.ini",
        assets_root / "Custom Scenery" / "scenery_packs.ini",
    ]
    for ini_path in ini_candidates:
        if ini_path.exists():
            with ini_path.open("r", encoding="utf-8", errors="ignore") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line.startswith("SCENERY_PACK "):
                        continue
                    rel_str = line.replace("SCENERY_PACK ", "", 1).strip()
                    if rel_str == "*GLOBAL_AIRPORTS*":
                        continue
                    rel_str = rel_str.replace("\\", "/")
                    p = Path(rel_str)
                    if p.is_absolute():
                        add_unique(custom_folders, p)
                    else:
                        add_unique(custom_folders, xp_root / p)
                        add_unique(custom_folders, assets_root / p)
            break

    for base in (xp_root, assets_root):
        add_unique(global_folders, base / "Global Scenery" / "Global Airports")
        add_unique(global_folders, base / "Global Scenery" / "X-Plane 12 Global Scenery")

    return custom_folders, global_folders


# ==============================================================================
# 1. APT.DAT PARSER
# ==============================================================================
def find_airport_runways(
    icao: str, scenery_folders: list[Path], source_tag: str
) -> dict | None:
    """Finds the highest-priority apt.dat entry in scenery_folders for the ICAO."""
    icao = icao.upper().strip()
    apt_files = []
    for folder in scenery_folders:
        candidate = folder / "Earth nav data" / "apt.dat"
        if candidate.exists():
            apt_files.append((folder, candidate))

    for folder, apt_file in apt_files:
        with apt_file.open("r", encoding="utf-8", errors="ignore") as f:
            in_target = False
            airport_name = icao
            airport_elev_ft = 0.0
            runways = []

            for line in f:
                parts = line.strip().split()
                if not parts:
                    continue
                code = parts[0]

                if code in ("1", "16", "17") and len(parts) >= 5:
                    if in_target:
                        break
                    if parts[4].upper() == icao:
                        in_target = True
                        airport_elev_ft = float(parts[1])
                        airport_name = " ".join(parts[5:]) if len(parts) > 5 else icao

                elif in_target and code == "100" and len(parts) >= 26:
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

            if in_target and runways:
                return {
                    "icao": icao,
                    "name": airport_name,
                    "elev_ft": airport_elev_ft,
                    "source": str(apt_file),
                    "package_name": folder.name,
                    "source_tag": source_tag,
                    "runways": runways,
                }

    return None


def filter_and_orient_runways(runways: list[dict], rwy_query: str | None) -> list[dict]:
    if not rwy_query:
        return runways

    q = rwy_query.upper().strip()
    selected = []
    for rwy in runways:
        id1 = rwy["rwy1_id"].upper()
        id2 = rwy["rwy2_id"].upper()
        pair_fwd = f"{id1}/{id2}"
        pair_rev = f"{id2}/{id1}"

        if q == id1 or q == pair_fwd:
            selected.append(rwy)
        elif q == id2 or q == pair_rev:
            selected.append({
                "rwy1_id": rwy["rwy2_id"],
                "lat1": rwy["lat2"],
                "lon1": rwy["lon2"],
                "disp1_m": rwy["disp2_m"],
                "rwy2_id": rwy["rwy1_id"],
                "lat2": rwy["lat1"],
                "lon2": rwy["lon1"],
                "disp2_m": rwy["disp1_m"],
                "width_m": rwy["width_m"],
            })

    if not selected:
        avail = ", ".join(f"{r['rwy1_id']}/{r['rwy2_id']}" for r in runways)
        raise ValueError(f"Runway '{rwy_query}' not found. Available runways: {avail}")
    return selected


# ==============================================================================
# 2. DSF MESH & RASTER DEM EXTRACTION
# ==============================================================================
def get_dsf_tile_name(lat: float, lon: float) -> str:
    lat_floor = math.floor(lat)
    lon_floor = math.floor(lon)
    lat_10 = math.floor(lat_floor / 10.0) * 10
    lon_10 = math.floor(lon_floor / 10.0) * 10
    return f"{lat_10:+03d}{lon_10:+04d}/{lat_floor:+03d}{lon_floor:+04d}.dsf"


def is_likely_overlay_package(folder: Path) -> bool:
    name_lower = folder.name.lower()
    return any(kw in name_lower for kw in OVERLAY_KEYWORDS)


def parse_raster_data_line(
    tokens: list[str], raster_layers: list[str], tmpdir: Path
) -> dict | None:
    kv = {}
    positional = []
    for tok in tokens[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv[k.lower()] = v
        else:
            positional.append(tok)

    raw_path = None
    for tok in positional:
        if tok.endswith(".raw") or "/" in tok or "\\" in tok:
            p = Path(tok)
            raw_path = p if p.is_absolute() else (tmpdir / p)
            break

    if raw_path is None:
        return None

    layer_name = ""
    if "layer" in kv and kv["layer"].isdigit():
        idx = int(kv["layer"])
        if 0 <= idx < len(raster_layers):
            layer_name = raster_layers[idx]

    is_elevation = ("elevation" in layer_name.lower()) or (
        "elevation" in raw_path.name.lower()
    )
    if not is_elevation and len(raster_layers) == 1 and "elevation" in raster_layers[0].lower():
        is_elevation = True

    if not is_elevation:
        return None

    try:
        width = int(kv["width"])
        height = int(kv["height"])
    except KeyError:
        return None

    return {
        "width": width,
        "height": height,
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
        res = subprocess.run(
            [str(dsftool_path), "--dsf2text", str(dsf_path), str(txt_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if res.returncode != 0 or not txt_path.exists():
            return None

        pts_lon, pts_lat, pts_elev = [], [], []
        raster_layers: list[str] = []
        elev_raster: dict | None = None
        is_overlay = False

        with txt_path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("PROPERTY sim/overlay 1"):
                    is_overlay = True
                    break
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
                        raster_layers.append(parts[-1])
                elif line.startswith("RASTER_DATA "):
                    parsed = parse_raster_data_line(
                        line.split(), raster_layers, tmpdir_path
                    )
                    if parsed is not None:
                        elev_raster = parsed

        if is_overlay:
            return None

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

        if elev_raster and elev_raster["dem_file"].exists():
            w, h = elev_raster["width"], elev_raster["height"]
            bpp = elev_raster["bpp"]
            flags = elev_raster["flags"]
            dem_file: Path = elev_raster["dem_file"]
            file_bytes = dem_file.stat().st_size
            expected_px = w * h

            if file_bytes == expected_px * 4 or bpp == 4 or (flags & 4):
                dtype = np.float32
            elif file_bytes == expected_px * 2 or bpp == 2:
                dtype = np.int16 if (flags & 1) else np.uint16
            elif file_bytes == expected_px or bpp == 1:
                dtype = np.int8 if (flags & 1) else np.uint8
            else:
                return None

            raw_arr = np.fromfile(dem_file, dtype=dtype)
            if raw_arr.size != expected_px:
                return None

            raw = raw_arr.reshape((h, w))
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
    dsftool_path: Path,
    scenery_folders: list[Path],
    sample_lats: np.ndarray,
    sample_lons: np.ndarray,
) -> tuple[np.ndarray, Path]:
    mid_lat, mid_lon = float(np.mean(sample_lats)), float(np.mean(sample_lons))
    rel_dsf = get_dsf_tile_name(mid_lat, mid_lon)

    for folder in scenery_folders:
        if is_likely_overlay_package(folder):
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if not candidate.exists():
            continue

        elev_m = try_extract_from_single_dsf(
            candidate, dsftool_path, sample_lats, sample_lons
        )
        if elev_m is not None:
            return elev_m, candidate

    raise RuntimeError(
        f"No base terrain mesh found for {rel_dsf} in the selected scenery layers."
    )


# ==============================================================================
# 3. ANOMALY FILTERING & STAIR-STEP SMOOTHING
# ==============================================================================
def clean_runway_anomalies(
    dist_m: np.ndarray,
    elev_m: np.ndarray,
    max_grade_pct: float = 4.5,
    window_m: float = 250.0,
    step_blend_m: float = 200.0,
) -> tuple[np.ndarray, int]:
    """
    Removes abrupt mesh artifacts (viaduct drops, spikes, positive bumps) and
    blends DEM stair-step transitions while keeping threshold elevations anchored.
    """
    if max_grade_pct <= 0.0 or len(dist_m) < 5:
        return elev_m.copy(), 0

    step_m = float(np.median(np.diff(dist_m)))
    if step_m <= 0:
        return elev_m.copy(), 0

    win_samples = max(5, int(round(window_m / step_m)))
    if win_samples % 2 == 0:
        win_samples += 1

    baseline = median_filter(elev_m, size=win_samples, mode="nearest")
    residual = elev_m - baseline

    local_grade_pct = np.zeros_like(elev_m)
    local_grade_pct[1:] = np.abs(np.diff(elev_m) / step_m) * 100.0
    local_grade_pct[:-1] = np.maximum(local_grade_pct[:-1], local_grade_pct[1:])

    outliers = (np.abs(residual) > 0.75) | (local_grade_pct > max_grade_pct)

    pad_samples = max(2, int(round(25.0 / step_m)))
    dilated = outliers.copy()
    for shift in range(1, pad_samples + 1):
        dilated[shift:] |= outliers[:-shift]
        dilated[:-shift] |= outliers[shift:]

    dilated[0] = False
    dilated[-1] = False

    n_removed = int(np.sum(dilated))
    valid_idx = np.where(~dilated)[0]

    if len(valid_idx) >= 2 and n_removed > 0:
        cleaned = np.interp(dist_m, dist_m[valid_idx], elev_m[valid_idx])
    else:
        cleaned = elev_m.copy()

    if step_blend_m > step_m * 2:
        blend_samples = max(3, int(round(step_blend_m / step_m)))
        if blend_samples % 2 == 0:
            blend_samples += 1

        smoothed = uniform_filter1d(cleaned, size=blend_samples, mode="nearest")
        half_w = blend_samples // 2
        taper = np.ones_like(cleaned)
        if half_w > 0 and len(cleaned) > 2 * half_w:
            ramp = np.linspace(0.0, 1.0, half_w)
            taper[:half_w] = ramp
            taper[-half_w:] = ramp[::-1]
        cleaned = cleaned * (1.0 - taper) + smoothed * taper
        cleaned[0] = elev_m[0]
        cleaned[-1] = elev_m[-1]

    return cleaned, n_removed


# ==============================================================================
# 4. GEOMETRY, SEGMENTATION, CSV EXPORT & SKYBRARY-STYLE PLOT
# ==============================================================================
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def detect_slope_segments(dist_m: np.ndarray, elev_m: np.ndarray, tol_m: float = 0.45):
    def dp_indices(start: int, end: int) -> list[int]:
        if end - start <= 1:
            return [start, end]
        x0, y0 = dist_m[start], elev_m[start]
        x1, y1 = dist_m[end], elev_m[end]
        dx, dy = x1 - x0, y1 - y0
        norm = math.hypot(dx, dy)
        dists = (
            np.abs(dy * (dist_m[start + 1 : end] - x0) - dx * (elev_m[start + 1 : end] - y0))
            / norm
        )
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
        if seg_len < 15.0:
            continue
        slope_pct = ((elev_m[b] - elev_m[a]) / seg_len) * 100.0
        segments.append(
            (dist_m[a], dist_m[b], elev_m[a] * M_TO_FT, elev_m[b] * M_TO_FT, slope_pct)
        )
    return segments


def compute_sample_slopes(
    dist_m: np.ndarray, elev_m: np.ndarray, segments: list[tuple]
) -> np.ndarray:
    """
    Assigns the detected linear segment grade (%) to each sample point along the runway
    (falling back to local finite-difference grade if no segments cover a point).
    """
    slopes = np.full(len(dist_m), np.nan, dtype=np.float64)
    for x0, x1, _, _, slope_pct in segments:
        mask = (dist_m >= x0 - 1e-6) & (dist_m <= x1 + 1e-6)
        slopes[mask] = slope_pct

    if np.any(np.isnan(slopes)):
        local_grad = np.gradient(elev_m, dist_m) * 100.0
        nan_mask = np.isnan(slopes)
        slopes[nan_mask] = local_grad[nan_mask]

    return slopes


def export_profile_csv(
    csv_path: Path,
    icao: str,
    rwy: dict,
    dist_m: np.ndarray,
    sample_lats: np.ndarray,
    sample_lons: np.ndarray,
    elev_m: np.ndarray,
    segments: list[tuple],
):
    """Exports point-by-point runway profile samples to a UTF-8 CSV file."""
    rwy_ident = f"{rwy['rwy1_id']}/{rwy['rwy2_id']}"
    elev_ft = elev_m * M_TO_FT
    sample_slopes = compute_sample_slopes(dist_m, elev_m, segments)

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "icao",
            "runway",
            "distance_m",
            "latitude",
            "longitude",
            "elevation_ft",
            "slope_pct",
        ])
        for d_m, lat, lon, el_ft, slp in zip(
            dist_m, sample_lats, sample_lons, elev_ft, sample_slopes
        ):
            writer.writerow([
                icao,
                rwy_ident,
                f"{d_m:.2f}",
                f"{lat:.7f}",
                f"{lon:.7f}",
                f"{el_ft:.2f}",
                f"{slp:.3f}",
            ])


def render_profile_subplot(
    ax: plt.Axes,
    profile_data: dict,
    show_raw: bool = False,
):
    """Renders a single SKYbrary-style runway profile onto a matplotlib Axes."""
    airport = profile_data["airport"]
    rwy = profile_data["rwy"]
    dist_m = profile_data["dist_m"]
    elev_m = profile_data["elev_m"]
    raw_elev_m = profile_data["raw_elev_m"]
    used_dsf = profile_data["used_dsf"]
    layer_label = profile_data["layer_label"]

    elev_ft = elev_m * M_TO_FT
    total_len_m = float(dist_m[-1])
    avg_slope_pct = ((elev_m[-1] - elev_m[0]) / total_len_m) * 100.0
    segments = profile_data["segments"]

    all_ft = np.concatenate([elev_ft, raw_elev_m * M_TO_FT]) if show_raw else elev_ft
    min_y = math.floor((all_ft.min() - 25) / 10) * 10
    max_y = math.ceil((all_ft.max() + 35) / 10) * 10
    y_span = max_y - min_y

    ax.fill_between(dist_m, min_y, elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)

    if show_raw:
        ax.plot(
            dist_m,
            raw_elev_m * M_TO_FT,
            color="#e74c3c",
            linestyle="--",
            linewidth=1.1,
            alpha=0.65,
            zorder=3,
            label="Raw Unfiltered Mesh",
        )

    ax.plot(
        dist_m,
        elev_ft,
        color="#2b2b2b",
        linewidth=3.2,
        zorder=4,
        label="Runway Centerline",
    )

    for x0, x1, y0, y1, slope in segments:
        seg_len = x1 - x0
        if x0 > total_len_m * 0.03:
            ax.vlines(x0, min_y, y0, colors="#7a7a7a", linestyles=":", linewidth=0.9, zorder=3)

        mid_x = 0.5 * (x0 + x1)
        if seg_len < max(160.0, total_len_m * 0.07):
            continue
        if mid_x < total_len_m * 0.14 or mid_x > total_len_m * 0.86:
            continue

        mid_y = 0.5 * (y0 + y1)
        angle_deg = (
            math.degrees(math.atan2((y1 - y0) / y_span, (x1 - x0) / total_len_m)) * 0.45
        )
        sign = "+" if slope > 0.05 else ""
        ax.text(
            mid_x,
            mid_y + y_span * 0.035,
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
        xytext=(12, 18),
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
        xytext=(-12, -36),
        textcoords="offset points",
        ha="right",
        fontsize=9,
        fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#c0392b", lw=1),
        arrowprops=dict(arrowstyle="->", color="#c0392b"),
        zorder=7,
    )

    mesh_pkg = used_dsf.parent.parent.parent.name
    apt_pkg = airport["package_name"]
    prefix = f"[{layer_label}] " if layer_label else ""

    ax.set_xlim(-total_len_m * 0.04, total_len_m * 1.04)
    ax.set_ylim(min_y, max_y)
    ax.set_ylabel("Elevation (ft AMSL)", fontsize=10, fontweight="bold")
    ax.set_title(
        f"{prefix}{airport['icao']} ({airport['name']}) — RWY {rwy['rwy1_id']}/{rwy['rwy2_id']} "
        f"| Length: {total_len_m:.0f} m | Avg Slope: {avg_slope_pct:+.2f}%\n"
        f"apt.dat: {apt_pkg}  |  Terrain Mesh: {mesh_pkg}",
        fontsize=10.5,
        fontweight="bold",
        pad=10,
    )
    if show_raw:
        ax.legend(loc="upper right", fontsize=8.5, framealpha=0.9)
    ax.grid(True, linestyle="--", alpha=0.45, zorder=1)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def save_profiles_figure(
    profiles: list[dict], out_file: Path, show_raw: bool = False
):
    n = len(profiles)
    fig, axes = plt.subplots(
        nrows=n,
        ncols=1,
        figsize=(11, 4.9 * n),
        dpi=150,
        squeeze=False,
    )
    for idx, prof in enumerate(profiles):
        ax = axes[idx][0]
        render_profile_subplot(ax, prof, show_raw=show_raw)
        if idx == n - 1:
            ax.set_xlabel("Distance along runway centerline (m)", fontsize=10, fontweight="bold")

    plt.tight_layout()
    plt.savefig(out_file)
    plt.close(fig)
    print(f"Saved runway profile chart to: {out_file}")


# ==============================================================================
# 5. PROFILE PIPELINE FOR A SCENERY LAYER
# ==============================================================================
def build_runway_profile(
    airport: dict,
    rwy: dict,
    mesh_folders: list[Path],
    dsftool_path: Path,
    max_grade: float,
    filter_window: float,
    step_blend_m: float,
    layer_label: str = "",
) -> dict:
    total_len_m = haversine_m(rwy["lat1"], rwy["lon1"], rwy["lat2"], rwy["lon2"])
    num_samples = max(25, int(total_len_m // 5) + 1)
    sample_lats = np.linspace(rwy["lat1"], rwy["lat2"], num_samples)
    sample_lons = np.linspace(rwy["lon1"], rwy["lon2"], num_samples)
    dist_m = np.linspace(0.0, total_len_m, num_samples)

    raw_elev_m, used_dsf = extract_elevations_from_dsf_stack(
        dsftool_path, mesh_folders, sample_lats, sample_lons
    )
    elev_m, n_smoothed = clean_runway_anomalies(
        dist_m,
        raw_elev_m,
        max_grade_pct=max_grade,
        window_m=filter_window,
        step_blend_m=step_blend_m,
    )
    segments = detect_slope_segments(dist_m, elev_m)

    mesh_pkg = used_dsf.parent.parent.parent.name
    tag_str = f"[{layer_label}] " if layer_label else ""
    print(
        f"  {tag_str}apt: {airport['package_name']} | mesh: {mesh_pkg} "
        f"({n_smoothed} points smoothed)"
    )
    return {
        "airport": airport,
        "rwy": rwy,
        "dist_m": dist_m,
        "sample_lats": sample_lats,
        "sample_lons": sample_lons,
        "elev_m": elev_m,
        "raw_elev_m": raw_elev_m,
        "used_dsf": used_dsf,
        "segments": segments,
        "layer_label": layer_label,
    }


def make_csv_path(
    base_csv: str | None,
    icao: str,
    rwy: dict,
    total_rwys: int,
    pkg_mode: str | None,
    layer_suffix: str = "",
) -> Path:
    rwy_slug = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}"
    layer_part = f"_{layer_suffix}" if layer_suffix else ""
    if base_csv:
        p = Path(base_csv)
        if total_rwys == 1 and not layer_suffix:
            return p
        return p.with_name(f"{p.stem}_RWY_{rwy_slug}{layer_part}{p.suffix or '.csv'}")

    mode_part = f"_{pkg_mode}" if (pkg_mode and not layer_suffix) else ""
    return Path(f"{icao}_RWY_{rwy_slug}{mode_part}{layer_part}_profile.csv")


# ==============================================================================
# MAIN EXECUTION
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Generate a SKYbrary-style longitudinal runway slope profile from X-Plane 12 scenery."
    )
    parser.add_argument("icao", help="Airport ICAO code (e.g., LFLJ, EDDC, LPMA, EGLC)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway identifier (e.g., 04, 22, or 04/22). Plots all runways if omitted.",
    )
    parser.add_argument(
        "-o", "--output", default=None, help="Output PNG filename (optional)"
    )
    parser.add_argument(
        "--csv",
        nargs="?",
        const="AUTO",
        default=None,
        help="Export runway profile data to CSV (optional path; defaults to <ICAO>_RWY_<ID>_profile.csv)",
    )
    parser.add_argument(
        "--scenery-package",
        choices=["global", "custom", "all"],
        default=None,
        help=(
            "Scenery source selection: 'global' (X-Plane 12 default only), "
            "'custom' (highest-priority custom scenery with fallback to global), "
            "'all' (stacked comparison of custom + global). "
            "Omit for default highest-priority behavior."
        ),
    )
    parser.add_argument(
        "--max-grade",
        type=float,
        default=4.5,
        help="Maximum allowed local grade %% before interpolating mesh spikes/drops (default: 4.5; use 22 for steep STOL strips like LFLJ; 0 to disable)",
    )
    parser.add_argument(
        "--filter-window",
        type=float,
        default=250.0,
        help="Rolling median baseline window in meters for anomaly detection (default: 250.0)",
    )
    parser.add_argument(
        "--step-blend-m",
        type=float,
        default=200.0,
        help="Transition smoothing window in meters to blend DEM stair-steps (default: 200.0; 0 to disable)",
    )
    parser.add_argument(
        "--show-raw",
        action="store_true",
        help="Overlay unfiltered raw mesh elevation as a dashed red line for comparison",
    )
    parser.add_argument(
        "--xp-root",
        type=Path,
        default=DEFAULT_XPLANE_ROOT,
        help=f"X-Plane 12 root path (default: {DEFAULT_XPLANE_ROOT})",
    )
    parser.add_argument(
        "--assets-root",
        type=Path,
        default=DEFAULT_ASSETS_ROOT,
        help=f"X-Plane 12 assets root path (default: {DEFAULT_ASSETS_ROOT})",
    )
    parser.add_argument(
        "--xptools",
        type=Path,
        default=DEFAULT_XPTOOLS_DIR,
        help=f"XPTools directory containing DSFTool (default: {DEFAULT_XPTOOLS_DIR})",
    )
    args = parser.parse_args()

    icao = args.icao.upper().strip()
    dsftool_path = find_dsftool(args.xptools)
    custom_folders, global_folders = get_scenery_layers(args.xp_root, args.assets_root)
    all_folders = custom_folders + global_folders
    pkg_mode = args.scenery_package

    base_rwy_list = None
    if pkg_mode == "global":
        ref_apt = find_airport_runways(icao, global_folders, "GLOBAL")
        if ref_apt is None:
            raise ValueError(f"Airport {icao} with land runways not found in Global Scenery.")
        base_rwy_list = filter_and_orient_runways(ref_apt["runways"], args.runway)
    else:
        ref_apt = find_airport_runways(icao, all_folders, "DEFAULT")
        if ref_apt is None:
            raise ValueError(f"Airport {icao} with land runways not found in X-Plane scenery.")
        base_rwy_list = filter_and_orient_runways(ref_apt["runways"], args.runway)

    custom_csv_arg = None if args.csv in (None, "AUTO") else args.csv

    for rwy_template in base_rwy_list:
        rwy_query_oriented = rwy_template["rwy1_id"]
        profiles_to_plot: list[dict] = []

        if pkg_mode is None:
            apt = find_airport_runways(icao, all_folders, "")
            rwy = filter_and_orient_runways(apt["runways"], rwy_query_oriented)[0]
            prof = build_runway_profile(
                apt, rwy, all_folders, dsftool_path,
                args.max_grade, args.filter_window, args.step_blend_m,
            )
            profiles_to_plot.append(prof)
            if args.csv is not None:
                csv_out = make_csv_path(custom_csv_arg, icao, rwy, len(base_rwy_list), None)
                export_profile_csv(
                    csv_out, icao, rwy, prof["dist_m"],
                    prof["sample_lats"], prof["sample_lons"], prof["elev_m"], prof["segments"]
                )
                print(f"Saved CSV profile data to: {csv_out}")

        elif pkg_mode == "global":
            apt = find_airport_runways(icao, global_folders, "GLOBAL")
            rwy = filter_and_orient_runways(apt["runways"], rwy_query_oriented)[0]
            prof = build_runway_profile(
                apt, rwy, global_folders, dsftool_path,
                args.max_grade, args.filter_window, args.step_blend_m,
                layer_label="GLOBAL",
            )
            profiles_to_plot.append(prof)
            if args.csv is not None:
                csv_out = make_csv_path(custom_csv_arg, icao, rwy, len(base_rwy_list), "global")
                export_profile_csv(
                    csv_out, icao, rwy, prof["dist_m"],
                    prof["sample_lats"], prof["sample_lons"], prof["elev_m"], prof["segments"]
                )
                print(f"Saved CSV profile data to: {csv_out}")

        elif pkg_mode == "custom":
            custom_apt = find_airport_runways(icao, custom_folders, "CUSTOM")
            if custom_apt is not None:
                rwy = filter_and_orient_runways(custom_apt["runways"], rwy_query_oriented)[0]
                prof = build_runway_profile(
                    custom_apt, rwy, all_folders, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m,
                    layer_label="CUSTOM",
                )
            else:
                print(f"  No custom airport apt.dat found for {icao}; checking custom mesh / falling back to Global.")
                global_apt = find_airport_runways(icao, global_folders, "CUSTOM / GLOBAL")
                rwy = filter_and_orient_runways(global_apt["runways"], rwy_query_oriented)[0]
                prof = build_runway_profile(
                    global_apt, rwy, all_folders, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m,
                    layer_label="CUSTOM / GLOBAL",
                )
            profiles_to_plot.append(prof)
            if args.csv is not None:
                csv_out = make_csv_path(custom_csv_arg, icao, rwy, len(base_rwy_list), "custom")
                export_profile_csv(
                    csv_out, icao, rwy, prof["dist_m"],
                    prof["sample_lats"], prof["sample_lons"], prof["elev_m"], prof["segments"]
                )
                print(f"Saved CSV profile data to: {csv_out}")

        elif pkg_mode == "all":
            global_apt = find_airport_runways(icao, global_folders, "GLOBAL")
            global_prof = None
            if global_apt is not None:
                g_rwy = filter_and_orient_runways(global_apt["runways"], rwy_query_oriented)[0]
                global_prof = build_runway_profile(
                    global_apt, g_rwy, global_folders, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m,
                    layer_label="GLOBAL",
                )

            custom_apt = find_airport_runways(icao, custom_folders, "CUSTOM")
            custom_prof = None
            top_apt = custom_apt if custom_apt is not None else global_apt
            if top_apt is not None:
                c_rwy = filter_and_orient_runways(top_apt["runways"], rwy_query_oriented)[0]
                cand_prof = build_runway_profile(
                    top_apt, c_rwy, all_folders, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m,
                    layer_label="CUSTOM",
                )
                has_custom_apt = custom_apt is not None
                has_custom_mesh = (
                    global_prof is None
                    or cand_prof["used_dsf"] != global_prof["used_dsf"]
                )
                if has_custom_apt or has_custom_mesh:
                    custom_prof = cand_prof

            if custom_prof is not None:
                profiles_to_plot.append(custom_prof)
                if args.csv is not None:
                    csv_out = make_csv_path(
                        custom_csv_arg, icao, custom_prof["rwy"], len(base_rwy_list), "all", "custom"
                    )
                    export_profile_csv(
                        csv_out, icao, custom_prof["rwy"], custom_prof["dist_m"],
                        custom_prof["sample_lats"], custom_prof["sample_lons"],
                        custom_prof["elev_m"], custom_prof["segments"]
                    )
                    print(f"Saved Custom CSV profile data to: {csv_out}")
            else:
                print(f"  No custom airport or custom terrain mesh found for {icao}; showing Global Scenery only.")

            if global_prof is not None:
                profiles_to_plot.append(global_prof)
                if args.csv is not None:
                    suffix = "global" if custom_prof is not None else ""
                    csv_out = make_csv_path(
                        custom_csv_arg, icao, global_prof["rwy"], len(base_rwy_list), "all", suffix
                    )
                    export_profile_csv(
                        csv_out, icao, global_prof["rwy"], global_prof["dist_m"],
                        global_prof["sample_lats"], global_prof["sample_lons"],
                        global_prof["elev_m"], global_prof["segments"]
                    )
                    print(f"Saved Global CSV profile data to: {csv_out}")

        rwy_slug = f"{rwy_template['rwy1_id']}_{rwy_template['rwy2_id']}"
        mode_suffix = f"_{pkg_mode}" if pkg_mode else ""
        if args.output:
            out_path = Path(args.output)
            if len(base_rwy_list) > 1:
                out_path = out_path.with_name(
                    f"{out_path.stem}_RWY_{rwy_slug}{mode_suffix}{out_path.suffix}"
                )
        else:
            out_path = Path(f"{icao}_RWY_{rwy_slug}{mode_suffix}_profile.png")

        save_profiles_figure(profiles_to_plot, out_path, show_raw=args.show_raw)


if __name__ == "__main__":
    main()

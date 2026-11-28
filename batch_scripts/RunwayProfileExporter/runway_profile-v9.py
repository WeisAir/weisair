#!/usr/bin/env python3
"""
X-Plane 12 Runway Longitudinal Slope Profile Generator (v9)
===========================================================
Extracts runway centerline geometry from X-Plane 12 apt.dat files and samples
the underlying terrain mesh / raster DEM via Laminar Research's DSFTool to
render SKYbrary-style runway longitudinal slope profiles.

v9 Improvements:
  - Symmetrical anomaly + step/bump removal (--max-grade, default 4.5%):
    * Detects BOTH upward bumps (like LPMA's +6 ft bump near 2,400 m) and
      downward viaduct gaps by enforcing a maximum local grade in both directions
      and iteratively removing runs that deviate from the rolling median baseline.
    * Smooths sharp "stairway steps" (like EDDC around 650 m where a flat terrain
      plateau steps down onto a constant slope) via configurable curvature/step
      blending (--smooth-steps / --step-blend-m, default 200 m).
  - Cleaner grade labels: hides tiny labels on short transition segments and
    prevents overlap with threshold callout boxes.

Usage:
  python3 runway_profile-v9.py LPMA
  python3 runway_profile-v9.py EDDC --show-raw
  python3 runway_profile-v9.py LFLJ --max-grade 22 --step-blend-m 60
"""

import argparse
import math
import subprocess
import tempfile
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
from scipy.ndimage import median_filter, uniform_filter1d

# ==============================================================================
# DEFAULT PATHS (Configured for Stephan's Ubuntu setup)
# ==============================================================================
DEFAULT_XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
DEFAULT_ASSETS_ROOT = Path("/home/stephan/X-Plane-12-Assets")
DEFAULT_XPTOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895

# Known overlay-only package folder patterns (never contain base terrain mesh)
OVERLAY_DIR_KEYWORDS = (
    "global airports",
    "simheaven",
    "x-world",
    "landmarks",
    "vfr-objects",
    "treelines",
    "forests",
    "ext_libs",
)


# ==============================================================================
# 1. TOOL & SCENERY PRIORITY RESOLUTION
# ==============================================================================
def resolve_dsftool(xptools_dir: Path) -> Path:
    """Locates the DSFTool binary inside the XPTools directory."""
    candidates = [
        xptools_dir / "DSFTool",
        xptools_dir / "tools" / "DSFTool",
        xptools_dir / "bin" / "DSFTool",
    ]
    for c in candidates:
        if c.is_file():
            return c
    for found in xptools_dir.rglob("DSFTool"):
        if found.is_file():
            return found
    raise FileNotFoundError(f"Could not locate DSFTool binary inside {xptools_dir}")


def get_scenery_roots(xp_root: Path, assets_root: Path) -> list[Path]:
    """Returns existing X-Plane root directories that may hold Custom/Global Scenery."""
    roots = []
    for candidate in (xp_root, assets_root):
        if candidate and candidate.exists() and candidate not in roots:
            roots.append(candidate)
    return roots


def resolve_pack_path(raw_path: str, roots: list[Path]) -> Path | None:
    """Resolves a scenery_packs.ini entry (handling Windows slashes & symlinks)."""
    clean = raw_path.strip().replace("\\", "/").rstrip("/")
    p = Path(clean)
    if p.is_absolute() and p.exists():
        return p.resolve()
    for root in roots:
        candidate = (root / clean).resolve()
        if candidate.exists():
            return candidate
    return None


def get_scenery_folders(xp_root: Path, assets_root: Path) -> list[Path]:
    """Reads scenery_packs.ini in priority order, followed by Global Scenery."""
    roots = get_scenery_roots(xp_root, assets_root)
    folders: list[Path] = []
    seen: set[Path] = set()

    def add_folder(path: Path | None):
        if path and path.exists():
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                folders.append(resolved)

    ini_candidates = [r / "Custom Scenery" / "scenery_packs.ini" for r in roots]
    for ini_path in ini_candidates:
        if ini_path.is_file():
            with ini_path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("SCENERY_PACK "):
                        rel = line[len("SCENERY_PACK "):].strip()
                        add_folder(resolve_pack_path(rel, roots))
            break

    for root in roots:
        for custom_dir in sorted((root / "Custom Scenery").glob("*")) if (root / "Custom Scenery").exists() else []:
            if custom_dir.is_dir():
                add_folder(custom_dir)

    for root in roots:
        add_folder(root / "Global Scenery" / "Global Airports")
    for root in roots:
        add_folder(root / "Global Scenery" / "X-Plane 12 Global Scenery")

    return folders


def is_likely_overlay_folder(folder: Path) -> bool:
    """Fast heuristic check to skip obvious overlay-only scenery packages."""
    name_lower = folder.name.lower()
    return any(kw in name_lower for kw in OVERLAY_DIR_KEYWORDS)


# ==============================================================================
# 2. APT.DAT PARSER
# ==============================================================================
def find_airport_runways(icao: str, scenery_folders: list[Path]) -> dict:
    """Finds the highest-priority apt.dat entry for the ICAO and extracts runways."""
    icao = icao.upper().strip()
    apt_files = []
    for folder in scenery_folders:
        candidate = folder / "Earth nav data" / "apt.dat"
        if candidate.is_file():
            apt_files.append(candidate)

    for apt_file in apt_files:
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
                    "runways": runways,
                }

    raise ValueError(f"Airport '{icao}' with land runways not found in X-Plane scenery.")


def select_runways(runways: list[dict], rwy_filter: str | None) -> list[dict]:
    """Filters and orients runways based on optional user CLI argument."""
    if not rwy_filter:
        return runways

    target = rwy_filter.upper().strip()
    matched = []
    for rwy in runways:
        id1 = rwy["rwy1_id"].upper()
        id2 = rwy["rwy2_id"].upper()
        pair_fwd = f"{id1}/{id2}"
        pair_rev = f"{id2}/{id1}"

        if target in (id1, pair_fwd):
            matched.append(rwy)
        elif target in (id2, pair_rev):
            matched.append({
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

    if not matched:
        available = ", ".join(f"{r['rwy1_id']}/{r['rwy2_id']}" for r in runways)
        raise ValueError(f"Runway '{rwy_filter}' not found. Available runways: {available}")
    return matched


# ==============================================================================
# 3. DSF MESH & ELEVATION EXTRACTION
# ==============================================================================
def get_dsf_tile_name(lat: float, lon: float) -> str:
    """Computes the X-Plane 1x1 deg DSF relative path (e.g. +40+000/+45+006.dsf)."""
    lat_floor = math.floor(lat)
    lon_floor = math.floor(lon)
    lat_10 = math.floor(lat_floor / 10.0) * 10
    lon_10 = math.floor(lon_floor / 10.0) * 10

    dir_name = f"{lat_10:+03d}{lon_10:+04d}"
    file_name = f"{lat_floor:+03d}{lon_floor:+04d}.dsf"
    return f"{dir_name}/{file_name}"


def find_candidate_dsfs(lat: float, lon: float, scenery_folders: list[Path]) -> list[Path]:
    """Finds all matching DSFs in priority order, skipping known overlay folders."""
    rel_dsf = get_dsf_tile_name(lat, lon)
    matches = []
    for folder in scenery_folders:
        if is_likely_overlay_folder(folder):
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if candidate.is_file():
            matches.append(candidate)
    if not matches:
        raise FileNotFoundError(f"No terrain DSF tile found for {rel_dsf} in scenery folders.")
    return matches


def parse_raster_data_line(parts: list[str], raster_layers: list[str], tmpdir: Path) -> dict | None:
    """Parses X-Plane 12 DSF RASTER_DATA lines (both key=value and positional formats)."""
    kv = {}
    positional = []
    for tok in parts[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv[k.lower()] = v
        else:
            positional.append(tok)

    raw_file = None
    for tok in reversed(positional):
        if tok.endswith(".raw") or "/" in tok or "\\" in tok:
            raw_file = Path(tok)
            if not raw_file.is_absolute():
                raw_file = tmpdir / raw_file.name
            break

    is_elevation = False
    if raw_file and "elevation" in raw_file.name.lower():
        is_elevation = True
    elif "layer" in kv:
        idx = int(kv["layer"])
        if 0 <= idx < len(raster_layers) and "elevation" in raster_layers[idx].lower():
            is_elevation = True
    elif positional and positional[0].isdigit():
        idx = int(positional[0])
        if 0 <= idx < len(raster_layers) and "elevation" in raster_layers[idx].lower():
            is_elevation = True
    elif "elevation" in raster_layers and len(raster_layers) == 1:
        is_elevation = True

    if not is_elevation or raw_file is None:
        return None

    return {
        "width": int(kv.get("width", 3601)),
        "height": int(kv.get("height", 3601)),
        "bpp": int(kv.get("bpp", 2)),
        "flags": int(kv.get("flags", 5)),
        "scale": float(kv.get("scale", 1.0)),
        "offset": float(kv.get("offset", 0.0)),
        "raw_file": raw_file,
    }


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    """Attempts to extract terrain elevations from a single DSF. Returns None if overlay-only."""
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
        if res.returncode != 0 or not txt_path.is_file():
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
                    parsed = parse_raster_data_line(line.split(), raster_layers, tmpdir_path)
                    if parsed is not None:
                        elev_raster = parsed

        if len(pts_elev) < 10 and elev_raster and elev_raster["raw_file"].is_file():
            w, h = elev_raster["width"], elev_raster["height"]
            flags = elev_raster["flags"]
            bpp = elev_raster["bpp"]
            if flags & 4 or bpp == 4:
                dtype = np.float32
            elif flags & 1:
                dtype = np.int16
            else:
                dtype = np.uint16

            raw = np.fromfile(elev_raster["raw_file"], dtype=dtype).reshape((h, w))
            raw = raw.astype(np.float64) * elev_raster["scale"] + elev_raster["offset"]

            lat_floor, lon_floor = math.floor(sample_lats[0]), math.floor(sample_lons[0])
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

        if len(pts_elev) < 3:
            return None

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


def extract_elevations_from_dsf_stack(
    dsf_candidates: list[Path], dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> tuple[np.ndarray, Path]:
    """Iterates through DSF candidates in priority order until base terrain mesh is found."""
    for dsf_path in dsf_candidates:
        elev_m = try_extract_from_single_dsf(dsf_path, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, dsf_path
        print(f"  Skipping overlay-only DSF: {dsf_path}")

    raise RuntimeError("No base terrain mesh DSF found in scenery stack for this coordinate.")


# ==============================================================================
# 4. SYMMETRICAL MESH ANOMALY & STAIR-STEP FILTERING
# ==============================================================================
def clean_mesh_anomalies(
    dist_m: np.ndarray,
    elev_m: np.ndarray,
    max_grade_pct: float = 4.5,
    filter_window_m: float = 350.0,
    step_blend_m: float = 200.0,
) -> tuple[np.ndarray, int]:
    """
    Removes both upward/downward mesh anomalies (viaduct gaps, positive terrain
    bumps) and smooths abrupt DEM stair-steps:
      1. Iterative baseline + bilateral grade rejection: flags any point whose
         slope into/out of it exceeds `max_grade_pct` OR whose elevation deviates
         significantly from a wide rolling median baseline, then interpolates
         cleanly across the flagged run.
      2. Stair-step transition blending: applies a moving-average kernel of
         width `step_blend_m` across sharp grade-break corners (like EDDC's
         flat-to-sloped step) while preserving exact threshold elevations.
    """
    if max_grade_pct <= 0.0 or len(dist_m) < 5:
        return elev_m.copy(), 0

    step_m = float(np.median(np.diff(dist_m)))
    win_samples = max(7, int(round(filter_window_m / max(step_m, 1.0))))
    if win_samples % 2 == 0:
        win_samples += 1

    cleaned = elev_m.copy()
    total_fixed = 0

    # Iterative bilateral spike/bump/gap cleanup (catches both + and - anomalies)
    for _ in range(6):
        baseline = median_filter(cleaned, size=win_samples, mode="nearest")
        # Tight tolerance (~0.75 m) catches positive bumps like LPMA's +6 ft plateau
        residual = np.abs(cleaned - baseline)
        tol_m = max(0.75, (max_grade_pct / 100.0) * (filter_window_m * 0.12))

        local_grade = np.abs(np.gradient(cleaned, dist_m)) * 100.0
        bad_mask = (local_grade > max_grade_pct) | (residual > tol_m)

        # Keep threshold endpoints anchored unless they themselves are extreme spikes
        bad_mask[0] = False
        bad_mask[-1] = False

        # Expand bad runs slightly so entry/exit ramps of bumps/gaps are also bridged
        if np.any(bad_mask):
            bad_idx = np.where(bad_mask)[0]
            expanded = bad_mask.copy()
            for idx in bad_idx:
                lo = max(1, idx - 2)
                hi = min(len(cleaned) - 1, idx + 3)
                expanded[lo:hi] = True
            bad_mask = expanded

        num_bad = int(np.sum(bad_mask))
        if num_bad == 0:
            break

        total_fixed = max(total_fixed, num_bad)
        good = ~bad_mask
        cleaned = np.interp(dist_m, dist_m[good], cleaned[good])

    # Smooth sharp stairway-step corners (e.g., EDDC step around 650 m)
    if step_blend_m > step_m * 2:
        blend_samples = max(3, int(round(step_blend_m / max(step_m, 1.0))))
        if blend_samples % 2 == 0:
            blend_samples += 1
        smoothed = uniform_filter1d(cleaned, size=blend_samples, mode="nearest")
        # Pin the exact start & end threshold elevations so endpoint callouts stay exact
        taper = np.minimum(
            np.linspace(0.0, 1.0, len(cleaned)) * (len(cleaned) / max(blend_samples, 1)),
            1.0,
        )
        taper = np.minimum(taper, taper[::-1])
        cleaned = cleaned * (1.0 - taper) + smoothed * taper

    return cleaned, total_fixed


# ==============================================================================
# 5. GEOMETRY & SKYBRARY-STYLE PROFILE PLOT
# ==============================================================================
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def detect_slope_segments(dist_m: np.ndarray, elev_m: np.ndarray, tol_m: float = 0.45):
    """Simplifies the elevation profile into linear grade segments (Douglas-Peucker)."""
    def dp_indices(start: int, end: int) -> list[int]:
        if end - start <= 1:
            return [start, end]
        x0, y0 = dist_m[start], elev_m[start]
        x1, y1 = dist_m[end], elev_m[end]
        dx, dy = x1 - x0, y1 - y0
        norm = math.hypot(dx, dy)
        if norm == 0:
            return [start, end]
        dists = np.abs(dy * (dist_m[start + 1:end] - x0) - dx * (elev_m[start + 1:end] - y0)) / norm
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
        segments.append((dist_m[a], dist_m[b], elev_m[a] * M_TO_FT, elev_m[b] * M_TO_FT, slope_pct))
    return segments


def plot_skybrary_profile(
    airport: dict,
    rwy: dict,
    dist_m: np.ndarray,
    elev_m: np.ndarray,
    out_file: str,
    raw_elev_m: np.ndarray | None = None,
):
    """Renders a SKYbrary-style longitudinal runway slope diagram."""
    elev_ft = elev_m * M_TO_FT
    total_len_m = dist_m[-1]
    avg_slope_pct = ((elev_m[-1] - elev_m[0]) / total_len_m) * 100.0
    segments = detect_slope_segments(dist_m, elev_m)

    fig, ax = plt.subplots(figsize=(11, 4.8), dpi=150)

    min_y = math.floor((elev_ft.min() - 25) / 10) * 10
    max_y = math.ceil((elev_ft.max() + 35) / 10) * 10
    ax.fill_between(dist_m, min_y, elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)

    if raw_elev_m is not None:
        raw_ft = raw_elev_m * M_TO_FT
        ax.plot(
            dist_m,
            raw_ft,
            color="#c0392b",
            linestyle="--",
            linewidth=1.1,
            alpha=0.55,
            zorder=3,
            label="Raw Unfiltered Mesh",
        )

    ax.plot(dist_m, elev_ft, color="#2b2b2b", linewidth=3.2, zorder=4, label="Runway Centerline")

    for x0, x1, y0, y1, slope in segments:
        ax.vlines(x0, min_y, y0, colors="#7a7a7a", linestyles=":", linewidth=0.9, zorder=3)
        seg_len = x1 - x0
        mid_x = 0.5 * (x0 + x1)
        mid_y = 0.5 * (y0 + y1)

        # Avoid cluttering short segments or colliding with threshold callout boxes
        if seg_len < max(160.0, total_len_m * 0.07):
            continue
        if mid_x < total_len_m * 0.16 or mid_x > total_len_m * 0.84:
            continue

        angle_deg = math.degrees(math.atan2((y1 - y0) / (max_y - min_y), seg_len / total_len_m)) * 0.45
        sign = "+" if slope > 0.05 else ""
        label_str = "0.0%" if abs(slope) < 0.05 else f"{sign}{slope:.1f}%"
        ax.text(
            mid_x,
            mid_y + (max_y - min_y) * 0.035,
            label_str,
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

    if raw_elev_m is not None:
        ax.legend(loc="upper left", frameon=True, fontsize=8.5)

    ax.set_xlim(-total_len_m * 0.04, total_len_m * 1.04)
    ax.set_ylim(min_y, max_y)
    ax.set_xlabel("Distance along runway centerline (m)", fontsize=10, fontweight="bold")
    ax.set_ylabel("Elevation (ft AMSL)", fontsize=10, fontweight="bold")
    ax.set_title(
        f"{airport['icao']} ({airport['name']}) — RWY {rwy['rwy1_id']}/{rwy['rwy2_id']} "
        f"Longitudinal Profile | Length: {total_len_m:.0f} m | Avg Slope: {avg_slope_pct:+.2f}%",
        fontsize=11,
        fontweight="bold",
        pad=12,
    )
    ax.grid(True, linestyle="--", alpha=0.45, zorder=1)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    plt.tight_layout()
    plt.savefig(out_file)
    plt.close(fig)
    print(f"Saved runway profile chart to: {out_file}")


# ==============================================================================
# MAIN EXECUTION
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Generate SKYbrary-style runway slope profiles from X-Plane 12 scenery."
    )
    parser.add_argument("icao", help="4-letter ICAO airport code (e.g. LFLJ, EDDC, LPMA)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway identifier (e.g. 04, 22, or 04/22). Omit to export all runways.",
    )
    parser.add_argument(
        "-o", "--output", default=None, help="Custom output PNG filename (single runway only)"
    )
    parser.add_argument(
        "--max-grade",
        type=float,
        default=4.5,
        help="Max allowed local grade (%%) before interpolating positive/negative mesh anomalies (default: 4.5; 0 disables)",
    )
    parser.add_argument(
        "--filter-window",
        type=float,
        default=350.0,
        help="Rolling median baseline window in meters for anomaly detection (default: 350)",
    )
    parser.add_argument(
        "--step-blend-m",
        type=float,
        default=200.0,
        help="Transition smoothing window in meters to soften DEM stairway steps (default: 200; 0 disables)",
    )
    parser.add_argument(
        "--show-raw",
        action="store_true",
        help="Overlay the raw unfiltered terrain mesh as a dashed red line for comparison",
    )
    parser.add_argument(
        "--xp-root", type=Path, default=DEFAULT_XPLANE_ROOT, help="Path to X-Plane 12 root folder"
    )
    parser.add_argument(
        "--assets-root", type=Path, default=DEFAULT_ASSETS_ROOT, help="Path to X-Plane 12 assets folder"
    )
    parser.add_argument(
        "--xptools-dir", type=Path, default=DEFAULT_XPTOOLS_DIR, help="Path to XPTools directory"
    )
    args = parser.parse_args()

    dsftool_path = resolve_dsftool(args.xptools_dir)
    scenery_folders = get_scenery_folders(args.xp_root, args.assets_root)
    airport = find_airport_runways(args.icao, scenery_folders)
    selected_runways = select_runways(airport["runways"], args.runway)

    print(f"Loaded {airport['icao']} ({airport['name']}) from:
  {airport['source']}")

    for rwy in selected_runways:
        total_len_m = haversine_m(rwy["lat1"], rwy["lon1"], rwy["lat2"], rwy["lon2"])
        num_samples = max(25, int(total_len_m // 5) + 1)
        sample_lats = np.linspace(rwy["lat1"], rwy["lat2"], num_samples)
        sample_lons = np.linspace(rwy["lon1"], rwy["lon2"], num_samples)
        dist_m = np.linspace(0.0, total_len_m, num_samples)

        mid_lat, mid_lon = float(np.mean(sample_lats)), float(np.mean(sample_lons))
        dsf_candidates = find_candidate_dsfs(mid_lat, mid_lon, scenery_folders)
        print(f"Searching terrain mesh for RWY {rwy['rwy1_id']}/{rwy['rwy2_id']}...")

        raw_elev_m, used_dsf = extract_elevations_from_dsf_stack(
            dsf_candidates, dsftool_path, sample_lats, sample_lons
        )
        print(f"  Using mesh from: {used_dsf}")

        clean_elev_m, num_fixed = clean_mesh_anomalies(
            dist_m,
            raw_elev_m,
            max_grade_pct=args.max_grade,
            filter_window_m=args.filter_window,
            step_blend_m=args.step_blend_m,
        )
        if num_fixed > 0:
            print(f"  Interpolated {num_fixed} mesh anomaly samples (max-grade={args.max_grade}%).")

        if args.output and len(selected_runways) == 1:
            out_file = args.output
        else:
            rwy_tag = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}"
            out_file = f"{airport['icao']}_RWY_{rwy_tag}_profile.png"

        plot_skybrary_profile(
            airport,
            rwy,
            dist_m,
            clean_elev_m,
            out_file,
            raw_elev_m=raw_elev_m if args.show_raw else None,
        )


if __name__ == "__main__":
    main()

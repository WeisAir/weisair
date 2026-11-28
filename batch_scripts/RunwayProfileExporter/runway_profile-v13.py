#!/usr/bin/env python3
"""
X-Plane 12 Longitudinal Runway Slope Profile Generator (SKYbrary Style) — v13
Linux / Ubuntu edition with automatic overlay skipping, terrain anomaly &
stair-step smoothing, multi-format DEM raster support, and --scenery-package
selection (global, custom, all) detecting both custom apt.dat and custom meshes.
"""

import argparse
import math
import os
import subprocess
import tempfile
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
from scipy.ndimage import median_filter, uniform_filter1d

# ==============================================================================
# DEFAULT CONFIGURATION (LINUX UBUNTU PATHS)
# ==============================================================================
DEFAULT_XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
DEFAULT_ASSET_ROOTS = [
    Path("/home/stephan/X-Plane 12"),
    Path("/home/stephan/X-Plane-12-Assets"),
]
DEFAULT_XPTOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895

# Folder name patterns that never contain base terrain meshes (3D overlays only)
OVERLAY_ONLY_HINTS = (
    "global airports",
    "simheaven",
    "x-world",
    "landmarks",
    "vfr-objects",
    "yortho4xp_overlays",
    "treelines",
    "forests",
    "ext_libs",
)


# ==============================================================================
# 1. BINARY & SCENERY PRIORITY DISCOVERY
# ==============================================================================
def find_dsftool(xptools_dir: Path) -> Path:
    """Finds the Linux DSFTool executable inside the XPTools directory."""
    candidates = [
        xptools_dir / "DSFTool",
        xptools_dir / "tools" / "DSFTool",
        xptools_dir / "bin" / "DSFTool",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    for found in xptools_dir.rglob("DSFTool"):
        if found.is_file():
            return found
    raise FileNotFoundError(
        f"DSFTool binary not found inside {xptools_dir}. "
        "Please pass --dsftool /path/to/DSFTool."
    )


def resolve_scenery_path(xp_root: Path, asset_roots: list[Path], raw_rel: str) -> Path | None:
    """Resolves a scenery_packs.ini path across primary X-Plane root and split asset roots."""
    norm_rel = raw_rel.replace("\\", "/").strip()
    p = Path(norm_rel)
    if p.is_absolute() and p.exists():
        return p.resolve()

    for root in [xp_root] + asset_roots:
        candidate = (root / norm_rel).resolve()
        if candidate.exists():
            return candidate
    return None


def get_scenery_layers(
    xp_root: Path, asset_roots: list[Path]
) -> tuple[list[Path], list[Path]]:
    """
    Returns (custom_folders, global_folders):
      - custom_folders: Custom Scenery entries in scenery_packs.ini priority order
      - global_folders: Default X-Plane 12 Global Airports & Global Scenery folders
    """
    custom_folders = []
    seen = set()

    ini_paths = [
        r / "Custom Scenery" / "scenery_packs.ini"
        for r in [xp_root] + asset_roots
        if (r / "Custom Scenery" / "scenery_packs.ini").is_file()
    ]

    if ini_paths:
        with ini_paths[0].open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line.startswith("SCENERY_PACK "):
                    raw_rel = line.replace("SCENERY_PACK ", "", 1).strip()
                    full_path = resolve_scenery_path(xp_root, asset_roots, raw_rel)
                    if full_path and full_path not in seen:
                        # Exclude Global Airports if referenced inside scenery_packs.ini
                        if "global airports" in full_path.name.lower():
                            continue
                        seen.add(full_path)
                        custom_folders.append(full_path)
    else:
        for root in [xp_root] + asset_roots:
            cs_dir = root / "Custom Scenery"
            if cs_dir.is_dir():
                for child in sorted(cs_dir.iterdir()):
                    if child.is_dir() and child.resolve() not in seen:
                        seen.add(child.resolve())
                        custom_folders.append(child.resolve())

    global_folders = []
    for root in [xp_root] + asset_roots:
        for rel in (
            Path("Global Scenery") / "Global Airports",
            Path("Global Scenery") / "X-Plane 12 Global Scenery",
        ):
            candidate = (root / rel).resolve()
            if candidate.exists() and candidate not in seen:
                seen.add(candidate)
                global_folders.append(candidate)

    return custom_folders, global_folders


def find_airport_runways(icao: str, scenery_folders: list[Path]) -> dict | None:
    """Finds the highest-priority apt.dat entry for the ICAO in the given folder list."""
    icao = icao.upper().strip()
    apt_files = []
    for folder in scenery_folders:
        candidate = folder / "Earth nav data" / "apt.dat"
        if candidate.is_file():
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
                    "package_name": folder.name,
                    "package_path": folder,
                    "source": str(apt_file),
                    "runways": runways,
                }

    return None


# ==============================================================================
# 2. DSF MESH & ELEVATION EXTRACTION (WITH OVERLAY FILTERING)
# ==============================================================================
def get_dsf_tile_name(lat: float, lon: float) -> str:
    """Computes the X-Plane 1x1 deg DSF relative path (e.g. +50+000/+51+000.dsf)."""
    lat_floor = math.floor(lat)
    lon_floor = math.floor(lon)
    lat_10 = math.floor(lat_floor / 10.0) * 10
    lon_10 = math.floor(lon_floor / 10.0) * 10

    dir_name = f"{lat_10:+03d}{lon_10:+04d}"
    file_name = f"{lat_floor:+03d}{lon_floor:+04d}.dsf"
    return f"{dir_name}/{file_name}"


def is_likely_overlay_folder(folder: Path) -> bool:
    """Fast heuristic check for known overlay-only scenery packages."""
    name_lower = folder.name.lower()
    return any(hint in name_lower for hint in OVERLAY_ONLY_HINTS)


def find_candidate_dsfs(lat: float, lon: float, scenery_folders: list[Path]) -> list[tuple[Path, Path]]:
    """Returns (folder, dsf_path) pairs in priority order that may contain terrain mesh."""
    rel_dsf = get_dsf_tile_name(lat, lon)
    candidates = []
    for folder in scenery_folders:
        if is_likely_overlay_folder(folder):
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if candidate.is_file():
            candidates.append((folder, candidate))
    return candidates


def parse_raster_data_line(parts: list[str], raster_layers: list[str], tmpdir: Path) -> dict | None:
    """Parses X-Plane 11/12 RASTER_DATA lines in either key=value or positional format."""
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
            raw_file = tok
            break
    if not raw_file and "file" in kv:
        raw_file = kv["file"]
    if not raw_file:
        return None

    raw_path = Path(raw_file)
    if not raw_path.is_absolute():
        raw_path = tmpdir / raw_path

    is_elevation = "elevation" in raw_path.name.lower()
    if not is_elevation and "layer" in kv:
        idx = int(kv["layer"])
        if 0 <= idx < len(raster_layers) and "elevation" in raster_layers[idx]:
            is_elevation = True
    if not is_elevation and len(raster_layers) == 1 and "elevation" in raster_layers[0]:
        is_elevation = True

    if not is_elevation:
        return None

    if "width" in kv and "height" in kv:
        return {
            "width": int(kv["width"]),
            "height": int(kv["height"]),
            "bpp": int(kv.get("bpp", 2)),
            "flags": int(kv.get("flags", 1)),
            "scale": float(kv.get("scale", 1.0)),
            "offset": float(kv.get("offset", 0.0)),
            "dem_file": raw_path,
        }

    num_tokens = [t for t in positional if t != raw_file]
    if len(num_tokens) >= 7:
        layer_idx = int(num_tokens[0])
        if 0 <= layer_idx < len(raster_layers) and "elevation" not in raster_layers[layer_idx]:
            return None
        return {
            "width": int(num_tokens[1]),
            "height": int(num_tokens[2]),
            "bpp": int(num_tokens[3]),
            "flags": int(num_tokens[4]),
            "scale": float(num_tokens[5]),
            "offset": float(num_tokens[6]),
            "dem_file": raw_path,
        }

    return None


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    """
    Attempts to extract elevation samples from a single DSF.
    Returns None if the DSF is an overlay-only file or fails DSFTool conversion.
    """
    min_lat, max_lat = sample_lats.min() - 0.03, sample_lats.max() + 0.03
    min_lon, max_lon = sample_lons.min() - 0.03, sample_lons.max() + 0.03

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir_path = Path(tmpdir)
        txt_path = tmpdir_path / "tile.txt"

        proc = subprocess.run(
            [str(dsftool_path), "--dsf2text", str(dsf_path), str(txt_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if proc.returncode != 0 or not txt_path.is_file():
            return None

        pts_lon, pts_lat, pts_elev = [], [], []
        raster_layers = []
        elev_raster = None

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
                    layer_name = parts[-1].lower() if len(parts) >= 2 else ""
                    raster_layers.append(layer_name)

                elif line.startswith("RASTER_DATA "):
                    parsed = parse_raster_data_line(line.split(), raster_layers, tmpdir_path)
                    if parsed is not None:
                        elev_raster = parsed

        # Case A: Elevation stored in DEM raster layer
        if len(pts_elev) < 10 and elev_raster and elev_raster["dem_file"].is_file():
            w, h = elev_raster["width"], elev_raster["height"]
            bpp = elev_raster["bpp"]
            flags = elev_raster["flags"]
            dem_file = elev_raster["dem_file"]

            file_bytes = dem_file.stat().st_size
            expected_pixels = w * h

            if file_bytes == expected_pixels * 4 or bpp == 4 or (flags & 4):
                dtype = np.float32
            elif file_bytes == expected_pixels * 2 or bpp == 2:
                dtype = np.int16 if (flags & 1) else np.uint16
            elif file_bytes == expected_pixels or bpp == 1:
                dtype = np.int8 if (flags & 1) else np.uint8
            else:
                return None

            raw = np.fromfile(dem_file, dtype=dtype).reshape((h, w))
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

        # Case B: Elevation stored directly in TIN mesh vertices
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

    return None


def extract_elevations_from_dsf_stack(
    dsf_candidates: list[tuple[Path, Path]],
    dsftool_path: Path,
    sample_lats: np.ndarray,
    sample_lons: np.ndarray,
) -> tuple[np.ndarray, Path, Path]:
    """Iterates through candidate DSFs in priority order until a valid terrain mesh is found."""
    for folder, dsf_path in dsf_candidates:
        elev_m = try_extract_from_single_dsf(dsf_path, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, folder, dsf_path
        print(f"  Skipping non-mesh/overlay DSF: {dsf_path}")

    raise RuntimeError("No DSF containing valid terrain elevation data was found.")


# ==============================================================================
# 3. TERRAIN ANOMALY & STAIR-STEP FILTERING
# ==============================================================================
def clean_mesh_anomalies(
    dist_m: np.ndarray,
    elev_m: np.ndarray,
    max_grade_pct: float = 4.5,
    window_m: float = 250.0,
    step_blend_m: float = 200.0,
) -> tuple[np.ndarray, int]:
    """
    1. Detects and linearly interpolates across sharp DEM spikes, viaduct cut-outs,
       and local terrain bumps that exceed max_grade_pct or deviate from a rolling
       median baseline.
    2. Applies an endpoint-pinned moving-average blend (step_blend_m) to soften
       sharp DEM raster stair-steps while preserving threshold elevations.
    """
    cleaned = elev_m.copy()
    n = len(dist_m)
    if n < 5:
        return cleaned, 0

    dx = float(np.median(np.diff(dist_m)))
    if dx <= 0:
        return cleaned, 0

    anomalous = np.zeros(n, dtype=bool)

    if max_grade_pct > 0:
        win_pts = max(7, int(round(window_m / dx)))
        if win_pts % 2 == 0:
            win_pts += 1
        win_pts = min(win_pts, n if n % 2 == 1 else n - 1)

        baseline = median_filter(cleaned, size=win_pts, mode="nearest")
        residual = np.abs(cleaned - baseline)

        local_grade_pct = np.zeros(n)
        step_grades = np.abs(np.diff(cleaned) / np.diff(dist_m)) * 100.0
        local_grade_pct[:-1] = np.maximum(local_grade_pct[:-1], step_grades)
        local_grade_pct[1:] = np.maximum(local_grade_pct[1:], step_grades)

        anomalous = (local_grade_pct > max_grade_pct) | (residual > 0.75)

        pad = max(2, int(round(20.0 / dx)))
        padded = anomalous.copy()
        for idx in np.where(anomalous)[0]:
            lo = max(0, idx - pad)
            hi = min(n, idx + pad + 1)
            padded[lo:hi] = True
        anomalous = padded

        if np.any(anomalous) and not np.all(anomalous):
            valid = ~anomalous
            cleaned[anomalous] = np.interp(dist_m[anomalous], dist_m[valid], cleaned[valid])

    if step_blend_m > 0 and n >= 7:
        blend_pts = max(3, int(round(step_blend_m / dx)))
        if blend_pts % 2 == 0:
            blend_pts += 1
        blend_pts = min(blend_pts, n if n % 2 == 1 else n - 1)

        if blend_pts >= 3:
            smoothed = uniform_filter1d(cleaned, size=blend_pts, mode="nearest")
            delta_start = cleaned[0] - smoothed[0]
            delta_end = cleaned[-1] - smoothed[-1]
            t = (dist_m - dist_m[0]) / max(1e-6, (dist_m[-1] - dist_m[0]))
            cleaned = smoothed + delta_start * (1.0 - t) + delta_end * t

    return cleaned, int(np.sum(anomalous))


# ==============================================================================
# 4. GEOMETRY, RUNWAY SELECTION & SKYBRARY-STYLE PROFILE PLOT
# ==============================================================================
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def orient_runway(rwy: dict, requested_rwy: str | None) -> dict:
    """Flips threshold order if the user explicitly specified the reciprocal runway first."""
    if not requested_rwy:
        return rwy
    req = requested_rwy.upper().strip()
    first_token = req.split("/")[0].strip()
    if first_token == rwy["rwy2_id"].upper():
        return {
            "rwy1_id": rwy["rwy2_id"],
            "lat1": rwy["lat2"],
            "lon1": rwy["lon2"],
            "disp1_m": rwy["disp2_m"],
            "rwy2_id": rwy["rwy1_id"],
            "lat2": rwy["lat1"],
            "lon2": rwy["lon1"],
            "disp2_m": rwy["disp1_m"],
            "width_m": rwy["width_m"],
        }
    return rwy


def select_runways(airport: dict, requested_rwy: str | None) -> list[dict]:
    """Filters and orients runways matching requested_rwy, or returns all runways."""
    all_rwys = airport["runways"]
    if not requested_rwy:
        return all_rwys

    req = requested_rwy.upper().strip()
    matched = []
    for rwy in all_rwys:
        r1 = rwy["rwy1_id"].upper()
        r2 = rwy["rwy2_id"].upper()
        pair_a = f"{r1}/{r2}"
        pair_b = f"{r2}/{r1}"
        if req in (r1, r2, pair_a, pair_b):
            matched.append(orient_runway(rwy, req))

    if not matched:
        available = ", ".join(f"{r['rwy1_id']}/{r['rwy2_id']}" for r in all_rwys)
        raise ValueError(
            f"Runway '{requested_rwy}' not found at {airport['icao']}. "
            f"Available runways: {available}"
        )
    return matched


def detect_slope_segments(dist_m: np.ndarray, elev_m: np.ndarray, tol_m: float = 0.35):
    """Simplifies the elevation profile into linear grade segments (Douglas-Peucker)."""
    def dp_indices(start: int, end: int) -> list[int]:
        if end - start <= 1:
            return [start, end]
        x0, y0 = dist_m[start], elev_m[start]
        x1, y1 = dist_m[end], elev_m[end]
        dx, dy = x1 - x0, y1 - y0
        norm = math.hypot(dx, dy)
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


def compute_runway_profile(
    airport: dict,
    rwy: dict,
    dsf_candidates: list[tuple[Path, Path]],
    dsftool_path: Path,
    max_grade_pct: float,
    filter_window_m: float,
    step_blend_m: float,
    label_tag: str = "",
) -> dict:
    """Extracts and cleans the elevation profile for a single runway and DSF stack."""
    total_len_m = haversine_m(rwy["lat1"], rwy["lon1"], rwy["lat2"], rwy["lon2"])
    num_samples = max(25, int(total_len_m // 5) + 1)
    sample_lats = np.linspace(rwy["lat1"], rwy["lat2"], num_samples)
    sample_lons = np.linspace(rwy["lon1"], rwy["lon2"], num_samples)
    dist_m = np.linspace(0.0, total_len_m, num_samples)

    raw_elev_m, mesh_folder, used_dsf = extract_elevations_from_dsf_stack(
        dsf_candidates, dsftool_path, sample_lats, sample_lons
    )

    elev_m, smoothed_count = clean_mesh_anomalies(
        dist_m,
        raw_elev_m,
        max_grade_pct=max_grade_pct,
        window_m=filter_window_m,
        step_blend_m=step_blend_m,
    )

    return {
        "airport": airport,
        "rwy": rwy,
        "dist_m": dist_m,
        "elev_m": elev_m,
        "raw_elev_m": raw_elev_m,
        "smoothed_count": smoothed_count,
        "apt_package": airport["package_name"],
        "mesh_package": mesh_folder.name,
        "used_dsf": used_dsf,
        "label_tag": label_tag,
    }


def render_profile_on_axis(ax, profile: dict, show_raw: bool = False):
    """Draws a single SKYbrary-style longitudinal runway slope profile onto a Matplotlib axis."""
    airport = profile["airport"]
    rwy = profile["rwy"]
    dist_m = profile["dist_m"]
    elev_m = profile["elev_m"]
    raw_elev_m = profile["raw_elev_m"]

    elev_ft = elev_m * M_TO_FT
    raw_elev_ft = raw_elev_m * M_TO_FT
    total_len_m = dist_m[-1]
    avg_slope_pct = ((elev_m[-1] - elev_m[0]) / total_len_m) * 100.0
    segments = detect_slope_segments(dist_m, elev_m)

    all_ft = np.concatenate([elev_ft, raw_elev_ft]) if show_raw else elev_ft
    min_y = math.floor((all_ft.min() - 25) / 10) * 10
    max_y = math.ceil((all_ft.max() + 35) / 10) * 10

    ax.fill_between(dist_m, min_y, elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)

    if show_raw:
        ax.plot(
            dist_m,
            raw_elev_ft,
            color="#c0392b",
            linestyle="--",
            linewidth=1.2,
            alpha=0.65,
            zorder=3,
            label="Unfiltered X-Plane Mesh",
        )

    ax.plot(dist_m, elev_ft, color="#2b2b2b", linewidth=3.2, zorder=4, label="Runway Centerline")

    # Segment breakpoint drop lines & non-overlapping slope % callouts
    min_label_seg_m = max(90.0, total_len_m * 0.045)
    for x0, x1, y0, y1, slope in segments:
        ax.vlines(x0, min_y, y0, colors="#7a7a7a", linestyles=":", linewidth=0.9, zorder=3)
        seg_len = x1 - x0
        mid_x = 0.5 * (x0 + x1)
        mid_y = 0.5 * (y0 + y1)

        if seg_len < min_label_seg_m:
            continue
        if mid_x < total_len_m * 0.085 or mid_x > total_len_m * 0.915:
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

    ax.set_xlim(-total_len_m * 0.04, total_len_m * 1.04)
    ax.set_ylim(min_y, max_y)
    ax.set_xlabel("Distance along runway centerline (m)", fontsize=10, fontweight="bold")
    ax.set_ylabel("Elevation (ft AMSL)", fontsize=10, fontweight="bold")

    prefix = f"[{profile['label_tag']}] " if profile["label_tag"] else ""
    ax.set_title(
        f"{prefix}{airport['icao']} ({airport['name']}) — RWY {rwy['rwy1_id']}/{rwy['rwy2_id']} "
        f"| Length: {total_len_m:.0f} m | Avg Slope: {avg_slope_pct:+.2f}%\n"
        f"Airport: {profile['apt_package']}  •  Terrain Mesh: {profile['mesh_package']}",
        fontsize=10.5,
        fontweight="bold",
        pad=10,
    )

    if show_raw:
        ax.legend(loc="upper right", fontsize=8.5, framealpha=0.9)

    ax.grid(True, linestyle="--", alpha=0.45, zorder=1)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def save_profiles_figure(profiles: list[dict], out_file: Path, show_raw: bool = False):
    """Renders 1 or 2 profiles vertically into a single PNG image."""
    n = len(profiles)
    fig, axes = plt.subplots(n, 1, figsize=(11, 4.9 * n), dpi=150, squeeze=False)
    for idx, prof in enumerate(profiles):
        render_profile_on_axis(axes[idx][0], prof, show_raw=show_raw)

    plt.tight_layout(h_pad=2.4)
    plt.savefig(out_file)
    plt.close(fig)
    print(f"Saved runway profile chart to: {out_file}")


# ==============================================================================
# MAIN EXECUTION
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(
        description="Export SKYbrary-style runway slope profiles from X-Plane 12 scenery."
    )
    parser.add_argument("icao", help="Airport ICAO code (e.g. LFLJ, EDDC, EDDF, EGLC)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway ID (e.g. 04, 22, or 04/22). Omit to export all runways.",
    )
    parser.add_argument(
        "-o", "--output", default=None, help="Output PNG path (only used when exporting one runway)"
    )
    parser.add_argument(
        "--scenery-package",
        choices=["global", "custom", "all"],
        default=None,
        help=(
            "Scenery source selection: "
            "'global' = X-Plane 12 default global scenery only; "
            "'custom' = highest-priority custom scenery (falls back to global); "
            "'all' = stacked comparison chart with Custom on top and Global below; "
            "omit = default priority behavior (v11)."
        ),
    )
    parser.add_argument(
        "--max-grade",
        type=float,
        default=4.5,
        help="Max allowed local grade %% before smoothing anomalies (default: 4.5; use 22 for LFLJ, 0 to disable)",
    )
    parser.add_argument(
        "--filter-window",
        type=float,
        default=250.0,
        help="Rolling median baseline window in meters for anomaly detection (default: 250)",
    )
    parser.add_argument(
        "--step-blend-m",
        type=float,
        default=200.0,
        help="Moving-average blend distance in meters to soften DEM stair-steps (default: 200; 0 to disable)",
    )
    parser.add_argument(
        "--show-raw",
        action="store_true",
        help="Overlay unfiltered X-Plane mesh elevation as a dashed red line",
    )
    parser.add_argument(
        "--xplane-root",
        type=Path,
        default=DEFAULT_XPLANE_ROOT,
        help=f"X-Plane 12 installation path (default: {DEFAULT_XPLANE_ROOT})",
    )
    parser.add_argument(
        "--xptools-dir",
        type=Path,
        default=DEFAULT_XPTOOLS_DIR,
        help=f"XPTools directory containing DSFTool (default: {DEFAULT_XPTOOLS_DIR})",
    )
    parser.add_argument(
        "--dsftool",
        type=Path,
        default=None,
        help="Direct path to DSFTool executable (overrides --xptools-dir)",
    )
    args = parser.parse_args()

    dsftool_path = args.dsftool if args.dsftool else find_dsftool(args.xptools_dir)
    custom_folders, global_folders = get_scenery_layers(args.xplane_root, DEFAULT_ASSET_ROOTS)

    if not custom_folders and not global_folders:
        raise FileNotFoundError("No X-Plane scenery folders found. Check --xplane-root.")

    pkg_mode = args.scenery_package
    icao = args.icao.upper().strip()

    # Resolve airport definitions for each mode
    global_airport = find_airport_runways(icao, global_folders)
    custom_airport = find_airport_runways(icao, custom_folders)

    # Determine runway list from whichever primary airport definition applies
    ref_airport = (
        global_airport
        if pkg_mode == "global"
        else (custom_airport or global_airport)
    )
    if not ref_airport:
        raise ValueError(f"Airport {icao} with land runways not found in X-Plane scenery.")

    selected_rwys = select_runways(ref_airport, args.runway)

    if args.output and len(selected_rwys) > 1:
        raise ValueError(
            "Cannot use a single -o/--output filename when exporting multiple runways. "
            "Specify a single runway (e.g. '04') or omit -o."
        )

    for ref_rwy in selected_rwys:
        mid_lat = 0.5 * (ref_rwy["lat1"] + ref_rwy["lat2"])
        mid_lon = 0.5 * (ref_rwy["lon1"] + ref_rwy["lon2"])

        custom_dsfs = find_candidate_dsfs(mid_lat, mid_lon, custom_folders)
        global_dsfs = find_candidate_dsfs(mid_lat, mid_lon, global_folders)
        combined_dsfs = custom_dsfs + global_dsfs

        profiles_to_plot = []

        if pkg_mode is None:
            # Default behavior (identical to v11: highest-priority apt.dat + highest-priority mesh)
            apt = custom_airport if custom_airport else global_airport
            rwy = select_runways(apt, f"{ref_rwy['rwy1_id']}/{ref_rwy['rwy2_id']}")[0]
            prof = compute_runway_profile(
                apt, rwy, combined_dsfs, dsftool_path,
                args.max_grade, args.filter_window, args.step_blend_m, label_tag=""
            )
            print(
                f"  apt: {prof['apt_package']} | mesh: {prof['mesh_package']} "
                f"({prof['smoothed_count']} points smoothed)"
            )
            profiles_to_plot.append(prof)

        elif pkg_mode == "global":
            if not global_airport:
                raise ValueError(f"Airport {icao} not found in X-Plane 12 Global Scenery.")
            rwy = select_runways(global_airport, f"{ref_rwy['rwy1_id']}/{ref_rwy['rwy2_id']}")[0]
            prof = compute_runway_profile(
                global_airport, rwy, global_dsfs, dsftool_path,
                args.max_grade, args.filter_window, args.step_blend_m, label_tag="GLOBAL"
            )
            print(
                f"  [GLOBAL] apt: {prof['apt_package']} | mesh: {prof['mesh_package']} "
                f"({prof['smoothed_count']} points smoothed)"
            )
            profiles_to_plot.append(prof)

        elif pkg_mode == "custom":
            if custom_airport or custom_dsfs:
                apt = custom_airport if custom_airport else global_airport
                rwy = select_runways(apt, f"{ref_rwy['rwy1_id']}/{ref_rwy['rwy2_id']}")[0]
                prof = compute_runway_profile(
                    apt, rwy, combined_dsfs, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m, label_tag="CUSTOM"
                )
                print(
                    f"  [CUSTOM] apt: {prof['apt_package']} | mesh: {prof['mesh_package']} "
                    f"({prof['smoothed_count']} points smoothed)"
                )
                profiles_to_plot.append(prof)
            else:
                print(f"  No custom scenery found for {icao}; falling back to Global Scenery.")
                rwy = select_runways(global_airport, f"{ref_rwy['rwy1_id']}/{ref_rwy['rwy2_id']}")[0]
                prof = compute_runway_profile(
                    global_airport, rwy, global_dsfs, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m, label_tag="GLOBAL"
                )
                profiles_to_plot.append(prof)

        elif pkg_mode == "all":
            # Custom layer can be driven by a custom apt.dat, a custom terrain mesh (Ortho4XP/HD Mesh), or both
            has_custom_apt = custom_airport is not None
            has_custom_mesh = False
            custom_prof = None

            if custom_dsfs or has_custom_apt:
                c_apt = custom_airport if custom_airport else global_airport
                c_rwy = select_runways(c_apt, f"{ref_rwy['rwy1_id']}/{ref_rwy['rwy2_id']}")[0]
                try:
                    cand_prof = compute_runway_profile(
                        c_apt, c_rwy, combined_dsfs, dsftool_path,
                        args.max_grade, args.filter_window, args.step_blend_m, label_tag="CUSTOM"
                    )
                    has_custom_mesh = cand_prof["mesh_package"] != "X-Plane 12 Global Scenery"
                    if has_custom_apt or has_custom_mesh:
                        custom_prof = cand_prof
                except RuntimeError:
                    custom_prof = None

            if custom_prof is not None:
                print(
                    f"  [CUSTOM] apt: {custom_prof['apt_package']} | mesh: {custom_prof['mesh_package']} "
                    f"({custom_prof['smoothed_count']} points smoothed)"
                )
                profiles_to_plot.append(custom_prof)
            else:
                print(f"  No custom airport or custom mesh found for {icao}; showing Global Scenery only.")

            if global_airport:
                g_rwy = select_runways(global_airport, f"{ref_rwy['rwy1_id']}/{ref_rwy['rwy2_id']}")[0]
                g_prof = compute_runway_profile(
                    global_airport, g_rwy, global_dsfs, dsftool_path,
                    args.max_grade, args.filter_window, args.step_blend_m, label_tag="GLOBAL"
                )
                print(
                    f"  [GLOBAL] apt: {g_prof['apt_package']} | mesh: {g_prof['mesh_package']} "
                    f"({g_prof['smoothed_count']} points smoothed)"
                )
                profiles_to_plot.append(g_prof)

        if args.output:
            out_path = Path(args.output)
        else:
            suffix = f"_{pkg_mode}" if pkg_mode else ""
            out_path = Path(f"{icao}_RWY_{ref_rwy['rwy1_id']}_{ref_rwy['rwy2_id']}{suffix}_profile.png")

        save_profiles_figure(profiles_to_plot, out_path, show_raw=args.show_raw)


if __name__ == "__main__":
    main()

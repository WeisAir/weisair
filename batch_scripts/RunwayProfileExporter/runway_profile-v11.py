#!/usr/bin/env python3
"""
X-Plane 12 Longitudinal Runway Slope Profile Exporter (SKYbrary Style)

Derives runway threshold geometry from X-Plane 12 apt.dat files (respecting
scenery_packs.ini priority) and samples terrain elevation from the highest-priority
terrain mesh / raster DEM .dsf file via Laminar Research's DSFTool.
"""

import argparse
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
from scipy.ndimage import median_filter, uniform_filter1d

# ==============================================================================
# DEFAULT LINUX PATHS (Can also be overridden via CLI flags)
# ==============================================================================
DEFAULT_XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
DEFAULT_ASSETS_ROOT = Path("/home/stephan/X-Plane-12-Assets")
DEFAULT_XPTOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895

# Folder/pack name patterns that only contain 3D/vector overlays (never base terrain mesh)
OVERLAY_ONLY_HINTS = (
    "global airports",
    "simheaven",
    "x-world",
    "landmarks",
    "vfr-objects",
    "forests",
    "overlays",
)


# ==============================================================================
# 1. PATH DISCOVERY & SCENERY PRIORITY
# ==============================================================================
def find_dsftool(xptools_dir: Path) -> Path:
    """Locates the DSFTool executable inside the XPTools directory."""
    candidates = [
        xptools_dir / "DSFTool",
        xptools_dir / "tools" / "DSFTool",
        xptools_dir / "bin" / "DSFTool",
    ]
    for candidate in candidates:
        if candidate.is_file():
            if not os.access(candidate, os.X_OK):
                try:
                    os.chmod(candidate, 0o755)
                except OSError:
                    pass
            return candidate

    for match in xptools_dir.rglob("DSFTool"):
        if match.is_file():
            if not os.access(match, os.X_OK):
                try:
                    os.chmod(match, 0o755)
                except OSError:
                    pass
            return match

    raise FileNotFoundError(
        f"Could not find DSFTool executable inside {xptools_dir}. "
        "Pass the exact binary path via --dsftool."
    )


def resolve_scenery_path(raw_path: str, roots: list[Path]) -> Path | None:
    """Resolves a path from scenery_packs.ini across X-Plane root / asset directories."""
    norm = raw_path.replace("\\", "/").strip()
    p = Path(norm)
    if p.is_absolute() and p.exists():
        return p.resolve()

    for root in roots:
        candidate = root / norm
        if candidate.exists():
            return candidate.resolve()
    return None


def get_scenery_folders(xp_root: Path, assets_root: Path | None = None) -> list[Path]:
    """Reads scenery_packs.ini in priority order, followed by Global Scenery."""
    roots = [xp_root]
    if assets_root and assets_root.exists() and assets_root != xp_root:
        roots.append(assets_root)

    folders: list[Path] = []
    seen: set[Path] = set()

    def add_folder(folder: Path | None) -> None:
        if folder and folder.exists():
            resolved = folder.resolve()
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
                        rel_path = line.replace("SCENERY_PACK ", "", 1).strip()
                        add_folder(resolve_scenery_path(rel_path, roots))
            break

    # Fallback to Global Airports and Global Scenery across all candidate roots
    for root in roots:
        add_folder(root / "Global Scenery" / "Global Airports")
        add_folder(root / "Global Scenery" / "X-Plane 12 Global Scenery")

    return folders


def is_likely_overlay_package(folder: Path) -> bool:
    """Fast heuristic check to skip known overlay-only packages before running DSFTool."""
    lower_path = str(folder).lower()
    return any(hint in lower_path for hint in OVERLAY_ONLY_HINTS)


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

                # Airport header (1 = land, 16 = seaplane, 17 = heliport)
                if code in ("1", "16", "17") and len(parts) >= 5:
                    if in_target_airport:
                        break
                    if parts[4].upper() == icao:
                        in_target_airport = True
                        airport_elev_ft = float(parts[1])
                        airport_name = " ".join(parts[5:]) if len(parts) > 5 else icao

                # Land runway row code 100 (apt.dat 1100/1200 spec)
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

    raise ValueError(f"Airport {icao} with land runways not found in X-Plane scenery.")


def select_runways(runways: list[dict], rwy_query: str | None) -> list[dict]:
    """Filters and orients runways based on user CLI query (e.g. '04', '22', '04/22')."""
    if not rwy_query:
        return runways

    q = rwy_query.upper().strip()
    selected = []
    for rwy in runways:
        r1 = rwy["rwy1_id"].upper()
        r2 = rwy["rwy2_id"].upper()
        pair_fwd = f"{r1}/{r2}"
        pair_rev = f"{r2}/{r1}"

        if q in (r1, pair_fwd):
            selected.append(rwy)
        elif q in (r2, pair_rev):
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
        available = ", ".join(f"{r['rwy1_id']}/{r['rwy2_id']}" for r in runways)
        raise ValueError(f"Runway '{rwy_query}' not found. Available runways: {available}")

    return selected


# ==============================================================================
# 3. DSF MESH & RASTER DEM EXTRACTION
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
    """Returns all DSF files covering (lat, lon) in priority order, filtering out known overlays."""
    rel_dsf = get_dsf_tile_name(lat, lon)
    matches = []
    for folder in scenery_folders:
        if is_likely_overlay_package(folder):
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if candidate.is_file():
            matches.append(candidate)

    if not matches:
        raise FileNotFoundError(f"No terrain mesh DSF tile found for {rel_dsf} in scenery folders.")
    return matches


def parse_raster_data_line(parts: list[str], raster_layers: list[str], tmpdir: Path) -> dict | None:
    """Parses X-Plane 11/12 RASTER_DATA lines (both key=value and positional syntax)."""
    kv: dict[str, str] = {}
    positional: list[str] = []
    for tok in parts[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv[k.lower()] = v
        else:
            positional.append(tok)

    raw_filename = positional[-1] if positional else kv.get("file", "")
    if not raw_filename:
        return None

    dem_path = Path(raw_filename)
    if not dem_path.is_absolute():
        dem_path = tmpdir / dem_path

    is_elevation = "elevation" in dem_path.name.lower()
    if not is_elevation and "layer" in kv and kv["layer"].isdigit():
        idx = int(kv["layer"])
        if 0 <= idx < len(raster_layers) and "elevation" in raster_layers[idx].lower():
            is_elevation = True
    elif not is_elevation and len(raster_layers) == 1 and "elevation" in raster_layers[0].lower():
        is_elevation = True

    if not is_elevation:
        return None

    if "width" in kv and "height" in kv:
        return {
            "width": int(kv["width"]),
            "height": int(kv["height"]),
            "bpp": int(kv.get("bpp", 2)),
            "flags": int(kv.get("flags", 5)),
            "scale": float(kv.get("scale", 1.0)),
            "offset": float(kv.get("offset", 0.0)),
            "dem_file": dem_path,
        }

    if len(positional) >= 8:
        return {
            "width": int(positional[1]),
            "height": int(positional[2]),
            "bpp": int(positional[3]),
            "flags": int(positional[4]),
            "scale": float(positional[5]),
            "offset": float(positional[6]),
            "dem_file": dem_path,
        }

    return None


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    """Attempts to extract runway terrain elevations from a single DSF; returns None if overlay-only."""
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
                    if parsed:
                        elev_raster = parsed

        # Case 1: Mesh vertices point to the embedded raster DEM (-32768.0 sentinel)
        if len(pts_elev) < 10 and elev_raster and elev_raster["dem_file"].is_file():
            w, h = elev_raster["width"], elev_raster["height"]
            bpp = elev_raster["bpp"]
            flags = elev_raster["flags"]

            # Determine binary element type from flags and byte size
            if bpp == 4:
                dtype = np.float32 if (flags & 4) else (np.int32 if (flags & 1) else np.uint32)
            elif bpp == 1:
                dtype = np.int8 if (flags & 1) else np.uint8
            else:
                dtype = np.int16 if (flags & 1) else np.uint16

            raw_flat = np.fromfile(elev_raster["dem_file"], dtype=dtype)
            expected = h * w

            # Handle mismatches between header bpp/dimensions and actual binary payload
            if raw_flat.size != expected:
                file_bytes = elev_raster["dem_file"].stat().st_size
                if file_bytes == expected * 4:
                    raw_flat = np.fromfile(elev_raster["dem_file"], dtype=np.float32)
                elif file_bytes == expected * 2:
                    alt_dtype = np.int16 if (flags & 1) else np.uint16
                    raw_flat = np.fromfile(elev_raster["dem_file"], dtype=alt_dtype)
                elif raw_flat.size > 0 and raw_flat.size % w == 0:
                    h = raw_flat.size // w
                elif raw_flat.size > 0 and raw_flat.size % h == 0:
                    w = raw_flat.size // h
                else:
                    return None

            raw = raw_flat.reshape((h, w)).astype(np.float64) * elev_raster["scale"] + elev_raster["offset"]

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

        # Case 2: Direct TIN mesh vertex interpolation (e.g. Ortho4XP / custom airport mesh)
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
    candidate_dsfs: list[Path], dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> tuple[np.ndarray, Path]:
    """Iterates through candidate DSFs in priority order until a valid terrain mesh is extracted."""
    for dsf_path in candidate_dsfs:
        elev_m = try_extract_from_single_dsf(dsf_path, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, dsf_path
        print(f"  Skipping non-mesh DSF: {dsf_path}")

    raise RuntimeError("No valid terrain mesh or elevation raster found in any matching DSF.")


# ==============================================================================
# 4. GEOMETRY, ANOMALY FILTERING & SKYBRARY-STYLE PROFILE PLOT
# ==============================================================================
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def filter_mesh_anomalies(
    dist_m: np.ndarray,
    elev_m: np.ndarray,
    max_grade_pct: float = 4.5,
    window_m: float = 350.0,
    step_blend_m: float = 200.0,
) -> tuple[np.ndarray, int]:
    """
    Removes local X-Plane mesh gaps (viaducts/bridges) and positive bumps/steps by:
    1) Flagging samples whose local slope exceeds max_grade_pct or whose elevation deviates
       from a rolling median baseline by more than 0.75 m.
    2) Expanding anomaly masks across narrow gaps/bumps and linearly interpolating across them.
    3) Applying a moving-average transition blend (step_blend_m) to soften DEM stair-steps
       while keeping threshold elevations pinned.
    """
    cleaned = elev_m.copy()
    step_m = float(np.median(np.diff(dist_m))) if len(dist_m) > 1 else 5.0
    total_flagged = 0

    if max_grade_pct > 0.0 and len(dist_m) >= 5:
        win_samples = max(7, int(round(window_m / max(step_m, 1.0))))
        if win_samples % 2 == 0:
            win_samples += 1

        pad_samples = max(2, int(round(20.0 / max(step_m, 1.0))))

        for _ in range(4):
            baseline = median_filter(cleaned, size=win_samples, mode="nearest")
            residual = np.abs(cleaned - baseline)

            local_slope_pct = np.zeros_like(cleaned)
            dx = np.diff(dist_m)
            dy = np.diff(cleaned)
            seg_slopes = np.abs(dy / np.maximum(dx, 0.1)) * 100.0
            local_slope_pct[:-1] = np.maximum(local_slope_pct[:-1], seg_slopes)
            local_slope_pct[1:] = np.maximum(local_slope_pct[1:], seg_slopes)

            bad = (local_slope_pct > max_grade_pct) | (residual > 0.75)
            bad[0] = False
            bad[-1] = False

            if not np.any(bad):
                break

            expanded = bad.copy()
            for shift in range(1, pad_samples + 1):
                expanded[shift:] |= bad[:-shift]
                expanded[:-shift] |= bad[shift:]
            expanded[0] = False
            expanded[-1] = False

            good_idx = np.where(~expanded)[0]
            bad_idx = np.where(expanded)[0]
            if len(good_idx) < 2 or len(bad_idx) == 0:
                break

            cleaned[bad_idx] = np.interp(dist_m[bad_idx], dist_m[good_idx], cleaned[good_idx])
            total_flagged += int(len(bad_idx))

    if step_blend_m > 0.0 and len(cleaned) >= 5:
        blend_samples = max(3, int(round(step_blend_m / max(step_m, 1.0))))
        if blend_samples % 2 == 0:
            blend_samples += 1
        start_val, end_val = cleaned[0], cleaned[-1]
        cleaned = uniform_filter1d(cleaned, size=blend_samples, mode="nearest")
        cleaned[0] = start_val
        cleaned[-1] = end_val

    return cleaned, total_flagged


def detect_slope_segments(dist_m: np.ndarray, elev_m: np.ndarray, tol_m: float = 0.35):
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
        if seg_len < 10.0:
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

    # Optional raw unfiltered mesh trace for visual comparison
    if raw_elev_m is not None and not np.allclose(raw_elev_m, elev_m):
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

    # Terrain fill & smoothed runway surface line
    ax.fill_between(dist_m, min_y, elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)
    ax.plot(dist_m, elev_ft, color="#2b2b2b", linewidth=3.2, zorder=4, label="Runway Centerline")

    # Segment breakpoint vertical drop lines & slope % callouts
    for x0, x1, y0, y1, slope in segments:
        seg_len = x1 - x0
        if x0 > 0:
            ax.vlines(x0, min_y, y0, colors="#7a7a7a", linestyles=":", linewidth=0.9, zorder=3)

        mid_x = 0.5 * (x0 + x1)
        # Skip labels on very short transition segments or directly under threshold callout boxes
        if seg_len < max(110.0, total_len_m * 0.05):
            continue
        if mid_x < total_len_m * 0.13 or mid_x > total_len_m * 0.87:
            continue

        mid_y = 0.5 * (y0 + y1)
        angle_deg = math.degrees(math.atan2((y1 - y0) / (max_y - min_y), (x1 - x0) / total_len_m)) * 0.45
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

    # Threshold elevation callouts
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

    if raw_elev_m is not None and not np.allclose(raw_elev_m, elev_m):
        ax.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.9, fontsize=8.5)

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
# CLI ENTRYPOINT
# ==============================================================================
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export SKYbrary-style runway slope profiles from X-Plane 12 scenery."
    )
    parser.add_argument("icao", help="4-letter airport ICAO code (e.g., LFLJ, EDDC, LPMA)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway identifier (e.g., 04, 22, or 04/22). Omit to export all runways.",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Custom output PNG filename (when exporting a single runway).",
    )
    parser.add_argument(
        "--xp-root",
        type=Path,
        default=DEFAULT_XPLANE_ROOT,
        help=f"X-Plane 12 root directory (default: {DEFAULT_XPLANE_ROOT})",
    )
    parser.add_argument(
        "--assets-root",
        type=Path,
        default=DEFAULT_ASSETS_ROOT,
        help=f"Additional X-Plane 12 assets directory (default: {DEFAULT_ASSETS_ROOT})",
    )
    parser.add_argument(
        "--xptools",
        type=Path,
        default=DEFAULT_XPTOOLS_DIR,
        help=f"Directory containing X-Plane DSFTool (default: {DEFAULT_XPTOOLS_DIR})",
    )
    parser.add_argument(
        "--dsftool",
        type=Path,
        default=None,
        help="Direct path to DSFTool binary (overrides --xptools search).",
    )
    parser.add_argument(
        "--max-grade",
        type=float,
        default=4.5,
        help="Max allowed local grade %% before interpolating mesh gaps/bumps (default: 4.5; 0 disables).",
    )
    parser.add_argument(
        "--filter-window",
        type=float,
        default=350.0,
        help="Rolling median window in meters for anomaly detection (default: 350).",
    )
    parser.add_argument(
        "--step-blend-m",
        type=float,
        default=200.0,
        help="Moving-average blend length in meters to soften DEM stair-steps (default: 200; 0 disables).",
    )
    parser.add_argument(
        "--show-raw",
        action="store_true",
        help="Overlay the raw unfiltered mesh elevation as a dashed red line.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    try:
        dsftool_path = args.dsftool if args.dsftool else find_dsftool(args.xptools)
        scenery_folders = get_scenery_folders(args.xp_root, args.assets_root)
        if not scenery_folders:
            raise FileNotFoundError(
                f"No X-Plane scenery folders found under {args.xp_root} or {args.assets_root}"
            )

        airport = find_airport_runways(args.icao, scenery_folders)
        print(f"Loaded {airport['icao']} ({airport['name']}) from:\n  {airport['source']}")

        target_runways = select_runways(airport["runways"], args.runway)

        for rwy in target_runways:
            rwy_label = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}"
            out_file = (
                args.output
                if (args.output and len(target_runways) == 1)
                else f"{airport['icao']}_RWY_{rwy_label}_profile.png"
            )

            total_len_m = haversine_m(rwy["lat1"], rwy["lon1"], rwy["lat2"], rwy["lon2"])
            num_samples = max(25, int(total_len_m // 5) + 1)
            sample_lats = np.linspace(rwy["lat1"], rwy["lat2"], num_samples)
            sample_lons = np.linspace(rwy["lon1"], rwy["lon2"], num_samples)
            dist_m = np.linspace(0.0, total_len_m, num_samples)

            mid_lat, mid_lon = float(np.mean(sample_lats)), float(np.mean(sample_lons))
            candidate_dsfs = find_candidate_dsfs(mid_lat, mid_lon, scenery_folders)
            print(f"Searching terrain mesh for RWY {rwy['rwy1_id']}/{rwy['rwy2_id']}...")

            raw_elev_m, used_dsf = extract_elevations_from_dsf_stack(
                candidate_dsfs, dsftool_path, sample_lats, sample_lons
            )
            print(f"  Using terrain mesh: {used_dsf}")

            elev_m, fixed_count = filter_mesh_anomalies(
                dist_m,
                raw_elev_m,
                max_grade_pct=args.max_grade,
                window_m=args.filter_window,
                step_blend_m=args.step_blend_m,
            )
            if fixed_count > 0:
                print(
                    f"  Interpolated {fixed_count} mesh anomaly sample(s) "
                    f"(max-grade={args.max_grade}%, window={args.filter_window}m)."
                )

            plot_skybrary_profile(
                airport,
                rwy,
                dist_m,
                elev_m,
                out_file,
                raw_elev_m=raw_elev_m if args.show_raw else None,
            )

    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

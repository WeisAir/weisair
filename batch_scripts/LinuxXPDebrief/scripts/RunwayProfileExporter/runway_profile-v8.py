#!/usr/bin/env python3
"""
X-Plane 12 Runway Longitudinal Slope Profile Generator (v8)
Generates SKYbrary-style runway elevation & gradient diagrams from X-Plane 12
Custom Scenery and Global Scenery (apt.dat + .dsf mesh/raster DEM), including
configurable mesh anomaly/spike filtering for bridge decks and tunnel cut-outs.
"""

import argparse
import math
import subprocess
import tempfile
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
from scipy.ndimage import median_filter

# ==============================================================================
# DEFAULT CONFIGURATION (Linux Ubuntu)
# ==============================================================================
DEFAULT_XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
DEFAULT_ASSETS_ROOT = Path("/home/stephan/X-Plane-12-Assets")
DEFAULT_TOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895

# Folders known to contain only overlays (no terrain mesh)
OVERLAY_NAME_HINTS = (
    "global airports",
    "simheaven",
    "x-world",
    "landmarks",
    "vfr-objects",
    "forests",
    "network",
    "overlays",
    "yortho4xp_overlays",
)


# ==============================================================================
# 1. TOOL & SCENERY PATH RESOLUTION
# ==============================================================================
def find_dsftool(tools_dir: Path) -> Path:
    """Locates the DSFTool binary inside the XPTools directory."""
    candidates = [
        tools_dir / "DSFTool",
        tools_dir / "tools" / "DSFTool",
        tools_dir / "bin" / "DSFTool",
    ]
    for c in candidates:
        if c.is_file():
            return c
    for found in tools_dir.rglob("DSFTool"):
        if found.is_file():
            return found
    raise FileNotFoundError(f"Could not find DSFTool binary inside {tools_dir}")


def resolve_scenery_path(rel_path: str, roots: list[Path]) -> Path | None:
    """Resolves a scenery_packs.ini path against X-Plane root and linked asset roots."""
    clean_rel = rel_path.replace("\\", "/").strip()
    p = Path(clean_rel)
    if p.is_absolute() and p.exists():
        return p.resolve()

    for root in roots:
        candidate = (root / clean_rel).resolve()
        if candidate.exists():
            return candidate
    return None


def get_scenery_folders(xp_root: Path, assets_root: Path) -> list[Path]:
    """Reads scenery_packs.ini in priority order, followed by Global Scenery."""
    folders: list[Path] = []
    seen: set[Path] = set()
    search_roots = [r for r in (xp_root, assets_root) if r.exists()]

    def add_folder(p: Path | None):
        if p and p.exists():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                folders.append(rp)

    ini_candidates = [
        xp_root / "Custom Scenery" / "scenery_packs.ini",
        assets_root / "Custom Scenery" / "scenery_packs.ini",
    ]
    for ini_path in ini_candidates:
        if ini_path.exists():
            with ini_path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("SCENERY_PACK "):
                        rel_path = line[len("SCENERY_PACK "):].strip()
                        add_folder(resolve_scenery_path(rel_path, search_roots))
            break

    for root in search_roots:
        add_folder(root / "Global Scenery" / "Global Airports")
        add_folder(root / "Global Scenery" / "X-Plane 12 Global Scenery")

    return folders


# ==============================================================================
# 2. APT.DAT PARSER
# ==============================================================================
def find_airport_runways(icao: str, scenery_folders: list[Path]) -> dict:
    """Finds the highest-priority apt.dat entry for the ICAO and extracts runways."""
    icao = icao.upper().strip()
    apt_files = [
        folder / "Earth nav data" / "apt.dat"
        for folder in scenery_folders
        if (folder / "Earth nav data" / "apt.dat").is_file()
    ]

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

    raise ValueError(f"Airport {icao} with land runways not found in X-Plane scenery.")


def select_runways(runways: list[dict], rwy_query: str | None) -> list[dict]:
    """Filters and orients runways based on user CLI query (e.g., '04', '22', '04/22')."""
    if not rwy_query:
        return runways

    q = rwy_query.upper().strip()
    matched = []

    for rwy in runways:
        r1 = rwy["rwy1_id"].upper()
        r2 = rwy["rwy2_id"].upper()
        pair_fwd = f"{r1}/{r2}"
        pair_rev = f"{r2}/{r1}"

        if q == r1 or q == pair_fwd:
            matched.append(rwy)
        elif q == r2 or q == pair_rev:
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
        raise ValueError(f"Runway '{rwy_query}' not found. Available runways: {available}")

    return matched


# ==============================================================================
# 3. DSF MESH & ELEVATION EXTRACTION
# ==============================================================================
def get_dsf_tile_name(lat: float, lon: float) -> str:
    """Computes the X-Plane 1x1 deg DSF relative path (e.g. +50+000/+50+008.dsf)."""
    lat_floor = math.floor(lat)
    lon_floor = math.floor(lon)
    lat_10 = math.floor(lat_floor / 10.0) * 10
    lon_10 = math.floor(lon_floor / 10.0) * 10

    dir_name = f"{lat_10:+03d}{lon_10:+04d}"
    file_name = f"{lat_floor:+03d}{lon_floor:+04d}.dsf"
    return f"{dir_name}/{file_name}"


def is_likely_overlay_folder(folder: Path) -> bool:
    """Fast heuristic to skip known overlay-only packages before running DSFTool."""
    name_lower = folder.name.lower()
    return any(hint in name_lower for hint in OVERLAY_NAME_HINTS)


def find_candidate_dsfs(lat: float, lon: float, scenery_folders: list[Path]) -> list[Path]:
    """Returns candidate DSF tiles in priority order, skipping known overlay packages."""
    rel_dsf = get_dsf_tile_name(lat, lon)
    candidates = []
    for folder in scenery_folders:
        if is_likely_overlay_folder(folder):
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if candidate.is_file():
            candidates.append(candidate)
    if not candidates:
        raise FileNotFoundError(f"No terrain DSF tile found for {rel_dsf} in scenery folders.")
    return candidates


def parse_raster_data_line(parts: list[str], raster_layers: list[str], tmpdir: Path) -> dict | None:
    """Parses X-Plane 11/12 RASTER_DATA lines (both key=value and positional formats)."""
    kv = {}
    positional = []
    for token in parts[1:]:
        if "=" in token:
            k, v = token.split("=", 1)
            kv[k.lower()] = v
        else:
            positional.append(token)

    raw_file = None
    for token in reversed(positional):
        p = Path(token)
        if not p.is_absolute():
            p = tmpdir / p.name
        if p.exists():
            raw_file = p
            break

    if raw_file is None:
        return None

    is_elevation = False
    if "layer" in kv:
        try:
            idx = int(kv["layer"])
            if 0 <= idx < len(raster_layers) and "elevation" in raster_layers[idx].lower():
                is_elevation = True
        except ValueError:
            pass
    if "elevation" in raw_file.name.lower():
        is_elevation = True
    if not is_elevation and len(raster_layers) == 1 and "elevation" in raster_layers[0].lower():
        is_elevation = True

    if not is_elevation:
        return None

    try:
        if kv:
            width = int(kv["width"])
            height = int(kv["height"])
            bpp = int(kv.get("bpp", 2))
            flags = int(kv.get("flags", 5))
            scale = float(kv.get("scale", 1.0))
            offset = float(kv.get("offset", 0.0))
        elif len(positional) >= 7:
            width = int(positional[1])
            height = int(positional[2])
            bpp = int(positional[3])
            flags = int(positional[4])
            scale = float(positional[5])
            offset = float(positional[6])
        else:
            return None
    except (KeyError, ValueError):
        return None

    return {
        "width": width,
        "height": height,
        "bpp": bpp,
        "flags": flags,
        "scale": scale,
        "offset": offset,
        "file": raw_file,
    }


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    """Attempts to extract terrain elevations from one DSF; returns None if overlay-only."""
    min_lat, max_lat = sample_lats.min() - 0.03, sample_lats.max() + 0.03
    min_lon, max_lon = sample_lons.min() - 0.03, sample_lons.max() + 0.03

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir_path = Path(tmpdir)
        txt_path = tmpdir_path / "tile.txt"
        res = subprocess.run(
            [str(dsftool_path), "--dsf2text", str(dsf_path), str(txt_path)],
            check=False,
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

        # 2. Fallback to raster DEM layer (e.g., X-Plane 12 default Global Scenery)
        if elev_raster and elev_raster["file"].is_file():
            w, h = elev_raster["width"], elev_raster["height"]
            flags = elev_raster["flags"]
            bpp = elev_raster["bpp"]
            if flags & 4 or bpp == 4:
                dtype = np.float32
            elif flags & 1:
                dtype = np.int16
            else:
                dtype = np.uint16

            raw = np.fromfile(elev_raster["file"], dtype=dtype)
            if raw.size != w * h:
                return None
            raw = raw.reshape((h, w)).astype(np.float64) * elev_raster["scale"] + elev_raster["offset"]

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

        return None


def extract_elevations_from_dsf_stack(
    dsf_candidates: list[Path], dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> tuple[np.ndarray, Path]:
    """Iterates through DSF candidates in priority order until a terrain mesh is found."""
    for dsf_path in dsf_candidates:
        elev_m = try_extract_from_single_dsf(dsf_path, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, dsf_path
        print(f"  Skipping non-mesh DSF: {dsf_path}")

    raise RuntimeError(
        "No valid terrain mesh or elevation raster found in any matching DSF tile."
    )


# ==============================================================================
# 4. MESH ANOMALY / SPIKE FILTERING
# ==============================================================================
def clean_mesh_anomalies(
    dist_m: np.ndarray,
    elev_m: np.ndarray,
    max_grade_pct: float = 8.0,
    window_m: float = 250.0,
) -> tuple[np.ndarray, int]:
    """
    Detects and linearly interpolates over unrealistic mesh spikes/drop-outs
    (e.g., LPMA bridge/tunnel cut-outs in base DEMs) where local terrain
    deviates sharply from the surrounding runway trend or exceeds max_grade_pct.
    """
    if max_grade_pct <= 0 or len(elev_m) < 5:
        return elev_m.copy(), 0

    step_m = float(np.median(np.diff(dist_m))) if len(dist_m) > 1 else 5.0
    win_samples = max(5, int(round(window_m / max(step_m, 1.0))))
    if win_samples % 2 == 0:
        win_samples += 1
    win_samples = min(win_samples, len(elev_m) if len(elev_m) % 2 == 1 else len(elev_m) - 1)

    # 1. Baseline trend via rolling median (immune to narrow bridge/ravine drop-outs)
    baseline = median_filter(elev_m, size=win_samples, mode="nearest")

    # Maximum plausible elevation deviation over half a window at max_grade_pct
    half_win_m = 0.5 * win_samples * step_m
    max_dev_m = max(1.5, (max_grade_pct / 100.0) * half_win_m * 0.6)
    outlier_mask = np.abs(elev_m - baseline) > max_dev_m

    # 2. Also flag point-to-point slopes exceeding max_grade_pct and expand 1 sample
    local_grades = np.abs(np.diff(elev_m) / np.maximum(np.diff(dist_m), 0.1)) * 100.0
    steep_pts = np.zeros(len(elev_m), dtype=bool)
    steep_pts[:-1] |= local_grades > max_grade_pct
    steep_pts[1:] |= local_grades > max_grade_pct
    outlier_mask |= steep_pts

    # Dilate mask by 2 samples on each side so ramp edges into the pit are also smoothed
    padded = np.pad(outlier_mask, 2, mode="edge")
    dilated_mask = (
        padded[:-4] | padded[1:-3] | padded[2:-2] | padded[3:-1] | padded[4:]
    )

    num_replaced = int(np.sum(dilated_mask))
    if num_replaced == 0:
        return elev_m.copy(), 0

    # Keep endpoints anchored if they were accidentally caught
    valid_mask = ~dilated_mask
    if np.sum(valid_mask) < 2:
        return elev_m.copy(), 0

    cleaned = np.interp(dist_m, dist_m[valid_mask], elev_m[valid_mask])
    return cleaned, num_replaced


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
    out_file: Path,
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
    y_span = max_y - min_y

    # Optional dashed ghost line showing uncorrected raw mesh anomalies
    if raw_elev_m is not None and not np.allclose(raw_elev_m, elev_m):
        ax.plot(
            dist_m,
            raw_elev_m * M_TO_FT,
            color="#c0392b",
            linestyle="--",
            linewidth=1.1,
            alpha=0.55,
            zorder=3,
            label="Raw Unfiltered Mesh",
        )

    ax.fill_between(dist_m, min_y, elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)
    ax.plot(dist_m, elev_ft, color="#2b2b2b", linewidth=3.2, zorder=4, label="Runway Centerline")

    # Skip slope text labels near the threshold callout boxes (first/last 7% of runway)
    for x0, x1, y0, y1, slope in segments:
        ax.vlines(x0, min_y, y0, colors="#7a7a7a", linestyles=":", linewidth=0.9, zorder=3)
        mid_x = 0.5 * (x0 + x1)
        if mid_x < total_len_m * 0.08 or mid_x > total_len_m * 0.92 or (x1 - x0) < 75.0:
            continue
        mid_y = 0.5 * (y0 + y1)
        angle_deg = math.degrees(math.atan2((y1 - y0) / y_span, (x1 - x0) / total_len_m)) * 0.45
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

    if raw_elev_m is not None and not np.allclose(raw_elev_m, elev_m):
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
# CLI ENTRYPOINT
# ==============================================================================
def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate SKYbrary-style runway slope profiles from X-Plane 12 scenery."
    )
    parser.add_argument("icao", help="Airport ICAO code (e.g., LFLJ, LPMA, EDDC)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway ID or pair (e.g., 05, 23, 05/23). Omit to plot all runways.",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        default=None,
        help="Optional output PNG file path (used when plotting a single runway).",
    )
    parser.add_argument(
        "--max-grade",
        type=float,
        default=8.0,
        help="Max realistic local grade (%%) before interpolating mesh spikes/gaps (default: 8.0, 0 to disable).",
    )
    parser.add_argument(
        "--filter-window",
        type=float,
        default=250.0,
        help="Rolling baseline window in meters for mesh anomaly detection (default: 250.0).",
    )
    parser.add_argument(
        "--show-raw",
        action="store_true",
        help="Overlay the uncorrected raw mesh profile as a dashed red line when anomalies are filtered.",
    )
    parser.add_argument(
        "--xp-root",
        type=Path,
        default=DEFAULT_XPLANE_ROOT,
        help=f"Path to X-Plane 12 root directory (default: {DEFAULT_XPLANE_ROOT})",
    )
    parser.add_argument(
        "--assets-root",
        type=Path,
        default=DEFAULT_ASSETS_ROOT,
        help=f"Path to X-Plane 12 assets directory (default: {DEFAULT_ASSETS_ROOT})",
    )
    parser.add_argument(
        "--tools-dir",
        type=Path,
        default=DEFAULT_TOOLS_DIR,
        help=f"Path to XPTools directory containing DSFTool (default: {DEFAULT_TOOLS_DIR})",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    dsftool_path = find_dsftool(args.tools_dir)
    scenery_folders = get_scenery_folders(args.xp_root, args.assets_root)

    airport = find_airport_runways(args.icao, scenery_folders)
    print(f"Loaded {airport['icao']} ({airport['name']}) from:\n  {airport['source']}")

    target_runways = select_runways(airport["runways"], args.runway)

    for rwy in target_runways:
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
        print(f"  Using terrain mesh: {used_dsf}")

        elev_m, num_cleaned = clean_mesh_anomalies(
            dist_m,
            raw_elev_m,
            max_grade_pct=args.max_grade,
            window_m=args.filter_window,
        )
        if num_cleaned > 0:
            print(
                f"  Interpolated {num_cleaned} mesh anomaly sample(s) "
                f"(max_grade={args.max_grade}%, window={args.filter_window}m)"
            )

        if args.output and len(target_runways) == 1:
            out_file = args.output
        else:
            rwy_tag = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}".replace("/", "_")
            out_file = Path(f"{airport['icao']}_RWY_{rwy_tag}_profile.png")

        plot_skybrary_profile(
            airport,
            rwy,
            dist_m,
            elev_m,
            out_file,
            raw_elev_m=raw_elev_m if args.show_raw else None,
        )


if __name__ == "__main__":
    main()

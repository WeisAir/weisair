#!/usr/bin/env python3
"""
Extracts runway geometry from X-Plane 12 apt.dat files (respecting scenery_packs.ini
priority) and samples terrain elevation from DSF mesh/raster DEM tiles via Laminar
Research's DSFTool to generate a SKYbrary-style longitudinal runway slope profile.

Usage:
  python3 runway_profile-v5.py LFLJ
  python3 runway_profile-v5.py EDDC 04
  python3 runway_profile-v5.py EDDC 22
  python3 runway_profile-v5.py EDDF 07C/25C -o frankfurt_07c.png
"""

import argparse
import math
import os
import subprocess
import tempfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # Headless-safe backend for Linux terminals
import matplotlib.pyplot as plt
import numpy as np
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator

# ==============================================================================
# DEFAULT LINUX CONFIGURATION
# ==============================================================================
DEFAULT_XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
DEFAULT_ASSETS_ROOT = Path("/home/stephan/X-Plane-12-Assets")
DEFAULT_XPTOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895


def find_dsftool(xptools_dir: Path) -> Path:
    """Locates DSFTool binary inside the XPTools directory."""
    candidates = [
        xptools_dir / "DSFTool",
        xptools_dir / "tools" / "DSFTool",
        xptools_dir / "bin" / "DSFTool",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand

    if xptools_dir.exists():
        for root, _, files in os.walk(xptools_dir):
            if "DSFTool" in files:
                return Path(root) / "DSFTool"

    raise FileNotFoundError(
        f"DSFTool binary not found inside {xptools_dir}. "
        "Please verify your XPTools installation path."
    )


def resolve_scenery_path(xp_root: Path, assets_root: Path, raw_path: str) -> Path | None:
    """Resolves relative or absolute scenery paths across X-Plane and Assets roots."""
    norm = raw_path.replace("\\", "/").strip()
    p = Path(norm)
    if p.is_absolute() and p.exists():
        return p.resolve()

    for base in (xp_root, assets_root):
        if base and base.exists():
            candidate = (base / norm).resolve()
            if candidate.exists():
                return candidate
    return None


# ==============================================================================
# 1. SCENERY PRIORITY & APT.DAT PARSER
# ==============================================================================
def get_scenery_folders(xp_root: Path, assets_root: Path) -> list[Path]:
    """Reads scenery_packs.ini in priority order, followed by Global Scenery."""
    folders = []
    seen = set()

    def add_folder(p: Path | None):
        if p and p.exists() and p not in seen:
            seen.add(p)
            folders.append(p)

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
                        rel_path = line.replace("SCENERY_PACK ", "", 1).strip()
                        resolved = resolve_scenery_path(xp_root, assets_root, rel_path)
                        add_folder(resolved)
            break

    # Scan Custom Scenery directories directly if no scenery_packs.ini was found
    if not folders:
        for base in (xp_root, assets_root):
            cs_dir = base / "Custom Scenery"
            if cs_dir.exists():
                for child in sorted(cs_dir.iterdir()):
                    if child.is_dir():
                        add_folder(child.resolve())

    # Standard X-Plane 12 Global Scenery fallbacks (checking both root and assets dir)
    for base in (xp_root, assets_root):
        add_folder((base / "Global Scenery" / "Global Airports").resolve())
        add_folder((base / "Global Scenery" / "X-Plane 12 Global Scenery").resolve())

    return folders


def find_airport_runways(icao: str, scenery_folders: list[Path]) -> dict:
    """Finds the highest-priority apt.dat entry for the ICAO and extracts runways."""
    icao = icao.upper().strip()
    apt_files = []
    for folder in scenery_folders:
        candidate = folder / "Earth nav data" / "apt.dat"
        if candidate.exists():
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

    raise ValueError(f"Airport '{icao}' with land runways not found in X-Plane scenery.")


def select_runways(runways: list[dict], rwy_query: str | None) -> list[dict]:
    """Filters and orients runways based on optional user CLI selection."""
    if not rwy_query:
        return runways

    q = rwy_query.upper().strip()
    selected = []

    for rwy in runways:
        r1 = rwy["rwy1_id"].upper()
        r2 = rwy["rwy2_id"].upper()
        pair_fwd = f"{r1}/{r2}"
        pair_rev = f"{r2}/{r1}"

        if q == r1 or q == pair_fwd:
            selected.append(rwy)
        elif q == r2 or q == pair_rev:
            # Swap ends so the chart runs left-to-right from the requested threshold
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
# 2. DSF MESH & ELEVATION EXTRACTION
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


def find_all_candidate_dsfs(lat: float, lon: float, scenery_folders: list[Path]) -> list[Path]:
    """Returns all matching DSFs in priority order (skipping overlay-only folders later)."""
    rel_dsf = get_dsf_tile_name(lat, lon)
    matches = []
    for folder in scenery_folders:
        candidate = folder / "Earth nav data" / rel_dsf
        if candidate.exists():
            matches.append(candidate)
    if not matches:
        raise FileNotFoundError(f"No DSF tile found for {rel_dsf} in scenery folders.")
    return matches


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    """
    Attempts to extract terrain elevation from a single DSF.
    Returns None if the DSF is an overlay-only package without terrain mesh.
    """
    min_lat, max_lat = sample_lats.min() - 0.03, sample_lats.max() + 0.03
    min_lon, max_lon = sample_lons.min() - 0.03, sample_lons.max() + 0.03

    with tempfile.TemporaryDirectory() as tmpdir:
        txt_path = Path(tmpdir) / "tile.txt"
        subprocess.run(
            [str(dsftool_path), "--dsf2text", str(dsf_path), str(txt_path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        pts_lon, pts_lat, pts_elev = [], [], []
        raster_defs = []
        raster_datas = []
        is_overlay = False

        with txt_path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("PROPERTY sim/overlay 1"):
                    is_overlay = True
                    break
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
                    # X-Plane DSF format: RASTER_DEF <name> (e.g. "RASTER_DEF elevation")
                    # Order of RASTER_DEF lines defines the 0-based raster layer index
                    parts = line.split()
                    layer_name = parts[1] if len(parts) > 1 else ""
                    raster_defs.append(layer_name)
                elif line.startswith("RASTER_DATA "):
                    # X-Plane DSF format:
                    # RASTER_DATA version=<v> bpp=<b> flags=<f> width=<w> height=<h> scale=<s> offset=<o> <filename>
                    # OR positional: RASTER_DATA <version> <bpp> <flags> <width> <height> <scale> <offset> <filename>
                    parts = line.split()
                    meta = {}
                    kv_pairs = [p for p in parts[1:] if "=" in p]
                    if kv_pairs:
                        for kv in kv_pairs:
                            k, v = kv.split("=", 1)
                            meta[k] = v
                        meta["file"] = parts[-1]
                    elif len(parts) >= 9:
                        meta["version"] = parts[1]
                        meta["bpp"] = parts[2]
                        meta["flags"] = parts[3]
                        meta["width"] = parts[4]
                        meta["height"] = parts[5]
                        meta["scale"] = parts[6]
                        meta["offset"] = parts[7]
                        meta["file"] = parts[8]
                    raster_datas.append(meta)

        if is_overlay:
            return None

        # Check if mesh uses embedded raster DEM heights (-32768.0 sentinel vertices)
        if len(pts_elev) < 10 and raster_defs and raster_datas:
            elev_idx = None
            for idx, name in enumerate(raster_defs):
                if "elevation" in name.lower():
                    elev_idx = idx
                    break
            if elev_idx is None:
                elev_idx = 0

            if elev_idx < len(raster_datas):
                meta = raster_datas[elev_idx]
                dem_file = Path(tmpdir) / meta["file"]
                if dem_file.exists():
                    w = int(meta["width"])
                    h = int(meta["height"])
                    bpp = int(meta["bpp"])
                    flags = int(meta["flags"])
                    scale = float(meta["scale"])
                    offset = float(meta["offset"])

                    if flags & 4:
                        dtype = np.float32
                    elif bpp == 1:
                        dtype = np.int8 if (flags & 1) else np.uint8
                    elif bpp == 4:
                        dtype = np.int32 if (flags & 1) else np.uint32
                    else:
                        dtype = np.int16 if (flags & 1) else np.uint16

                    raw = np.fromfile(dem_file, dtype=dtype).reshape((h, w))
                    raw = raw.astype(np.float64) * scale + offset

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
    """Iterates through DSF candidates in priority order until a terrain mesh DSF is found."""
    for dsf_path in dsf_candidates:
        elev_m = try_extract_from_single_dsf(dsf_path, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, dsf_path
        print(f"  Skipping overlay-only DSF: {dsf_path}")

    raise RuntimeError(
        "No base terrain mesh DSF found in any scenery layer for this airport tile."
    )


# ==============================================================================
# 3. GEOMETRY & SKYBRARY-STYLE PROFILE PLOT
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


def plot_skybrary_profile(airport: dict, rwy: dict, dist_m: np.ndarray, elev_m: np.ndarray, out_file: Path):
    """Renders a SKYbrary-style longitudinal runway slope diagram."""
    elev_ft = elev_m * M_TO_FT
    total_len_m = dist_m[-1]
    avg_slope_pct = ((elev_m[-1] - elev_m[0]) / total_len_m) * 100.0
    segments = detect_slope_segments(dist_m, elev_m)

    fig, ax = plt.subplots(figsize=(11, 4.8), dpi=150)

    min_y = math.floor((elev_ft.min() - 25) / 10) * 10
    max_y = math.ceil((elev_ft.max() + 35) / 10) * 10
    ax.fill_between(dist_m, min_y, elev_ft, color="#d9cfc1", alpha=0.85, zorder=2)
    ax.plot(dist_m, elev_ft, color="#2b2b2b", linewidth=3.2, zorder=4, label="Runway Centerline")

    for x0, x1, y0, y1, slope in segments:
        ax.vlines(x0, min_y, y0, colors="#7a7a7a", linestyles=":", linewidth=0.9, zorder=3)
        mid_x = 0.5 * (x0 + x1)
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
    )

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
        description="Generate a SKYbrary-style longitudinal runway slope profile from X-Plane 12 scenery."
    )
    parser.add_argument("icao", help="Airport ICAO code (e.g. LFLJ, EDDC, EDDF)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway identifier (e.g. 04, 22, or 04/22). Omit to export all runways.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output PNG filename (only used when exporting a single runway).",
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
        "--xptools-dir",
        type=Path,
        default=DEFAULT_XPTOOLS_DIR,
        help=f"Path to XPTools directory containing DSFTool (default: {DEFAULT_XPTOOLS_DIR})",
    )
    args = parser.parse_args()

    dsftool_path = find_dsftool(args.xptools_dir)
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
        dsf_candidates = find_all_candidate_dsfs(mid_lat, mid_lon, scenery_folders)

        print(f"Searching terrain mesh for RWY {rwy['rwy1_id']}/{rwy['rwy2_id']}...")
        elev_m, used_dsf = extract_elevations_from_dsf_stack(
            dsf_candidates, dsftool_path, sample_lats, sample_lons
        )
        print(f"  Using terrain mesh: {used_dsf}")

        if args.output and len(target_runways) == 1:
            out_file = args.output
        else:
            rwy_tag = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}".replace("/", "_")
            out_file = Path(f"{airport['icao']}_RWY_{rwy_tag}_profile.png")

        plot_skybrary_profile(airport, rwy, dist_m, elev_m, out_file)


if __name__ == "__main__":
    main()

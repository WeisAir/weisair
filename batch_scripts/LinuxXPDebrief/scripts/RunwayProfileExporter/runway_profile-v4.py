#!/usr/bin/env python3
"""
X-Plane 12 Longitudinal Runway Slope Profile Generator (SKYbrary Style)

Usage:
  python3 export_runway_profile.py LFLJ
  python3 export_runway_profile.py EDDF 07C
  python3 export_runway_profile.py EDDC 04/22
  python3 export_runway_profile.py LFLJ 22 -o courchevel_22.png
"""

import argparse
import math
import re
import subprocess
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator

# ==============================================================================
# CONFIGURATION (Ubuntu Linux Defaults)
# ==============================================================================
DEFAULT_XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
DEFAULT_XPTOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895


# ==============================================================================
# 1. PATH & BINARY DISCOVERY
# ==============================================================================
def find_dsftool(xptools_dir: Path) -> Path:
    """Finds DSFTool binary inside the XPTools directory."""
    if xptools_dir.is_file():
        return xptools_dir

    candidates = [
        xptools_dir / "tools" / "DSFTool",
        xptools_dir / "DSFTool",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    for match in xptools_dir.rglob("DSFTool*"):
        if match.is_file() and not match.suffix:
            return match

    raise FileNotFoundError(
        f"Could not locate DSFTool binary inside {xptools_dir}. "
        "Pass --dsftool /path/to/DSFTool explicitly."
    )


def resolve_xplane_paths(xp_root: Path) -> list[Path]:
    """Resolves scenery folders in scenery_packs.ini priority order, plus Global Scenery."""
    folders: list[Path] = []
    seen: set[Path] = set()

    def add_folder(p: Path):
        resolved = p.resolve()
        if resolved.exists() and resolved not in seen:
            seen.add(resolved)
            folders.append(resolved)

    # Check both X-Plane root and sibling X-Plane-12-Assets directory if symlinked/split
    search_roots = [xp_root]
    assets_sibling = xp_root.parent / "X-Plane-12-Assets"
    if assets_sibling.exists():
        search_roots.append(assets_sibling)

    for root in search_roots:
        ini_path = root / "Custom Scenery" / "scenery_packs.ini"
        if ini_path.exists():
            with ini_path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("SCENERY_PACK "):
                        raw_rel = line.replace("SCENERY_PACK ", "", 1).strip()
                        rel_posix = raw_rel.replace("\\", "/")
                        rel_path = Path(rel_posix)
                        if rel_path.is_absolute():
                            add_folder(rel_path)
                        else:
                            add_folder(root / rel_path)
                            add_folder(xp_root / rel_path)

    for root in search_roots:
        add_folder(root / "Global Scenery" / "Global Airports")
        add_folder(root / "Custom Scenery" / "Global Airports")
        add_folder(root / "Global Scenery" / "X-Plane 12 Global Scenery")

    return folders


# ==============================================================================
# 2. APT.DAT PARSER
# ==============================================================================
def find_airport_runways(icao: str, scenery_folders: list[Path]) -> dict:
    """Finds the highest-priority apt.dat entry for the ICAO and extracts runways."""
    icao = icao.upper().strip()
    apt_files: list[Path] = []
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

    raise ValueError(f"Airport {icao} with land runways not found in X-Plane scenery.")


def select_runways(runways: list[dict], rwy_query: str | None) -> list[dict]:
    """Filters and orients runways based on user query (e.g., '04', '22', '04/22', or None)."""
    if not rwy_query:
        return runways

    q = rwy_query.strip().upper().replace("-", "/")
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
        available = ", ".join(f"{r['rwy1_id']}/{r['rwy2_id']}" for r in runways)
        raise ValueError(f"Runway '{rwy_query}' not found. Available runways: {available}")

    return selected


# ==============================================================================
# 3. DSF MESH & ELEVATION EXTRACTION (WITH OVERLAY SKIPPING)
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


def find_candidate_mesh_dsfs(lat: float, lon: float, scenery_folders: list[Path]) -> list[Path]:
    """Returns all DSF files for (lat, lon) in priority order (skipping pure airport/landmark overlays)."""
    rel_dsf = get_dsf_tile_name(lat, lon)
    candidates: list[Path] = []
    for folder in scenery_folders:
        # Global Airports DSFs are strictly overlay objects/facades, never terrain mesh
        if folder.name == "Global Airports":
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if candidate.exists():
            candidates.append(candidate)
    if not candidates:
        raise FileNotFoundError(f"No DSF tile found for {rel_dsf} in scenery folders.")
    return candidates


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    """
    Attempts to extract terrain elevations from a single DSF.
    Returns None if the DSF is an overlay-only DSF with no terrain mesh or DEM raster.
    """
    min_lat, max_lat = sample_lats.min() - 0.03, sample_lats.max() + 0.03
    min_lon, max_lon = sample_lons.min() - 0.03, sample_lons.max() + 0.03

    with tempfile.TemporaryDirectory() as tmpdir:
        txt_path = Path(tmpdir) / "tile.txt"
        res = subprocess.run(
            [str(dsftool_path), "--dsf2text", str(dsf_path), str(txt_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if res.returncode != 0 or not txt_path.exists():
            return None

        pts_lon, pts_lat, pts_elev = [], [], []
        raster_meta: dict = {}
        dem_file: Path | None = None
        has_any_mesh = False

        with txt_path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("PROPERTY sim/overlay 1"):
                    # Pure overlay DSF (landmarks, W2XP, etc.) contains zero terrain mesh
                    return None
                elif line.startswith("PATCH_VERTEX "):
                    has_any_mesh = True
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
                    if "elevation" in line:
                        raster_meta["idx"] = int(parts[1])
                elif line.startswith("RASTER_DATA "):
                    parts = line.split()
                    if raster_meta.get("idx") == int(parts[1]):
                        raster_meta["width"] = int(parts[2])
                        raster_meta["height"] = int(parts[3])
                        raster_meta["bpp"] = int(parts[4])
                        raster_meta["flags"] = int(parts[5])
                        raster_meta["scale"] = float(parts[6])
                        raster_meta["offset"] = float(parts[7])
                        dem_file = Path(tmpdir) / parts[8]

        if not has_any_mesh and not dem_file:
            return None

        # Case A: Mesh uses embedded raster DEM heights (-32768.0 sentinel vertices)
        if len(pts_elev) < 10 and dem_file and dem_file.exists():
            w, h = raster_meta["width"], raster_meta["height"]
            flags = raster_meta["flags"]
            dtype = np.float32 if (flags & 4) else (np.int16 if (flags & 1) else np.uint16)
            raw = np.fromfile(dem_file, dtype=dtype).reshape((h, w))
            raw = raw.astype(np.float64) * raster_meta["scale"] + raster_meta["offset"]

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

        # Case B: Explicit 3D TIN mesh vertices (e.g. Ortho4XP or custom airport mesh)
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
    dsf_candidates: list[Path], dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> tuple[np.ndarray, Path]:
    """Iterates through candidate DSFs in priority order until a base terrain mesh is found."""
    if not dsftool_path.exists():
        raise FileNotFoundError(f"DSFTool not found at {dsftool_path}")

    for dsf_path in dsf_candidates:
        elev_m = try_extract_from_single_dsf(dsf_path, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, dsf_path
        print(f"  Skipping overlay-only DSF: {dsf_path}")

    raise RuntimeError(
        "No base terrain mesh DSF found for this tile. Ensure Global Scenery or an Ortho4XP mesh is installed."
    )


# ==============================================================================
# 4. GEOMETRY & SKYBRARY-STYLE PROFILE PLOT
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


def plot_skybrary_profile(
    airport: dict, rwy: dict, dist_m: np.ndarray, elev_m: np.ndarray, out_file: Path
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
    parser.add_argument("icao", help="Airport ICAO code (e.g., LFLJ, EDDC, EDDF)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway identifier (e.g., 04, 22, 04/22). If omitted, plots all runways.",
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="Optional output PNG file path (only valid when plotting a single runway).",
    )
    parser.add_argument(
        "--xp-root",
        type=Path,
        default=DEFAULT_XPLANE_ROOT,
        help=f"Path to X-Plane 12 directory (default: {DEFAULT_XPLANE_ROOT})",
    )
    parser.add_argument(
        "--dsftool",
        type=Path,
        default=DEFAULT_XPTOOLS_DIR,
        help=f"Path to DSFTool binary or XPTools directory (default: {DEFAULT_XPTOOLS_DIR})",
    )
    args = parser.parse_args()

    dsftool_path = find_dsftool(args.dsftool)
    scenery_folders = resolve_xplane_paths(args.xp_root)
    airport = find_airport_runways(args.icao, scenery_folders)
    target_runways = select_runways(airport["runways"], args.runway)

    if args.output and len(target_runways) > 1:
        raise ValueError("--output cannot be used when plotting multiple runways at once.")

    print(f"Loaded {airport['icao']} ({airport['name']}) from:\n  {airport['source']}")

    for rwy in target_runways:
        total_len_m = haversine_m(rwy["lat1"], rwy["lon1"], rwy["lat2"], rwy["lon2"])
        num_samples = max(25, int(total_len_m // 5) + 1)
        sample_lats = np.linspace(rwy["lat1"], rwy["lat2"], num_samples)
        sample_lons = np.linspace(rwy["lon1"], rwy["lon2"], num_samples)
        dist_m = np.linspace(0.0, total_len_m, num_samples)

        mid_lat, mid_lon = float(np.mean(sample_lats)), float(np.mean(sample_lons))
        dsf_candidates = find_candidate_mesh_dsfs(mid_lat, mid_lon, scenery_folders)
        print(f"Searching terrain mesh for RWY {rwy['rwy1_id']}/{rwy['rwy2_id']}...")

        elev_m, used_dsf = extract_elevations_from_dsf_stack(
            dsf_candidates, dsftool_path, sample_lats, sample_lons
        )
        print(f"  Using terrain mesh: {used_dsf}")

        if args.output:
            out_path = Path(args.output)
        else:
            safe_rwy = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}".replace("/", "_")
            out_path = Path(f"{airport['icao']}_RWY_{safe_rwy}_profile.png")

        plot_skybrary_profile(airport, rwy, dist_m, elev_m, out_path)


if __name__ == "__main__":
    main()

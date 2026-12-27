#!/usr/bin/env python3
import argparse
import math
import subprocess
import tempfile
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator

# ==============================================================================
# CONFIGURATION (Ubuntu Linux Defaults)
# ==============================================================================
XPLANE_ROOT = Path("/home/stephan/X-Plane 12")
XPLANE_ASSETS_ROOT = Path("/home/stephan/X-Plane-12-Assets")
XPTOOLS_DIR = Path("/home/stephan/X-Plane-12-Assets/tools/xptools_lin_24-5")

M_TO_FT = 3.280839895


# ==============================================================================
# 1. TOOL & SCENERY PRIORITY RESOLUTION
# ==============================================================================
def find_dsftool(tools_dir: Path) -> Path:
    """Locates the DSFTool binary inside the specified xptools directory."""
    candidates = [
        tools_dir / "DSFTool",
        tools_dir / "tools" / "DSFTool",
    ]
    for c in candidates:
        if c.is_file():
            return c
    for found in tools_dir.rglob("DSFTool"):
        if found.is_file():
            return found
    raise FileNotFoundError(f"DSFTool binary not found inside {tools_dir}")


def resolve_scenery_path(rel_path_str: str, roots: list[Path]) -> Path | None:
    """Resolves a path from scenery_packs.ini across X-Plane root/asset directories."""
    clean_rel = rel_path_str.replace("\\", "/").strip()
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
    folders = []
    seen = set()
    roots = [r for r in (xp_root, assets_root) if r.exists()]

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
                        full_path = resolve_scenery_path(rel_path, roots)
                        if full_path and full_path not in seen:
                            seen.add(full_path)
                            folders.append(full_path)
            break

    # Fallback to Global Airports and Global Scenery across both roots
    for root in roots:
        for sub in ("Global Scenery/Global Airports", "Global Scenery/X-Plane 12 Global Scenery"):
            candidate = (root / sub).resolve()
            if candidate.exists() and candidate not in seen:
                seen.add(candidate)
                folders.append(candidate)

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

    raise ValueError(f"Airport {icao} with land runways not found in X-Plane scenery.")


def select_and_orient_runways(runways: list[dict], rwy_query: str | None) -> list[dict]:
    """Filters runways by user query and orients threshold direction if a single end is given."""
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


def is_known_overlay_package(folder: Path) -> bool:
    """Quickly identifies overlay-only scenery packages without invoking DSFTool."""
    folder_str = str(folder).lower()
    if folder.name == "Global Airports":
        return True
    overlay_markers = ("simheaven", "landmarks", "vfr-objects", "x-world")
    return any(marker in folder_str for marker in overlay_markers)


def find_candidate_dsfs(lat: float, lon: float, scenery_folders: list[Path]) -> list[Path]:
    """Returns all DSF tiles covering (lat, lon) in scenery priority order."""
    rel_dsf = get_dsf_tile_name(lat, lon)
    candidates = []
    for folder in scenery_folders:
        if is_known_overlay_package(folder):
            continue
        candidate = folder / "Earth nav data" / rel_dsf
        if candidate.exists():
            candidates.append(candidate)
    if not candidates:
        raise FileNotFoundError(f"No terrain DSF tile found for {rel_dsf} in scenery folders.")
    return candidates


def parse_raster_data_line(parts: list[str], raster_layers: list[str], tmpdir: Path) -> dict | None:
    """Parses RASTER_DATA lines supporting both key=value (XP12) and positional formats."""
    kv = {}
    positional = []
    for tok in parts[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv[k.strip()] = v.strip()
        else:
            positional.append(tok)

    if kv:
        layer_idx = int(kv.get("layer", positional[0] if positional else 0))
        if layer_idx < len(raster_layers) and raster_layers[layer_idx] != "elevation":
            return None
        file_name = kv.get("file") or (positional[-1] if positional else None)
        if not file_name:
            return None
        return {
            "width": int(kv["width"]),
            "height": int(kv["height"]),
            "bpp": int(kv["bpp"]),
            "flags": int(kv["flags"]),
            "scale": float(kv.get("scale", 1.0)),
            "offset": float(kv.get("offset", 0.0)),
            "file": tmpdir / file_name,
        }

    # Positional fallback: RASTER_DATA <idx> <width> <height> <bpp> <flags> <scale> <offset> <file>
    if len(positional) >= 8:
        layer_idx = int(positional[0])
        if layer_idx < len(raster_layers) and raster_layers[layer_idx] != "elevation":
            return None
        return {
            "width": int(positional[1]),
            "height": int(positional[2]),
            "bpp": int(positional[3]),
            "flags": int(positional[4]),
            "scale": float(positional[5]),
            "offset": float(positional[6]),
            "file": tmpdir / positional[7],
        }
    return None


def try_extract_from_single_dsf(
    dsf_path: Path, dsftool_path: Path, sample_lats: np.ndarray, sample_lons: np.ndarray
) -> np.ndarray | None:
    """Attempts to extract terrain elevations from one DSF; returns None if overlay-only or unreadable."""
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
        if proc.returncode != 0 or not txt_path.exists():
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
                    if len(parts) >= 2:
                        layer_name = parts[-1]
                        raster_layers.append(layer_name)
                elif line.startswith("RASTER_DATA "):
                    parsed = parse_raster_data_line(line.split(), raster_layers, tmpdir_path)
                    if parsed is not None:
                        elev_raster = parsed

        # Case A: Raster DEM elevation layer (standard X-Plane 12 Global Scenery)
        if len(pts_elev) < 10 and elev_raster and elev_raster["file"].exists():
            w, h = elev_raster["width"], elev_raster["height"]
            flags = elev_raster["flags"]
            bpp = elev_raster["bpp"]
            if flags & 4:
                dtype = np.float32
            elif bpp == 2:
                dtype = np.int16 if (flags & 1) else np.uint16
            elif bpp == 4:
                dtype = np.int32 if (flags & 1) else np.uint32
            else:
                dtype = np.int16

            raw = np.fromfile(elev_raster["file"], dtype=dtype).reshape((h, w))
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

        # Case B: TIN mesh vertices with explicit elevations (Ortho4XP / custom airport mesh)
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
    """Iterates down the DSF priority stack, skipping overlay-only DSFs until base mesh is found."""
    if not dsftool_path.exists():
        raise FileNotFoundError(f"DSFTool not found at {dsftool_path}")

    for dsf_path in dsf_candidates:
        elev_m = try_extract_from_single_dsf(dsf_path, dsftool_path, sample_lats, sample_lons)
        if elev_m is not None:
            return elev_m, dsf_path
        print(f"  Skipping non-mesh/overlay DSF: {dsf_path}")

    raise RuntimeError("No terrain mesh or elevation raster found in any matching DSF tile.")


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
    parser.add_argument("icao", help="4-letter airport ICAO code (e.g., LFLJ, EDDC, EDDF)")
    parser.add_argument(
        "runway",
        nargs="?",
        default=None,
        help="Optional runway threshold or pair (e.g., 04, 22, or 04/22). Omit to export all runways.",
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="Optional output PNG path (only used when a single runway is selected).",
    )
    parser.add_argument("--xp-root", type=Path, default=XPLANE_ROOT, help="Path to X-Plane 12 root folder")
    parser.add_argument("--assets-root", type=Path, default=XPLANE_ASSETS_ROOT, help="Path to X-Plane 12 assets folder")
    parser.add_argument("--tools-dir", type=Path, default=XPTOOLS_DIR, help="Path to XPTools directory")
    args = parser.parse_args()

    dsftool_path = find_dsftool(args.tools_dir)
    scenery_folders = get_scenery_folders(args.xp_root, args.assets_root)
    airport = find_airport_runways(args.icao, scenery_folders)
    print(f"Loaded {airport['icao']} ({airport['name']}) from:\n  {airport['source']}")

    target_runways = select_and_orient_runways(airport["runways"], args.runway)

    for rwy in target_runways:
        total_len_m = haversine_m(rwy["lat1"], rwy["lon1"], rwy["lat2"], rwy["lon2"])
        num_samples = max(25, int(total_len_m // 5) + 1)
        sample_lats = np.linspace(rwy["lat1"], rwy["lat2"], num_samples)
        sample_lons = np.linspace(rwy["lon1"], rwy["lon2"], num_samples)
        dist_m = np.linspace(0.0, total_len_m, num_samples)

        mid_lat, mid_lon = float(np.mean(sample_lats)), float(np.mean(sample_lons))
        dsf_candidates = find_candidate_dsfs(mid_lat, mid_lon, scenery_folders)
        print(f"Searching terrain mesh for RWY {rwy['rwy1_id']}/{rwy['rwy2_id']}...")

        elev_m, used_dsf = extract_elevations_from_dsf_stack(
            dsf_candidates, dsftool_path, sample_lats, sample_lons
        )
        print(f"  Sampled elevation from: {used_dsf}")

        if args.output and len(target_runways) == 1:
            out_path = Path(args.output)
        else:
            rwy_tag = f"{rwy['rwy1_id']}_{rwy['rwy2_id']}".replace("/", "_")
            out_path = Path(f"{airport['icao']}_RWY_{rwy_tag}_profile.png")

        plot_skybrary_profile(airport, rwy, dist_m, elev_m, out_path)


if __name__ == "__main__":
    main()

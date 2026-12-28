#!/usr/bin/env python3
"""Publish landing profile PNGs and destination-airport metadata for the web app."""

import csv
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

SCRIPT_DIR = Path(__file__).resolve().parent
LANDINGS_DIRECTORY = SCRIPT_DIR / "landings"
WEBAPP_DATA_DIRECTORY = SCRIPT_DIR.parents[1] / "webapp" / "data"
FLIGHT_LOG_PATH = WEBAPP_DATA_DIRECTORY / "FlightLog1.0.csv"
WEBAPP_LANDINGS_DIRECTORY = WEBAPP_DATA_DIRECTORY / "landings"
MANIFEST_PATH = WEBAPP_LANDINGS_DIRECTORY / "manifest.json"
ICAO_PATTERN = re.compile(r"^[A-Z0-9]{4}$")
RUNWAY_DIRECTION_PATTERN = re.compile(r"^(?:0[1-9]|[12][0-9]|3[0-6])[LCR]?$")
RUNWAY_PATTERN = re.compile(r"_RWY_([A-Z0-9-]+)_flight_profile\.png$", re.IGNORECASE)


def load_destination_counts():
    if not FLIGHT_LOG_PATH.is_file():
        raise OSError(f"Flight log is missing or unreadable: {FLIGHT_LOG_PATH}")

    counts = {}
    with FLIGHT_LOG_PATH.open(newline="", encoding="utf-8-sig") as flight_log:
        reader = csv.DictReader(flight_log)
        if reader.fieldnames is None or "Arrival ICAO" not in reader.fieldnames:
            raise ValueError(f"Flight log is missing the Arrival ICAO column: {FLIGHT_LOG_PATH}")
        for row in reader:
            code = (row.get("Arrival ICAO") or "").strip().upper()
            if ICAO_PATTERN.fullmatch(code):
                counts[code] = counts.get(code, 0) + 1
    return counts


def load_runway_directions(source_directory, icao):
    directions = set()
    for source in sorted(
        source_directory.glob(f"{icao}_RWY_*_profile.csv"),
        key=lambda path: path.name.casefold(),
    ):
        with source.open(newline="", encoding="utf-8-sig") as runway_profile:
            reader = csv.DictReader(runway_profile)
            if reader.fieldnames is None or not {"icao", "runway"}.issubset(reader.fieldnames):
                raise ValueError(f"Runway profile is missing required columns: {source}")
            row = next(reader, None)
            if row is None:
                raise ValueError(f"Runway profile contains no data rows: {source}")

        profile_icao = (row.get("icao") or "").strip().upper()
        runway_pair = (row.get("runway") or "").strip().upper()
        directions_in_pair = runway_pair.split("/")
        if profile_icao != icao or len(directions_in_pair) != 2 or any(
            not RUNWAY_DIRECTION_PATTERN.fullmatch(direction)
            for direction in directions_in_pair
        ):
            raise ValueError(f"Runway profile contains invalid runway data: {source}")
        directions.update(directions_in_pair)

    return sorted(directions, key=lambda direction: (int(direction[:2]), direction[2:]))


def publish_profiles(destination_counts):
    airports = []
    WEBAPP_LANDINGS_DIRECTORY.mkdir(parents=True, exist_ok=True)

    for icao, flight_count in sorted(destination_counts.items()):
        source_directory = LANDINGS_DIRECTORY / icao
        runways = load_runway_directions(source_directory, icao) if source_directory.is_dir() else []
        profiles = []
        if source_directory.is_dir():
            output_directory = WEBAPP_LANDINGS_DIRECTORY / icao
            output_directory.mkdir(parents=True, exist_ok=True)
            for source in sorted(source_directory.iterdir(), key=lambda path: path.name.casefold()):
                if (
                    not source.is_file()
                    or source.suffix.lower() != ".png"
                    or not source.name.endswith("_flight_profile.png")
                ):
                    continue
                runway_match = RUNWAY_PATTERN.search(source.name)
                if runway_match is None:
                    continue
                destination = output_directory / source.name
                shutil.copy2(source, destination)
                relative_path = (Path("data") / "landings" / icao / source.name).as_posix()
                profile = {
                    "src": quote(relative_path, safe="/"),
                    "name": source.name,
                    "runway": runway_match.group(1).upper(),
                    "version": str(source.stat().st_mtime_ns),
                }
                data_source = source.with_name(
                    f"{source.name.removesuffix('_flight_profile.png')}_landing_data.json"
                )
                if data_source.is_file():
                    data_destination = output_directory / data_source.name
                    shutil.copy2(data_source, data_destination)
                    data_relative_path = (
                        Path("data") / "landings" / icao / data_source.name
                    ).as_posix()
                    profile["dataSrc"] = quote(data_relative_path, safe="/")
                    profile["dataVersion"] = str(data_source.stat().st_mtime_ns)
                profiles.append(profile)
        airports.append(
            {
                "icao": icao,
                "flightCount": flight_count,
                "runways": runways,
                "profiles": profiles,
            }
        )

    manifest = {"version": 3, "airports": airports}
    temporary_path = MANIFEST_PATH.with_name(f".{MANIFEST_PATH.name}.{os.getpid()}.tmp")
    try:
        with temporary_path.open("w", encoding="utf-8") as manifest_file:
            json.dump(manifest, manifest_file, ensure_ascii=False, indent=2)
            manifest_file.write("\n")
        os.replace(temporary_path, MANIFEST_PATH)
    finally:
        temporary_path.unlink(missing_ok=True)
    return sum(len(airport["profiles"]) for airport in airports)


def main():
    destination_counts = load_destination_counts()
    profile_count = publish_profiles(destination_counts)
    print(
        f"Published {profile_count} landing profiles for {len(destination_counts)} "
        f"destination airports to {WEBAPP_LANDINGS_DIRECTORY}"
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, csv.Error) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1) from error

#!/usr/bin/env python3
"""Publish the flight folders available to the web app."""

import json
import os
import re
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
FLIGHT_DIRECTORY = SCRIPT_DIR / "flights"
FLIGHT_FOLDERS_DESTINATION = (
    SCRIPT_DIR.parents[1] / "webapp" / "data" / "flight-folders.json"
)
FLIGHT_NAME_PATTERN = re.compile(
    r"^\d{8}_\d{4}_[A-Za-z0-9_-]+_[A-Za-z0-9_-]+_[A-Za-z0-9_-]+$"
)


def main():
    folders = (
        sorted(
            folder.name
            for folder in FLIGHT_DIRECTORY.iterdir()
            if folder.is_dir() and FLIGHT_NAME_PATTERN.fullmatch(folder.name)
        )
        if FLIGHT_DIRECTORY.is_dir()
        else []
    )
    temporary_path = FLIGHT_FOLDERS_DESTINATION.with_name(
        f".{FLIGHT_FOLDERS_DESTINATION.name}.{os.getpid()}.tmp"
    )
    try:
        with temporary_path.open("w", encoding="utf-8") as manifest_file:
            json.dump({"version": 1, "folders": folders}, manifest_file, indent=2)
            manifest_file.write("\n")
        os.replace(temporary_path, FLIGHT_FOLDERS_DESTINATION)
    finally:
        temporary_path.unlink(missing_ok=True)

    print(f"Published {len(folders)} flight folders to {FLIGHT_FOLDERS_DESTINATION}")


if __name__ == "__main__":
    main()

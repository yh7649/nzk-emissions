"""Download the open map layers the spatial step needs, and check each against its SHA-256.

Every file is listed once in ``gcam_kaist_spatial_sources.csv`` with its URL, its path under
``data/raw/spatial/`` and its SHA-256, so a fresh workspace fetches the same bytes. A file whose
checksum moved is reported instead of being used silently as if it were the recorded one.

Reads: ``reference/gcam_kaist_spatial_sources.csv`` (packaged, edited by hand) and the URLs in it.
Writes: the map layers under ``data/raw/spatial/`` (``make inputs``), read by ``districts.py``,
``surrogates.py`` and ``facilities.py`` through ``source_path``.
Decisions: none
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import pandas as pd
import requests

from nzk_emissions.config.paths import REFERENCE_DIR, SPATIAL_RAW_DIR

SOURCES_FILENAME = "gcam_kaist_spatial_sources.csv"
SOURCE_COLUMNS = (
    "file_id",
    "provider",
    "path",
    "url",
    "sha256",
    "license",
    "citation",
    "data_version",
    "note",
)


class SpatialSourceError(ValueError):
    """Raised when a source file is missing or does not match its recorded checksum."""


def load_sources(reference_dir: Path = REFERENCE_DIR) -> pd.DataFrame:
    frame = pd.read_csv(reference_dir / SOURCES_FILENAME, dtype=str, keep_default_na=False)
    missing = sorted(set(SOURCE_COLUMNS) - set(frame.columns))
    if missing:
        raise SpatialSourceError(f"{SOURCES_FILENAME} is missing columns {missing}")
    if frame["file_id"].duplicated().any():
        raise SpatialSourceError(f"{SOURCES_FILENAME} repeats a file_id")
    return frame


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def source_path(sources: pd.DataFrame, file_id: str, raw_dir: Path = SPATIAL_RAW_DIR) -> Path:
    """The local path of one source file, by its ``file_id``. Fails if it was never fetched."""
    rows = sources.loc[sources["file_id"] == file_id, "path"]
    if rows.empty:
        raise SpatialSourceError(f"unknown spatial source file {file_id}")
    path = raw_dir / rows.iloc[0]
    if not path.exists():
        raise SpatialSourceError(f"{path} is missing; run `make inputs`.")
    return path


def fetch(sources: pd.DataFrame, raw_dir: Path = SPATIAL_RAW_DIR) -> list[str]:
    """Download missing files and report any whose checksum moved."""
    notes: list[str] = []
    for row in sources.itertuples(index=False):
        target = raw_dir / row.path
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            # Download to a .part file and rename at the end, so a broken download never
            # leaves a truncated file that looks complete.
            partial = target.with_suffix(target.suffix + ".part")
            with requests.get(row.url, stream=True, timeout=120) as response:
                response.raise_for_status()
                with partial.open("wb") as handle:
                    # iter_content undoes any gzip transfer encoding, but response.raw would not.
                    for chunk in response.iter_content(chunk_size=1 << 20):
                        handle.write(chunk)
            partial.rename(target)
            notes.append(f"downloaded {row.path}")
        # A blank sha256 cell means the checksum is not recorded yet, so there is nothing to compare.
        digest = sha256(target)
        if row.sha256 and digest != row.sha256:
            notes.append(f"checksum differs for {row.path}: {digest}")
    return notes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="download missing files")
    parser.add_argument("--raw-dir", type=Path, default=SPATIAL_RAW_DIR)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    sources = load_sources()
    if args.fetch:
        for note in fetch(sources, args.raw_dir):
            print(note)
        return
    for row in sources.itertuples(index=False):
        present = (args.raw_dir / row.path).exists()
        print(f"{'ok' if present else 'MISSING':8} {row.path}")


if __name__ == "__main__":
    main()

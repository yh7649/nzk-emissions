"""Fetch the raw inputs the pipeline needs, with their recorded checksums.

Most map layers download from their publishers (nzk_emissions.spatial.sources). The files
listed in gcam_kaist_input_files.csv are the other raw inputs: the CAPSS district
spreadsheets, which their publishers serve again and `make inputs` downloads from there, and
the OpenStreetMap extract, which Geofabrik only serves as a latest copy that changes daily,
so this project mirrors it as an asset of a GitHub release. `make inputs` fetches these,
then the open layers.

The release location defaults to RELEASE_URL. Point it elsewhere with
NZK_EMISSIONS_INPUTS_URL (or `make inputs INPUTS_URL=...`), which may also be a local
folder holding the files. `--release-dir DIR` does the reverse: it copies the mirrored files from
the workspace into DIR, checksummed, ready to upload as release assets.

A table may say how each file is available (`availability`). It is `release` (mirrored),
`source` (its source serves it again, and it is recorded by URL and checksum only and
downloaded from `source_url`) or `private` (kept off every release and held outside the
repository, recorded by checksum so a copy can be checked). Without the column, a row with a
release asset is `release` and one without is `source`. Every download is checked against the
recorded SHA-256. A download that differs is never kept, and it stops the fetch only for a
required file.

Reads: ``reference/gcam_kaist_input_files.csv`` and ``reference/gcam_kaist_spatial_sources.csv``
(packaged), and the release (``RELEASE_URL`` or ``NZK_EMISSIONS_INPUTS_URL``) or each file's
``source_url``.
Writes: the raw files under ``data/raw/`` (read by ``factors/``, ``spatial/`` and
``gcam_nonco2/``), and with ``--release-dir`` copies for upload to a release.
Decisions: none
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil

import pandas as pd
import requests

from nzk_emissions.config.paths import RAW_DIR, REFERENCE_DIR
from nzk_emissions.spatial.sources import load_sources, sha256

# The packaged table of raw input files, one row per file, with its SHA-256.
INPUT_FILES_FILENAME = "gcam_kaist_input_files.csv"
INPUT_FILE_COLUMNS = (
    "file_id",
    "path",
    "sha256",
    "release_asset",
    "required",
    "needed_by",
    "source_url",
    "license",
    "note",
)
# The GitHub release that mirrors the files their publishers do not serve again unchanged.
RELEASE_TAG = "inputs-v1"
RELEASE_URL = f"https://github.com/yh7649/nzk-emissions/releases/download/{RELEASE_TAG}"
RELEASE_ENV = "NZK_EMISSIONS_INPUTS_URL"
# release: mirrored on the release; source: fetched from its publisher; private: never published.
AVAILABILITY = {"release", "source", "private"}


class InputFileError(ValueError):
    """Raised when the input-file table is inconsistent or a required file cannot be had."""


def with_availability(files: pd.DataFrame) -> pd.DataFrame:
    """The table with its availability column, inferred from release_asset when absent."""
    if "availability" in files.columns:
        return files
    return files.assign(
        availability=files["release_asset"].map(lambda a: "release" if a else "source")
    )


def load_input_files(
    reference_dir: Path = REFERENCE_DIR, filename: str = INPUT_FILES_FILENAME
) -> pd.DataFrame:
    """The input-file table, checked: unique ids, valid flags, and agreement with the map table."""
    frame = pd.read_csv(reference_dir / filename, dtype=str, keep_default_na=False)
    missing = sorted(set(INPUT_FILE_COLUMNS) - set(frame.columns))
    if missing:
        raise InputFileError(f"{filename} is missing columns {missing}")
    assets = frame.loc[frame["release_asset"] != "", "release_asset"]
    if frame["file_id"].duplicated().any() or assets.duplicated().any():
        raise InputFileError(f"{filename} repeats a file_id or release asset")
    if not frame["required"].isin(["true", "false"]).all():
        raise InputFileError(f"{filename}: required must be true or false")
    frame = with_availability(frame)
    if not frame["availability"].isin(AVAILABILITY).all():
        raise InputFileError(f"{filename}: availability must be one of {sorted(AVAILABILITY)}")
    if ((frame["availability"] == "release") != (frame["release_asset"] != "")).any():
        raise InputFileError(f"{filename}: only a release row names a release asset")
    # A mirrored map layer must be the very file the spatial source table records.
    spatial = load_sources(reference_dir).set_index("file_id")
    for row in frame.itertuples(index=False):
        if row.path.startswith("spatial/"):
            if row.file_id not in spatial.index:
                raise InputFileError(f"{row.file_id} is not in the spatial source table")
            source = spatial.loc[row.file_id]
            if f"spatial/{source['path']}" != row.path or source["sha256"] != row.sha256:
                raise InputFileError(f"{row.file_id} disagrees with the spatial source table")
    return frame


def _is_url(location: str) -> bool:
    """Whether a location is a web address rather than a local folder."""
    return location.startswith(("http://", "https://"))


def _origin(row: object, location: str) -> str:
    """Where a file is fetched from: its source for a ``source`` row, else the release."""
    if row.availability == "source":
        return row.source_url
    if _is_url(location):
        return f"{location.rstrip('/')}/{row.release_asset}"
    return str(Path(location).expanduser() / row.release_asset)


def _download(origin: str, partial: Path) -> None:
    """Save a URL, or copy a local file, to ``partial``."""
    if _is_url(origin):
        with requests.get(origin, stream=True, timeout=120) as reply:
            reply.raise_for_status()
            with partial.open("wb") as handle:
                for chunk in reply.iter_content(chunk_size=1 << 20):
                    handle.write(chunk)
    else:
        shutil.copyfile(Path(origin).expanduser(), partial)


def fetch(
    files: pd.DataFrame,
    *,
    raw_dir: Path = RAW_DIR,
    location: str = RELEASE_URL,
) -> list[str]:
    """Fetch every missing file, verify it, and raise if a required one is unavailable.

    A ``release`` row comes from ``location`` (the release URL or a local folder), a
    ``source`` row from its ``source_url``. An optional file that cannot be had, or whose
    download has another checksum (a publisher may replace a file), is a note, not a failure.
    """
    notes: list[str] = []
    failures: list[str] = []
    for row in with_availability(files).itertuples(index=False):
        target = raw_dir / row.path
        problems = failures if row.required == "true" else notes
        # A file already on disk is never overwritten: a different copy is reported, not
        # replaced, so a user can build from their own copy on purpose.
        if target.exists():
            if sha256(target) != row.sha256:
                notes.append(
                    f"{row.path} differs from the recorded copy; delete it to fetch the "
                    "recorded one, or keep it to build from your own copy"
                )
            continue
        if row.availability == "private":
            problems.append(
                f"{row.path}: private, kept off every release; put your own copy at this path "
                f"(checked against SHA-256 {row.sha256[:12]}…)"
            )
            continue
        origin = _origin(row, location)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Download to a ``.part`` file and rename it only once its checksum matches, so a broken
        # or changed download never sits where the build would read it.
        partial = target.with_name(target.name + ".part")
        try:
            _download(origin, partial)
        except (requests.RequestException, OSError) as error:
            partial.unlink(missing_ok=True)
            hint = f"Download it from {row.source_url} and save it as {target}"
            if row.availability == "release":
                # A file is mirrored on the release because its publisher serves a changing one.
                hint += (
                    "; the publisher's current file may differ from the recorded one "
                    f"(SHA-256 {row.sha256[:12]}…), and the build would then run on other data"
                )
            problems.append(f"{row.path}: could not fetch {origin} ({error}). {hint}.")
            continue
        digest = sha256(partial)
        if digest != row.sha256:
            partial.unlink()
            problems.append(f"{row.path}: fetched file has checksum {digest}, not {row.sha256}")
            continue
        partial.rename(target)
        notes.append(f"fetched {row.path}")
    if failures:
        raise InputFileError("\n".join(failures))
    return notes


def package(files: pd.DataFrame, destination: Path, raw_dir: Path = RAW_DIR) -> list[Path]:
    """Copy the workspace's copies into one folder for upload as release assets."""
    destination.mkdir(parents=True, exist_ok=True)
    written = []
    files = with_availability(files)
    for row in files.loc[files["availability"] == "release"].itertuples(index=False):
        source = raw_dir / row.path
        if not source.exists():
            raise InputFileError(f"{source} is missing, so it cannot be packaged")
        if sha256(source) != row.sha256:
            raise InputFileError(f"{source} does not match its recorded checksum")
        shutil.copyfile(source, destination / row.release_asset)
        written.append(destination / row.release_asset)
    return written


def build_parser() -> argparse.ArgumentParser:
    """The options of ``make inputs`` (``--fetch``), ``make release-inputs`` and ``make validate``."""
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--fetch", action="store_true", help="fetch missing files")
    action.add_argument("--release-dir", type=Path, help="copy the files here for a release")
    action.add_argument("--validate-only", action="store_true", help="only check the table")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--release-url", help="release URL or local folder holding the files")
    return parser


def release_url() -> str:
    """Where the mirrored files are fetched from: the environment variable, else the release."""
    return os.environ.get(RELEASE_ENV) or RELEASE_URL


def main(argv: list[str] | None = None) -> None:
    """Fetch, package or check the input files; with no action, list which are on disk."""
    args = build_parser().parse_args(argv)
    files = load_input_files()
    if args.validate_only:
        print(f"{INPUT_FILES_FILENAME}: {len(files)} files, consistent with the spatial sources")
        return
    try:
        if args.fetch:
            location = args.release_url or release_url()
            for note in fetch(files, raw_dir=args.raw_dir, location=location):
                print(note)
            return
        if args.release_dir:
            for path in package(files, args.release_dir, args.raw_dir):
                print(f"packaged {path}")
            print(f"Upload these as assets of the GitHub release tagged {RELEASE_TAG}.")
            return
    except InputFileError as error:
        raise SystemExit(f"error: {error}") from error
    for row in files.itertuples(index=False):
        target = args.raw_dir / row.path
        state = "ok" if target.exists() else "MISSING" if row.required == "true" else "optional"
        print(f"{state:8} {row.path}")


if __name__ == "__main__":
    main()

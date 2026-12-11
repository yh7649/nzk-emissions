from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import pytest

from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.run.input_files import (
    InputFileError,
    fetch,
    load_input_files,
    package,
)


def _table(**files: tuple[bytes, bool]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "file_id": name,
                "path": f"capss/{name}.xlsx",
                "sha256": hashlib.sha256(content).hexdigest(),
                "release_asset": f"{name}.xlsx",
                "required": "true" if required else "false",
                "source_url": f"https://example.org/{name}",
            }
            for name, (content, required) in files.items()
        ]
    )


def test_packaged_table_is_consistent_with_the_spatial_sources() -> None:
    files = load_input_files()
    assert {"capss_2021", "osm_korea"} <= set(files["file_id"])


def test_capss_downloads_from_its_publisher_and_only_the_osm_extract_is_mirrored() -> None:
    files = load_input_files().set_index("file_id")
    editions = pd.read_csv(REFERENCE_DIR / "capss_editions.csv", dtype=str).set_index("file")
    for file_id in ("capss_2021", "capss_2015"):
        row = files.loc[file_id]
        edition = editions.loc[Path(row["path"]).name]
        assert row["availability"] == "source" and row["release_asset"] == ""
        assert (row["source_url"], row["sha256"]) == (edition["download_url"], edition["sha256"])
    assert files.index[files["availability"] == "release"].tolist() == ["osm_korea"]


def test_fetch_copies_and_verifies_files_from_a_folder(tmp_path: Path) -> None:
    release = tmp_path / "release"
    release.mkdir()
    (release / "a.xlsx").write_bytes(b"alpha")
    files = _table(a=(b"alpha", True), b=(b"beta", False))
    raw = tmp_path / "raw"
    notes = fetch(files, raw_dir=raw, location=str(release))
    assert (raw / "capss/a.xlsx").read_bytes() == b"alpha"
    assert any("fetched capss/a.xlsx" in note for note in notes)
    assert any("https://example.org/b" in note for note in notes)  # optional: a note only

    (raw / "capss/a.xlsx").write_bytes(b"changed")
    notes = fetch(files.iloc[:1], raw_dir=raw, location=str(release))
    assert "differs from the recorded copy" in notes[0]


def test_fetch_fails_on_a_missing_or_corrupt_required_file(tmp_path: Path) -> None:
    release = tmp_path / "release"
    release.mkdir()
    with pytest.raises(InputFileError, match="https://example.org/a"):
        fetch(_table(a=(b"alpha", True)), raw_dir=tmp_path / "raw", location=str(release))
    (release / "a.xlsx").write_bytes(b"tampered")
    with pytest.raises(InputFileError, match="checksum"):
        fetch(_table(a=(b"alpha", True)), raw_dir=tmp_path / "raw", location=str(release))
    assert not (tmp_path / "raw/capss/a.xlsx").exists()


def test_package_collects_release_assets(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "capss").mkdir(parents=True)
    (raw / "capss/a.xlsx").write_bytes(b"alpha")
    written = package(_table(a=(b"alpha", True)), tmp_path / "dist", raw)
    assert [path.name for path in written] == ["a.xlsx"]
    (raw / "capss/a.xlsx").write_bytes(b"other")
    with pytest.raises(InputFileError, match="checksum"):
        package(_table(a=(b"alpha", True)), tmp_path / "dist", raw)


def test_a_source_file_comes_from_its_source_and_is_never_packaged(tmp_path: Path) -> None:
    publisher = tmp_path / "publisher"
    publisher.mkdir()
    (publisher / "a.xlsx").write_bytes(b"alpha")
    files = _table(a=(b"alpha", True)).assign(
        availability="source", release_asset="", source_url=str(publisher / "a.xlsx")
    )
    raw = tmp_path / "raw"
    # The release folder does not hold it: a source row never looks there.
    notes = fetch(files, raw_dir=raw, location=str(tmp_path / "release"))
    assert notes == ["fetched capss/a.xlsx"]
    assert (raw / "capss/a.xlsx").read_bytes() == b"alpha"
    assert package(files, tmp_path / "dist", raw) == []

    # The publisher replaced the file, so it is never kept. A required file stops, and an optional one is noted.
    (raw / "capss/a.xlsx").unlink()
    (publisher / "a.xlsx").write_bytes(b"replaced")
    with pytest.raises(InputFileError, match="checksum"):
        fetch(files, raw_dir=raw, location=str(tmp_path / "release"))
    notes = fetch(files.assign(required="false"), raw_dir=raw, location=str(tmp_path / "release"))
    assert len(notes) == 1 and "checksum" in notes[0]
    assert not (raw / "capss/a.xlsx").exists()


def test_a_source_file_is_downloaded_from_its_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = []

    class Reply:
        def __enter__(self) -> Reply:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int) -> list[bytes]:
            return [b"alp", b"ha"]

    def get(url: str, **kwargs: object) -> Reply:
        requested.append(url)
        return Reply()

    monkeypatch.setattr("nzk_emissions.run.input_files.requests.get", get)
    url = "https://example.org/download.do?fileId=1"
    files = _table(a=(b"alpha", True)).assign(
        availability="source", release_asset="", source_url=url
    )
    notes = fetch(files, raw_dir=tmp_path / "raw", location="https://example.org/release")
    assert requested == [url]
    assert notes == ["fetched capss/a.xlsx"]
    assert (tmp_path / "raw/capss/a.xlsx").read_bytes() == b"alpha"


def test_a_private_file_is_never_fetched_or_packaged(tmp_path: Path) -> None:
    files = _table(a=(b"alpha", False)).assign(availability="private", release_asset="")
    notes = fetch(files, raw_dir=tmp_path / "raw", location=str(tmp_path / "release"))
    assert len(notes) == 1 and "private" in notes[0] and "own copy" in notes[0]
    assert package(files, tmp_path / "dist", tmp_path / "raw") == []

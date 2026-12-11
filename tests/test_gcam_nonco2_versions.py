"""The released versions of the files (versions.py)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from nzk_emissions.gcam_nonco2 import gcam_emission_objects
from nzk_emissions.gcam_nonco2 import versions as nonco2_versions


def _version_table(tmp_path: Path, rows: list[dict[str, str]]) -> Path:
    pd.DataFrame(rows, columns=list(nonco2_versions.VERSION_COLUMNS)).to_csv(
        tmp_path / nonco2_versions.VERSIONS_FILENAME, index=False
    )
    return tmp_path


def _version(version: str, day: str, core: str, pm: str, variant: str = "kepco") -> dict[str, str]:
    return {
        "version": version,
        "variant": variant,
        "date": day,
        "review_state": "draft",
        "core_sha256": core,
        "extension_sha256": pm,
        "changes": "",
    }


def test_the_packaged_version_table_loads() -> None:
    versions = nonco2_versions.load_versions()
    assert nonco2_versions.VERSION_PATTERN.fullmatch(versions["version"].iloc[-1])


def test_a_build_takes_the_version_its_content_matches_and_no_other(tmp_path: Path) -> None:
    versions = nonco2_versions.load_versions(
        _version_table(
            tmp_path,
            [
                _version("0.1.0", "2026-11-11", "a", "b"),
                _version("0.2.0", "2026-12-01", "c", "b"),
            ],
        )
    )
    old = nonco2_versions.match_version(versions, "a", "b", variant="kepco")
    assert (old["version"], old["date"], old["released"]) == ("0.1.0", "2026-11-11", True)
    new = nonco2_versions.match_version(versions, "c", "d", variant="kepco")
    assert new["version"] == "0.2.0+unreleased"
    assert not new["released"]
    assert new["date"] is None


@pytest.mark.parametrize(
    "rows",
    [
        [_version("0.2.0", "2026-11-11", "a", "b"), _version("0.1.0", "2026-11-12", "c", "d")],
        [_version("0.1.0", "2026-11-12", "a", "b"), _version("0.2.0", "2026-11-11", "c", "d")],
        [_version("0.1.0", "2026-11-11", "a", "b"), _version("0.2.0", "2026-11-12", "a", "b")],
        [_version("v1", "2026-11-11", "a", "b")],
        # a variant twice in one version, an unknown variant, the variants out of order
        [_version("0.1.0", "2026-11-11", "a", "b"), _version("0.1.0", "2026-11-11", "c", "d")],
        [_version("0.1.0", "2026-11-11", "a", "b", "capss")],
        [
            _version("0.2.0", "2026-11-12", "a", "b"),
            _version("0.1.0", "2026-11-11", "c", "d", "capss_only"),
        ],
        # a variant back to an older version's content, a release leaving out a variant
        [
            _version("0.1.0", "2026-11-11", "a", "b"),
            _version("0.2.0", "2026-11-12", "c", "d"),
            _version("0.3.0", "2026-11-13", "a", "b"),
        ],
        [
            _version("0.1.0", "2026-11-11", "a", "b"),
            _version("0.1.0", "2026-11-11", "c", "d", "capss_only"),
            _version("0.2.0", "2026-11-12", "e", "f"),
        ],
        # a release that changes neither variant
        [
            _version("0.1.0", "2026-11-11", "a", "b"),
            _version("0.1.0", "2026-11-11", "c", "d", "capss_only"),
            _version("0.2.0", "2026-11-12", "a", "b"),
            _version("0.2.0", "2026-11-12", "c", "d", "capss_only"),
        ],
    ],
)
def test_the_version_table_must_increase_and_name_distinct_content(
    tmp_path: Path, rows: list[dict[str, str]]
) -> None:
    with pytest.raises(gcam_emission_objects.NonCO2FilesError):
        nonco2_versions.load_versions(_version_table(tmp_path, rows))


def test_a_release_that_changes_one_variant_records_the_other_unchanged(
    tmp_path: Path,
) -> None:
    # A KEPCO factor moves only the kepco bodies: capss_only repeats its hashes in 0.7.0.
    versions = nonco2_versions.load_versions(
        _version_table(
            tmp_path,
            [
                _version("0.5.0", "2026-11-12", "k5", "p5"),
                _version("0.6.0", "2026-11-13", "k6", "p6"),
                _version("0.6.0", "2026-11-13", "c6", "q6", "capss_only"),
                _version("0.7.0", "2026-11-14", "k7", "p6"),
                _version("0.7.0", "2026-11-14", "c6", "q6", "capss_only"),
            ],
        )
    )
    unchanged = nonco2_versions.match_version(versions, "c6", "q6", variant="capss_only")
    assert (unchanged["version"], unchanged["released"]) == ("0.7.0", True)
    changed = nonco2_versions.match_version(versions, "k7", "p6", variant="kepco")
    assert (changed["version"], changed["released"]) == ("0.7.0", True)
    older = nonco2_versions.match_version(versions, "k6", "p6", variant="kepco")
    assert (older["version"], older["released"]) == ("0.6.0", True)


def test_both_variants_of_a_version_share_its_number_and_match_their_own_rows(
    tmp_path: Path,
) -> None:
    versions = nonco2_versions.load_versions(
        _version_table(
            tmp_path,
            [
                # capss_only is first released with 0.2.0, as with 0.6.0 in the packaged table
                _version("0.1.0", "2026-11-11", "a", "b"),
                _version("0.2.0", "2026-12-01", "e", "f"),
                _version("0.2.0", "2026-12-01", "c", "d", "capss_only"),
            ],
        )
    )
    own = nonco2_versions.match_version(versions, "c", "d", variant="capss_only")
    assert (own["version"], own["variant"], own["released"]) == ("0.2.0", "capss_only", True)
    # The other variant's content is no release of this one.
    other = nonco2_versions.match_version(versions, "c", "d", variant="kepco")
    assert (other["version"], other["variant"], other["released"]) == (
        "0.2.0+unreleased",
        "kepco",
        False,
    )
    newer = nonco2_versions.match_version(versions, "e", "f", variant="capss_only")
    assert newer["version"] == "0.2.0+unreleased"
    assert "capss_only" in newer["review_state"]
    # A variant with no row yet is labeled after the latest version.
    first = nonco2_versions.match_version(versions.iloc[:1], "c", "d", variant="capss_only")
    assert (first["version"], first["released"]) == ("0.1.0+unreleased", False)
    with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="unknown variant"):
        nonco2_versions.match_version(versions, "a", "b", variant="capss")


def test_the_package_version_is_the_released_one() -> None:
    import tomllib

    import nzk_emissions

    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    assert nzk_emissions.__version__ == tomllib.loads(pyproject.read_text())["project"]["version"]

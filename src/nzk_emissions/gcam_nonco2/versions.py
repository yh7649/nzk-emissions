"""Names the version of a build's XML files by matching their content to the released versions.

``gcam_kaist_nonco2_versions.csv`` has one row per released version and variant of the two XML
files, with the SHA-256 of each file's body (everything after the header comment). A build whose
bodies match a row of its variant carries that version. Any other build is labeled
"<latest>+unreleased". Both variants of a release share its number.

Reads: ``gcam_kaist_nonco2_versions.csv`` (packaged, ``reference/``, with one row per variant
added by hand at each release) and the code's own version and commit (``run/provenance.py``).
Writes: nothing. It returns the version record to ``cli`` (into the XML headers and the metadata)
and to ``run_check/`` (which version a run loaded), and the line the headers print
(``version_note``).
Decisions: none
"""

from __future__ import annotations

from datetime import date
import hashlib
from pathlib import Path
import re

import pandas as pd

from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.gcam_nonco2.gcam_emission_objects import NonCO2FilesError
from nzk_emissions.gcam_nonco2.settings import DEFAULT_VARIANT, VARIANTS, variant_of
from nzk_emissions.run import provenance

VERSIONS_FILENAME = "gcam_kaist_nonco2_versions.csv"
VERSION_COLUMNS = (
    "version",
    "variant",
    "date",
    "review_state",
    "core_sha256",
    "extension_sha256",
    "changes",
)
VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+")
UNRELEASED = "+unreleased"


def _version_key(version: str) -> tuple[int, ...]:
    """``0.10.1`` as (0, 10, 1), so versions sort as numbers, not as text."""
    return tuple(int(part) for part in version.split("."))


def load_versions(reference_dir: Path = REFERENCE_DIR) -> pd.DataFrame:
    """The released versions of the XML files, oldest first, checked for order and form.

    One row per version and variant: the variants of one release share its number and sit
    together, so versions and dates never decrease down the table and increase within a
    variant. What each release must record: ``_check_release_content``.
    """
    versions = pd.read_csv(reference_dir / VERSIONS_FILENAME, dtype=str, keep_default_na=False)
    missing = set(VERSION_COLUMNS) - set(versions.columns)
    if missing:
        raise NonCO2FilesError(f"{VERSIONS_FILENAME} lacks columns {sorted(missing)}")
    if versions.empty:
        raise NonCO2FilesError(f"{VERSIONS_FILENAME} has no versions")
    bad = [v for v in versions["version"] if not VERSION_PATTERN.fullmatch(v)]
    if bad:
        raise NonCO2FilesError(
            f"{VERSIONS_FILENAME}: versions must be MAJOR.MINOR.PATCH, not {bad}"
        )
    unknown = sorted(set(versions["variant"]) - set(VARIANTS))
    if unknown:
        raise NonCO2FilesError(
            f"{VERSIONS_FILENAME}: variants must be one of {sorted(VARIANTS)}, not {unknown}"
        )
    keys = [_version_key(v) for v in versions["version"]]
    dates = [date.fromisoformat(d) for d in versions["date"]]
    if any(b < a for a, b in zip(keys, keys[1:])) or any(b < a for a, b in zip(dates, dates[1:])):
        raise NonCO2FilesError(
            f"{VERSIONS_FILENAME}: versions and dates must not decrease down the table"
        )
    if versions.duplicated(["version", "variant"]).any():
        raise NonCO2FilesError(f"{VERSIONS_FILENAME}: a version records a variant twice")
    _check_release_content(versions)
    return versions


def _check_release_content(versions: pd.DataFrame) -> None:
    """Each release records every variant already released and changes at least one of them.

    A release can change one variant and leave the other as it was (a KEPCO factor moves only
    the ``kepco`` bodies, since ``capss_only`` reads no KEPCO factor): the unchanged variant
    still gets a row, repeating its previous hashes, so the release's number labels its build
    too (``match_version`` takes the latest row). A variant may repeat only its previous row:
    content going back to an older version's is refused, as is a release that changes nothing.
    """
    content = versions["core_sha256"] + versions["extension_sha256"]
    previous: dict[str, str] = {}
    earlier: dict[str, set[str]] = {}
    for version, rows in versions.groupby("version", sort=False):
        missing = sorted(set(previous) - set(rows["variant"]))
        if missing:
            raise NonCO2FilesError(
                f"{VERSIONS_FILENAME}: {version} has no row for {missing}, released before it; "
                "record each variant in every release, with its previous hashes if unchanged"
            )
        unchanged = 0
        for variant, digest in zip(rows["variant"], content.loc[rows.index]):
            if digest == previous.get(variant):
                unchanged += 1
            elif digest in earlier.setdefault(variant, set()):
                raise NonCO2FilesError(
                    f"{VERSIONS_FILENAME}: the {variant} row of {version} records the content "
                    "of an older version"
                )
            earlier[variant].add(digest)
            previous[variant] = digest
        if unchanged == len(rows):
            raise NonCO2FilesError(f"{VERSIONS_FILENAME}: {version} changes no variant's content")


def body_sha256(body: str) -> str:
    """SHA-256 of an XML file's body, the part after its header comment."""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def match_version(
    versions: pd.DataFrame,
    core_sha256: str,
    extension_sha256: str,
    *,
    variant: str = DEFAULT_VARIANT,
) -> dict[str, object]:
    """The recorded version of this variant whose content these bodies are.

    A build that matches no row of its variant is the latest version of the table (any
    variant: they share numbers) marked unreleased.
    """
    variant_of(variant)
    same = versions.loc[
        (versions["variant"] == variant)
        & (versions["core_sha256"] == core_sha256)
        & (versions["extension_sha256"] == extension_sha256)
    ]
    latest = versions.iloc[-1]
    if same.empty:
        return {
            "version": f"{latest['version']}{UNRELEASED}",
            "variant": variant,
            "date": None,
            "review_state": (
                f"unreleased: differs from every {variant} version in {VERSIONS_FILENAME} "
                f"(latest {latest['version']})"
            ),
            "released": False,
            "core_sha256": core_sha256,
            "extension_sha256": extension_sha256,
        }
    row = same.iloc[-1]
    return {
        "version": row["version"],
        "variant": variant,
        "date": row["date"],
        "review_state": row["review_state"],
        "released": True,
        "core_sha256": core_sha256,
        "extension_sha256": extension_sha256,
    }


def version_note(version: dict[str, object]) -> str:
    """How a file's header names its version: the number, the release date and the state.

    A released version gives its date and the first part of its recorded review state
    (``draft``), and points to the decisions log for what is still open. The full review state is
    kept as it was at release, so it goes stale as decisions are taken and stays out of headers.
    An unreleased build gives its number and why it matches no release.
    """
    if not version.get("released"):
        return f"version {version['version']} ({version['review_state']})"
    state = str(version["review_state"]).split(";")[0]
    return (
        f"version {version['version']} (XML content as released on {version['date']}, {state}. "
        "Open decisions are in nzk-emissions' docs/decisions.csv)"
    )


def code_source() -> dict[str, object]:
    """The nzk-emissions code that built the files: its version, commit and cleanliness.

    The bundle manifest's ``producer`` record (``provenance.producer``): a run from a git
    checkout reports that checkout's HEAD, an installed release the commit it was installed
    from, never the HEAD of a repository its venv happens to sit in. During ``build_nonco2_files``
    it is the record taken when the build started.
    """
    record = provenance.producer()
    return {key: record[key] for key in ("version", "commit", "uncommitted_changes")}

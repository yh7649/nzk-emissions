"""Check the expected factor table, the factors as last built that a rebuild must reproduce.

The expected factor table (``gcam_kaist_ef_expected.csv``) records the factors as built from
the reference scenario ``ref``, with power on factors calibrated to CAPSS 2021 (no KEPCO plug-in).
``make ef-groups-check`` rebuilds them and fails on any difference
(``compare_expected``), so a changed factor is noticed and the table is updated on purpose, in
a commit that says why. The build also reads two things from it: GCAM-KAIST's own rate for a
``gcam_gap_fill`` row when the build runs without GCAM's own emissions, and the base-year
activity each scenario is compared with.

Reads: ``reference/gcam_kaist_ef_expected.csv`` (copied there by hand from ``make ef-groups``'s
candidate after review).
Writes: nothing (tables in memory). ``cli.py`` writes the candidate table to
``results/diagnostics/ef_groups/``. The expected table goes to ``factor_table.py`` (gap-fill
source) and ``projection.py`` (base-year check), and ``spatial/bundle.py`` reuses its columns.
Decisions: C14 (leave-real-gaps-blank)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import CAPSS_POLLUTANTS
from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.factors.tables import (
    BLANK_STATUSES,
    EMISSION_METHODS,
    VALUE_STATUSES,
    EFGroupError,
)

EXPECTED_FILENAME = "gcam_kaist_ef_expected.csv"

# The expected factor table's columns: the factor, its status and the base-year numbers it was
# calibrated from.
EXPECTED_COLUMNS = (
    "group_id",
    "pollutant",
    "group_ief",
    "group_ief_unit",
    "activity_unit",
    "group_status",
    "factor_method",
    "proxy_source_group_id",
    "base_year",
    "capss_base_year_kg",
    "gcam_base_year_activity",
    "modeled_base_year_kg",
)

# ``compare_expected``: a rebuilt factor that moves more than this (0.01%) from the expected one
# fails. The table stores 6 significant figures, so this tolerance only absorbs rounding.
EXPECTED_RTOL = 1e-4


def load_expected(reference_dir: Path = REFERENCE_DIR) -> pd.DataFrame | None:
    """The expected factor table as text (blank for a missing factor), or None if absent."""
    path = reference_dir / EXPECTED_FILENAME
    if not path.exists():
        return None
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def expected_frame(group_factors: pd.DataFrame) -> pd.DataFrame:
    """The expected factor table's columns of a factor build, rounded for stable diffs."""
    frame = group_factors[list(EXPECTED_COLUMNS)].copy()
    frame["group_ief"] = frame["group_ief"].map(lambda v: f"{v:.6g}" if pd.notna(v) else "")
    frame["capss_base_year_kg"] = frame["capss_base_year_kg"].map(lambda v: f"{v:.6g}")
    frame["gcam_base_year_activity"] = frame["gcam_base_year_activity"].map(lambda v: f"{v:.6g}")
    frame["modeled_base_year_kg"] = frame["modeled_base_year_kg"].map(
        lambda v: f"{v:.6g}" if pd.notna(v) else ""
    )
    return frame


def validate_expected(expected: pd.DataFrame, groups: pd.DataFrame) -> None:
    """Check the expected factor table against the group table and the never-zero rule.

    A valued status needs a positive factor, and a gap status stays blank, never zero. A group the
    table does not list at all is allowed (``groups_missing_from_expected``): the factor check
    then fails until it is added. A group listed with some species missing, or a row for a
    group that no longer emits, is not.
    """
    errors: list[str] = []
    emitting = set(groups.loc[groups["factor_method"].isin(EMISSION_METHODS), "group_id"])
    # Every listed group has exactly one row per CAPSS pollutant.
    listed = emitting & set(expected["group_id"])
    wanted = {(g, p) for g in listed for p in CAPSS_POLLUTANTS}
    present = set(zip(expected["group_id"], expected["pollutant"]))
    if present != wanted:
        missing = sorted(wanted - present)[:10]
        extra = sorted(present - wanted)[:10]
        errors.append(f"rows disagree with the groups (missing {missing}, extra {extra})")
    # C14 (leave-real-gaps-blank): a row with a value status must be positive (a zero would be a
    # missing factor passed off as a measurement), and a gap status must be blank.
    for row in expected.itertuples(index=False):
        value = str(row.group_ief)
        if row.group_status in VALUE_STATUSES:
            try:
                if float(value) <= 0:
                    errors.append(f"{row.group_id}/{row.pollutant}: factor must be positive")
            except ValueError:
                errors.append(
                    f"{row.group_id}/{row.pollutant}: status {row.group_status} needs a value"
                )
        elif row.group_status in BLANK_STATUSES:
            if value not in {"", "nan"}:
                errors.append(
                    f"{row.group_id}/{row.pollutant}: status {row.group_status} must stay blank"
                )
        else:
            errors.append(f"{row.group_id}/{row.pollutant}: unknown status {row.group_status!r}")
    if errors:
        raise EFGroupError(f"{EXPECTED_FILENAME} is inconsistent:\n  " + "\n  ".join(errors[:30]))


def groups_missing_from_expected(expected: pd.DataFrame, groups: pd.DataFrame) -> list[str]:
    """Emission groups the expected factor table does not list yet."""
    emitting = set(groups.loc[groups["factor_method"].isin(EMISSION_METHODS), "group_id"])
    return sorted(emitting - set(expected["group_id"]))


def compare_expected(
    expected: pd.DataFrame, built: pd.DataFrame, rtol: float = EXPECTED_RTOL
) -> list[str]:
    """Every difference between the expected factor table and a fresh build (empty: they agree).

    A row present on one side only, a changed status, or a factor or modeled base-year mass
    that moved by more than ``rtol`` is a difference.
    """
    left = expected.set_index(["group_id", "pollutant"])
    right = expected_frame(built).set_index(["group_id", "pollutant"])
    differences = []
    for key in right.index.union(left.index):
        if key not in left.index or key not in right.index:
            differences.append(f"{key}: present on one side only")
            continue
        a, b = left.loc[key], right.loc[key]
        if a["group_status"] != b["group_status"]:
            differences.append(f"{key}: status {a['group_status']} -> {b['group_status']}")
            continue
        for column in ("group_ief", "modeled_base_year_kg"):
            va, vb = str(a.get(column, "")), str(b[column])
            if va in {"", "nan"} and vb in {"", "nan"}:
                continue
            if va in {"", "nan"} or vb in {"", "nan"}:
                differences.append(f"{key}: {column} {va or 'blank'} -> {vb or 'blank'}")
            elif not np.isclose(float(va), float(vb), rtol=rtol, atol=0.0):
                differences.append(f"{key}: {column} {va} -> {vb}")
    return differences

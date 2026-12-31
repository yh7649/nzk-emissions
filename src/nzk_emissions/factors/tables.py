"""Load and check the grouping tables, and hold the factor step's shared vocabulary.

Several hundred GCAM-KAIST technologies collapse into a few dozen emission factor groups. Four
packaged tables (in ``src/nzk_emissions/reference/``) define the groups and their factors:

- ``gcam_kaist_ef_groups.csv``: one row per group, with its activity unit and the method that
  supplies its factor.
- ``gcam_kaist_ef_group_gcam_rules.csv``: ordered regex rules that send every active GCAM
  technology (sector/subsector/technology) to a group for each process it carries (road vehicles
  carry exhaust, road-dust and fuel-retail processes, for example).
- ``gcam_kaist_ef_group_capss_rules.csv``: ordered rules that send every CAPSS category x fuel
  row to exactly one group.
- ``gcam_kaist_ef_overrides.csv``: proxy or blank species marked as not emitted (hydrogen
  has no carbon or sulfur, for example).

A fifth table, the factors not calibrated to CAPSS ("uncalibrated"), is KEPCO's power-plant
factors. It comes from the optional nzk-emissions-kepco plug-in (``power_factors.py``) and has
the columns ``UNCALIBRATED_COLUMNS``.

``load_ef_tables`` reads them and ``validate_ef_tables`` fails on any inconsistency. The
vocabulary below (factor methods and statuses, activity units, table columns) is shared by
every module of this folder and by the rest of the package. The model-wide constants (base
year, pollutants) are in ``config/constants.py``.

Reads: the four grouping tables above (in ``reference/``, edited by hand), and the
uncalibrated power factors (``power_factors.py``, the KEPCO plug-in's table or none).
Writes: nothing. The checked tables (``EFTables``) go to every module of this folder and to
``spatial/`` and ``gcam_nonco2/``.
Decisions: G1 (five-treatments-for-technologies), G6 (index-driven-groups), C10
(proxy-factors-for-new-technologies), C14 (leave-real-gaps-blank), K3
(kepco-zeros-are-unmeasured), F1 (constant-factors-from-2021), C22
(ships-and-flights-on-international-fuel), C23 (fishing-and-leisure-boats-on-domestic-fuel)
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import TYPE_CHECKING

import pandas as pd

from nzk_emissions.config.constants import CAPSS_POLLUTANTS, MWH_PER_EJ
from nzk_emissions.config.paths import REFERENCE_DIR

if TYPE_CHECKING:
    from nzk_emissions.factors.power_factors import PowerFactors

# ------------------------------------------------------------------------ keys and activity units

# The columns that name one member technology of a group.
TECHNOLOGY_KEY = ["group_id", "sector", "subsector", "technology"]

# Uncalibrated factor unit -> (activity unit it applies to, activity units per factor denominator).
# KEPCO reports kg per MWh generated, and GCAM reports electricity output in EJ, so a factor in
# kg/MWh is applied to EJ x MWH_PER_EJ (K1, power-kepco-factors).
UNCALIBRATED_UNITS: dict[str, tuple[str, float]] = {"kg/MWh": ("EJ", MWH_PER_EJ)}

# Activity unit -> (denominator multiplier, numerator multiplier, factor unit). The
# factor is emissions_kg * numerator / (activity * denominator). GCAM's units are large
# (EJ, Mt, billion pass-km), so each is rescaled to a factor unit a reader can compare with an
# inventory handbook: EJ -> kg/GJ, Mt -> kg/t, billion pass-km -> g/pass-km.
# G6 (index-driven-groups): solvents, waste and other processes that GCAM drives by a unitless
# index (unit "index") get a factor in kg per GCAM index unit.
# G7 (population-scaled-small-sources): "thous" (thousand people) gives kg per person.
UNIT_SCALES: dict[str, tuple[float, float, str]] = {
    "EJ": (1e9, 1.0, "kg/GJ"),
    "Mt": (1e6, 1.0, "kg/t"),
    "Mt N": (1e6, 1.0, "kg/t N"),
    "Pcal": (1e6, 1.0, "kg/Gcal"),
    "billion pass-km": (1e9, 1e3, "g/pass-km"),
    "billion ton-km": (1e9, 1e3, "g/ton-km"),
    "thous km2": (1e3, 1.0, "kg/km2"),
    "thous": (1e3, 1.0, "kg/person"),
    "index": (1.0, 1.0, "kg/GCAM index unit"),
}


# -------------------------------------------------------------------- factor methods and statuses

# The factor methods of an emission group (``factor_method``, see ``factor_table.py``):
# C1 (calibrate-groups-to-capss-2021), C10 (proxy-factors-for-new-technologies), C11
# (gcam-coefficients-for-land-fires-and-extraction), and research_gap for no factor yet.
EMISSION_METHODS = {"capss_2021_calibrated", "proxy_group", "gcam_gap_fill", "research_gap"}

# Groups with no factor: no on-site emissions or market nodes (``none``), F-gases (``excluded``).
BOOKKEEPING_METHODS = {"none", "excluded"}

# How a group treats its technologies (``aggregation``, per G1, five-treatments-for-technologies):
# collapse (GCAM splits it only for reasons that do not change emissions, such as income
# deciles), embedded_mix (one factor over a mix GCAM never changes, per G2,
# constant-2021-mix-in-mixed-groups), keep (a group of its own), proxy_activity (CAPSS's mass
# carried by a related GCAM driver, such as an index, land area or population, rather than the
# source's own activity), and none/excluded for the bookkeeping groups.
AGGREGATIONS = {"collapse", "embedded_mix", "keep", "proxy_activity", "none", "excluded"}

# How a group's mass moves after 2021 in the bundle (``future_trajectory``,
# ``projection.project``).
#   constant_2021: the 2021 factor times each year's activity (F1, constant-factors-from-2021).
#   held_2021_mass: the 2021 factor times 2021 activity in every year, so the mass stays at CAPSS
#     2021 (C23, fishing-and-leisure-boats-on-domestic-fuel).
#   open_sea_held_2021: the part of the 2021 mass CAPSS books on the open sea (바다) is held at
#     2021, and the rest is the 2021 factor times each year's activity (C22,
#     ships-and-flights-on-international-fuel).
# In gcam mode the same parts of GCAM's own 2021 mass are held (``spatial/gcam_mass.py``).
TRAJECTORIES = {"constant_2021", "held_2021_mass", "open_sea_held_2021"}

# A group whose 2021 factor should change with fleet turnover once an emission factor multiplier
# table is chosen says so here. Until then it stays constant at 2021 like every other group.
TURNOVER_MULTIPLIERS = {"", "pending"}

# What a GCAM rule's path gives its group: its activity flow, emissions booked inside another
# member's factor (IE, included elsewhere), or nothing.
ROLES = {"activity", "booked", "none"}

# How a CAPSS rule assigns its rows: to one group, or split over several by their fuel shares.
ASSIGNMENTS = {"direct", "prorata"}

# What an override may do to a species: mark it as not emitted.
OVERRIDE_ACTIONS = {"not_emitted"}

# An uncalibrated factor's method (``factor_method`` in the uncalibrated factor table) is also the
# status of the rows it covers. Each method has its own status. kepco_annual_ef is KEPCO's NOx,
# SOx or TSP factor from CEMS data. kepco_tsp_capss_size is K4 (power-pm-from-kepco-tsp), KEPCO's
# TSP times CAPSS's PM10/TSP or PM2.5/TSP. kepco_pm25_capss_bc is K6 (power-bc-from-kepco-pm25),
# that PM2.5 times the group's CAPSS BC/PM2.5. The plug-in computes the values, and this package
# only checks and applies them.
UNCALIBRATED_ROW_STATUSES = {"kepco_annual_ef", "kepco_tsp_capss_size", "kepco_pm25_capss_bc"}

# Methods that derive a pollutant KEPCO's CEMS data do not cover, and the pollutants they may give.
UNCALIBRATED_DERIVED_POLLUTANTS = {
    "kepco_tsp_capss_size": {"PM10", "PM2.5"},
    "kepco_pm25_capss_bc": {"BC"},
}

# Statuses of a row that has a factor (positive, never zero).
VALUE_STATUSES = {
    "capss_2021_calibrated",
    "proxy_group",
    "gcam_gap_fill",
    *UNCALIBRATED_ROW_STATUSES,
}

# Rows whose group_ief is CAPSS mass over base-year activity (for uncalibrated rows, the factor of
# the technologies without an uncalibrated factor).
CAPSS_STATUSES = {"capss_2021_calibrated", *UNCALIBRATED_ROW_STATUSES}

# Statuses of a row whose factor stays blank, with the reason (never zero, per C14,
# leave-real-gaps-blank): CAPSS or GCAM-KAIST has no mass for it (not_estimated_by_*), CAPSS has
# mass but the group has no 2021 activity to divide it by (no_base_year_activity), no source
# chosen yet (research_gap), the proxy source group has no factor for the species
# (proxy_source_blank), or the process cannot emit it (not_emitted, per C13, not-emitted-overrides).
BLANK_STATUSES = {
    "not_estimated_by_capss",
    "not_estimated_by_gcam",
    "no_base_year_activity",
    "research_gap",
    "proxy_source_blank",
    "not_emitted",
}


# ---------------------------------------------------------------------------- the grouping tables

# The grouping tables, in ``src/nzk_emissions/reference/``.
GROUPS_FILENAME = "gcam_kaist_ef_groups.csv"
GCAM_RULES_FILENAME = "gcam_kaist_ef_group_gcam_rules.csv"
CAPSS_RULES_FILENAME = "gcam_kaist_ef_group_capss_rules.csv"
OVERRIDES_FILENAME = "gcam_kaist_ef_overrides.csv"

# Their columns.
GROUP_COLUMNS = (
    "group_id",
    "sector_group",
    "group_name",
    "process",
    "activity_unit",
    "aggregation",
    "factor_method",
    "proxy_source_group_id",
    "future_trajectory",
    "turnover_multiplier",
    "activity_id",
    "known_gaps",
    "note",
)

GCAM_RULE_COLUMNS = (
    "rule_id",
    "sector",
    "subsector",
    "technology",
    "process",
    "group_id",
    "role",
    "activity_flow",
    "activity_flow_names",
    "note",
)

CAPSS_RULE_COLUMNS = (
    "rule_id",
    "capss_level1",
    "capss_level2",
    "capss_level3",
    "capss_fuel",
    "group_id",
    "assignment",
    "note",
)

OVERRIDE_COLUMNS = ("group_id", "pollutant", "action", "reason")

UNCALIBRATED_COLUMNS = (
    "uncalibrated_id",
    "group_id",
    "sector",
    "subsector",
    "technology",
    "pollutant",
    "factor",
    "unit",
    "activity_flow",
    "activity_flow_names",
    "factor_method",
    "source_key",
    "source_year",
    "basis",
    "note",
)


class EFGroupError(ValueError):
    """Raised when the grouping tables or their inputs are inconsistent."""


@dataclass(frozen=True)
class EFTables:
    groups: pd.DataFrame
    gcam_rules: pd.DataFrame
    capss_rules: pd.DataFrame
    overrides: pd.DataFrame
    uncalibrated: pd.DataFrame


def ef_from_mass(mass_kg: float, activity: float, unit: str) -> float:
    """The factor that gives ``mass_kg`` on ``activity``, in ``unit``'s factor unit."""
    denominator, numerator, _ = UNIT_SCALES[unit]
    return mass_kg * numerator / (activity * denominator)


def mass_from_ef(ef: float, activity: float, unit: str) -> float:
    """The mass in kg that factor ``ef`` gives on ``activity`` (inverse of ``ef_from_mass``)."""
    denominator, numerator, _ = UNIT_SCALES[unit]
    return ef * activity * denominator / numerator


def read_reference_table(path: Path, columns: tuple[str, ...]) -> pd.DataFrame:
    """A packaged table as text, with ``columns`` in that order. Fails if one is missing."""
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise EFGroupError(f"{path.name} lacks columns: {', '.join(missing)}")
    return frame[list(columns)]


def compile_pattern(pattern: str, where: str) -> re.Pattern[str]:
    """A rule's regular expression, or an error that names the rule (``where``)."""
    try:
        return re.compile(pattern)
    except re.error as error:
        raise EFGroupError(f"{where}: invalid pattern {pattern!r}: {error}") from error


def load_ef_tables(
    reference_dir: Path = REFERENCE_DIR, power_factors: PowerFactors | None = None
) -> EFTables:
    """Read and validate the grouping tables, with the uncalibrated factors of ``power_factors``.

    Without ``power_factors`` (``power_factors.py``) there are no uncalibrated factors, so every
    power technology takes its group's implied emission factor calibrated to CAPSS 2021.
    """
    from nzk_emissions.factors.power_factors import capss_power_factors

    tables = EFTables(
        groups=read_reference_table(reference_dir / GROUPS_FILENAME, GROUP_COLUMNS),
        gcam_rules=read_reference_table(reference_dir / GCAM_RULES_FILENAME, GCAM_RULE_COLUMNS),
        capss_rules=read_reference_table(reference_dir / CAPSS_RULES_FILENAME, CAPSS_RULE_COLUMNS),
        overrides=read_reference_table(reference_dir / OVERRIDES_FILENAME, OVERRIDE_COLUMNS),
        uncalibrated=(power_factors or capss_power_factors()).uncalibrated,
    )
    validate_ef_tables(tables)
    return tables


def validate_ef_tables(tables: EFTables) -> None:  # noqa: PLR0912
    """Fail on any structural inconsistency across the grouping tables."""
    errors: list[str] = []
    groups = tables.groups
    if groups["group_id"].duplicated().any():
        errors.append(
            f"duplicate group_id: {sorted(groups.loc[groups.group_id.duplicated(), 'group_id'])}"
        )
    known = set(groups["group_id"])
    methods = dict(zip(groups["group_id"], groups["factor_method"]))
    units = dict(zip(groups["group_id"], groups["activity_unit"]))
    for row in groups.itertuples(index=False):
        if row.factor_method not in EMISSION_METHODS | BOOKKEEPING_METHODS:
            errors.append(f"{row.group_id}: unknown factor_method {row.factor_method!r}")
        if row.aggregation not in AGGREGATIONS:
            errors.append(f"{row.group_id}: unknown aggregation {row.aggregation!r}")
        if row.factor_method in EMISSION_METHODS:
            if row.activity_unit not in UNIT_SCALES:
                errors.append(f"{row.group_id}: unsupported activity_unit {row.activity_unit!r}")
            if row.future_trajectory not in TRAJECTORIES:
                errors.append(
                    f"{row.group_id}: unknown future_trajectory {row.future_trajectory!r}"
                )
            if row.turnover_multiplier not in TURNOVER_MULTIPLIERS:
                errors.append(
                    f"{row.group_id}: unknown turnover_multiplier {row.turnover_multiplier!r}"
                )
        # C10 (proxy-factors-for-new-technologies): a technology new after 2021 takes the
        # factor of a named group that CAPSS calibrates, per the same activity unit.
        if row.factor_method == "proxy_group":
            if row.proxy_source_group_id not in known:
                errors.append(
                    f"{row.group_id}: proxy_source_group_id {row.proxy_source_group_id!r} is unknown"
                )
            elif methods[row.proxy_source_group_id] != "capss_2021_calibrated":
                errors.append(f"{row.group_id}: proxy must point at a calibrated group")
            elif units[row.proxy_source_group_id] != row.activity_unit:
                # The proxy copies the factor unchanged, so it must be per the same unit.
                errors.append(
                    f"{row.group_id}: activity_unit {row.activity_unit!r} differs from its "
                    f"proxy {row.proxy_source_group_id}'s {units[row.proxy_source_group_id]!r}"
                )
        elif row.proxy_source_group_id:
            errors.append(
                f"{row.group_id}: proxy_source_group_id is set but factor_method is not proxy_group"
            )

    # GCAM rules: each sends GCAM technologies (regex on sector/subsector/technology) to a group
    # for one process, and names the flow (fuel input or product output) that is its activity.
    rules = tables.gcam_rules
    if rules["rule_id"].duplicated().any():
        errors.append(
            f"duplicate GCAM rule_id: {sorted(rules.loc[rules.rule_id.duplicated(), 'rule_id'])}"
        )
    for row in rules.itertuples(index=False):
        where = f"GCAM rule {row.rule_id}"
        for field in ("sector", "subsector", "technology"):
            compile_pattern(getattr(row, field), where)
        if row.group_id not in known:
            errors.append(f"{where}: unknown group_id {row.group_id!r}")
            continue
        if row.role not in ROLES:
            errors.append(f"{where}: unknown role {row.role!r}")
        pseudo = methods[row.group_id] in BOOKKEEPING_METHODS
        if (row.role == "none") != pseudo:
            errors.append(f"{where}: role 'none' must point at a pseudo group and only there")
        if row.process == "none" and row.role != "none":
            errors.append(f"{where}: process 'none' needs role 'none'")
        if row.role == "activity":
            if row.activity_flow not in {"input", "output"} or not row.activity_flow_names:
                errors.append(
                    f"{where}: activity rules need activity_flow and activity_flow_names"
                )
        elif row.activity_flow or row.activity_flow_names:
            errors.append(f"{where}: only activity rules carry an activity flow")

    # CAPSS rules: each sends CAPSS category x fuel rows to one group (direct) or splits them
    # fuel-less direct-method rows over several by fuel (prorata, C4,
    # split-direct-method-rows-by-fuel). CAPSS mass may only
    # feed groups whose factor is calibrated to it, or it would be counted nowhere.
    capss = tables.capss_rules
    if capss["rule_id"].duplicated().any():
        errors.append(
            f"duplicate CAPSS rule_id: {sorted(capss.loc[capss.rule_id.duplicated(), 'rule_id'])}"
        )
    for row in capss.itertuples(index=False):
        where = f"CAPSS rule {row.rule_id}"
        for field in ("capss_level1", "capss_level2", "capss_level3", "capss_fuel"):
            compile_pattern(getattr(row, field), where)
        if row.assignment not in ASSIGNMENTS:
            errors.append(f"{where}: unknown assignment {row.assignment!r}")
        targets = row.group_id.split("|")
        if row.assignment == "direct" and len(targets) != 1:
            errors.append(f"{where}: a direct rule names exactly one group")
        if row.assignment == "prorata" and len(targets) < 2:
            errors.append(f"{where}: a prorata rule names at least two groups")
        for target in targets:
            if target not in known:
                errors.append(f"{where}: unknown group_id {target!r}")
            elif methods[target] != "capss_2021_calibrated":
                errors.append(f"{where}: CAPSS mass may only go to calibrated groups ({target})")

    # Overrides: species a process cannot emit (C13, not-emitted-overrides), each with a reason.
    overrides = tables.overrides
    keys = list(zip(overrides["group_id"], overrides["pollutant"]))
    if len(keys) != len(set(keys)):
        errors.append("duplicate group/pollutant pairs in the override table")
    for row in overrides.itertuples(index=False):
        where = f"override {row.group_id}/{row.pollutant}"
        if row.group_id not in known or methods[row.group_id] not in EMISSION_METHODS:
            errors.append(f"{where}: not an emission group")
        if row.pollutant not in CAPSS_POLLUTANTS:
            errors.append(f"{where}: unknown pollutant")
        if row.action not in OVERRIDE_ACTIONS:
            errors.append(f"{where}: unknown action {row.action!r}")
        if not row.reason:
            errors.append(f"{where}: every override needs a reason")

    # Uncalibrated factors (KEPCO's power factors, from the plug-in, only with kepco). K1
    # (power-kepco-factors): each names its source and basis and applies to a power group that
    # CAPSS also calibrates, so technologies it does not cover keep the implied emission factor.
    uncalibrated = tables.uncalibrated
    if uncalibrated["uncalibrated_id"].duplicated().any():
        errors.append(
            f"duplicate uncalibrated_id: {sorted(uncalibrated.loc[uncalibrated.uncalibrated_id.duplicated(), 'uncalibrated_id'])}"
        )
    for row in uncalibrated.itertuples(index=False):
        where = f"uncalibrated factor {row.uncalibrated_id}"
        for field in ("sector", "subsector", "technology"):
            compile_pattern(getattr(row, field), where)
        if row.group_id not in known or methods[row.group_id] != "capss_2021_calibrated":
            errors.append(f"{where}: uncalibrated factors apply to calibrated groups only")
        if row.factor_method not in UNCALIBRATED_ROW_STATUSES:
            errors.append(
                f"{where}: factor_method must be one of {sorted(UNCALIBRATED_ROW_STATUSES)}"
            )
        if row.pollutant not in CAPSS_POLLUTANTS:
            errors.append(f"{where}: unknown pollutant {row.pollutant!r}")
        derived = UNCALIBRATED_DERIVED_POLLUTANTS.get(row.factor_method)
        if derived is not None and row.pollutant not in derived:
            errors.append(f"{where}: {row.factor_method} gives only {sorted(derived)}")
        if row.unit not in UNCALIBRATED_UNITS:
            errors.append(f"{where}: unit must be one of {sorted(UNCALIBRATED_UNITS)}")
        if row.activity_flow not in {"input", "output"} or not row.activity_flow_names:
            errors.append(f"{where}: needs activity_flow and activity_flow_names")
        try:
            value = float(row.factor)
            int(row.source_year)
        except ValueError:
            errors.append(f"{where}: factor must be a number and source_year a year")
        else:
            # K3 (kepco-zeros-are-unmeasured): a reported zero is not a measurement, so the
            # technology keeps the implied emission factor. float() also reads 'nan' and 'inf',
            # which would become a missing mass: leave the factor out instead.
            if not math.isfinite(value) or value <= 0:
                errors.append(f"{where}: factor must be positive and finite, not {row.factor!r}")
        if not row.factor_method or not row.basis:
            errors.append(f"{where}: every uncalibrated factor names its source and basis")

    if errors:
        raise EFGroupError("ef group tables are inconsistent:\n  " + "\n  ".join(errors))

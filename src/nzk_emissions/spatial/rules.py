"""Load the spatial allocation rules and the other spatial tables, and check that they agree.

Each emission group has one spatial rule: whether it is released from stacks (``point``) or at
ground level (``grid``), where its district shares come from (``district_basis``), which
surrogate spreads it within a district, and, for stacks, which facility type it goes to. The
surrogate table links each surrogate to a gap-filling one, ending at ``uniform``. The category
placement table moves some CAPSS categories of a group elsewhere: a stack group's fugitive rows to
the ground, a ground-level group's kiln rows to the cement stacks, or a ground-level group's
rows to another surrogate. It also marks fugitive dust, which reaches InMAP only in part.

Reads: from ``reference/``, ``gcam_kaist_spatial_rules.csv``,
``gcam_kaist_spatial_surrogates.csv``, ``gcam_kaist_road_class_weights.csv``,
``gcam_kaist_stack_defaults.csv``, ``gcam_kaist_point_facilities.csv`` and
``gcam_kaist_spatial_category_rules.csv`` (packaged, edited by hand). For the check, also the
emission factor groups (``factors/tables.py``) and the source list (``sources.py``).
Writes: nothing. ``make validate`` runs the check, and ``surrogates.py``, ``allocation.py`` and
``bundle.py`` use the tables.
Decisions: P5 (spatial-surrogates), P8 (ships-near-coast-and-at-sea), P10 (elevated-sources),
P13 (stack-parameters), P20 (rural-burning-off-population), P21 (fugitive-dust-transport-fraction),
C24 (ammonia-slip)
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import re

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import CAPSS_POLLUTANTS
from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.spatial.grid import EMISSIONS_GRID

RULES_FILENAME = "gcam_kaist_spatial_rules.csv"
SURROGATES_FILENAME = "gcam_kaist_spatial_surrogates.csv"
ROAD_WEIGHTS_FILENAME = "gcam_kaist_road_class_weights.csv"
STACK_DEFAULTS_FILENAME = "gcam_kaist_stack_defaults.csv"
FACILITIES_FILENAME = "gcam_kaist_point_facilities.csv"
CATEGORY_RULES_FILENAME = "gcam_kaist_spatial_category_rules.csv"

RULE_COLUMNS = (
    "group_id",
    "allocation_geometry",
    "district_basis",
    "district_pattern_group_id",
    "surrogate_id",
    "facility_type",
    "unlisted_allocation",
    "note",
)
SURROGATE_COLUMNS = (
    "surrogate_id",
    "kind",
    "source_file_ids",
    "selector",
    "gap_fill_surrogate_id",
    "description",
)
ROAD_COLUMNS = ("fclass", "aadt_veh_per_day", "ldv_share", "hdv_share", "bus_share", "note")
STACK_PARAMETERS = (
    "stack_height_m",
    "stack_diameter_m",
    "exit_gas_temperature_k",
    "exit_gas_velocity_m_s",
)
STACK_DEFAULT_COLUMNS = ("facility_type", *STACK_PARAMETERS, "source")
FACILITY_COLUMNS = (
    "facility_id",
    "facility_type",
    "name",
    "province",
    "district",
    "latitude",
    "longitude",
    "capacity_mw",
    "location_source",
    *STACK_PARAMETERS,
    "stack_source",
    "note",
)
CATEGORY_RULE_COLUMNS = (
    "rule_id",
    "capss_level1",
    "capss_level2",
    "capss_level3",
    "pollutants",
    "placement",
    "target",
    "note",
)

# P10 (elevated-sources): a rule's allocation_geometry says stack (point) or ground level (grid).
# "none" is for the bookkeeping groups that emit nothing on site.
ALLOCATION_GEOMETRIES = {"grid", "point", "none"}
# P12 (surrogate-located-power-point-sources): what a point group does in a district with no listed
# facility: a surrogate-located stack at the peak cell of the district's surrogate, or release on
# the ground grid.
UNLISTED_ALLOCATIONS = {"surrogate_located", "grid"}
# Where a group's district shares come from: its own CAPSS 2021 mass (P2), another group's
# shares (P9), or a surrogate spread over the whole country (P9). See allocation.district_shares.
DISTRICT_BASES = {"capss", "borrowed_group", "national", "none"}
SURROGATE_KINDS = {
    "raster_sum",
    "landcover",
    "osm_polygons",
    "osm_roads",
    "osm_lines",
    "osm_points",
    "ship_density",
    "water",
    "uniform",
}
# P10 (elevated-sources): where a CAPSS category's share of a group goes instead of the group's
# own rule. ground: a stack group's fugitive rows, at ground level on its surrogate. stack: a
# ground-level group's rows, on the district's facilities of the target chain. surrogate: a
# ground-level group's rows, on the target surrogate (P8, P20). dust: P21
# (fugitive-dust-transport-fraction), a ground-level group's fugitive dust rows, on the group's
# own surrogate times each cell's transportable fraction.
PLACEMENTS = {"ground", "stack", "surrogate", "dust"}
# The placements that name no target.
UNTARGETED_PLACEMENTS = {"ground", "dust"}
# A facility_type may be a chain, "power_coal|cement": the first type (or its family) a district
# has wins.
CHAIN_SEPARATOR = "|"
# Every gap-filling order must end here, so every district always has somewhere to put mass.
TERMINAL_SURROGATE = "uniform"
ROAD_SELECTORS = {"ldv", "hdv", "bus", "all"}


class SpatialRuleError(ValueError):
    """Raised when the spatial reference tables are inconsistent."""


def _no_category_rules() -> pd.DataFrame:
    return pd.DataFrame(columns=list(CATEGORY_RULE_COLUMNS))


@dataclass
class SpatialTables:
    """The six packaged spatial tables, every cell read as text."""

    rules: pd.DataFrame
    surrogates: pd.DataFrame
    road_weights: pd.DataFrame
    stack_defaults: pd.DataFrame
    facilities: pd.DataFrame
    category_rules: pd.DataFrame = field(default_factory=_no_category_rules)


def facility_chain(facility_type: str) -> list[str]:
    """The facility types of a rule's ``facility_type``, in the order they are tried."""
    return [t for t in facility_type.split(CHAIN_SEPARATOR) if t]


def _read(path: Path, columns: tuple[str, ...]) -> pd.DataFrame:
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise SpatialRuleError(f"{path.name} is missing columns {missing}")
    return frame[list(columns)]


def load_spatial_tables(reference_dir: Path = REFERENCE_DIR) -> SpatialTables:
    """Read the six tables, keeping only the expected columns, and fail if one is missing."""
    return SpatialTables(
        rules=_read(reference_dir / RULES_FILENAME, RULE_COLUMNS),
        surrogates=_read(reference_dir / SURROGATES_FILENAME, SURROGATE_COLUMNS),
        road_weights=_read(reference_dir / ROAD_WEIGHTS_FILENAME, ROAD_COLUMNS),
        stack_defaults=_read(reference_dir / STACK_DEFAULTS_FILENAME, STACK_DEFAULT_COLUMNS),
        facilities=_read(reference_dir / FACILITIES_FILENAME, FACILITY_COLUMNS),
        category_rules=_read(reference_dir / CATEGORY_RULES_FILENAME, CATEGORY_RULE_COLUMNS),
    )


def surrogate_gap_fill_order(surrogates: pd.DataFrame, surrogate_id: str) -> list[str]:
    """The surrogate and its gap-fill surrogates, ending at the uniform surrogate.

    P5 (spatial-surrogates): a district without any of a surrogate (no industrial land, say)
    falls back to the next one in this order, for example industrial -> builtup -> uniform.
    """
    gap_fill = dict(zip(surrogates["surrogate_id"], surrogates["gap_fill_surrogate_id"]))
    order = [surrogate_id]
    while order[-1] != TERMINAL_SURROGATE:
        following = gap_fill.get(order[-1], "")
        if not following:
            raise SpatialRuleError(f"surrogate order {order} does not reach {TERMINAL_SURROGATE}")
        if following in order:
            raise SpatialRuleError(f"surrogate order {order} loops back to {following}")
        order.append(following)
    return order


def _positive(frame: pd.DataFrame, columns: tuple[str, ...], label: str, blank_ok: bool) -> None:
    """Fail unless every value is a positive number (or blank, where ``blank_ok``)."""
    for column in columns:
        text = frame[column].astype(str).str.strip()
        values = pd.to_numeric(text.where(text != ""), errors="coerce")
        bad = values.isna() & (text != "") if blank_ok else values.isna()
        bad |= values.notna() & (values <= 0)
        if bad.any():
            raise SpatialRuleError(f"{label}: {column} must be a positive number")


def validate_spatial_tables(  # noqa: PLR0912
    tables: SpatialTables, groups: pd.DataFrame, source_file_ids: set[str]
) -> None:
    """Fail on any inconsistency between the spatial tables and with the factor groups.

    Every factor group must have exactly one rule, so no group's mass is left unplaced.
    """
    rules, surrogates = tables.rules, tables.surrogates
    # The surrogates: known kinds, gap-filling orders that end at uniform, sources that exist.
    if surrogates["surrogate_id"].duplicated().any():
        raise SpatialRuleError("surrogate_id repeats")
    if not set(surrogates["kind"]).issubset(SURROGATE_KINDS):
        raise SpatialRuleError(
            f"unknown surrogate kinds {set(surrogates['kind']) - SURROGATE_KINDS}"
        )
    if TERMINAL_SURROGATE not in set(surrogates["surrogate_id"]):
        raise SpatialRuleError(f"the {TERMINAL_SURROGATE} surrogate is required")
    for row in surrogates.itertuples(index=False):
        surrogate_gap_fill_order(surrogates, row.surrogate_id)
        files = {f for f in row.source_file_ids.split("|") if f}
        if files - source_file_ids:
            raise SpatialRuleError(
                f"{row.surrogate_id}: unknown sources {files - source_file_ids}"
            )
        # P8 (ships-near-coast-and-at-sea): each ship surrogate is one vessel class's AIS layer.
        if row.kind == "ship_density" and len(files) != 1:
            raise SpatialRuleError(f"{row.surrogate_id}: a ship surrogate reads one AIS layer")
        if row.kind == "osm_roads" and row.selector not in ROAD_SELECTORS:
            raise SpatialRuleError(f"{row.surrogate_id}: road selector must be {ROAD_SELECTORS}")

    # The rules: one per emission factor group, consistent with the group's factor method.
    if rules["group_id"].duplicated().any():
        raise SpatialRuleError("a group has more than one spatial rule")
    missing = set(groups["group_id"]) ^ set(rules["group_id"])
    if missing:
        raise SpatialRuleError(f"spatial rules and EF groups disagree on {sorted(missing)}")
    method = dict(zip(groups["group_id"], groups["factor_method"]))
    capss_groups = set(rules.loc[rules["district_basis"] == "capss", "group_id"])
    known = set(surrogates["surrogate_id"])
    facility_types = set(tables.stack_defaults["facility_type"])
    for row in rules.itertuples(index=False):
        where = f"spatial rule {row.group_id}"
        if (
            row.allocation_geometry not in ALLOCATION_GEOMETRIES
            or row.district_basis not in DISTRICT_BASES
        ):
            raise SpatialRuleError(f"{where}: bad allocation_geometry or district_basis")
        # Bookkeeping groups (factor method none or excluded) emit nothing on site, and only they
        # may skip spatial allocation.
        pseudo = method[row.group_id] in {"none", "excluded"}
        if pseudo != (row.allocation_geometry == "none") or pseudo != (
            row.district_basis == "none"
        ):
            raise SpatialRuleError(
                f"{where}: only no-emission groups take allocation_geometry none"
            )
        if row.allocation_geometry == "none":
            continue
        if row.surrogate_id not in known:
            raise SpatialRuleError(f"{where}: unknown surrogate {row.surrogate_id}")
        if (row.district_basis == "borrowed_group") != bool(row.district_pattern_group_id):
            raise SpatialRuleError(
                f"{where}: borrowed_group needs exactly a district_pattern_group_id"
            )
        # P9 (allocation-for-new-technologies): a group may only borrow the shares of a group that
        # has its own CAPSS 2021 shares, so borrowing never chains.
        if row.district_pattern_group_id and row.district_pattern_group_id not in capss_groups:
            raise SpatialRuleError(
                f"{where}: borrowed group {row.district_pattern_group_id} is not CAPSS-based"
            )
        if (row.allocation_geometry == "point") != bool(row.facility_type):
            raise SpatialRuleError(f"{where}: point rules, and only they, name a facility type")
        # C24 (ammonia-slip): a chain such as power_coal|cement needs defaults for every type.
        lacking = set(facility_chain(row.facility_type)) - facility_types
        if lacking:
            raise SpatialRuleError(f"{where}: no stack defaults for {sorted(lacking)}")
        if (row.allocation_geometry == "point") != (
            row.unlisted_allocation in UNLISTED_ALLOCATIONS
        ):
            raise SpatialRuleError(
                f"{where}: point rules need unlisted_allocation in {UNLISTED_ALLOCATIONS}"
            )

    # The road weights (P6), stack defaults (P13) and facilities (P11).
    roads = tables.road_weights
    if roads["fclass"].duplicated().any():
        raise SpatialRuleError("road class repeats")
    shares = roads[["ldv_share", "hdv_share", "bus_share"]].astype(float).sum(axis=1)
    if not np.allclose(shares, 1.0, atol=1e-6):
        raise SpatialRuleError("road vehicle shares must sum to one per class")
    _positive(roads, ("aadt_veh_per_day",), "road weights", blank_ok=False)
    _positive(tables.stack_defaults, STACK_PARAMETERS, "stack defaults", blank_ok=False)

    facilities = tables.facilities
    if facilities["facility_id"].duplicated().any():
        raise SpatialRuleError("facility_id repeats")
    if not set(facilities["facility_type"]).issubset(facility_types):
        raise SpatialRuleError("facility type without stack defaults")
    _positive(facilities, ("capacity_mw",), "facilities", blank_ok=True)
    _positive(facilities, STACK_PARAMETERS, "facilities", blank_ok=True)
    lat = facilities["latitude"].astype(float)
    lon = facilities["longitude"].astype(float)
    if not (
        lat.between(EMISSIONS_GRID.south, EMISSIONS_GRID.north).all()
        and lon.between(EMISSIONS_GRID.west, EMISSIONS_GRID.east).all()
    ):
        raise SpatialRuleError("facility coordinates fall outside the emissions grid")
    _validate_category_rules(tables.category_rules, known, facility_types)


def _validate_category_rules(
    category_rules: pd.DataFrame, surrogate_ids: set[str], facility_types: set[str]
) -> None:
    """Fail on a category placement row that could not be applied (P10, elevated-sources).

    Which groups a row touches depends on CAPSS, so ``check_placements`` checks that part when
    the build has mapped CAPSS 2021.
    """
    if category_rules["rule_id"].duplicated().any():
        raise SpatialRuleError("category placement rule_id repeats")
    for row in category_rules.itertuples(index=False):
        where = f"category placement {row.rule_id}"
        for column in ("capss_level1", "capss_level2", "capss_level3"):
            try:
                re.compile(getattr(row, column))
            except re.error as error:
                raise SpatialRuleError(f"{where}: bad {column} pattern ({error})") from error
        pollutants = set(row.pollutants.split("|"))
        if row.pollutants != "*" and not pollutants <= set(CAPSS_POLLUTANTS):
            raise SpatialRuleError(
                f"{where}: unknown pollutants {pollutants - set(CAPSS_POLLUTANTS)}"
            )
        if row.placement not in PLACEMENTS:
            raise SpatialRuleError(f"{where}: placement must be one of {sorted(PLACEMENTS)}")
        if (row.placement in UNTARGETED_PLACEMENTS) == bool(row.target):
            raise SpatialRuleError(
                f"{where}: stack and surrogate need a target, ground and dust none"
            )
        if row.placement == "stack" and set(facility_chain(row.target)) - facility_types:
            raise SpatialRuleError(f"{where}: no stack defaults for {row.target}")
        if row.placement == "surrogate" and row.target not in surrogate_ids:
            raise SpatialRuleError(f"{where}: unknown surrogate {row.target}")


def placement_key(placement: str, target: str) -> str:
    """How a placement is named in the allocation: ``ground``, ``dust``, ``stack:cement``, ..."""
    return placement if placement in UNTARGETED_PLACEMENTS else f"{placement}:{target}"


def check_placements(placed: dict[str, set[str]], rules: pd.DataFrame) -> None:
    """Fail where a category placement touches a group it cannot apply to (P10).

    ``placed`` lists, per group, the placement keys its CAPSS 2021 rows took. ``ground`` moves a
    stack group's rows to the ground, so it only applies to point groups. ``stack``,
    ``surrogate`` and ``dust`` move a ground-level group's rows, so they only apply to grid
    groups.
    """
    geometry = dict(zip(rules["group_id"], rules["allocation_geometry"]))
    for group_id, keys in placed.items():
        for key in keys:
            wanted = "point" if key == "ground" else "grid"
            if geometry.get(group_id) != wanted:
                raise SpatialRuleError(
                    f"category placement {key} reaches {group_id}, a "
                    f"{geometry.get(group_id, 'unknown')} group. It applies to {wanted} groups only"
                )


def facility_stacks(facilities: pd.DataFrame, defaults: pd.DataFrame) -> pd.DataFrame:
    """Facilities with every stack field filled, recording where each value came from.

    P13 (stack-parameters): a facility's own stack height, diameter, exit temperature (K) and
    exit velocity (m/s) where the facility table has them (KEPCO coal plants), else the default
    of its facility type (``gcam_kaist_stack_defaults.csv``).
    """
    merged = facilities.merge(defaults, on="facility_type", suffixes=("", "_default"))
    for column in STACK_PARAMETERS:
        own = pd.to_numeric(merged[column].replace("", np.nan), errors="coerce")
        merged[column] = own.fillna(merged[f"{column}_default"].astype(float))
    merged["stack_source"] = np.where(
        merged["stack_source"].astype(str).str.strip() != "",
        merged["stack_source"],
        "default: " + merged["source"],
    )
    for column in ("latitude", "longitude"):
        merged[column] = merged[column].astype(float)
    merged["capacity_mw"] = pd.to_numeric(
        merged["capacity_mw"].replace("", np.nan), errors="coerce"
    )
    return merged[list(FACILITY_COLUMNS)]


def main(argv: list[str] | None = None) -> None:
    """``make validate``: check the spatial tables and print a one-line summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true", help="check the tables and exit")
    parser.parse_args(argv)
    from nzk_emissions.factors.tables import load_ef_tables
    from nzk_emissions.spatial.sources import load_sources

    tables = load_spatial_tables()
    validate_spatial_tables(tables, load_ef_tables().groups, set(load_sources()["file_id"]))
    print(
        f"spatial tables valid: {len(tables.rules)} group rules, "
        f"{len(tables.surrogates)} surrogates, {len(tables.facilities)} facilities, "
        f"{len(tables.category_rules)} category placements"
    )


if __name__ == "__main__":
    main()

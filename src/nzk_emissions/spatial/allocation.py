"""Place each group's national mass, first by district shares, then in grid cells and stacks.

Each group's national total is split over the 250 districts (시군구) by the group's CAPSS 2021
district shares (``capss_district_mass``, ``district_shares``), pollutant by pollutant. Where CAPSS
gives the group none of a pollutant, that pollutant takes the group's average pattern, and a group
with no 2021 location takes another group's or a national surrogate's. Within a district, point
groups go to their facilities' stacks (``point_allocation``, ``stack_maps``), and grid groups
to the cells of their surrogate (``gridding_matrix``), walking the surrogate gap-filling order
where a district lacks the primary one. The category placement table moves some CAPSS categories
of a group elsewhere (``placement_fractions``): a stack group's fugitive rows to the ground, a
ground-level group's lime kilns to the cement stacks, passenger ships to their own AIS layer, and
charcoal kilns and open burning off population. Fugitive dust reaches the grid times each
cell's transportable fraction. ``allocate`` does all of this for one scenario-year. A group
whose open-sea mass is held at 2021 (C22) keeps that mass on the open sea and puts the rest on
its other districts (``open_sea_patterns``), so its district pattern changes with the year.

Reads: CAPSS 2021 and the CAPSS mapping rules (passed in by ``bundle.py`` and mapped with
``factors/mapping.py``), the spatial tables and category placements (``rules.py``), and from
``data/interim/spatial/`` (made by ``surrogates.py``) the surrogate weights, the district table, the district raster and
each cell's dust transportable fraction.
Writes: nothing (share matrices in memory, and ``bundle.py`` writes the files).
Decisions: P2 (district-shares-from-capss-2021), P5 (spatial-surrogates), P7
(livestock-on-farmland), P8 (ships-near-coast-and-at-sea), P9 (allocation-for-new-technologies),
P10 (elevated-sources), P11 (facility-list), P12 (surrogate-located-power-point-sources), P14
(missing-factors-add-nothing), P20 (rural-burning-off-population), P21
(fugitive-dust-transport-fraction), C22 (ships-and-flights-on-international-fuel), C24
(ammonia-slip)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse

from nzk_emissions.config.constants import CAPSS_POLLUTANTS, INMAP_POLLUTANTS
from nzk_emissions.config.paths import SPATIAL_INTERIM_DIR
from nzk_emissions.factors.mapping import assign_capss, map_capss
from nzk_emissions.spatial.districts import OPEN_SEA_ID, district_key
from nzk_emissions.spatial.grid import EMISSIONS_GRID, WORKING_GRID
from nzk_emissions.spatial.rules import (
    STACK_PARAMETERS,
    SpatialTables,
    facility_chain,
    facility_stacks,
    placement_key,
    surrogate_gap_fill_order,
)
from nzk_emissions.spatial.surrogates import (
    DISTRICT_RASTER_FILENAME,
    DISTRICTS_FILENAME,
    DUST_FRACTION_FILENAME,
    WEIGHTS_FILENAME,
)

# The columns that identify a CAPSS source category (three levels of source, then fuel).
CATEGORY = ["capss_level1", "capss_level2", "capss_level3", "capss_fuel"]
# The columns of point_allocation's facility shares, one row per (group, placement, district,
# stack).
POINT_SHARE_COLUMNS = [
    "group_id",
    "placement",
    "district_id",
    "point_id",
    "facility_type",
    "longitude",
    "latitude",
    *STACK_PARAMETERS,
    "share",
    "method",
]


class AllocationError(ValueError):
    """Raised when allocated mass does not equal the national mass (mass conservation)."""


def group_mass_table(national: pd.DataFrame, where: str) -> pd.DataFrame:
    """kg per group (rows) and pollutant (columns) for one scenario-year of the projection.

    P14 (missing-factors-add-nothing): a projection row without a mass (a ``nan`` multiplier,
    activity or GCAM mass) is refused: summed as usual it would become 0 kg and be recorded as
    allocated. A cell is blank only where
    the projection has no row for that group and pollutant.
    """
    missing = national.loc[national["emissions_kg"].isna(), ["group_id", "pollutant"]]
    if not missing.empty:
        pairs = sorted({f"{g}/{p}" for g, p in missing.itertuples(index=False, name=None)})
        raise AllocationError(
            f"{where}: no mass for {', '.join(pairs[:10])}; a missing factor, activity or "
            "multiplier cannot be allocated as zero"
        )
    return (
        national.groupby(["group_id", "pollutant"])["emissions_kg"]
        .sum(min_count=1)
        .unstack("pollutant")
    )


def category_placements(categories: pd.DataFrame, category_rules: pd.DataFrame) -> pd.Series:
    """The placement key of each (CAPSS category, pollutant) row: '' where no row matches.

    P10 (elevated-sources): the first row of the category placement table whose three levels
    fully match and whose pollutants include the row's pollutant gives ``ground``,
    ``stack:<facility chain>`` or ``surrogate:<surrogate_id>`` (``rules.placement_key``).
    """
    keys = pd.Series("", index=categories.index, dtype=object)
    open_rows = pd.Series(True, index=categories.index)
    for rule in category_rules.itertuples(index=False):
        hit = open_rows.copy()
        for column in ("capss_level1", "capss_level2", "capss_level3"):
            hit &= categories[column].astype(str).str.fullmatch(getattr(rule, column))
        if rule.pollutants != "*":
            hit &= categories["pollutant"].isin(rule.pollutants.split("|"))
        keys[hit] = placement_key(rule.placement, rule.target)
        open_rows &= ~hit
    return keys


def capss_district_mass(
    capss: pd.DataFrame, capss_rules: pd.DataFrame, category_rules: pd.DataFrame
) -> pd.DataFrame:
    """CAPSS 2021 mass per district, group, pollutant and placement, with the EF build's mapping.

    Each category goes to the group its first-matching rule names. Fuel-less direct-method
    rows are split over their candidate groups with the same national shares the factor
    build uses, so district masses add back to the calibrated group totals. ``placement`` is
    the category placement key (``category_placements``), '' for the group's own rule.
    """
    # Map CAPSS categories to groups exactly as the factor build does (factors/mapping.py), then
    # turn that into each category's share going to each group, per pollutant.
    national, _ = map_capss(capss, capss_rules)
    assigned, _ = assign_capss(national.loc[national["rule_id"] != ""])
    group_mass = assigned.melt(
        id_vars=[*CATEGORY, "group_id"],
        value_vars=list(CAPSS_POLLUTANTS),
        var_name="pollutant",
        value_name="kg",
    )
    category_mass = national.melt(
        id_vars=CATEGORY,
        value_vars=list(CAPSS_POLLUTANTS),
        var_name="pollutant",
        value_name="total",
    )
    shares = group_mass.merge(category_mass, on=[*CATEGORY, "pollutant"])
    shares = shares.loc[shares["total"] > 0]
    shares = (
        shares.assign(share=shares["kg"] / shares["total"])
        .groupby([*CATEGORY, "pollutant", "group_id"], as_index=False)["share"]
        .sum()
    )
    # Apply those category shares to each district's CAPSS rows: kg per district and group.
    district = capss.melt(
        id_vars=["province", "district", *CATEGORY],
        value_vars=list(CAPSS_POLLUTANTS),
        var_name="pollutant",
        value_name="kg",
    )
    district = district.loc[district["kg"] != 0]
    merged = district.merge(shares, on=[*CATEGORY, "pollutant"], how="inner")
    merged["kg"] = merged["kg"] * merged["share"]
    keys = merged[[*CATEGORY, "pollutant"]].drop_duplicates()
    keys["placement"] = category_placements(keys, category_rules)
    merged = merged.merge(keys, on=[*CATEGORY, "pollutant"])
    return merged.groupby(
        ["province", "district", "group_id", "pollutant", "placement"], as_index=False
    )["kg"].sum()


@dataclass
class SpatialInputs:
    """What ``surrogates.py`` built: the district table, the district raster and the weights.

    ``dust_fraction`` is each emissions-grid cell's transportable fraction of fugitive dust
    (P21, fugitive-dust-transport-fraction), flat in the grid's cell order.
    """

    districts: pd.DataFrame
    raster: np.ndarray
    weights: pd.DataFrame
    dust_fraction: np.ndarray | None = None

    @property
    def district_ids(self) -> np.ndarray:
        return self.districts["district_id"].to_numpy()


def load_spatial_inputs(surrogates_dir: Path = SPATIAL_INTERIM_DIR) -> SpatialInputs:
    """Read the surrogate step's outputs, and fail with the command to run if any is missing."""
    paths = [
        surrogates_dir / n
        for n in (
            DISTRICTS_FILENAME,
            DISTRICT_RASTER_FILENAME,
            WEIGHTS_FILENAME,
            DUST_FRACTION_FILENAME,
        )
    ]
    missing = [p.name for p in paths if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"{missing} missing in {surrogates_dir}; run `python -m nzk_emissions.spatial.surrogates`."
        )
    districts = pd.read_csv(paths[0], dtype={"district_code": str}, keep_default_na=False)
    return SpatialInputs(
        districts, np.load(paths[1]), pd.read_parquet(paths[2]), np.load(paths[3]).ravel()
    )


def _national_surrogate_shares(
    order: list[str], weights: pd.DataFrame, district_ids: np.ndarray
) -> pd.Series:
    """Each district's share of the whole country's surrogate weight, open sea excluded.

    Used for groups with no CAPSS location (P9, allocation-for-new-technologies). The first surrogate
    in the gap-filling order that has any weight anywhere is used.
    """
    for surrogate_id in order:
        per_district = (
            weights.loc[weights["surrogate_id"] == surrogate_id]
            .groupby("district_id")["weight"]
            .sum()
            .reindex(district_ids, fill_value=0.0)
        )
        # A national spread never puts mass on the open sea.
        if OPEN_SEA_ID in per_district.index:
            per_district.loc[OPEN_SEA_ID] = 0.0
        if per_district.sum() > 0:
            return per_district / per_district.sum()
    raise AllocationError(f"surrogate order {order} has no weight anywhere")


def _with_district_ids(district_mass: pd.DataFrame, inputs: SpatialInputs) -> pd.DataFrame:
    """The InMAP pollutants' rows of ``capss_district_mass``, with each district's district_id."""
    lookup = {
        district_key(s, g): int(i)
        for s, g, i in zip(
            inputs.districts["province"],
            inputs.districts["district"],
            inputs.districts["district_id"],
        )
    }
    mass = district_mass.loc[district_mass["pollutant"].isin(INMAP_POLLUTANTS)].copy()
    mass["district_id"] = [district_key(s, g) for s, g in zip(mass["province"], mass["district"])]
    unknown = sorted(set(mass["district_id"]) - set(lookup))
    if unknown:
        raise AllocationError(f"CAPSS districts without a boundary: {unknown}")
    mass["district_id"] = mass["district_id"].map(lookup)
    return mass


def placed_groups(district_mass: pd.DataFrame) -> dict[str, set[str]]:
    """The placement keys each group's CAPSS 2021 rows took (for ``rules.check_placements``)."""
    placed = district_mass.loc[(district_mass["placement"] != "") & (district_mass["kg"] > 0)]
    return {g: set(rows["placement"]) for g, rows in placed.groupby("group_id")}


def placement_fractions(
    district_mass: pd.DataFrame, inputs: SpatialInputs
) -> dict[str, dict[str, np.ndarray]]:
    """Per group and placement key: its fraction of the group's (pollutant x district) mass.

    P10 (elevated-sources): a point group releases its ``ground`` fraction at ground level and
    the rest from its stacks. A grid group puts its ``stack:<chain>`` fraction on the district's
    facilities of that chain and its ``surrogate:<id>`` fraction on that surrogate (P8, P20). Its
    ``dust`` fraction is fugitive dust, which stays on its own surrogate but reaches the grid
    only in part (P21). Constant in every year, like the district shares (P3).
    """
    mass = _with_district_ids(district_mass, inputs)
    position = {d: i for i, d in enumerate(inputs.district_ids)}
    fractions: dict[str, dict[str, np.ndarray]] = {}
    placed = mass.loc[(mass["placement"] != "") & (mass["kg"] > 0)]
    for group_id in placed["group_id"].unique():
        rows = mass.loc[mass["group_id"] == group_id]
        total = np.zeros((len(INMAP_POLLUTANTS), len(position)))
        parts = {
            k: np.zeros_like(total)
            for k in placed.loc[placed["group_id"] == group_id, "placement"].unique()
        }
        for p, pollutant in enumerate(INMAP_POLLUTANTS):
            sel = rows.loc[rows["pollutant"] == pollutant]
            columns = sel["district_id"].map(position).to_numpy()
            np.add.at(total[p], columns, sel["kg"].to_numpy())
            for key, part in parts.items():
                one = sel["placement"] == key
                np.add.at(part[p], columns[one.to_numpy()], sel.loc[one, "kg"].to_numpy())
        fractions[group_id] = {
            key: np.divide(part, total, out=np.zeros_like(total), where=total > 0)
            for key, part in parts.items()
        }
    return fractions


def district_shares(
    district_mass: pd.DataFrame,
    tables: SpatialTables,
    inputs: SpatialInputs,
) -> tuple[dict[str, np.ndarray], pd.DataFrame]:
    """Each group's (pollutant x district) share matrix and how it was derived.

    P2 (district-shares-from-capss-2021): a group's national mass is split over the districts
    in proportion to its CAPSS 2021 mass there, pollutant by pollutant. A pollutant the group's
    CAPSS rows never emit borrows the mean share pattern of the pollutants they do, so a
    proxy factor's mass lands where the group's activity is. P9 (allocation-for-new-technologies): a
    ``borrowed_group`` rule copies another group's shares, and a ``national`` rule spreads the
    national total over its surrogate. P3 (constant-district-shares): the result is built once and
    used for every year.

    Only the five pollutants InMAP takes are allocated (``INMAP_POLLUTANTS``).
    """
    district_ids = inputs.district_ids
    mass = _with_district_ids(district_mass, inputs)
    position = {d: i for i, d in enumerate(district_ids)}

    shares: dict[str, np.ndarray] = {}
    sources: list[dict[str, object]] = []
    rules = tables.rules.loc[tables.rules["allocation_geometry"] != "none"].set_index("group_id")
    # Groups with their own CAPSS 2021 mass.
    for group_id, rule in rules.loc[rules["district_basis"] == "capss"].iterrows():
        matrix = np.zeros((len(INMAP_POLLUTANTS), len(district_ids)))
        rows = mass.loc[mass["group_id"] == group_id]
        for p, pollutant in enumerate(INMAP_POLLUTANTS):
            sel = rows.loc[rows["pollutant"] == pollutant]
            for district_id, kg in zip(sel["district_id"], sel["kg"]):
                matrix[p, position[district_id]] += kg
        # Normalize each pollutant's row to shares. Rows with no CAPSS mass take the mean pattern.
        totals = matrix.sum(axis=1)
        has = totals > 0
        if has.any():
            matrix[has] /= totals[has, None]
            mean = matrix[has].mean(axis=0)
            matrix[~has] = mean / mean.sum()
            origin = "capss_2021_district_mass"
        else:
            # The group has CAPSS rules but no CAPSS mass in any InMAP pollutant: spread it
            # nationally over its surrogate instead.
            order = surrogate_gap_fill_order(tables.surrogates, rule["surrogate_id"])
            national = _national_surrogate_shares(order, inputs.weights, district_ids)
            matrix[:] = national.to_numpy()
            origin = "national_surrogate_no_capss_mass"
        shares[group_id] = matrix
        for p, pollutant in enumerate(INMAP_POLLUTANTS):
            sources.append(
                {
                    "group_id": group_id,
                    "pollutant": pollutant,
                    "share_origin": origin
                    if has[p] or origin != "capss_2021_district_mass"
                    else "mean_of_group_pollutants",
                }
            )
    # P9: groups with no 2021 location borrow another group's shares (DRI at the steelworks, ...).
    for group_id, rule in rules.loc[rules["district_basis"] == "borrowed_group"].iterrows():
        shares[group_id] = shares[rule["district_pattern_group_id"]].copy()
        sources += [
            {
                "group_id": group_id,
                "pollutant": p,
                "share_origin": f"borrowed:{rule['district_pattern_group_id']}",
            }
            for p in INMAP_POLLUTANTS
        ]
    # P9: groups with no CAPSS category at all spread over their surrogate nationally.
    for group_id, rule in rules.loc[rules["district_basis"] == "national"].iterrows():
        order = surrogate_gap_fill_order(tables.surrogates, rule["surrogate_id"])
        national = _national_surrogate_shares(order, inputs.weights, district_ids).to_numpy()
        shares[group_id] = np.tile(national, (len(INMAP_POLLUTANTS), 1))
        sources += [
            {"group_id": group_id, "pollutant": p, "share_origin": "national_surrogate"}
            for p in INMAP_POLLUTANTS
        ]
    # Mass conservation: every pollutant's shares must add up to the whole national total.
    for group_id, matrix in shares.items():
        if not np.allclose(matrix.sum(axis=1), 1.0, atol=1e-9):
            raise AllocationError(f"{group_id}: district shares do not sum to one")
    return shares, pd.DataFrame(sources)


@dataclass
class OpenSeaPattern:
    """Where a group's held open-sea mass and the rest of its mass go (pollutant x district).

    ``at_sea`` puts the held mass in the open-sea pseudo-district (a row of zeros for a pollutant
    the group has no open-sea mass of). ``rest`` is the group's district shares with the open
    sea set to 0 and each row renormalized, keeping the full row for a pollutant that is all at
    sea.
    """

    at_sea: np.ndarray
    rest: np.ndarray


def open_sea_patterns(
    shares: dict[str, np.ndarray], groups: list[str], inputs: SpatialInputs
) -> dict[str, OpenSeaPattern]:
    """The open-sea patterns of the groups whose open-sea mass is held at 2021.

    C22 (ships-and-flights-on-international-fuel): ``open_sea_held_2021`` groups hold their CAPSS
    2021 open-sea (바다) mass, which stays on the open sea, while the rest follows the year's
    activity over the group's other districts. Built once, from the CAPSS 2021 shares.
    """
    sea = np.flatnonzero(inputs.district_ids == OPEN_SEA_ID)
    patterns: dict[str, OpenSeaPattern] = {}
    for group_id in groups:
        matrix = shares[group_id]
        at_sea = np.zeros_like(matrix)
        rest = matrix.copy()
        if sea.size:
            at_sea[:, sea] = (matrix[:, sea] > 0).astype(float)
            rest[:, sea] = 0.0
        totals = rest.sum(axis=1)
        has = totals > 0
        rest[has] /= totals[has, None]
        rest[~has] = matrix[~has]
        patterns[group_id] = OpenSeaPattern(at_sea, rest)
    return patterns


def gridding_matrix(
    surrogate_id: str, tables: SpatialTables, inputs: SpatialInputs
) -> tuple[sparse.csr_matrix, pd.DataFrame]:
    """District-by-cell matrix whose rows sum to one, for one surrogate.

    P5 (spatial-surrogates): within a district, mass goes to the cells in proportion to the
    surrogate's weight there. A district with none of the surrogate uses the first one in the
    gap-filling order (primary, secondary, ..., uniform) that it has. P7
    (livestock-on-farmland) is one such rule: the livestock groups name the agland surrogate.
    Also returns the surrogate each district actually used (a diagnostic).
    """
    order = surrogate_gap_fill_order(tables.surrogates, surrogate_id)
    district_ids = inputs.district_ids
    weights = inputs.weights.loc[inputs.weights["surrogate_id"].isin(order)]
    totals = weights.groupby(["surrogate_id", "district_id"])["weight"].sum()
    # Pick, per district, the first surrogate in the order with positive weight there.
    chosen: dict[int, str] = {}
    for district_id in district_ids:
        for candidate in order:
            if totals.get((candidate, district_id), 0.0) > 0:
                chosen[int(district_id)] = candidate
                break
        else:
            chosen[int(district_id)] = ""
    picks = pd.DataFrame({"district_id": list(chosen), "used_surrogate_id": list(chosen.values())})
    selected = weights.merge(
        picks,
        left_on=["district_id", "surrogate_id"],
        right_on=["district_id", "used_surrogate_id"],
    )
    # Normalize within each district so the row sums to one.
    selected["w"] = selected["weight"] / selected.groupby("district_id")["weight"].transform("sum")
    position = pd.Series(np.arange(len(district_ids)), index=district_ids)
    matrix = sparse.csr_matrix(
        (
            selected["w"].to_numpy(),
            (position[selected["district_id"]].to_numpy(), selected["cell"].to_numpy()),
        ),
        shape=(len(district_ids), EMISSIONS_GRID.size),
    )
    picks["surrogate_id"] = surrogate_id
    return matrix, picks


def _cell_center(cell: int) -> tuple[float, float]:
    """Longitude and latitude of an emissions-grid cell's center, from its flat index."""
    row, col = divmod(int(cell), EMISSIONS_GRID.nx)
    return float(EMISSIONS_GRID.lon_centers()[col]), float(EMISSIONS_GRID.lat_centers()[row])


def point_allocation(
    tables: SpatialTables,
    inputs: SpatialInputs,
    gridding_matrices: dict[str, sparse.csr_matrix],
    placements: dict[str, dict[str, np.ndarray]] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Facility shares for every (point group, district), and for every stack placement.

    P10 (elevated-sources), P11 (facility-list), P12 (surrogate-located-power-point-sources). Mass goes
    to the district's facilities of the rule's type, else to any facility of the same family (for
    example another fuel's power plant). A ``facility_type`` chain such as ``power_coal|cement``
    (C24, ammonia-slip) tries each type in turn, its own type and then its family, and takes the
    first one the district has. A district with none gets a surrogate-located point source of
    the chain's first type at the peak cell of its gridding-matrix row when the rule says
    ``surrogate_located``. Under ``grid`` it has no row here and its mass stays on the ground grid
    (fuel depots, cement grinding, and other low releases). Several facilities in one district
    split the mass by capacity (MW) when all have one, else equally.

    ``placements`` (``placement_fractions``) adds, for a grid group's ``stack:<chain>``
    placement, rows for that chain with unlisted districts left on the group's surrogate. The
    ``placement`` column says which rows are which ('' for the group's own rule).

    Returns the facility shares and the facility table with its district.
    """
    facilities = facility_stacks(tables.facilities, tables.stack_defaults)
    lookup = {
        district_key(s, g): int(i)
        for s, g, i in zip(
            inputs.districts["province"],
            inputs.districts["district"],
            inputs.districts["district_id"],
        )
    }
    facilities["district_id"] = [
        lookup.get(district_key(s, g), 0)
        for s, g in zip(facilities["province"], facilities["district"])
    ]
    if (facilities["district_id"] == 0).any():
        bad = facilities.loc[facilities["district_id"] == 0, "facility_id"].tolist()
        raise AllocationError(f"facilities in unknown districts: {bad}")
    # Check that each facility's coordinates lie in the district it is listed under. A pixel
    # outside every district or in the open sea (a plant on reclaimed land) is let through.
    index = WORKING_GRID.flat_index(facilities["longitude"], facilities["latitude"])
    on_grid = inputs.raster.ravel()[index]
    mismatch = (on_grid > 0) & (on_grid != OPEN_SEA_ID) & (on_grid != facilities["district_id"])
    if mismatch.any():
        bad = facilities.loc[mismatch, ["facility_id", "district"]].to_dict("records")
        raise AllocationError(f"facility coordinates fall in another district: {bad}")
    # The family is the facility type's first word: power_coal and power_gas are both "power".
    facilities["family"] = facilities["facility_type"].str.split("_").str[0]
    defaults = tables.stack_defaults.set_index("facility_type")

    # The groups' own point rules, then one pseudo-rule per grid group's stack placement.
    point_rules = [
        (r.group_id, "", r.facility_type, r.surrogate_id, r.unlisted_allocation)
        for r in tables.rules.loc[tables.rules["allocation_geometry"] == "point"].itertuples()
    ]
    surrogate_of = dict(zip(tables.rules["group_id"], tables.rules["surrogate_id"]))
    for group_id, keys in sorted((placements or {}).items()):
        for key in sorted(k for k in keys if k.startswith("stack:")):
            chain = key.removeprefix("stack:")
            point_rules.append((group_id, key, chain, surrogate_of[group_id], "grid"))

    rows: list[dict[str, object]] = []
    position = {int(d): i for i, d in enumerate(inputs.district_ids)}
    # Each district's facilities of each type and of each family, grouped once here rather
    # than filtered again for every rule and district. A district with none of a type or family
    # has no entry, and the lookups below give an empty table.
    of_type = {key: subset for key, subset in facilities.groupby(["district_id", "facility_type"])}
    of_family = {key: subset for key, subset in facilities.groupby(["district_id", "family"])}
    no_facilities = facilities.iloc[0:0]
    for group_id, placement, facility_type, surrogate_id, unlisted in point_rules:
        matrix = gridding_matrices[surrogate_id]
        chain = facility_chain(facility_type)
        for district_id in inputs.district_ids:
            district_id = int(district_id)
            own, method = no_facilities, "facility"
            for wanted in chain:
                own, method = of_type.get((district_id, wanted), no_facilities), "facility"
                if own.empty:
                    family = wanted.split("_")[0]
                    own = of_family.get((district_id, family), no_facilities)
                    method = "same_family_facility"
                if not own.empty:
                    break
            if own.empty and unlisted == "grid":
                continue  # no row: the district's mass stays on the ground grid
            if own.empty:
                # P12: a surrogate-located stack at the peak cell of the district's row
                # of the rule's surrogate, with the first type's default stack parameters.
                matrix_row = matrix.getrow(position[district_id])
                cell = int(matrix_row.indices[np.argmax(matrix_row.data)])
                lon, lat = _cell_center(cell)
                stack = defaults.loc[chain[0]]
                rows.append(
                    {
                        "group_id": group_id,
                        "placement": placement,
                        "district_id": district_id,
                        "point_id": f"surrogate_located_{chain[0]}_{district_id}",
                        "facility_type": chain[0],
                        "longitude": lon,
                        "latitude": lat,
                        **{c: float(stack[c]) for c in STACK_PARAMETERS},
                        "share": 1.0,
                        "method": "surrogate_located",
                    }
                )
                continue
            # Split over the listed facilities by capacity, or equally if any capacity is blank.
            capacity = own["capacity_mw"]
            split = capacity / capacity.sum() if capacity.notna().all() else 1.0 / len(own)
            for (_, facility), share in zip(
                own.iterrows(), np.broadcast_to(np.asarray(split, dtype=float), (len(own),))
            ):
                rows.append(
                    {
                        "group_id": group_id,
                        "placement": placement,
                        "district_id": district_id,
                        "point_id": facility["facility_id"],
                        "facility_type": facility["facility_type"],
                        "longitude": facility["longitude"],
                        "latitude": facility["latitude"],
                        **{c: float(facility[c]) for c in STACK_PARAMETERS},
                        "share": float(share),
                        "method": method
                        + ("_by_capacity" if capacity.notna().all() and len(own) > 1 else ""),
                    }
                )
    return pd.DataFrame(rows, columns=POINT_SHARE_COLUMNS), facilities


def _with_held_open_sea(
    districts_kg: np.ndarray,
    vector: np.ndarray,
    held: pd.DataFrame,
    group_id: str,
    pattern: OpenSeaPattern,
) -> np.ndarray:
    """A group's district kg with its held open-sea kg at sea and the rest on its other shares."""
    held_kg = np.array(
        [
            float(held.at[group_id, p])
            if group_id in held.index and p in held.columns and pd.notna(held.at[group_id, p])
            else np.nan
            for p in INMAP_POLLUTANTS
        ]
    )
    has = ~np.isnan(held_kg)
    if not has.any():
        return districts_kg
    # Held mass needs an open-sea cell to go to, or it would be lost.
    lost = has & (held_kg > 0) & (pattern.at_sea.sum(axis=1) <= 0)
    if lost.any():
        names = [p for p, x in zip(INMAP_POLLUTANTS, lost) if x]
        raise AllocationError(f"{group_id}: held {names} mass but no open-sea share to hold it")
    out = districts_kg.copy()
    h = held_kg[has]
    out[has] = h[:, None] * pattern.at_sea[has] + (vector[has] - h)[:, None] * pattern.rest[has]
    return out


@dataclass
class Stacks:
    """Where the stacked mass goes: one district-by-stack share matrix per group and placement.

    The maps are keyed by (group, placement): (group, '') for a point group's own rule, and
    (group, 'stack:<chain>') for a grid group's stack placement (P10, elevated-sources).
    """

    point_ids: list[str]  # every stack, in the order of the matrices' columns
    maps: dict[tuple[str, str], sparse.csr_matrix]  # district x stack shares
    meta: pd.DataFrame  # one row per stack (index point_id): type, location, stack parameters
    # each district's share left on the ground, per map
    grid_share: dict[tuple[str, str], np.ndarray]
    # per group and placement key: (pollutant x district) fraction placed by the category
    # placement table (``placement_fractions``)
    placements: dict[str, dict[str, np.ndarray]]


def stack_maps(
    point_shares: pd.DataFrame,
    district_ids: np.ndarray,
    active: pd.DataFrame,
    placements: dict[str, dict[str, np.ndarray]] | None = None,
) -> Stacks:
    """The share matrices of ``point_allocation``'s facility shares.

    For each point group and each grid group's stack placement: a district x stack matrix of
    shares, and each district's share left on the ground (1 where no stack takes its mass).
    ``placements`` (``placement_fractions``) is kept for the active groups only.
    """
    if "placement" not in point_shares.columns:
        point_shares = point_shares.assign(placement="")
    position = {int(d): i for i, d in enumerate(district_ids)}
    point_ids = point_shares["point_id"].drop_duplicates().tolist()
    point_index = {p: i for i, p in enumerate(point_ids)}
    point_maps: dict[tuple[str, str], sparse.csr_matrix] = {}
    for (group_id, placement), rows in point_shares.groupby(["group_id", "placement"]):
        point_maps[(group_id, placement)] = sparse.csr_matrix(
            (
                rows["share"].to_numpy(),
                (
                    rows["district_id"].map(position).to_numpy(),
                    rows["point_id"].map(point_index).to_numpy(),
                ),
            ),
            shape=(len(district_ids), len(point_ids)),
        )
    empty = sparse.csr_matrix((len(district_ids), len(point_ids)))
    for group_id in active.loc[active["allocation_geometry"] == "point", "group_id"]:
        # No facility of its family anywhere and unlisted districts go to the grid: an empty
        # map, so all of the group's mass stays on the ground grid.
        point_maps.setdefault((group_id, ""), empty)
    kept = {g: f for g, f in (placements or {}).items() if g in set(active["group_id"])}
    for group_id, fractions in kept.items():
        for key in fractions:
            if key.startswith("stack:"):
                point_maps.setdefault((group_id, key), empty)
    point_meta = point_shares.drop_duplicates("point_id").set_index("point_id").loc[point_ids]
    # The stack's label: how its groups reach it, without the capacity split, or "mixed" when
    # they reach it in different ways. point_allocation.csv has each group's full method.
    base = point_shares["method"].str.removesuffix("_by_capacity")
    methods = base.groupby(point_shares["point_id"]).unique().loc[point_ids]
    point_meta["method"] = [m[0] if len(m) == 1 else "mixed" for m in methods]
    grid_share = {
        key: 1.0 - np.asarray(matrix.sum(axis=1)).ravel() for key, matrix in point_maps.items()
    }
    return Stacks(point_ids, point_maps, point_meta, grid_share, kept)


def allocate(  # noqa: PLR0912, PLR0913
    mass: pd.DataFrame,
    active: pd.DataFrame,
    shares: dict[str, np.ndarray],
    stacks: Stacks,
    gridding_matrices: dict[str, sparse.csr_matrix],
    held: pd.DataFrame | None = None,
    held_patterns: dict[str, OpenSeaPattern] | None = None,
    dust_fraction: np.ndarray | None = None,
) -> tuple[dict[str, np.ndarray], np.ndarray, dict[str, np.ndarray], np.ndarray]:
    """One scenario-year's group masses (``group_mass_table``) on the ground grid and the stacks.

    Each group's national mass is split over the districts by its share matrix
    (``district_shares``). A point group's district mass goes to its stacks, except its
    ground-level fraction (P10, elevated-sources) and what no stack takes. A grid group's
    stack placement goes to its stacks, and a surrogate placement to that surrogate (P10). Ground
    mass goes to the cells of the rule's surrogate (``gridding_matrix``). P3
    (constant-district-shares): the same share matrices serve every scenario-year. Only the national masses change. A group or pollutant with no mass allocates
    nothing (P14, missing-factors-add-nothing). ``group_mass_table`` has already refused a missing
    mass. Returns the ground grid per pollutant (kg per cell), the stack masses
    (pollutant x stack), each group's district masses (pollutant x district) and the fugitive
    dust kg per pollutant that does not reach InMAP.

    P21 (fugitive-dust-transport-fraction): a grid group's ``dust`` fraction goes on its own
    surrogate, and each cell keeps it times ``dust_fraction`` (``SpatialInputs.dust_fraction``).
    The rest is the returned kg that does not reach InMAP.

    ``held`` (kg per group and pollutant, NaN where nothing is held) and ``held_patterns``
    (``open_sea_patterns``) apply C22 (ships-and-flights-on-international-fuel): a group's held kg
    goes to the open sea, and the rest of its national kg to its other districts. A pollutant
    without a held value keeps the group's shares.
    """
    geometry_of = dict(zip(active["group_id"], active["allocation_geometry"]))
    surrogate_of = dict(zip(active["group_id"], active["surrogate_id"]))
    grid = {p: np.zeros(EMISSIONS_GRID.size) for p in INMAP_POLLUTANTS}
    by_surrogate: dict[str, np.ndarray] = {}
    dust_by_surrogate: dict[str, np.ndarray] = {}
    point_mass = np.zeros((len(INMAP_POLLUTANTS), len(stacks.point_ids)))
    by_district: dict[str, np.ndarray] = {}
    for group_id in active["group_id"]:
        # National kg of each InMAP pollutant for this group (blank -> 0: nothing to allocate).
        vector = np.array(
            [
                float(mass.at[group_id, p])
                if group_id in mass.index and p in mass.columns and pd.notna(mass.at[group_id, p])
                else 0.0
                for p in INMAP_POLLUTANTS
            ]
        )
        # kg per pollutant and district = national kg x district share.
        districts_kg = vector[:, None] * shares[group_id]
        if held is not None and held_patterns and group_id in held_patterns:
            districts_kg = _with_held_open_sea(
                districts_kg, vector, held, group_id, held_patterns[group_id]
            )
        by_district[group_id] = districts_kg
        key = surrogate_of[group_id]
        fractions = stacks.placements.get(group_id, {})
        if geometry_of[group_id] == "point":
            # P10: the ground-level fraction stays on the ground, and the rest goes to the stacks.
            at_ground = districts_kg * fractions.get("ground", 0.0)
            stacked = districts_kg - at_ground
            point_mass += stacked @ stacks.maps[(group_id, "")]
            on_ground = at_ground + stacked * stacks.grid_share[(group_id, "")]
            if on_ground.any():
                by_surrogate[key] = by_surrogate.get(key, 0) + on_ground
            continue
        # A grid group: its placed fractions go to their stacks or surrogates (P10), and the
        # rest, with whatever no stack takes, to its own surrogate.
        rest = districts_kg
        for placement, fraction in fractions.items():
            moved = districts_kg * fraction
            rest = rest - moved
            if placement.startswith("stack:"):
                point_mass += moved @ stacks.maps[(group_id, placement)]
                rest = rest + moved * stacks.grid_share[(group_id, placement)]
            elif placement == "dust":
                dust_by_surrogate[key] = dust_by_surrogate.get(key, 0) + moved
            else:
                target = placement.removeprefix("surrogate:")
                by_surrogate[target] = by_surrogate.get(target, 0) + moved
        by_surrogate[key] = by_surrogate.get(key, 0) + rest
    # Ground-level mass is summed per surrogate first, so each gridding matrix is applied once.
    for surrogate_id, districts_kg in by_surrogate.items():
        cells = sparse.csr_matrix(districts_kg) @ gridding_matrices[surrogate_id]
        for p, pollutant in enumerate(INMAP_POLLUTANTS):
            grid[pollutant] += cells.getrow(p).toarray().ravel()
    # P21: fugitive dust is gridded the same way, then each cell keeps its transportable fraction.
    not_transported = np.zeros(len(INMAP_POLLUTANTS))
    if dust_by_surrogate and dust_fraction is None:
        raise AllocationError("fugitive dust rows need the cells' transportable fractions")
    for surrogate_id, districts_kg in dust_by_surrogate.items():
        cells = (sparse.csr_matrix(districts_kg) @ gridding_matrices[surrogate_id]).toarray()
        kept = cells * dust_fraction
        not_transported += cells.sum(axis=1) - kept.sum(axis=1)
        for p, pollutant in enumerate(INMAP_POLLUTANTS):
            grid[pollutant] += kept[p]
    return grid, point_mass, by_district, not_transported

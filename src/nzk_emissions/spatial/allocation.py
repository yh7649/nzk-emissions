"""Place each group's national mass, first by district shares, then in grid cells and stacks.

Each group's national total is split over the 250 districts (시군구) by the group's CAPSS 2021
district shares (``capss_district_mass``, ``district_shares``), pollutant by pollutant. Where CAPSS
gives the group none of a pollutant, that pollutant takes the group's average pattern, and a group
with no 2021 location takes another group's or a national surrogate's. Within a district, point
groups go to their facilities' stacks (``point_allocation``, ``stack_maps``), except what
evaporates at ground level (``ground_level_fractions``). Grid groups go to the cells of their
surrogate (``gridding_matrix``), walking the surrogate gap-filling order where a district lacks
the primary one. ``allocate`` does all of this for one scenario-year.

Reads: CAPSS 2021 and the CAPSS mapping rules (passed in by ``bundle.py`` and mapped with
``factors/mapping.py``), the spatial tables (``rules.py``), and from ``data/interim/spatial/``
(made by ``surrogates.py``) the surrogate weights, the district table and the district raster.
Writes: nothing (share matrices in memory, and ``bundle.py`` writes the files).
Decisions: P2 (district-shares-from-capss-2021), P5 (spatial-surrogates), P7
(livestock-on-farmland), P9 (allocation-for-new-technologies), P10 (elevated-sources), P11
(facility-list), P12 (surrogate-located-power-point-sources), P14 (missing-factors-add-nothing)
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
    facility_stacks,
    surrogate_gap_fill_order,
)
from nzk_emissions.spatial.surrogates import (
    DISTRICT_RASTER_FILENAME,
    DISTRICTS_FILENAME,
    WEIGHTS_FILENAME,
)

# The columns that identify a CAPSS source category (three levels of source, then fuel).
CATEGORY = ["capss_level1", "capss_level2", "capss_level3", "capss_fuel"]
# P10 (elevated-sources): CAPSS categories whose VOC evaporates from tanks and loading at ground
# level, not from a stack: fuel transport and storage (terminals, depots, filling stations) and
# refinery product storage and handling. A point group releases their share at ground level in
# every district, its facilities' districts included.
GROUND_LEVEL_LEVEL1 = "에너지수송 및 저장"
GROUND_LEVEL_LEVEL3 = "석유제품 저장 및 취급"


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


def released_at_ground(categories: pd.DataFrame) -> pd.Series:
    """True for the CAPSS rows released at ground level even in a stack group (P10)."""
    return (categories["capss_level1"] == GROUND_LEVEL_LEVEL1) | (
        categories["capss_level3"] == GROUND_LEVEL_LEVEL3
    )


def capss_district_mass(capss: pd.DataFrame, capss_rules: pd.DataFrame) -> pd.DataFrame:
    """CAPSS 2021 mass per district, group and pollutant, with the EF build's mapping.

    Each category goes to the group its first-matching rule names. Fuel-less direct-method
    rows are split over their candidate groups with the same national shares the factor
    build uses, so district masses add back to the calibrated group totals. ``ground_kg`` is
    the part from categories released at ground level (``released_at_ground``).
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
    merged["ground_kg"] = merged["kg"].where(released_at_ground(merged), 0.0)
    return merged.groupby(["province", "district", "group_id", "pollutant"], as_index=False)[
        ["kg", "ground_kg"]
    ].sum()


@dataclass
class SpatialInputs:
    """What ``surrogates.py`` built: the district table, the district raster and the weights."""

    districts: pd.DataFrame
    raster: np.ndarray
    weights: pd.DataFrame

    @property
    def district_ids(self) -> np.ndarray:
        return self.districts["district_id"].to_numpy()


def load_spatial_inputs(surrogates_dir: Path = SPATIAL_INTERIM_DIR) -> SpatialInputs:
    """Read the surrogate step's outputs, and fail with the command to run if any is missing."""
    paths = [
        surrogates_dir / n
        for n in (DISTRICTS_FILENAME, DISTRICT_RASTER_FILENAME, WEIGHTS_FILENAME)
    ]
    missing = [p.name for p in paths if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"{missing} missing in {surrogates_dir}; run `python -m nzk_emissions.spatial.surrogates`."
        )
    districts = pd.read_csv(paths[0], dtype={"district_code": str}, keep_default_na=False)
    return SpatialInputs(districts, np.load(paths[1]), pd.read_parquet(paths[2]))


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


def ground_level_fractions(
    district_mass: pd.DataFrame, inputs: SpatialInputs
) -> dict[str, np.ndarray]:
    """Per group with ground-level CAPSS rows: their fraction of its (pollutant x district) mass.

    P10 (elevated-sources): a point group releases this fraction at ground level and the rest
    from its stacks. Constant in every year, like the district shares (P3).
    """
    mass = _with_district_ids(district_mass, inputs)
    position = {d: i for i, d in enumerate(inputs.district_ids)}
    fractions: dict[str, np.ndarray] = {}
    for group_id in mass.loc[mass["ground_kg"] > 0, "group_id"].unique():
        rows = mass.loc[mass["group_id"] == group_id]
        total = np.zeros((len(INMAP_POLLUTANTS), len(position)))
        ground = np.zeros_like(total)
        for p, pollutant in enumerate(INMAP_POLLUTANTS):
            sel = rows.loc[rows["pollutant"] == pollutant]
            columns = sel["district_id"].map(position).to_numpy()
            np.add.at(total[p], columns, sel["kg"].to_numpy())
            np.add.at(ground[p], columns, sel["ground_kg"].to_numpy())
        fractions[group_id] = np.divide(ground, total, out=np.zeros_like(total), where=total > 0)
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
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Facility shares for every (point group, district).

    P10 (elevated-sources), P11 (facility-list), P12 (surrogate-located-power-point-sources). Mass goes
    to the district's facilities of the rule's type, else to any facility of the same family (for
    example another fuel's power plant). A district with neither gets a surrogate-located point
    source at the peak cell of its gridding-matrix row when the rule says ``surrogate_located``.
    Under ``grid`` it has no row here and its mass stays on the ground grid (fuel depots, cement
    grinding, and other low releases). Several facilities in one district split the mass by
    capacity (MW) when all have one, else equally.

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

    rows: list[dict[str, object]] = []
    point_rules = tables.rules.loc[tables.rules["allocation_geometry"] == "point"]
    position = {int(d): i for i, d in enumerate(inputs.district_ids)}
    for rule in point_rules.itertuples(index=False):
        matrix = gridding_matrices[rule.surrogate_id]
        family = rule.facility_type.split("_")[0]
        for district_id in inputs.district_ids:
            district_id = int(district_id)
            here = facilities.loc[facilities["district_id"] == district_id]
            own = here.loc[here["facility_type"] == rule.facility_type]
            method = "facility"
            if own.empty:
                own = here.loc[here["family"] == family]
                method = "same_family_facility"
            if own.empty and rule.unlisted_allocation == "grid":
                continue  # no row: the district's mass stays on the ground grid
            if own.empty:
                # P12: a surrogate-located stack at the peak cell of the district's row
                # of the rule's surrogate, with the facility type's default stack parameters.
                matrix_row = matrix.getrow(position[district_id])
                cell = int(matrix_row.indices[np.argmax(matrix_row.data)])
                lon, lat = _cell_center(cell)
                stack = defaults.loc[rule.facility_type]
                rows.append(
                    {
                        "group_id": rule.group_id,
                        "district_id": district_id,
                        "point_id": f"surrogate_located_{rule.facility_type}_{district_id}",
                        "facility_type": rule.facility_type,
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
                        "group_id": rule.group_id,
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
    return pd.DataFrame(rows), facilities


@dataclass
class Stacks:
    """Where the point groups' mass goes: one district-by-stack share matrix per group."""

    point_ids: list[str]  # every stack, in the order of the matrices' columns
    maps: dict[str, sparse.csr_matrix]  # per point group: district x stack shares
    meta: pd.DataFrame  # one row per stack (index point_id): type, location, stack parameters
    grid_share: dict[str, np.ndarray]  # per point group: each district's share left on the ground
    # per point group with ground-level CAPSS rows: (pollutant x district) fraction released at
    # ground level before any goes to a stack (``ground_level_fractions``)
    ground_fraction: dict[str, np.ndarray]


def stack_maps(
    point_shares: pd.DataFrame,
    district_ids: np.ndarray,
    active: pd.DataFrame,
    ground_fraction: dict[str, np.ndarray] | None = None,
) -> Stacks:
    """The share matrices of ``point_allocation``'s facility shares, for every point group.

    For each point group: a district x stack matrix of shares, and each district's share left on
    the ground (1 where no stack takes its mass). ``ground_fraction`` (``ground_level_fractions``)
    is kept for the point groups only.
    """
    position = {int(d): i for i, d in enumerate(district_ids)}
    point_ids = point_shares["point_id"].drop_duplicates().tolist()
    point_index = {p: i for i, p in enumerate(point_ids)}
    point_maps: dict[str, sparse.csr_matrix] = {}
    for group_id, rows in point_shares.groupby("group_id"):
        point_maps[group_id] = sparse.csr_matrix(
            (
                rows["share"].to_numpy(),
                (
                    rows["district_id"].map(position).to_numpy(),
                    rows["point_id"].map(point_index).to_numpy(),
                ),
            ),
            shape=(len(district_ids), len(point_ids)),
        )
    for group_id in active.loc[active["allocation_geometry"] == "point", "group_id"]:
        # No facility of its family anywhere and unlisted districts go to the grid: an empty
        # map, so all of the group's mass stays on the ground grid.
        point_maps.setdefault(group_id, sparse.csr_matrix((len(district_ids), len(point_ids))))
    point_meta = point_shares.drop_duplicates("point_id").set_index("point_id").loc[point_ids]
    # The stack's label: how its groups reach it, without the capacity split, or "mixed" when
    # they reach it in different ways. point_allocation.csv has each group's full method.
    base = point_shares["method"].str.removesuffix("_by_capacity")
    methods = base.groupby(point_shares["point_id"]).unique().loc[point_ids]
    point_meta["method"] = [m[0] if len(m) == 1 else "mixed" for m in methods]
    grid_share: dict[str, np.ndarray] = {}
    for group_id in point_maps:
        point_share = np.asarray(point_maps[group_id].sum(axis=1)).ravel()
        grid_share[group_id] = 1.0 - point_share
    ground = {g: f for g, f in (ground_fraction or {}).items() if g in point_maps}
    return Stacks(point_ids, point_maps, point_meta, grid_share, ground)


def allocate(
    mass: pd.DataFrame,
    active: pd.DataFrame,
    shares: dict[str, np.ndarray],
    stacks: Stacks,
    gridding_matrices: dict[str, sparse.csr_matrix],
) -> tuple[dict[str, np.ndarray], np.ndarray, dict[str, np.ndarray]]:
    """One scenario-year's group masses (``group_mass_table``) on the ground grid and the stacks.

    Each group's national mass is split over the districts by its share matrix
    (``district_shares``). A point group's district mass goes to its stacks, except its
    ground-level fraction (P10, elevated-sources) and what no stack takes. Ground mass goes to
    the cells of the rule's surrogate (``gridding_matrix``). P3 (constant-district-shares): the same share matrices serve every
    scenario-year. Only the national masses change. A group or pollutant with no mass allocates
    nothing (P14, missing-factors-add-nothing). ``group_mass_table`` has already refused a missing
    mass. Returns the ground grid per pollutant (kg per cell), the stack masses
    (pollutant x stack) and each group's district masses (pollutant x district).
    """
    geometry_of = dict(zip(active["group_id"], active["allocation_geometry"]))
    surrogate_of = dict(zip(active["group_id"], active["surrogate_id"]))
    grid = {p: np.zeros(EMISSIONS_GRID.size) for p in INMAP_POLLUTANTS}
    by_surrogate: dict[str, np.ndarray] = {}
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
        by_district[group_id] = districts_kg
        key = surrogate_of[group_id]
        if geometry_of[group_id] == "point":
            # P10: the ground-level fraction stays on the ground, and the rest goes to the stacks.
            at_ground = districts_kg * stacks.ground_fraction.get(group_id, 0.0)
            stacked = districts_kg - at_ground
            point_mass += stacked @ stacks.maps[group_id]
            on_ground = at_ground + stacked * stacks.grid_share[group_id]
            if on_ground.any():
                by_surrogate[key] = by_surrogate.get(key, 0) + on_ground
        else:
            by_surrogate[key] = by_surrogate.get(key, 0) + districts_kg
    # Ground-level mass is summed per surrogate first, so each gridding matrix is applied once.
    for surrogate_id, districts_kg in by_surrogate.items():
        cells = sparse.csr_matrix(districts_kg) @ gridding_matrices[surrogate_id]
        for p, pollutant in enumerate(INMAP_POLLUTANTS):
            grid[pollutant] += cells.getrow(p).toarray().ravel()
    return grid, point_mass, by_district

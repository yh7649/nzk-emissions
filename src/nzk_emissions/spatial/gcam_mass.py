"""Allocate GCAM's own emission masses instead of this package's (``build --mass-source gcam``).

By default the build computes each group's mass from GCAM's activity and the Korean factors. With
``--mass-source gcam`` it takes the masses GCAM itself reports per technology (APHIAM's emissions
tables, ``aphiam/gcam-activity/1``), holds the ship groups at 2021 (below) and allocates the
result: same groups, same district shares and surrogates, same emissions bundle. That is the main
runs' mode (S5 (gcam-emissions-for-main-runs)), meant for a GCAM-KAIST that loads the CAPSS-based
non-CO2 input files (``docs/gcam_nonco2.md``). Against a core GCAM, or a GCAM-KAIST without those
files, it puts that GCAM's own CEDS-based emissions on the map.

Spatial allocation works per emission group, but GCAM reports one number per technology and
species, and several groups can share a technology (a petrol car's NMVOC is exhaust plus
fuel-station evaporation, and a power plant's NH3 includes SCR slip). Each technology's mass is
split over the groups whose emission object it is (``gcam_nonco2/gcam_emission_objects.py``) in
proportion to what this package's own factors put there that year. Where the factors put nothing
there, the mass goes to the first group the rules give that technology, then to the group a booked
technology belongs to, and otherwise to ``oth_population_scaled`` and is reported as unmapped, so
no mass is dropped.

A pollutant GCAM does not carry at all for the region (core GCAM has no PM2.5) cannot come
from GCAM. Writing it as zero would hide it, so it keeps this package's own masses, and the
manifest records the source of every pollutant. ``gcam_mass_coverage.csv`` also lists the
mass this package's factors would put on technologies and species GCAM has no emission object
for. That mass is not added to a pollutant GCAM carries.

The ship groups are held at 2021 as in package mode (``combine``). Fishing and leisure boats keep
all of their 2021 mass (C23), because no fuel in GCAM-KAIST stands for fishing and the boats
would otherwise fade as cargo ships change fuel. Cargo and passenger ships keep their open-sea
part (C22). The held mass is GCAM's own 2021 mass in the same scenario, so after 2021 it follows
neither GCAM's fuel nor its pollution controls. After 2021 the bundle's total therefore differs
from GCAM's by what the holds change. ``gcam_mass_coverage.csv`` shows both (``gcam_kg`` and
``bundle_kg``), and ``gcam_mass_by_group.csv`` keeps GCAM's masses as they are before the holds.

Reads: GCAM's emissions per technology and species (APHIAM's ``aphiam/gcam-activity/1``
emissions tables, passed in by ``run/cli.py``). Also the emission object map
(``gcam_nonco2/gcam_emission_objects.py``), this package's implied factors and technology
members, and the groups' trajectories and open-sea shares (``factors/``), all passed in by
``bundle.py``.
Writes: nothing (tables in memory). ``bundle.py`` writes ``gcam_mass_by_group.csv``,
``gcam_mass_split.csv`` and ``gcam_mass_coverage.csv`` to the bundle's ``diagnostics/``.
Decisions: S5 (gcam-emissions-for-main-runs), since this is how the main runs get their masses,
P14 (missing-factors-add-nothing), since a pollutant or year GCAM does not report is never written
as zero, and C22 (ships-and-flights-on-international-fuel) and C23
(fishing-and-leisure-boats-on-domestic-fuel), whose holds apply to GCAM's masses too
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import BASE_YEAR, CAPSS_POLLUTANTS
from nzk_emissions.factors.projection import held_shares
from nzk_emissions.factors.tables import (
    TECHNOLOGY_KEY,
    UNCALIBRATED_ROW_STATUSES,
    mass_from_ef,
)
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    EMISSION_OBJECT_KEY,
    SPECIES_SUFFIX,
    parse_species,
)

# kg per unit of GCAM's emissions tables (Tg = 1e9 kg, Gg and kt = 1e6 kg).
KG_PER_UNIT = {"Tg": 1e9, "Gg": 1e6, "kt": 1e6, "t": 1e3, "kg": 1.0}
# Mass that matches no group is allocated with the population-scaled small sources (so spread by
# population) and reported as unmapped, rather than dropped.
UNMAPPED_GROUP = "oth_population_scaled"


def technology_masses(
    group_factors: pd.DataFrame,
    members: pd.DataFrame,
    uncalibrated_mass: pd.DataFrame,
    scenario: str,
) -> pd.DataFrame:
    """This package's own mass on every technology, pollutant and year of one scenario.

    The group's implied factor times the technology's activity, or for a technology with an
    uncalibrated factor that factor times its own flow (K1 (power-kepco-factors): KEPCO kg/MWh x
    electricity output, see docs/factors.md §4). No emission factor multipliers are applied: these
    masses only weight how GCAM's mass is split over groups.
    """
    valued = group_factors.loc[
        group_factors["group_ief"].notna(),
        ["group_id", "pollutant", "group_ief", "activity_unit", "group_status"],
    ]
    technologies = members.loc[members["scenario"] == scenario]
    table = technologies.merge(valued, on="group_id", how="inner")
    table["kg"] = [
        mass_from_ef(float(ef), float(value), unit)
        for ef, value, unit in zip(table["group_ief"], table["value"], table["activity_unit"])
    ]
    # Rows with a factor per technology (KEPCO power) take that technology's own mass.
    shaped = table["group_status"].isin(UNCALIBRATED_ROW_STATUSES)
    if shaped.any() and not uncalibrated_mass.empty:
        uncalibrated = (
            uncalibrated_mass.loc[uncalibrated_mass["scenario"] == scenario]
            .set_index([*TECHNOLOGY_KEY, "pollutant", "year"])["uncalibrated_kg"]
            .to_dict()
        )
        keys = zip(
            table["group_id"],
            table["sector"],
            table["subsector"],
            table["technology"],
            table["pollutant"],
            table["year"],
        )
        kepco_kg = pd.Series([uncalibrated.get(key, np.nan) for key in keys], index=table.index)
        use = shaped.to_numpy() & kepco_kg.notna().to_numpy()
        table.loc[use, "kg"] = kepco_kg[use].to_numpy()
    columns = ["group_id", "process", "sector", "subsector", "technology", "scenario", "year"]
    return table[[*columns, "pollutant", "kg"]]


def gcam_kg(emissions: pd.DataFrame) -> pd.DataFrame:
    """GCAM's emissions as kg per emission object, CAPSS pollutant, species suffix, scenario, year.

    An emission object is the GCAM sector/subsector/technology that carries the species. GCAM
    species names (``NOx``, ``NMVOC_AGR``, ...) are parsed into a CAPSS pollutant and a suffix
    that tells processes apart (for example agricultural waste burning). Species that are not
    CAPSS pollutants (CO2, CH4, ...) are dropped.
    """
    parsed = emissions["species"].map(parse_species)
    rows = emissions.loc[parsed.notna()].copy()
    rows["pollutant"] = parsed.loc[rows.index].map(lambda p: p[0])
    rows["species_suffix"] = parsed.loc[rows.index].map(lambda p: p[1])
    rows = rows.loc[rows["pollutant"].isin(CAPSS_POLLUTANTS)]
    unknown = sorted(set(rows["unit"]) - set(KG_PER_UNIT))
    if unknown:
        raise ValueError(f"GCAM emissions in units this package cannot convert: {unknown}")
    rows["kg"] = rows["value"] * rows["unit"].map(KG_PER_UNIT)
    rows = rows.rename(
        columns={
            "sector_type": "object_sector_type",
            "sector": "object_sector",
            "subsector": "object_subsector",
            "technology": "object_technology",
        }
    )
    keys = [*EMISSION_OBJECT_KEY, "pollutant", "species_suffix", "scenario", "year"]
    return rows.groupby(keys, as_index=False)["kg"].sum()


def group_masses(
    emissions: pd.DataFrame, emission_objects: pd.DataFrame, own: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split GCAM's mass per technology over the groups whose emission object it is.

    Returns kg per group, pollutant, scenario and year, and how each technology's mass was
    split (``share``, ``first_rule``, ``booked``, ``unmapped``).
    """
    gcam_masses = gcam_kg(emissions)
    # The package's own mass per emission object and group sets the split weights.
    emission_objects = emission_objects.assign(
        species_suffix=emission_objects["process"].map(lambda p: SPECIES_SUFFIX.get(p, ""))
    )
    activity_objects = emission_objects.loc[emission_objects["role"] == "activity"]
    own_keys = ["group_id", "process", "sector", "subsector", "technology"]
    weights = own.merge(
        activity_objects[[*own_keys, *EMISSION_OBJECT_KEY, "species_suffix"]], on=own_keys
    )
    weights = weights.groupby(
        [*EMISSION_OBJECT_KEY, "species_suffix", "pollutant", "scenario", "year", "group_id"],
        as_index=False,
    )["kg"].sum()
    by_object = {
        key: part
        for key, part in weights.groupby(
            [*EMISSION_OBJECT_KEY, "species_suffix", "pollutant", "scenario", "year"], sort=False
        )
    }
    # Fallbacks, in order: the first group the rules give the emission object, then the group
    # of a booked technology (one whose emissions the factors count inside another member's
    # factor: IE, included elsewhere).
    first_rule: dict[tuple[str, ...], str] = {}
    for row in activity_objects.itertuples(index=False):
        key = (*(getattr(row, k) for k in EMISSION_OBJECT_KEY), row.species_suffix)
        first_rule.setdefault(key, row.group_id)
    booked: dict[tuple[str, ...], str] = {}
    for row in emission_objects.loc[emission_objects["role"] == "booked"].itertuples(index=False):
        key = (*(getattr(row, k) for k in EMISSION_OBJECT_KEY), row.species_suffix)
        booked.setdefault(key, row.group_id)

    out, how = [], []
    for row in gcam_masses.itertuples(index=False):
        emission_object = tuple(getattr(row, k) for k in EMISSION_OBJECT_KEY)
        key = (*emission_object, row.species_suffix, row.pollutant, row.scenario, row.year)
        part = by_object.get(key)
        if part is not None and part["kg"].sum() > 0:
            # Split in proportion to the package's own mass on each group this year.
            shares = part["kg"] / part["kg"].sum()
            for group_id, share in zip(part["group_id"], shares):
                out.append((group_id, row.pollutant, row.scenario, row.year, row.kg * share))
            method = "share"
        elif (*emission_object, row.species_suffix) in first_rule:
            out.append(
                (
                    first_rule[(*emission_object, row.species_suffix)],
                    row.pollutant,
                    row.scenario,
                    row.year,
                    row.kg,
                )
            )
            method = "first_rule"
        elif (*emission_object, row.species_suffix) in booked:
            out.append(
                (
                    booked[(*emission_object, row.species_suffix)],
                    row.pollutant,
                    row.scenario,
                    row.year,
                    row.kg,
                )
            )
            method = "booked"
        else:
            out.append((UNMAPPED_GROUP, row.pollutant, row.scenario, row.year, row.kg))
            method = "unmapped"
        how.append(
            {
                **{
                    k: getattr(row, k)
                    for k in (
                        *EMISSION_OBJECT_KEY,
                        "species_suffix",
                        "pollutant",
                        "scenario",
                        "year",
                        "kg",
                    )
                },
                "split": method,
            }
        )
    masses = pd.DataFrame(
        out, columns=["group_id", "pollutant", "scenario", "year", "emissions_kg"]
    )
    masses = masses.groupby(["group_id", "pollutant", "scenario", "year"], as_index=False)[
        "emissions_kg"
    ].sum()
    return masses, pd.DataFrame(how)


def sources_by_pollutant(
    emissions: pd.DataFrame, scenarios: list[str]
) -> dict[str, dict[str, str]]:
    """Per scenario and pollutant: ``gcam`` if GCAM carries the pollutant at all, else ``package``.

    A pollutant GCAM reports nowhere (core GCAM has no PM2.5) keeps the package's own masses:
    taking GCAM's absent value would write it as zero.
    """
    gcam_masses = gcam_kg(emissions)
    carried = gcam_masses.loc[gcam_masses["kg"] > 0].groupby("scenario")["pollutant"].agg(set)
    return {
        scenario: {
            pollutant: "gcam" if pollutant in carried.get(scenario, set()) else "package"
            for pollutant in CAPSS_POLLUTANTS
        }
        for scenario in scenarios
    }


def combine(
    projection: pd.DataFrame,
    masses: pd.DataFrame,
    sources: dict[str, dict[str, str]],
    groups: list[str],
    trajectories: dict[str, str] | None = None,
    open_sea_share: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """The package's projection with GCAM's masses in place of every pollutant GCAM carries.

    For those pollutants every allocated group gets GCAM's mass, zero where GCAM reports none for
    that group. A pollutant GCAM carries must have mass in every model year of that scenario's
    projection: a year it reports nothing for is missing, not zero, and is refused.
    ``trajectories`` and ``open_sea_share`` (``projection.trajectory_inputs``) then hold the ship
    groups at 2021 (``_hold_at_2021``). The package's own rows already have their holds.
    """
    keep = projection.loc[
        [
            sources[s][p] == "package"
            for s, p in zip(projection["scenario"], projection["pollutant"])
        ]
    ]
    rows = []
    for scenario, chosen in sources.items():
        # Each scenario's own years: scenarios can end in different years.
        years = sorted(projection.loc[projection["scenario"] == scenario, "year"].unique())
        for pollutant, source in chosen.items():
            if source != "gcam":
                continue
            part = masses.loc[
                (masses["scenario"] == scenario) & (masses["pollutant"] == pollutant)
            ]
            reported = set(part.loc[part["emissions_kg"] > 0, "year"])
            absent = [int(y) for y in years if y not in reported]
            if absent:
                raise ValueError(
                    f"GCAM reports {pollutant} for scenario {scenario!r} but not in {absent}; "
                    "a missing year cannot be written as zero"
                )
            # Here a group GCAM gives nothing is a real zero: GCAM reports the pollutant that year,
            # just not on that group's technologies.
            found = part.set_index(["group_id", "year"])["emissions_kg"]
            for group_id in groups:
                for year in years:
                    kg = float(found.get((group_id, year), 0.0))
                    rows.append(
                        {
                            "group_id": group_id,
                            "pollutant": pollutant,
                            "scenario": scenario,
                            "year": year,
                            # No activity or multiplier behind a GCAM mass.
                            "activity": np.nan,
                            "emissions_constant_ef_kg": kg,
                            "ef_multiplier": 1.0,
                            "emissions_kg": kg,
                            "held_kg": 0.0,
                        }
                    )
    replaced = _hold_at_2021(
        pd.DataFrame(rows, columns=projection.columns), trajectories or {}, open_sea_share
    )
    return pd.concat([keep, replaced], ignore_index=True)


def _hold_at_2021(
    rows: pd.DataFrame, trajectories: dict[str, str], open_sea_share: pd.DataFrame | None
) -> pd.DataFrame:
    """GCAM's group masses (``combine``'s rows) with the ship groups held at 2021.

    C22 (ships-and-flights-on-international-fuel) and C23
    (fishing-and-leisure-boats-on-domestic-fuel): the same shares are held as in package mode
    (``projection.held_shares``). From 2021 on, the held part is that share of the group's 2021
    GCAM mass in the same scenario, and the rest is GCAM's mass for the year. So a held group
    keeps its held mass in a year GCAM reports none for it.

    Where GCAM gives a held group none of a pollutant in 2021 there is nothing to hold. If GCAM
    gives it none later either, the group stays zero like any other group GCAM reports nothing for.
    If GCAM gives it some later, the hold would drop that mass, so it is refused.
    """
    share = held_shares(rows, trajectories, open_sea_share)
    keys = ["group_id", "pollutant", "scenario"]
    in_2021 = rows.loc[rows["year"] == BASE_YEAR].set_index(keys)["emissions_kg"]
    base = in_2021.reindex(pd.MultiIndex.from_frame(rows[keys])).fillna(0.0).to_numpy()
    dropped = rows.loc[(share > 0) & (base == 0) & (rows["emissions_kg"] > 0), keys]
    if not dropped.empty:
        raise ValueError(
            f"GCAM gives held groups no {BASE_YEAR} mass to hold but gives them mass later: "
            f"{sorted(set(dropped.itertuples(index=False, name=None)))[:10]}"
        )
    held = share * base
    kg = held + (1.0 - share) * rows["emissions_kg"]
    return rows.assign(emissions_constant_ef_kg=kg, emissions_kg=kg, held_kg=held)


def coverage(
    emissions: pd.DataFrame,
    own: pd.DataFrame,
    emission_objects: pd.DataFrame,
    split: pd.DataFrame,
    projection: pd.DataFrame,
) -> pd.DataFrame:
    """Per scenario, year and pollutant: GCAM's mass, how it was split, and what GCAM leaves out.

    ``package_not_in_gcam_kg`` is what this package's factors put on technologies and species
    GCAM has no emission object for (the coverage gaps the audit found in GCAM-KAIST without the
    non-CO2 files). ``bundle_kg`` is the national mass the bundle takes (``projection``, from
    ``combine``), blank in a year outside it. For a pollutant GCAM carries it differs from
    ``gcam_kg`` only by the ship holds (C22, C23), which can add or take away.
    """
    gcam_masses = gcam_kg(emissions)
    keys = ["scenario", "year", "pollutant"]
    gcam_total = gcam_masses.groupby(keys)["kg"].sum().rename("gcam_kg")
    if split.empty:  # GCAM carries none of this package's pollutants
        by_split = pd.DataFrame(index=pd.MultiIndex.from_tuples([], names=keys))
    else:
        by_split = split.pivot_table(
            index=keys, columns="split", values="kg", aggfunc="sum"
        ).add_suffix("_kg")
    activity_objects = emission_objects.loc[emission_objects["role"] == "activity"].assign(
        species_suffix=lambda h: h["process"].map(lambda p: SPECIES_SUFFIX.get(p, ""))
    )
    own_keys = ["group_id", "process", "sector", "subsector", "technology"]
    package_on_objects = own.merge(
        activity_objects[[*own_keys, *EMISSION_OBJECT_KEY, "species_suffix"]], on=own_keys
    )
    package_on_objects = package_on_objects.groupby(
        [*EMISSION_OBJECT_KEY, "species_suffix", *keys], as_index=False
    )["kg"].sum()
    present = gcam_masses.loc[
        gcam_masses["kg"] > 0, [*EMISSION_OBJECT_KEY, "species_suffix", *keys]
    ].assign(in_gcam=True)
    missing = package_on_objects.merge(
        present, on=[*EMISSION_OBJECT_KEY, "species_suffix", *keys], how="left"
    )
    not_in_gcam = missing.loc[missing["in_gcam"].isna()].groupby(keys)["kg"].sum()
    package_total = own.groupby(keys)["kg"].sum().rename("package_kg")
    parts = [gcam_total, by_split, package_total, not_in_gcam.rename("package_not_in_gcam_kg")]
    out = pd.concat([part for part in parts if not part.empty], axis=1)
    for column in ("gcam_kg", "package_kg", "package_not_in_gcam_kg"):
        if column not in out:
            out[column] = 0.0
    bundle_total = projection.groupby(keys)["emissions_kg"].sum().rename("bundle_kg")
    return out.fillna(0.0).join(bundle_total).reset_index()

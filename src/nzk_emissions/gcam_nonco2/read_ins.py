"""Set coefficients after 2021 for technologies that first run later, and where GCAM reads its own.

GCAM carries the last calibrated coefficient into the future. Technologies with no activity in
any calibration year that run later get read-in coefficients from the 2021 factors
(``future_coefficients``, with proxies and KEPCO's factors for new power technologies), since
GCAM cannot calibrate them. Where GCAM reads in its own absolute coefficients for future
periods, which would replace the calibration from 2025 on (international shipping SO2, gas
combined cycle, traditional biomass), the 2021 coefficient is written for every future period
instead (``read_in_override_coefficients``).

Reads: ``gcam_kaist_nonco2_read_in_overrides.csv`` (packaged, ``reference/``). Also the written
2021 calibration-year emissions (``calibration_year_emissions``), each year's group status
(``masses``), the emission objects and drivers (``drivers``) and the activity, passed in by
``cli``.
Writes: nothing. It returns the coefficients to ``cli``, which writes them as
``gcam_kaist_nonco2_coefficients.csv`` and ``gcam_kaist_nonco2_read_in_override_coefficients.csv``
and into the XML files, every future period 2025-2100.
Decisions: K2 (new-power-technologies-take-kepco-factors), N22
(read-in-overrides-for-future-coefficients), N23 (biomass-bc-oc-shares-of-pm25)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CALIBRATION_YEARS,
    CAPSS_POLLUTANTS,
    KG_PER_TG,
)
from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.factors.mapping import GroupedActivity
from nzk_emissions.factors.tables import (
    TECHNOLOGY_KEY,
    UNCALIBRATED_UNITS,
    mass_from_ef,
)
from nzk_emissions.gcam_nonco2.calibration_year_emissions import contribution_sum, is_partial
from nzk_emissions.gcam_nonco2.drivers import (
    COEFFICIENT_TABLE,
    choose_driver,
    driver_value,
    driver_values,
    flow_value,
)
from nzk_emissions.gcam_nonco2.gcam_emission_objects import EMISSION_OBJECT_KEY, OC, species_name
from nzk_emissions.gcam_nonco2.masses import FACTOR_STATUSES, YearInputEmissions
from nzk_emissions.gcam_nonco2.settings import PARTIAL

READ_IN_OVERRIDES_FILENAME = "gcam_kaist_nonco2_read_in_overrides.csv"
# What the build writes from them (``cli.py``, with the variant's suffix) and the run check reads.
READ_IN_OVERRIDE_COEFFICIENTS_FILENAME = "gcam_kaist_nonco2_read_in_override_coefficients.csv"


def load_read_in_overrides(reference_dir: Path = REFERENCE_DIR) -> pd.DataFrame:
    """Read-in overrides: technologies whose read-in future coefficients are replaced by 2021's."""
    return pd.read_csv(
        reference_dir / READ_IN_OVERRIDES_FILENAME, dtype=str, keep_default_na=False
    )


def _alternatives(pattern: str) -> list[str]:
    """A regular expression's top-level ``|`` alternatives (``BC|CO|(a|b)`` -> 3).

    Used to report each species a read-in override lists that matched nothing.
    """
    parts, depth, current = [], 0, ""
    for index, char in enumerate(pattern):
        escaped = index > 0 and pattern[index - 1] == "\\"
        if char in "([" and not escaped:
            depth += 1
        elif char in ")]" and not escaped:
            depth -= 1
        if char == "|" and depth == 0 and not escaped:
            parts.append(current)
            current = ""
            continue
        current += char
    parts.append(current)
    return parts


def read_in_override_coefficients(
    input_emissions: pd.DataFrame,
    read_in_overrides: pd.DataFrame,
    activity: pd.DataFrame,
    scenario: str,
    future_model_years: list[int],
) -> tuple[pd.DataFrame, list[str]]:
    """The 2021 coefficient of every written entry a read-in override names, per future model year.

    N22 (read-in-overrides-for-future-coefficients): GCAM copies a calibrated coefficient forward unless a
    later period reads one in. Where GCAM's own inputs read in absolute future coefficients,
    writing the 2021 coefficient into those periods (this file loads later) keeps the calibration.
    GDP controls still apply on top (N21, keep-gdp-controls). Returns the rows and what matched
    nothing, so a misspelled read-in override is visible: the id of one that matched no written
    2021 entry, and ``<read_in_override_id>: <species>`` for each species an override lists (its
    ``|``-separated alternatives) that matched none of the override's written 2021 entries, so a
    renamed or dropped species cannot silently hand its future back to GCAM's read-in.
    """
    base = input_emissions.loc[
        (input_emissions["year"] == BASE_YEAR) & (input_emissions["value"] > 0)
    ]
    rows, unmatched = [], []
    for read_in_override in read_in_overrides.itertuples(index=False):
        chosen = base.loc[
            base["object_sector"].str.fullmatch(read_in_override.object_sector)
            & base["object_subsector"].str.fullmatch(read_in_override.object_subsector)
            & base["object_technology"].str.fullmatch(read_in_override.object_technology)
            & base["species"].str.fullmatch(read_in_override.species)
        ]
        if chosen.empty:
            unmatched.append(read_in_override.read_in_override_id)
            continue
        unmatched += [
            f"{read_in_override.read_in_override_id}: {alternative}"
            for alternative in _alternatives(read_in_override.species)
            if not chosen["species"].str.fullmatch(alternative).any()
        ]
        # The 2021 coefficient: the 2021 mass (Tg) over the emission object's 2021 driver,
        # written into every future period.
        drivers = driver_values(chosen, activity, scenario)
        for (_, row), driver in zip(chosen.iterrows(), drivers):
            for year in future_model_years:
                rows.append(
                    {
                        **{k: row[k] for k in EMISSION_OBJECT_KEY},
                        "species": row["species"],
                        "table": COEFFICIENT_TABLE[row["table"]],
                        "input_name": row["input_name"],
                        "year": year,
                        "value": row["value"] / driver,
                        "extension": row["extension"],
                        "read_in_override_id": read_in_override.read_in_override_id,
                        "driver_2021": driver,
                    }
                )
    columns = [
        *EMISSION_OBJECT_KEY,
        "species",
        "table",
        "input_name",
        "year",
        "value",
        "extension",
    ]
    return pd.DataFrame(rows, columns=[*columns, "read_in_override_id", "driver_2021"]), unmatched


def capped_outside_read_in_overrides(
    capped: pd.DataFrame, read_in_overrides: pd.DataFrame
) -> list[str]:
    """2021 entries the cap writes on a read-in override's technology, for a species not listed.

    A read-in override names the species GCAM reads in for its technologies (N22,
    read-in-overrides-for-future-coefficients). When the cap of N17 (bc-and-oc-within-pm25) starts writing
    another species there (OC on traditional biomass did), GCAM may read that one in too and
    undo the cap from 2025. Which species a GCAM input file reads in is not known here, so the
    build warns rather than fails. Returns ``<read_in_override_id>: <technology> <species>`` per case.
    """
    base = capped.loc[(capped["year"] == BASE_YEAR) & (capped["kg"] > 0)]
    out = []
    for read_in_override in read_in_overrides.itertuples(index=False):
        here = base.loc[
            base["object_sector"].str.fullmatch(read_in_override.object_sector)
            & base["object_subsector"].str.fullmatch(read_in_override.object_subsector)
            & base["object_technology"].str.fullmatch(read_in_override.object_technology)
            & ~base["species"].str.fullmatch(read_in_override.species)
        ]
        out += [
            f"{read_in_override.read_in_override_id}: {row.object_sector} / {row.object_subsector} / "
            f"{row.object_technology} {row.species}"
            for row in here.itertuples(index=False)
        ]
    return out


def future_coefficients(
    per_year: list[YearInputEmissions],
    grouped: GroupedActivity,
    emission_objects: pd.DataFrame,
    drivers: dict[tuple[str, ...], tuple[str, str]],
    inputs: dict[tuple[str, str, str], pd.Series],
    activity: pd.DataFrame,
    new_species: frozenset[str] | set[str] = frozenset(),
) -> pd.DataFrame:
    """Read-in coefficients for technologies that run only after the calibration years.

    GCAM calibrates a coefficient from a calibration-year mass, so a technology with no activity in
    any calibration year needs its coefficient read in. It takes the 2021 factors: its
    group's, a proxy's, or KEPCO's for a new power technology (K2,
    new-power-technologies-take-kepco-factors). The coefficient is the technology's mass per unit of
    its driver in the first future model year it runs, in Tg. A species is read in under the
    calibration years' rule (``contribution_sum``: N5, no-estimate-does-not-block, and N8,
    new-species-write-resolved-part).

    Candidates are the technologies the activity extract shows running after 2021 (two
    scenarios, read to 2050 although GCAM-KAIST runs to 2100). A technology that runs only in
    another scenario, or first after 2050, gets no read-in and keeps GCAM's own coefficient
    (docs/gcam_nonco2.md, "New technologies").
    """
    base_edition = next(t for t in per_year if t.year == BASE_YEAR)
    lookup = base_edition.group_status.set_index(["group_id", "pollutant"])
    members = grouped.members
    base = members.loc[members["year"].isin(CALIBRATION_YEARS) & (members["value"] > 0)]
    assigned = members.merge(
        emission_objects.loc[emission_objects["role"] == "activity"],
        on=["group_id", "process", "sector", "subsector", "technology"],
    )
    base_objects = set(
        map(
            tuple,
            base.merge(
                emission_objects, on=["group_id", "process", "sector", "subsector", "technology"]
            )[EMISSION_OBJECT_KEY].to_numpy(),
        )
    )
    future = assigned.loc[(assigned["year"] > BASE_YEAR) & (assigned["value"] > 0)]
    uncalibrated = (
        grouped.assigned.set_index([*TECHNOLOGY_KEY, "pollutant"])
        if not grouped.assigned.empty
        else None
    )
    rows = []
    for emission_object, part in future.groupby(EMISSION_OBJECT_KEY):
        if tuple(emission_object) in base_objects:
            continue  # GCAM calibrates this emission object from calibration-year emissions
        # The driver, and its value in the first scenario and year the technology runs.
        table, input_name = drivers.get(tuple(emission_object)) or choose_driver(
            emission_object[0],
            emission_object[1],
            part.assign(weight=part["value"]),
            inputs.get(tuple(emission_object[1:])),
            subsector=emission_object[2],
        )
        first = part.sort_values(["year", "scenario"]).iloc[0]
        when = part.loc[(part["year"] == first["year"]) & (part["scenario"] == first["scenario"])]
        driver = driver_value(
            activity, emission_object, input_name, first["scenario"], first["year"]
        )
        if not driver > 0:
            continue
        sums: dict[str, list[object]] = {}
        for member in when.itertuples(index=False):
            # OC only for a group with an OC fraction of its PM2.5 (N23,
            # biomass-bc-oc-shares-of-pm25).
            for pollutant in (*CAPSS_POLLUTANTS, OC):
                species = species_name(pollutant, member.process)
                if species is None or (member.group_id, pollutant) not in lookup.index:
                    continue
                state = lookup.loc[(member.group_id, pollutant)]
                kg, origin = np.nan, state["status"]
                key = (
                    member.group_id,
                    member.sector,
                    member.subsector,
                    member.technology,
                    pollutant,
                )
                # K2 (new-power-technologies-take-kepco-factors): KEPCO's factor on the technology's
                # own flow (e.g. kg per MWh of output), with no CAPSS scaling.
                if uncalibrated is not None and key in uncalibrated.index:
                    row = uncalibrated.loc[key]
                    unit, per_unit = UNCALIBRATED_UNITS[row["unit"]]
                    flow = flow_value(activity, member, row["activity_flow"], unit)
                    kg = flow * per_unit * float(row["factor"])
                    origin = row["factor_method"]
                elif state["status"] in FACTOR_STATUSES:
                    kg = mass_from_ef(float(state["factor"]), member.value, state["activity_unit"])
                elif state["status"] == "not_emitted":
                    kg = 0.0
                entry = sums.setdefault(species, [[], set(), set()])
                entry[0].append(kg)
                entry[1].add(origin)
                entry[2].add(member.group_id)
        for species, (kgs, origins, group_ids) in sums.items():
            kg = contribution_sum(kgs, origins, species, new_species)
            if kg is None or pd.isna(kg):
                continue
            rows.append(
                {
                    **dict(zip(EMISSION_OBJECT_KEY, emission_object)),
                    "species": species,
                    "table": COEFFICIENT_TABLE[table],
                    "input_name": input_name,
                    "first_year": int(first["year"]),
                    "first_scenario": first["scenario"],
                    "driver_value": driver,
                    "coefficient": kg / KG_PER_TG / driver,  # Tg per unit of driver
                    "statuses": (PARTIAL if is_partial(origins, species, new_species) else "")
                    + "|".join(sorted(origins)),
                    "groups": "|".join(sorted(group_ids)),
                }
            )
    return pd.DataFrame.from_records(rows)

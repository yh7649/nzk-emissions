"""Decides which calibration-year emissions to write, and which of GCAM-KAIST's to keep or zero.

Each technology's mass goes to its emission object, on the GCAM technology that holds the
calibration-year emissions (``gcam_emission_objects``), and adds up per emission object, species
and year. An emission object, species and year is written only when every contribution to it is
resolved (``input_emission_rows``). If any contribution is a gap, GCAM's own value stays and the
emission object is listed, with our partial sum. A species GCAM-KAIST carries no Korean
emissions for (PM10 and PM2.5) has no value to keep, so there the resolved contributions are
written and the gap is still listed. An existing GCAM value whose mass the factor step's mapping
puts elsewhere (a booked technology, or one with no on-site emissions) is set to zero in the
years the receiving group is calibrated (``zero_or_keep``), so nothing is counted twice. A
missing factor is never written as zero. ``copied_forward`` writes the zeros that stop GCAM
copying an earlier year's factor into a later year that is not decided. BC and OC written as a
fraction of a biomass group's PM2.5 (``masses``) overwrite GCAM-KAIST's CEDS values like any
written entry.

Reads: each technology's mass and status (``masses``), the emission objects
(``gcam_emission_objects``), and GCAM-KAIST's own Korean emissions (the extract ``gcam_db/``
writes, ``make gcam-emissions``, loaded by ``cli``).
Writes: nothing. It returns the calibration-year emissions to write, the gaps (unresolved) and the
decision on each of GCAM-KAIST's own values (keep or zero) to ``cli``, which writes them as
``gcam_kaist_nonco2_input_emissions.csv``, ``gcam_kaist_nonco2_unresolved.csv`` and
``gcam_kaist_nonco2_kept.csv`` and passes them to ``carbon_cap``.
Decisions: G14 (district-heat-boilers-booked), N4 (gap-keeps-gcam-value), N5
(no-estimate-does-not-block), N7 (later-undecided-year-zeroed), N8
(new-species-write-resolved-part), N9 (zero-gcam-values-booked-elsewhere), N16
(biomass-power-bc-from-ceds), N18 (livestock-nmvoc-from-ceds), N19 (soil-nox-from-ceds), N20
(black-liquor-nox-from-gcam), N23 (biomass-bc-oc-shares-of-pm25)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from nzk_emissions.gcam_nonco2 import capss_editions as ce
from nzk_emissions.gcam_nonco2.carbon_cap import PM25, species_family
from nzk_emissions.gcam_nonco2.drivers import choose_driver
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    EMISSION_OBJECT_KEY,
    SPECIES_SUFFIX,
    NonCO2FilesError,
    parse_species,
    species_name,
)
from nzk_emissions.gcam_nonco2.settings import NON_BLOCKING, POSITIVE, RESOLVED

# GCAM-KAIST's OC species (CAPSS has none), and why such a value is kept. The reason strings below
# go into the output tables as they are.
OC_SPECIES = ("OC", "OC_AWB")
OC_KEPT_REASON = "GCAM's own: CAPSS has no OC"
_COPIED_FORWARD = (
    "and no GCAM-KAIST tag; the earlier calibration year's factor would be copied forward (N7)"
)
COPIED_FORWARD_NO_ESTIMATE = f"zeroed: CAPSS has no estimate this year {_COPIED_FORWARD}"
COPIED_FORWARD_NO_ACTIVITY = f"zeroed: no activity on this technology this year {_COPIED_FORWARD}"
COPIED_FORWARD_NOT_WRITTEN = f"zeroed: not written or kept this year {_COPIED_FORWARD}"


def _blocking(statuses: str) -> bool:
    """Whether an emission object's contributions (``a|b|...``) include a blocking gap.

    N5 (no-estimate-does-not-block): a contribution CAPSS has no estimate for is not a gap.
    """
    return bool(set(str(statuses).split("|")) - (RESOLVED | NON_BLOCKING))


def copied_forward(
    written: pd.DataFrame,
    decided: pd.DataFrame,
    years,
    unresolved: pd.DataFrame | None = None,
    active: set[tuple] | None = None,
) -> pd.DataFrame:
    """Zero entries where GCAM would otherwise copy an earlier calibration year's factor forward.

    N7 (later-undecided-year-zeroed).

    GCAM copies a technology's emission coefficient into the next calibration period that reads no
    value of its own. An emission object and species written in one calibration year, but neither
    written nor kept in a later one, would take the earlier year's factor. Where GCAM-KAIST has no
    value either, a zero keeps GCAM-KAIST's own value there, which is none. That happens when CAPSS
    has no estimate that year (``unresolved`` lists it with non-blocking statuses only) or the
    technology does not run that year (absent from ``active``, the emission objects and years with
    activity).

    A later year that is a gap (``unresolved`` with a blocking status) is not zeroed: a missing
    estimate never becomes zero (N4, gap-keeps-gcam-value). It stays in the unresolved table,
    which says that GCAM carries the earlier factor there (``earlier_factor_copied_forward``).
    """
    key = [*EMISSION_OBJECT_KEY, "species", "year"]
    present = set(map(tuple, written[key].to_numpy())) | set(map(tuple, decided[key].to_numpy()))
    reasons = (
        dict(zip(map(tuple, unresolved[key].to_numpy()), unresolved["statuses"]))
        if unresolved is not None and not unresolved.empty
        else {}
    )
    rows = []
    # For every emission object and species written with a positive mass, look at each later
    # calibration year that has neither a written entry nor a decision on GCAM-KAIST's own.
    for _, group in written.loc[written["kg"] > 0].groupby([*EMISSION_OBJECT_KEY, "species"]):
        first = group["year"].min()
        for year in sorted(years):
            if year <= first:
                continue
            emission_object = tuple(group.iloc[0][[*EMISSION_OBJECT_KEY, "species"]])
            here = emission_object + (year,)
            if here in present:
                continue
            if here in reasons and _blocking(reasons[here]):
                continue  # a real gap: GCAM carries the earlier factor, and the table says so
            if here in reasons:
                status = COPIED_FORWARD_NO_ESTIMATE
            elif active is not None and emission_object[:4] + (year,) not in active:
                status = COPIED_FORWARD_NO_ACTIVITY
            else:
                status = COPIED_FORWARD_NOT_WRITTEN
            source = group.loc[group["year"] < year].sort_values("year").iloc[-1]
            row = source.copy()
            row["year"] = year
            row["kg"] = 0.0
            row["value"] = 0.0
            row["gcam_tg"] = np.nan
            row["statuses"] = status
            row["groups"] = ""
            rows.append(row)
    if not rows:
        return written.iloc[0:0].copy()
    return pd.DataFrame(rows).reset_index(drop=True)


def earlier_factor_copied_forward(written: pd.DataFrame, unresolved: pd.DataFrame) -> pd.Series:
    """For each unresolved row: does a written earlier calibration year's factor carry into it?

    True where the emission object and species are written, with a positive value, in an earlier
    calibration year and the row is a gap that blocks (so ``copied_forward`` leaves it alone):
    GCAM then uses the earlier year's coefficient there, as an estimate in place of the missing
    one.
    """
    if unresolved.empty:
        return pd.Series(dtype=bool, index=unresolved.index)
    first = written.loc[written["kg"] > 0].groupby([*EMISSION_OBJECT_KEY, "species"])["year"].min()
    keys = list(map(tuple, unresolved[[*EMISSION_OBJECT_KEY, "species"]].to_numpy()))
    earliest = pd.Series([first.get(k, np.nan) for k in keys], index=unresolved.index)
    blocking = unresolved["statuses"].map(_blocking)
    return blocking & (earliest < unresolved["year"]) & ~unresolved["written_partial"]


def no_op_species(
    input_emissions: pd.DataFrame,
    coefficients: pd.DataFrame,
    read_in_overrides: pd.DataFrame,
    compared: bool,
) -> list[str]:
    """Species the files would write only as zeros, over no value GCAM-KAIST has.

    Such entries change nothing GCAM computes, so the files leave them out. Without GCAM-KAIST's
    own values to compare (``compared`` false) nothing is left out.
    """
    if not compared:
        return []
    frames = [
        f[["species", "value"]]
        for f in (input_emissions, coefficients, read_in_overrides)
        if not f.empty
    ]
    if not frames:
        return []
    values = pd.concat(frames, ignore_index=True)
    zero_only = values.groupby("species")["value"].agg(lambda v: bool(v.eq(0).all()))
    in_gcam = set(input_emissions.loc[input_emissions["gcam_tg"].fillna(0) > 0, "species"])
    return sorted(s for s, zero in zero_only.items() if zero and s not in in_gcam)


def _resolved(statuses: pd.Series) -> bool:
    """Whether an emission object's species can be written from its contributions.

    Every contribution must have a value or add nothing because CAPSS has no estimate for
    that process, and at least one must carry a value. A species that is physically not
    emitted by every contributor is written as zero.
    """
    found = set(statuses)
    if not found <= RESOLVED | NON_BLOCKING:
        return False
    return bool(found & POSITIVE) or found == {"not_emitted"}


def is_partial(statuses, species: str, new_species: frozenset[str] | set[str]) -> bool:
    """Whether an unresolved emission object's species is written from its resolved contributions.

    N8 (new-species-write-resolved-part): a gap keeps GCAM's own value (N4, gap-keeps-gcam-value),
    but for a species GCAM-KAIST has no Korean value for (PM10 and PM2.5) there is none to keep,
    and leaving the emission object out would make the gap a zero. Such an emission object's
    species is written from the contributions that carry a value, as long as one does, and its gap
    stays listed.
    """
    found = set(statuses)
    return species in new_species and not _resolved(statuses) and bool(found & POSITIVE)


def contribution_sum(kgs, statuses, species: str, new_species) -> float | None:
    """The mass to write for one emission object's species from its contributions, or None.

    The rule of the calibration years: ``_resolved`` (N5, no-estimate-does-not-block) and
    ``is_partial`` (N8, new-species-write-resolved-part). Contributions that add nothing (no
    CAPSS estimate) or are gaps are left out of the sum.
    """
    if not (_resolved(statuses) or is_partial(statuses, species, new_species)):
        return None
    values = [kg for kg in kgs if pd.notna(kg)]
    return float(sum(values)) if values else np.nan


def input_emission_rows(
    technology_mass: pd.DataFrame,
    emission_objects: pd.DataFrame,
    inputs: dict[tuple[str, str, str], pd.Series],
    new_species: frozenset[str] | set[str] = frozenset(),
) -> tuple[pd.DataFrame, pd.DataFrame, dict[tuple[str, ...], tuple[str, str]]]:
    """Emission object x species x year sums: the ones to write, and the unresolved ones (gaps).

    A resolved emission object's species is written. An unresolved one keeps GCAM's own value (N4,
    gap-keeps-gcam-value), except for a species in ``new_species`` (one GCAM-KAIST has no Korean
    value for), which is written from its resolved contributions and still listed as unresolved
    (``written_partial``, per N8, new-species-write-resolved-part). Masses are in kg.
    """
    keys = ["group_id", "process", "sector", "subsector", "technology"]
    columns = [*keys, *EMISSION_OBJECT_KEY, "activity_flow", "activity_flow_names"]
    located = technology_mass.merge(
        emission_objects.loc[emission_objects["role"] == "activity", columns].drop_duplicates(
            keys
        ),
        on=keys,
        how="left",
    )
    if located["object_technology"].isna().any():
        lost = located.loc[located["object_technology"].isna(), keys].drop_duplicates()
        raise NonCO2FilesError(
            f"technologies without an emission object:\n{lost.to_string(index=False)}"
        )
    located["species"] = [
        species_name(p, process) for p, process in zip(located["pollutant"], located["process"])
    ]
    located = located.loc[located["species"].notna()].copy()

    # Each emission object's driver follows the group with the most mass on it (N10,
    # driver-follows-largest-group). The tiny activity term breaks ties, so an emission object
    # whose contributions are all gaps (no kg) still ranks its groups by activity.
    drivers: dict[tuple[str, ...], tuple[str, str]] = {}
    weights = located.assign(weight=located["kg"].fillna(0.0) + 1e-30 * located["activity"])
    for emission_object, part in weights.groupby(EMISSION_OBJECT_KEY):
        drivers[emission_object] = choose_driver(
            emission_object[0],
            emission_object[1],
            part,
            inputs.get(tuple(emission_object[1:])),
            subsector=emission_object[2],
        )

    # One row per emission object, species and year: the summed kg (NaN if no contribution has a
    # value) and whether every contribution is resolved.
    grouped = located.groupby([*EMISSION_OBJECT_KEY, "species", "year"], dropna=False)
    summary = grouped.agg(
        kg=("kg", lambda s: s.sum(min_count=1)),
        resolved=("status", _resolved),
        positive=("status", lambda s: bool(set(s) & POSITIVE)),
        statuses=("status", lambda s: "|".join(sorted(set(s)))),
        groups=("group_id", lambda s: "|".join(sorted(set(s)))),
        pollutant=("pollutant", "first"),
    ).reset_index()
    summary["written_partial"] = (
        ~summary["resolved"] & summary["positive"] & summary["species"].isin(new_species)
    )
    summary = summary.drop(columns="positive")
    _check_oc_covers_emission_object(summary)
    written = summary.loc[summary["resolved"] | summary["written_partial"]].copy()
    unresolved = summary.loc[~summary["resolved"]].copy()
    return written, unresolved, drivers


def _check_oc_covers_emission_object(summary: pd.DataFrame) -> None:
    """Refuse an OC entry that only some of an emission object's groups contribute to.

    N23 (biomass-bc-oc-shares-of-pm25): OC comes only from a group's fraction of its PM2.5, and
    the written OC replaces all of GCAM-KAIST's OC on the emission object. An emission object
    that also holds a group with no OC fraction would lose that group's OC, so the build stops
    and the fractions table or the rules must change first. No emission object mixes them today.
    """
    key = [*EMISSION_OBJECT_KEY, "year"]
    oc = summary.loc[summary["species"] == OC_SPECIES[0]]
    if oc.empty:
        return
    pm = summary.loc[summary["species"] == PM25].set_index(key)["groups"]
    mixed = [
        f"{' / '.join(map(str, k[1:4]))} {k[4]}: OC from {groups}, PM2.5 from {pm.get(k)}"
        for k, groups in zip(map(tuple, oc[key].to_numpy()), oc["groups"])
        if pm.get(k, groups) != groups
    ]
    if mixed:
        raise NonCO2FilesError(
            "OC written from a PM2.5 fraction on an emission object shared with groups that have "
            "none (N23):\n" + "\n".join(mixed)
        )


def gcam_input_emissions(
    gcam_emissions: pd.DataFrame, scenario: str, years: tuple[int, ...]
) -> pd.DataFrame:
    """GCAM-KAIST's Korean emissions with a CAPSS pollutant, per emission object and year."""
    if gcam_emissions.empty:
        return pd.DataFrame(
            columns=[*EMISSION_OBJECT_KEY, "species", "year", "pollutant", "gcam_tg"]
        )
    rows = gcam_emissions.loc[
        (gcam_emissions["scenario"] == scenario) & gcam_emissions["year"].isin(years)
    ].copy()
    parsed = rows["gcam_pollutant"].map(parse_species)
    rows = rows.loc[parsed.notna()].copy()
    rows["pollutant"] = parsed.loc[rows.index].map(lambda p: p[0])
    rows = rows.rename(
        columns={
            "sector_type": "object_sector_type",
            "sector": "object_sector",
            "subsector": "object_subsector",
            "technology": "object_technology",
            "gcam_pollutant": "species",
        }
    )
    out = rows.groupby([*EMISSION_OBJECT_KEY, "species", "year", "pollutant"], as_index=False)[
        "gcam_emissions"
    ].sum()
    return out.rename(columns={"gcam_emissions": "gcam_tg"})


def gcam_species(gcam_emissions: pd.DataFrame) -> set[str]:
    """Every non-CO2 species GCAM-KAIST's own output carries for Korea, in any scenario."""
    return set(gcam_emissions["gcam_pollutant"]) if not gcam_emissions.empty else set()


def gcam_oc(gcam_emissions: pd.DataFrame, scenario: str, years: tuple[int, ...]) -> pd.DataFrame:
    """GCAM-KAIST's own Korean OC per emission object and year (docs/gcam_nonco2.md, "BC and OC
    within PM2.5").

    Shaped like ``gcam_input_emissions``, with pollutant ``OC``, so that ``zero_or_keep`` decides
    them with the other GCAM values: CAPSS has no OC, so OC is kept, except on a technology the
    factor step books to a group whose PM2.5 is resolved and written on another technology (N9,
    zero-gcam-values-booked-elsewhere: that PM2.5, OC included, is counted there). N17
    (bc-and-oc-within-pm25) then caps the kept OC beside an emission object's written PM2.5.
    Where the files write OC themselves (N23, biomass-bc-oc-shares-of-pm25), GCAM's OC is
    overwritten and needs no decision.
    """
    columns = [*EMISSION_OBJECT_KEY, "species", "year", "pollutant", "gcam_tg"]
    if gcam_emissions.empty:
        return pd.DataFrame(columns=columns)
    rows = gcam_emissions.loc[
        (gcam_emissions["scenario"] == scenario)
        & gcam_emissions["year"].isin(years)
        & gcam_emissions["gcam_pollutant"].isin(OC_SPECIES)
    ].rename(
        columns={
            "sector_type": "object_sector_type",
            "sector": "object_sector",
            "subsector": "object_subsector",
            "technology": "object_technology",
            "gcam_pollutant": "species",
        }
    )
    out = rows.groupby([*EMISSION_OBJECT_KEY, "species", "year"], as_index=False)[
        "gcam_emissions"
    ].sum()
    out = out.rename(columns={"gcam_emissions": "gcam_tg"})
    out = out.loc[out["gcam_tg"] > 0]
    return out.assign(pollutant="OC")[columns]


def _pm25_written(written: pd.DataFrame) -> set[tuple]:
    """Emission object, year and family of every positive, complete written PM2.5.

    These are where N17 (bc-and-oc-within-pm25) caps BC and OC.
    """
    if written.empty or "kg" not in written:
        return set()
    parts = [species_family(s) for s in written["species"]]
    complete = (
        ~written["written_partial"].fillna(False).astype(bool)
        if "written_partial" in written
        else pd.Series(True, index=written.index)
    )
    pm = (
        (pd.Series([p[0] for p in parts], index=written.index) == PM25)
        & (written["kg"].fillna(0.0) > 0)
        & complete
    )
    frame = written.loc[pm, [*EMISSION_OBJECT_KEY, "year"]]
    families = [p[1] for p, keep in zip(parts, pm) if keep]
    return {
        (*emission_object, family)
        for emission_object, family in zip(map(tuple, frame.to_numpy()), families)
    }


def _oc_decision(
    decision: tuple[str, str], emission_object_year_family: tuple, pm25_written: set[tuple]
) -> tuple[str, str]:
    """GCAM's OC, decided by the PM2.5 it is part of.

    N9 (zero-gcam-values-booked-elsewhere): zeroed where the PM2.5 status zeroes the technology
    (its PM2.5, OC included, is counted at the receiving group's technology, or nowhere) and no
    PM2.5 is written on this technology, since the cap of N17 (bc-and-oc-within-pm25) cannot reach
    the OC there. Where a PM2.5 is written on the technology itself (a power pass-through carries
    the emission object of the group it is booked to), the OC is kept and the cap bounds it.
    """
    verdict, reason = decision
    if verdict == "zero" and emission_object_year_family in pm25_written:
        return "keep", f"{OC_KEPT_REASON}; {reason}, but {PM25} is written here (N17 bounds it)"
    if verdict == "zero":
        return verdict, f"{reason} (OC counted as part of {PM25}, N9, N17)"
    return verdict, f"{OC_KEPT_REASON}; {reason}"


def zero_or_keep(
    existing: pd.DataFrame,
    written: pd.DataFrame,
    unresolved: pd.DataFrame,
    emission_objects: pd.DataFrame,
    statuses: pd.DataFrame,
    editions: dict[int, ce.Edition],
) -> pd.DataFrame:
    """Decide every existing GCAM value that is not overwritten: zero it or keep it.

    N9 (zero-gcam-values-booked-elsewhere): zero only where the factor step's mapping places
    that mass elsewhere and the receiving group is resolved that year (a booked technology), or
    where the technology has no on-site emissions and the edition reports the pollutant.
    Everything else keeps GCAM's value and says why (N4, gap-keeps-gcam-value). The CEDS values
    that stay because CAPSS has no estimate follow from this: N16 (biomass-power-bc-from-ceds),
    N18 (livestock-nmvoc-from-ceds), N19 (soil-nox-from-ceds) and N20
    (black-liquor-nox-from-gcam).

    GCAM's OC (pollutant ``OC``, from ``gcam_oc``) has no CAPSS pollutant of its own. OC is part of
    PM2.5, so PM2.5's status decides it: on a booked technology whose receiving group's PM2.5 is
    resolved, the OC is counted in that PM2.5 at the receiving group's technology and is zeroed
    like the BC beside it (black liquor on ``waste biomass for paper``), unless a PM2.5 is written
    on the same technology, where N17 (bc-and-oc-within-pm25) caps it instead (power, whose
    pass-through technologies are booked to the group whose emission object they carry). Otherwise
    it is kept.

    GCAM's BC on a booked technology follows the booking the same way (N9). It is zeroed where the
    receiving group's BC is resolved that year, and also where that group has no BC of its own but
    its PM2.5 is resolved, since BC is part of PM2.5 and is then counted in it (a district-heat
    boiler, G14 (district-heat-boilers-booked)). As with OC, a PM2.5 written on the same
    technology keeps the BC for N17 to cap.
    """
    # Only GCAM-KAIST's values that the files do not overwrite need a decision.
    key = [*EMISSION_OBJECT_KEY, "species", "year"]
    left = existing.merge(written[key], on=key, how="left", indicator=True)
    left = left.loc[left["_merge"] == "left_only"].drop(columns="_merge")
    open_reasons = unresolved.set_index(key)["statuses"]
    status = statuses.set_index(["year", "group_id", "pollutant"])["status"]
    pm25_written = _pm25_written(written)
    # The technologies whose emission object is their own but that have no activity of their
    # own: booked to another group (role ``booked``) or with no on-site emissions (``none``).
    own = emission_objects.loc[emission_objects["role"] != "activity"]
    own = own.loc[
        (own["object_sector"] == own["sector"])
        & (own["object_subsector"] == own["subsector"])
        & (own["object_technology"] == own["technology"])
    ]
    decisions = []
    for row in left.itertuples(index=False):
        k = (
            row.object_sector_type,
            row.object_sector,
            row.object_subsector,
            row.object_technology,
        )
        # A gap on this emission object keeps GCAM-KAIST's value (N4, gap-keeps-gcam-value).
        if (*k, row.species, row.year) in open_reasons.index:
            decisions.append(("keep", f"gap: {open_reasons.loc[(*k, row.species, row.year)]}"))
            continue
        # OC: CAPSS has none, so the PM2.5 it is part of stands for it (N9,
        # zero-gcam-values-booked-elsewhere, and N17, bc-and-oc-within-pm25).
        oc = row.pollutant == "OC"
        counted = PM25 if oc else row.pollutant
        suffix = species_family(row.species)[1] if oc else parse_species(row.species)[1]
        paths = own.loc[
            (own["object_sector"] == k[1])
            & (own["object_subsector"] == k[2])
            & (own["object_technology"] == k[3])
        ]
        paths = paths.loc[[SPECIES_SUFFIX.get(p, "") == suffix for p in paths["process"]]]
        if paths.empty:
            decision = ("keep", "no factor-step technology for this value")
            decisions.append(
                _oc_decision(decision, (*k, row.year, suffix), pm25_written) if oc else decision
            )
            continue
        # Zero the value only if every technology behind it says zero.
        outcomes = []
        bc_in_pm25 = False
        for path in paths.itertuples(index=False):
            if path.role == "booked":
                receiving = status.get((row.year, path.group_id, counted), "")
                # BC follows the booking like OC: with no resolved BC of its own, the receiving
                # group's PM2.5 counts it (N9, zero-gcam-values-booked-elsewhere).
                if row.pollutant == "BC" and receiving not in RESOLVED:
                    pm25 = status.get((row.year, path.group_id, PM25), "")
                    if pm25 in RESOLVED:
                        bc_in_pm25 = True
                        outcomes.append(
                            ("zero", f"booked to {path.group_id} (BC counted as part of {PM25})")
                        )
                        continue
                outcomes.append(
                    ("zero", f"booked to {path.group_id}")
                    if receiving in RESOLVED
                    else (
                        "keep",
                        f"booked to {path.group_id}, which is {receiving or 'absent'}"
                        + (f" for {PM25}" if oc else ""),
                    )
                )
            elif path.group_id == "none_on_site":
                outcomes.append(
                    ("zero", "no on-site emissions")
                    if counted in editions[row.year].pollutants
                    else (
                        "keep",
                        f"no on-site emissions, {PM25 if oc else 'pollutant'} not reported",
                    )
                )
            else:
                outcomes.append(("keep", f"{path.group_id} ({path.role})"))
        verdict = "zero" if all(o[0] == "zero" for o in outcomes) else "keep"
        decision = (verdict, "; ".join(sorted({o[1] for o in outcomes})))
        if verdict == "zero" and bc_in_pm25 and (*k, row.year, suffix) in pm25_written:
            decision = ("keep", f"{decision[1]}, but {PM25} is written here (N17 bounds it)")
        decisions.append(
            _oc_decision(decision, (*k, row.year, suffix), pm25_written) if oc else decision
        )
    left["decision"] = [d[0] for d in decisions]
    left["reason"] = [d[1] for d in decisions]
    return left

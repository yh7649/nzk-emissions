"""Keeps BC and OC within the PM2.5 written beside them, scaling down GCAM-KAIST's kept BC and OC.

BC and OC are part of PM2.5. Where an emission object's written PM2.5 is smaller than the BC and OC
it would carry (written, plus GCAM's own values kept beside it), GCAM's kept BC and OC are scaled
down together until the sum equals the written PM2.5, and written (``cap_carbon``). The other two
functions are the build's checks of the same rule, on the written entries and on the read-in
coefficients.

Reads: the entries to write (``calibration_year_emissions``) and the keep-or-zero decision on
GCAM-KAIST's own values (``calibration_year_emissions.zero_or_keep``), passed in by ``cli``.
Also the read-in coefficients (``read_ins``).
Writes: nothing. It returns the capped entries and the cap table to ``cli``, which writes the cap
table as ``gcam_kaist_nonco2_carbon_cap.csv`` and the capped entries into the XML files.
Decisions: N17 (bc-and-oc-within-pm25)
"""

from __future__ import annotations

import logging

import pandas as pd

from nzk_emissions.config.constants import KG_PER_TG
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    EMISSION_OBJECT_KEY,
    SUFFIXES,
    NonCO2FilesError,
)
from nzk_emissions.gcam_nonco2.settings import PARTIAL

LOGGER = logging.getLogger(__name__)

# N17 (bc-and-oc-within-pm25): BC and OC are part of PM2.5. CAPPED is the status of a kept GCAM
# value the build scales down to fit within the written PM2.5 (the text goes into the tables).
PM25 = "PM2.5"
CARBON = ("BC", "OC")
CAPPED = "capped: BC+OC within the written PM2.5 (N17)"
# Groups whose written BC may exceed their written PM2.5 until a factor-step fix lands, mapped to
# the decision that fixes it. The build warns and caps the kept BC and OC beside them to zero
# instead of failing. Empty since K6 (power-bc-from-kepco-pm25) landed: oil power's BC now
# follows its KEPCO PM2.5.
PENDING_BC_OVER_PM25: dict[str, str] = {}


def species_family(species: str) -> tuple[str, str]:
    """A GCAM species as (base, family suffix): ``BC_AWB`` -> (``BC``, ``_AWB``)."""
    suffix = next((s for s in SUFFIXES if species.endswith(s)), "")
    return (species[: -len(suffix)] if suffix else species), suffix


def cap_carbon(
    written: pd.DataFrame, decided: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Scale kept GCAM BC and OC down to fit within the PM2.5 written beside them.

    N17 (bc-and-oc-within-pm25).

    BC and OC are parts of PM2.5. For every emission object, year and family (plain, ``_AWB``,
    ``_AGR``) with a positive, fully resolved PM2.5 entry (written whether or not the PM file is
    loaded), the BC and OC GCAM would carry there are the written BC and OC plus GCAM's own values
    kept beside them. Where that exceeds the PM2.5, the kept BC and OC are scaled down by one
    factor until the sum equals the PM2.5, and written with status ``CAPPED``. Written entries are
    never changed. A written BC alone above the PM2.5 is an error, except for a group listed in
    ``PENDING_BC_OVER_PM25`` (logged as a warning, and the kept BC and OC there are capped to zero).
    Emission objects with no written PM2.5 keep GCAM's BC and OC as ``zero_or_keep`` left them: as
    they are, or zeroed on a booked technology whose PM2.5 is counted at another emission object
    (N9, zero-gcam-values-booked-elsewhere).

    Returns the capped entries (shaped like ``written``), ``decided`` with the capped values marked
    ``capped``, and one row per emission object, year and family with a written PM2.5 (the cap
    table).
    """
    # Split every species into its base (BC, OC, PM2.5) and family (plain, _AWB, _AGR): the cap
    # compares like with like, e.g. BC_AWB and OC_AWB against PM2.5_AWB.
    key = [*EMISSION_OBJECT_KEY, "year"]
    split = written.assign(
        base=[species_family(s)[0] for s in written["species"]],
        species_suffix=[species_family(s)[1] for s in written["species"]],
    )
    complete = ~split["written_partial"] if "written_partial" in split else True
    pm = split.loc[(split["base"] == PM25) & (split["kg"] > 0) & complete]
    carbon_written = split.loc[split["base"].isin(CARBON)]
    kept = decided.loc[decided["decision"] == "keep"]
    kept = kept.assign(
        base=[species_family(s)[0] for s in kept["species"]],
        species_suffix=[species_family(s)[1] for s in kept["species"]],
    )
    kept = kept.loc[kept["base"].isin(CARBON)]
    written_by = {
        (*k[:-1], base, family): (kg, groups)
        for k, base, family, kg, groups in zip(
            map(tuple, carbon_written[key + ["species"]].to_numpy()),
            carbon_written["base"],
            carbon_written["species_suffix"],
            carbon_written["kg"].fillna(0.0),
            carbon_written["groups"],
        )
    }
    kept_by: dict[tuple, list] = {}
    for index, emission_object, family in zip(
        kept.index, map(tuple, kept[key].to_numpy()), kept["species_suffix"]
    ):
        kept_by.setdefault((*emission_object, family), []).append(index)

    decided = decided.copy()
    capped, table = [], []
    # For each emission object, year and family with a written PM2.5 (kg): the written BC and OC,
    # and GCAM-KAIST's kept BC and OC (Tg, converted to kg).
    for row in pm.itertuples(index=False):
        emission_object = tuple(getattr(row, k) for k in key)
        pm_kg = float(row.kg)
        bc_w, bc_groups = written_by.get((*emission_object, "BC", row.species_suffix), (0.0, ""))
        oc_w, _ = written_by.get((*emission_object, "OC", row.species_suffix), (0.0, ""))
        indices = kept_by.get((*emission_object, row.species_suffix), [])
        held = kept.loc[indices]
        bc_k = float(held.loc[held["base"] == "BC", "gcam_tg"].sum()) * KG_PER_TG
        oc_k = float(held.loc[held["base"] == "OC", "gcam_tg"].sum()) * KG_PER_TG
        # Room left in the PM2.5 for the kept BC and OC once the written BC and OC are in.
        room = pm_kg - bc_w - oc_w
        status, scale = "within", 1.0
        if bc_w > pm_kg:
            pending = [g for g in str(bc_groups).split("|") if g in PENDING_BC_OVER_PM25]
            label = " / ".join(map(str, emission_object[1:4]))
            if not pending:
                raise NonCO2FilesError(
                    f"written BC above the written PM2.5 on {label} {emission_object[4]} "
                    f"(family {row.species_suffix or 'plain'}): {bc_w:.6g} kg BC, {pm_kg:.6g} kg PM2.5"
                )
            items = ", ".join(PENDING_BC_OVER_PM25[g] for g in pending)
            LOGGER.warning(
                "written BC above the written PM2.5 on %s %s: %.6g kg BC, %.6g kg PM2.5 "
                "(%s, pending %s); kept BC and OC there capped to zero",
                label,
                emission_object[4],
                bc_w,
                pm_kg,
                "|".join(pending),
                items,
            )
            status = f"exempt: written BC above the written PM2.5, pending {items}"
        # One factor scales the kept BC and OC together, so their ratio stays GCAM-KAIST's.
        if bc_k + oc_k > max(room, 0.0):
            scale = max(room, 0.0) / (bc_k + oc_k)
            if status == "within":
                status = "capped"
            for index in indices:
                source = decided.loc[index]
                kg = float(source["gcam_tg"]) * KG_PER_TG * scale
                capped.append(
                    {
                        **{
                            k: source[k]
                            for k in [*EMISSION_OBJECT_KEY, "species", "year", "pollutant"]
                        },
                        "gcam_tg": source["gcam_tg"],
                        "kg": kg,
                        "resolved": True,
                        "statuses": CAPPED if status == "capped" else f"{CAPPED}; {status}",
                        "groups": "",
                        "written_partial": False,
                    }
                )
                decided.at[index, "decision"] = "capped"
                decided.at[index, "reason"] = f"{source['reason']}; {CAPPED}"
        table.append(
            {
                **dict(zip(key, emission_object)),
                "pm25_species": row.species,
                "pm25_kg": pm_kg,
                "bc_written_kg": bc_w,
                "oc_written_kg": oc_w,
                "bc_kept_kg": bc_k,
                "oc_kept_kg": oc_k,
                "scale": scale,
                "bc_after_kg": bc_w + bc_k * scale,
                "oc_after_kg": oc_w + oc_k * scale,
                "removed_kg": (bc_k + oc_k) * (1.0 - scale),
                "status": status,
            }
        )
    columns = [
        *EMISSION_OBJECT_KEY,
        "species",
        "year",
        "pollutant",
        "gcam_tg",
        "kg",
        "resolved",
        "statuses",
        "groups",
        "written_partial",
    ]
    return pd.DataFrame(capped, columns=columns), decided, pd.DataFrame(table)


def carbon_over_pm25(input_emissions: pd.DataFrame, kept: pd.DataFrame) -> pd.DataFrame:
    """The check of N17 (bc-and-oc-within-pm25): every emission object, year and family whose
    BC and OC exceed the PM2.5 written there.

    ``input_emissions`` are the entries the files write (kg), ``kept`` GCAM's own values left in
    place (``gcam_tg``). On every emission object, year and family with a positive, complete PM2.5
    entry, the BC and OC GCAM carries (written plus kept) must not exceed it. Returns one row per
    breach, with ``exempt`` true where the written BC alone exceeds the PM2.5 for a group listed in
    ``PENDING_BC_OVER_PM25``. The build refuses any breach that is not exempt.
    """
    key = [*EMISSION_OBJECT_KEY, "year"]

    def split(frame: pd.DataFrame, kg: pd.Series) -> pd.DataFrame:
        parts = [species_family(s) for s in frame["species"]]
        return frame[key].assign(
            base=[p[0] for p in parts],
            species_suffix=[p[1] for p in parts],
            kg=kg.to_numpy(dtype=float),
            groups=frame["groups"].fillna("").astype(str).to_numpy() if "groups" in frame else "",
            partial=frame["written_partial"].fillna(False).astype(bool).to_numpy()
            if "written_partial" in frame
            else False,
        )

    written = split(input_emissions, input_emissions["kg"].fillna(0.0))
    held = split(kept, kept["gcam_tg"].fillna(0.0) * KG_PER_TG)
    at = [*key, "species_suffix"]
    pm = written.loc[(written["base"] == PM25) & (written["kg"] > 0) & ~written["partial"]]
    pm = pm[at].assign(pm25_kg=pm["kg"].to_numpy())
    both = pd.concat([written, held], ignore_index=True)
    totals = (
        both.loc[both["base"].isin(CARBON)]
        .groupby(at)["kg"]
        .sum()
        .rename("bc_oc_kg")
        .reset_index()
    )
    out = pm.merge(totals, on=at, how="left").fillna({"bc_oc_kg": 0.0})
    out = out.loc[out["bc_oc_kg"] > out["pm25_kg"] * (1 + 1e-9) + 1e-6].reset_index(drop=True)
    bc = written.loc[written["base"] == "BC"]
    pending = {
        tuple(r[at]): r["kg"]
        for _, r in bc.iterrows()
        if any(g in PENDING_BC_OVER_PM25 for g in r["groups"].split("|"))
    }
    out["exempt"] = [pending.get(tuple(r[at]), 0.0) > r["pm25_kg"] for _, r in out.iterrows()]
    return out


def read_in_bc_over_pm25(coefficients: pd.DataFrame) -> pd.DataFrame:
    """N17 (bc-and-oc-within-pm25) for read-ins: technologies whose read-in BC exceeds their
    read-in PM2.5.

    A read-in technology's species share one driver, so its coefficients compare directly. Only
    BC is checked: GCAM-KAIST's own OC for technologies that never ran in a calibration year is
    not in the extract, so the build cannot cap it (docs/gcam_nonco2.md, "New technologies").
    Returns one row per breach and family.
    """
    columns = [*EMISSION_OBJECT_KEY, "species_suffix", "bc", "pm25"]
    if coefficients.empty:
        return pd.DataFrame(columns=columns)
    parts = [species_family(s) for s in coefficients["species"]]
    frame = coefficients[EMISSION_OBJECT_KEY].assign(
        base=[p[0] for p in parts],
        species_suffix=[p[1] for p in parts],
        coefficient=coefficients["coefficient"].to_numpy(dtype=float),
        partial=coefficients["statuses"].astype(str).str.startswith(PARTIAL).to_numpy(),
    )
    at = [*EMISSION_OBJECT_KEY, "species_suffix"]
    bc = frame.loc[frame["base"] == "BC", [*at, "coefficient"]].rename(
        columns={"coefficient": "bc"}
    )
    pm = frame.loc[(frame["base"] == PM25) & ~frame["partial"], [*at, "coefficient"]]
    both = bc.merge(pm.rename(columns={"coefficient": "pm25"}), on=at)
    return both.loc[both["bc"] > both["pm25"] * (1 + 1e-9)].reset_index(drop=True)[columns]

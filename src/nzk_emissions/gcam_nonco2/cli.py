"""Builds GCAM-KAIST's non-CO2 input files for South Korea from CAPSS (``make gcam-nonco2``).

``build_nonco2_files`` runs the steps of the build in order (README.md in this folder) for one
variant and writes every table and both XML files. ``main`` is the ``gcam-nonco2`` command
(``python -m nzk_emissions.gcam_nonco2.cli``).

Reads: an APHIAM activity folder that includes 2005, 2010, 2015 and 2021 (``--activity``, from
APHIAM, or ``--scenarios``, GCAM scenarios read here with APHIAM's reader into
``data/interim/gcam_nonco2_activity/``). Also the CAPSS editions in ``data/raw/capss/`` (``make
capss-editions``), GCAM-KAIST's own Korean calibration-year emissions
(``data/interim/gcam_emissions_by_sector/gcam_kaist_nonco2_emissions_detail.csv``, from ``make
gcam-emissions``, ``gcam_db/``), the packaged tables in ``reference/`` (the factor groups and
rules, overrides, emission objects, splices, PM2.5 fractions, read-in overrides and versions) and
KEPCO's power factors from the nzk-emissions-kepco plug-in for the ``kepco`` variant
(``factors/``). With
``--gcamdata-out`` and ``--gcam-kaist``, the calibration-year activity and GCAM-KAIST's own
emissions come from a gcamdata build instead (``gcamdata_build``), and ``--activity`` or
``--scenarios``, if given, adds the solved run's years after 2021 to the XML files.
Writes: ``results/gcam_nonco2/``, with ``korea_nonco2_capss.xml`` and ``korea_nonco2_capss_pm.xml``
(for GCAM-KAIST, outside this repository), ``gcam_kaist_nonco2.metadata.json`` and the
``gcam_kaist_nonco2_*.csv`` tables (read by people and by ``run_check/``). The ``kepco`` variant
puts ``_kepco`` before each extension. With ``--gcamdata-tables`` (``make gcamdata-tables``, a
gcamdata build made without CAPSS, capss_only, calibration years only, at a release tag only), also
the tables GCAM-KAIST's data system reads to compute the same entries (``gcamdata_csv``, copied
into GCAM-KAIST by hand).
Decisions: N1 (each-year-from-its-own-edition) and C29 (refinery-categories-capss-2022-removes),
since ``build_nonco2_files`` reads each calibration year's own edition and gives 2021 the refinery
process rows of 2022. Also N3 (years-before-capss-keep-gcam), since only the calibration years are
written, and K10 (kepco-as-plugin), since the variant follows the power-factor setting. The
modules it calls apply the others.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
from pathlib import Path

import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CALIBRATION_YEARS,
    DEFAULT_CALIBRATION_SCENARIO,
    FUTURE_MODEL_YEARS,
    GCAM_REGION,
    KG_PER_TG,
)
from nzk_emissions.config.paths import CAPSS_RAW_DIR, INTERIM_DIR, REFERENCE_DIR
from nzk_emissions.factors.mapping import group_scenarios, read_gcam_emissions
from nzk_emissions.factors.power_factors import (
    PowerFactorError,
    PowerFactors,
    add_power_factors_option,
    load_power_factors,
)
from nzk_emissions.factors.tables import load_ef_tables
from nzk_emissions.gcam_nonco2 import capss_editions as ce
from nzk_emissions.gcam_nonco2.calibration_year_emissions import (
    copied_forward,
    earlier_factor_copied_forward,
    gcam_input_emissions,
    gcam_oc,
    gcam_species,
    input_emission_rows,
    no_op_species,
    zero_or_keep,
)
from nzk_emissions.gcam_nonco2.carbon_cap import cap_carbon, carbon_over_pm25, read_in_bc_over_pm25
from nzk_emissions.gcam_nonco2.diagnostics import (
    calibration_year_spread,
    checks_table,
    coefficient_series,
)
from nzk_emissions.gcam_nonco2.drivers import (
    check_drivers,
    check_input_names,
    driver_for,
    emission_object_inputs,
)
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    EMISSION_OBJECT_KEY,
    NonCO2FilesError,
    emission_object_map,
    load_emission_object_overrides,
)
from nzk_emissions.gcam_nonco2.gcamdata_build import RECIPE_COLUMNS, write_gcamdata_inputs
from nzk_emissions.gcam_nonco2.gcamdata_csv import (
    BuildTables,
    check_release,
    write_gcamdata_tables,
)
from nzk_emissions.gcam_nonco2.masses import (
    PM25_FRACTIONS_FILENAME,
    load_pm25_fractions,
    load_splices,
    year_input_emissions,
)
from nzk_emissions.gcam_nonco2.read_ins import (
    READ_IN_OVERRIDE_COEFFICIENTS_FILENAME,
    READ_IN_OVERRIDES_FILENAME,
    capped_outside_read_in_overrides,
    future_coefficients,
    load_read_in_overrides,
    read_in_override_coefficients,
)
from nzk_emissions.gcam_nonco2.settings import (
    CORE_SPECIES,
    CORE_XML,
    DEFAULT_OUTPUT_DIR,
    EXTENSION_XML,
    GCAM_NAMES,
    PARTIAL,
    PM25_FRACTION_METHODS,
    variant_file,
    variant_of,
)
from nzk_emissions.gcam_nonco2.versions import (
    body_sha256,
    code_source,
    load_versions,
    match_version,
)
from nzk_emissions.gcam_nonco2.xml_writer import write_xml_text, xml_body, xml_header
from nzk_emissions.run import provenance
from nzk_emissions.run.activity import read_activity_folder
from nzk_emissions.spatial.sources import sha256

LOGGER = logging.getLogger(__name__)

DEFAULT_GCAM_EMISSIONS_DETAIL = (
    INTERIM_DIR / "gcam_emissions_by_sector" / "gcam_kaist_nonco2_emissions_detail.csv"
)
# Where --scenarios writes the activity it reads with APHIAM's reader (an APHIAM activity folder).
NONCO2_ACTIVITY_DIR = INTERIM_DIR / "gcam_nonco2_activity"
# The years it reads: every calibration year, and the future model years the build checks to
# 2050.
NONCO2_ACTIVITY_YEARS = (2005, 2010, 2015, 2021, 2025, 2030, 2035, 2040, 2045, 2050)


def _read_gcam_emissions(
    gcam_emissions_path: Path | None, scenario: str, years: tuple[int, ...]
) -> pd.DataFrame:
    """GCAM-KAIST's own Korean calibration-year emissions. The build stops without them."""
    if gcam_emissions_path is None or not Path(gcam_emissions_path).exists():
        raise NonCO2FilesError(
            "GCAM-KAIST's own Korean calibration-year emissions are needed "
            f"({gcam_emissions_path or 'no path given'}): run "
            "`make gcam-emissions` (the gcam_db extract) first. Without them nothing is zeroed "
            "where the factor step counts that mass elsewhere, so the files would double count "
            "(docs/how-to/make_gcam_nonco2_files.md)"
        )
    gcam_emissions = read_gcam_emissions(Path(gcam_emissions_path))
    if gcam_emissions.loc[
        (gcam_emissions["scenario"] == scenario) & gcam_emissions["year"].isin(years)
    ].empty:
        raise NonCO2FilesError(
            f"{gcam_emissions_path} has no calibration-year emissions for scenario {scenario!r} "
            f"in {list(years)}"
        )
    return gcam_emissions


XML_COLUMNS = [
    *EMISSION_OBJECT_KEY,
    "year",
    "species",
    "table",
    "input_name",
    "value",
    "extension",
    "statuses",
]


def xml_entries(
    input_emissions: pd.DataFrame, coefficient_rows: pd.DataFrame, read_in_overrides: pd.DataFrame
) -> pd.DataFrame:
    """Every entry the two XML files write: calibration-year emissions, future coefficients and
    read-in overrides (N22, read-in-overrides-for-future-coefficients).

    ``extension`` stays boolean even when a part is empty (a build with no year after 2021 has no
    coefficient rows), so the split into the core and the PM file never sees an empty part's
    untyped column.
    """
    rows = pd.concat(
        [
            input_emissions[XML_COLUMNS],
            coefficient_rows[XML_COLUMNS],
            read_in_overrides.assign(
                statuses="read_in_override (N22): "
                + read_in_overrides["read_in_override_id"].astype(str)
            )[XML_COLUMNS],
        ],
        ignore_index=True,
    )
    rows["extension"] = rows["extension"].astype(bool)
    return rows


@provenance.recording()
def build_nonco2_files(  # noqa: PLR0915
    activity_dir: Path,
    *,
    capss_dir: Path = CAPSS_RAW_DIR,
    gcam_emissions_path: Path | None = DEFAULT_GCAM_EMISSIONS_DETAIL,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    scenario: str = DEFAULT_CALIBRATION_SCENARIO,
    years: tuple[int, ...] = CALIBRATION_YEARS,
    reference_dir: Path = REFERENCE_DIR,
    variant: str | PowerFactors | None = None,
    gcamdata_tables: Path | None = None,
    release: bool = False,
) -> dict[str, object]:
    """Build every table and both XML files, and return the metadata it writes.

    ``gcam_emissions_path`` is the extract of GCAM-KAIST's own Korean calibration-year emissions
    (``make gcam-emissions``, ``gcam_db/``). It is required: by it the build zeroes the GCAM values
    whose mass the factor step books elsewhere (N9, zero-gcam-values-booked-elsewhere), keeps the
    others (N4, gap-keeps-gcam-value), caps kept BC and OC (N17, bc-and-oc-within-pm25) and tells
    new species from carried ones (N8, new-species-write-resolved-part), so files built without it
    would count some sources twice.

    ``scenario`` is the label of the scenario whose 2005, 2010, 2015 and 2021 activity the files are calibrated
    on (default ``ref``). It must be in both the activity folder and the extract.

    ``variant`` (``VARIANTS``: ``capss_only`` or ``kepco``) is the power-factor choice. It
    decides whether KEPCO's (uncalibrated) factors are used, and every file the build
    writes carries its suffix (``variant_file``). ``kepco`` needs the nzk-emissions-kepco
    plug-in (``factors/power_factors.py``). Without a variant, the build makes the one
    ``POWER_FACTORS`` in ``config/constants.py`` names (K10, kepco-as-plugin). Power factors
    already loaded (``load_power_factors``) give their own choice.

    ``gcamdata_tables`` is a folder to write the tables GCAM-KAIST's gcamdata reads into
    (``gcamdata_csv``), from a capss_only build of the calibration years alone, read from a
    gcamdata build made without CAPSS (N28, N29). With ``release`` they are for a GCAM-KAIST pull
    request, and the build refuses unless the code is at its release tag (N26,
    export-only-at-a-release-tag). Without it their Source line says draft.
    """
    # --- 1. Inputs: variant, GCAM-KAIST's own values, the activity, the factor tables.
    if isinstance(variant, str):
        variant_of(variant)
    power = load_power_factors(variant)
    chosen_variant = variant_of(power.choice)
    variant = chosen_variant.name
    if BASE_YEAR not in years:
        raise NonCO2FilesError(
            f"{BASE_YEAR} must be among the years: its coefficients are copied forward"
        )
    gcam_emissions = _read_gcam_emissions(gcam_emissions_path, scenario, years)
    activity, manifest = read_activity_folder(activity_dir)
    missing_years = sorted(set(years) - set(activity["year"]))
    if missing_years:
        raise NonCO2FilesError(
            f"{activity_dir} has no activity for {missing_years}; extract it with APHIAM's "
            "reader including those years (docs/gcam_nonco2.md)"
        )
    if scenario not in set(activity["scenario"]):
        raise NonCO2FilesError(f"scenario {scenario!r} is not in {activity_dir}")
    # The one place the variants differ: with no uncalibrated factors, no technology is assigned
    # one, so year_input_emissions and future_coefficients take every power technology's implied
    # factor.
    tables = load_ef_tables(reference_dir, power)
    splices = load_splices(reference_dir)
    pm25_fractions = load_pm25_fractions(reference_dir, tables.groups)
    grouped = group_scenarios(activity, tables)
    if not grouped.unmatched_technologies.empty:
        raise NonCO2FilesError(
            "GCAM technologies no factor-step rule names:\n"
            + grouped.unmatched_technologies.to_string(index=False)
        )
    calibration_spread = calibration_year_spread(grouped.members, years)
    # Every mapped technology's emission object: where GCAM keeps its emissions.
    emission_objects = emission_object_map(
        grouped.technology_map, activity, load_emission_object_overrides(reference_dir)
    )
    inputs = emission_object_inputs(activity)

    # --- 2. Each calibration year's CAPSS mass per group, then per technology (``masses``).
    # N1 (each-year-from-its-own-edition): each year's edition is read once, here.
    # C29 (refinery-categories-capss-2022-removes): in 2021 only, the refinery process rows come
    # from the 2022 edition. The earlier calibration years keep their own editions.
    capss_by_year = {}
    for y in years:
        frame, edition = ce.read_edition(ce.edition_path(y, capss_dir))
        capss_by_year[y] = (ce.splice_base_edition(frame, edition), edition)
    # Every other edition's coverage is measured against the 2021 edition.
    base_edition_frame, base_edition_info = capss_by_year[BASE_YEAR]
    base_edition = ce.group_mass(base_edition_frame, base_edition_info, tables.capss_rules)
    per_year = []
    for y in years:
        frame, edition = capss_by_year[y]
        per_year.append(
            year_input_emissions(
                y,
                frame,
                edition,
                base_edition,
                tables,
                grouped,
                scenario,
                splices,
                pm25_fractions,
            )
        )
    technology_mass = pd.concat([t.technology_mass for t in per_year], ignore_index=True)
    statuses = pd.concat([t.group_status for t in per_year], ignore_index=True)

    # --- 3. Calibration-year emissions per emission object, species and year
    # (``calibration_year_emissions``): written where resolved, gaps listed, and a keep-or-zero
    # decision on each of GCAM-KAIST's own values not overwritten. New species are the ones
    # GCAM-KAIST carries no Korean value for (PM10, PM2.5).
    new_species = frozenset(GCAM_NAMES - gcam_species(gcam_emissions))
    written, unresolved, drivers = input_emission_rows(
        technology_mass, emission_objects, inputs, new_species
    )
    existing = gcam_input_emissions(gcam_emissions, scenario, years)
    editions = {t.year: t.edition for t in per_year}
    # GCAM's OC is decided with the CAPSS species, by the PM2.5 it is part of (N9,
    # zero-gcam-values-booked-elsewhere, and N17, bc-and-oc-within-pm25), unless the files write OC
    # there (N23, biomass-bc-oc-shares-of-pm25).
    with_oc = pd.concat([existing, gcam_oc(gcam_emissions, scenario, years)], ignore_index=True)
    decided = zero_or_keep(
        with_oc,
        written,
        unresolved,
        emission_objects,
        statuses,
        editions,
    ).reset_index(drop=True)

    key = [*EMISSION_OBJECT_KEY, "species", "year"]
    written = written.merge(with_oc[[*key, "gcam_tg"]], on=key, how="left")
    written["statuses"] = written["statuses"].where(
        ~written["written_partial"], PARTIAL + written["statuses"]
    )
    # --- 4. N17 (bc-and-oc-within-pm25): kept BC and OC scaled to fit the written PM2.5.
    capped, decided, cap_table = cap_carbon(written, decided)
    # GCAM reads calibration-year emissions in Tg, and the build works in kg.
    written["value"] = written["kg"] / KG_PER_TG
    capped["value"] = capped["kg"] / KG_PER_TG
    zeroed = decided.loc[decided["decision"] == "zero"].copy()
    zeroed["value"] = 0.0
    zeroed["kg"] = 0.0
    zeroed["statuses"] = "zeroed: " + zeroed["reason"].astype(str)
    zeroed["groups"] = ""
    # --- 5. N7 (later-undecided-year-zeroed): zeros that stop GCAM copying an earlier year's
    # factor into a later year that is not decided. ``active``: the emission objects and years with
    # activity.
    active = set(
        map(tuple, pd.concat([written, unresolved])[[*EMISSION_OBJECT_KEY, "year"]].to_numpy())
    )
    assigned = pd.concat([written, capped], ignore_index=True)
    zeroed_forward = copied_forward(assigned, decided, years, unresolved, active)
    unresolved["earlier_factor_copied_forward"] = earlier_factor_copied_forward(
        assigned, unresolved
    )
    input_emissions = pd.concat([written, capped, zeroed, zeroed_forward], ignore_index=True)
    # Check the cap held: refuse to write files with BC + OC above PM2.5 anywhere.
    over = carbon_over_pm25(input_emissions, decided.loc[decided["decision"] == "keep"])
    if not over.loc[~over["exempt"]].empty:
        raise NonCO2FilesError(
            "BC and OC above the PM2.5 written for the same technology (N17):\n"
            + over.loc[~over["exempt"]].to_string(index=False)
        )
    # --- 6. Each entry's driver (N10, driver-follows-largest-group), and which file it goes to
    # (N15, pm-species-in-separate-file). GCAM would abort on a missing input or drop a positive
    # mass on a zero driver, so both are checked here.
    chosen = [
        driver_for(tuple(h), drivers, inputs)
        for h in input_emissions[EMISSION_OBJECT_KEY].to_numpy()
    ]
    input_emissions["table"] = [c[0] for c in chosen]
    input_emissions["input_name"] = [c[1] for c in chosen]
    input_emissions["extension"] = ~input_emissions["species"].isin(CORE_SPECIES)
    check_input_names(input_emissions, inputs)
    check_drivers(input_emissions, activity, scenario)

    # --- 7. After 2021 (``read_ins``): read-in coefficients for technologies that first run
    # later (K2, new-power-technologies-take-kepco-factors), one row per future period 2025-2100.
    future_model_years = list(FUTURE_MODEL_YEARS)
    coefficients = future_coefficients(
        per_year, grouped, emission_objects, drivers, inputs, activity, new_species
    )
    over_read_in = read_in_bc_over_pm25(coefficients)
    if not over_read_in.empty:
        raise NonCO2FilesError(
            "read-in BC above the read-in PM2.5 for the same technology (N17):\n"
            + over_read_in.to_string(index=False)
        )
    if not coefficients.empty:
        coefficients["value"] = coefficients["coefficient"]
        coefficients["extension"] = ~coefficients["species"].isin(CORE_SPECIES)
        check_input_names(coefficients, inputs)
        coefficient_rows = coefficients.merge(
            pd.DataFrame({"year": future_model_years}), how="cross"
        )
    else:
        coefficient_rows = pd.DataFrame(
            columns=[
                *EMISSION_OBJECT_KEY,
                "species",
                "table",
                "input_name",
                "year",
                "value",
                "extension",
                "statuses",
            ]
        )
    # N22 (read-in-overrides-for-future-coefficients): where GCAM reads in its own future coefficients,
    # write the 2021 one instead. A row that matches nothing is an error, not a silent no-op.
    read_in_override_table = load_read_in_overrides(reference_dir)
    read_in_overrides, unmatched_read_in_overrides = read_in_override_coefficients(
        input_emissions, read_in_override_table, activity, scenario, future_model_years
    )
    if unmatched_read_in_overrides:
        raise NonCO2FilesError(
            "read-in overrides, or species they list, that match no written 2021 entry: "
            f"{unmatched_read_in_overrides}"
        )
    capped_outside = capped_outside_read_in_overrides(capped, read_in_override_table)
    for item in capped_outside:
        LOGGER.warning(
            "N17 writes %s in 2021 on a technology a read-in override names, but the override does not "
            "list it: if GCAM's input file reads in that species too, its value replaces the cap "
            "from 2025 (add it to %s or decide to let GCAM's value stand)",
            item,
            READ_IN_OVERRIDES_FILENAME,
        )
    # --- 8. Leave out species written only as zeros over no GCAM-KAIST value: no effect on GCAM.
    left_out = no_op_species(
        input_emissions, coefficients, read_in_overrides, compared=not gcam_emissions.empty
    )
    left_out_entries = int(
        input_emissions["species"].isin(left_out).sum()
        + coefficient_rows["species"].isin(left_out).sum()
    )
    if left_out:
        input_emissions = input_emissions.loc[~input_emissions["species"].isin(left_out)]
        coefficient_rows = coefficient_rows.loc[~coefficient_rows["species"].isin(left_out)]
        if not coefficients.empty:
            coefficients = coefficients.loc[~coefficients["species"].isin(left_out)]
    # A species left out is not new in the files either. From here new_species is only reported
    # (the gcamdata tables' species sentence and the metadata), so a species left out, such as
    # CO_AGR, is listed once, as left out.
    new_species = new_species - frozenset(left_out)

    checks = checks_table(
        per_year, statuses, written, decided, existing, technology_mass, capped, cap_table, over
    )

    # --- 9. Write the tables (``gcam_kaist_nonco2_*.csv``).
    output_dir.mkdir(parents=True, exist_ok=True)
    columns = [
        *EMISSION_OBJECT_KEY,
        "year",
        "species",
        "pollutant",
        "table",
        "input_name",
        "value",
        "gcam_tg",
        "statuses",
        "groups",
        "extension",
    ]
    input_emission_table = input_emissions.sort_values(["year", *EMISSION_OBJECT_KEY, "species"])[
        columns
    ]
    kept = decided.loc[decided["decision"] == "keep"]
    outputs = {
        "gcam_kaist_nonco2_input_emissions": input_emission_table,
        "gcam_kaist_nonco2_coefficients": coefficients,
        READ_IN_OVERRIDE_COEFFICIENTS_FILENAME.removesuffix(".csv"): read_in_overrides,
        "gcam_kaist_nonco2_kept": kept.merge(unresolved[[*key, "kg"]], on=key, how="left").rename(
            columns={"kg": "partial_capss_kg"}
        ),
        "gcam_kaist_nonco2_unresolved": unresolved,
        "gcam_kaist_nonco2_carbon_cap": cap_table,
        "gcam_kaist_nonco2_technology_mass": technology_mass,
        "gcam_kaist_nonco2_group_status": statuses,
        "gcam_kaist_nonco2_checks": checks,
        "gcam_kaist_nonco2_coefficient_series": coefficient_series(
            input_emission_table.loc[input_emission_table["value"].notna()],
            existing,
            activity,
            scenario,
        ),
        "gcam_kaist_nonco2_unmatched_capss": pd.concat(
            [t.unmatched_capss.assign(year=t.year) for t in per_year], ignore_index=True
        ),
    }
    for name, frame in outputs.items():
        frame.to_csv(output_dir / variant_file(f"{name}.csv", variant), index=False)

    # --- 10. Write the two XML files: the core file and the PM extension, each with a header
    # naming its version (matched on the body's SHA-256), variant and inputs. Then the metadata.
    xml_rows = xml_entries(input_emission_table, coefficient_rows, read_in_overrides)
    twice = xml_rows.duplicated([*EMISSION_OBJECT_KEY, "year", "species"], keep=False)
    if twice.any():
        raise NonCO2FilesError(
            "entries written twice:\n"
            + xml_rows.loc[twice, [*EMISSION_OBJECT_KEY, "year", "species", "table"]].to_string(
                index=False
            )
        )
    core_body, core_count = xml_body(xml_rows.loc[~xml_rows["extension"]])
    extension_body, extension_count = xml_body(xml_rows.loc[xml_rows["extension"]])
    version = match_version(
        load_versions(reference_dir),
        body_sha256(core_body),
        body_sha256(extension_body),
        variant=variant,
    )
    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    source = code_source()
    core_name, extension_name = (
        variant_file(CORE_XML, variant),
        variant_file(EXTENSION_XML, variant),
    )
    for name, body, role in (
        (core_name, core_body, "core"),
        (extension_name, extension_body, "extension"),
    ):
        header = xml_header(
            per_year,
            activity_dir,
            manifest,
            scenario,
            name,
            role,
            version,
            built_at,
            source,
            variant=chosen_variant,
        )
        write_xml_text(output_dir / name, header, body)
    # --- 11. The tables GCAM-KAIST's gcamdata reads (``gcamdata_csv``), if asked for.
    gcamdata_rows: dict[str, int] = {}
    if gcamdata_tables is not None:
        recipes = activity_dir / str((manifest.get("gcamdata") or {}).get("recipes") or "")
        gcamdata_rows = write_gcamdata_tables(
            BuildTables(
                variant=chosen_variant,
                scenario=scenario,
                activity=activity,
                manifest=manifest,
                recipes=pd.read_csv(recipes, dtype=str, keep_default_na=False).astype(
                    {"year": int, "term": int, "factor": int}
                )
                if recipes.is_file()
                else pd.DataFrame(columns=RECIPE_COLUMNS),
                per_year=per_year,
                ef_tables=tables,
                splices=splices,
                grouped=grouped,
                emission_objects=emission_objects,
                input_emissions=input_emission_table,
                cap_table=cap_table,
                gcam_values=with_oc,
                new_species=new_species,
                left_out=left_out,
                source=source,
            ),
            gcamdata_tables,
            release=release,
        )
    metadata = {
        "dataset": (
            "GCAM-KAIST non-CO2 input emissions and coefficients for South Korea from CAPSS"
        ),
        "version": version,
        "variant": {
            "name": chosen_variant.name,
            "uncalibrated_factors": chosen_variant.uncalibrated_factors,
            "meaning": chosen_variant.meaning,
            "power_factors": power.provenance(),
        },
        "created_at_utc": built_at,
        "built_by": source,
        "region": GCAM_REGION,
        "calibration_scenario": scenario,
        "calibration_year_activity_spread": calibration_spread,
        "years": list(years),
        "activity": {
            "folder": str(activity_dir),
            "producer": manifest.get("producer"),
            "scenarios": [s.get("label") for s in manifest.get("scenarios", [])],
        },
        "editions": [
            {
                "year": t.year,
                "file": t.edition.path.name,
                "sha256": sha256(t.edition.path),
                "pollutants": list(t.edition.pollutants),
                "capss_level1_categories": list(t.edition.capss_level1_categories),
                "scope_note": t.edition.scope_note,
            }
            for t in per_year
        ],
        "gcam_emissions": str(gcam_emissions_path) if not gcam_emissions.empty else None,
        "core_xml": {"file": core_name, "entries": core_count},
        "extension_xml": {"file": extension_name, "entries": extension_count},
        "rows": {name: int(len(frame)) for name, frame in outputs.items()},
        "gcamdata_tables": gcamdata_rows,
        "species_left_out": {
            "species": left_out,
            "entries": left_out_entries,
            "why": "written only as zeros, where GCAM-KAIST has no calibration-year emissions: "
            "no effect on GCAM",
        },
        "entries_zeroed": int(len(zeroed)),
        "entries_kept": int(len(kept)),
        "new_species": {
            "species": sorted(new_species),
            "partial_entries": int(written["written_partial"].sum()),
            "why": "GCAM-KAIST has no calibration-year emissions to keep: a gap writes the "
            "resolved contributions (N8)",
        },
        "carbon_cap": {
            "decision": "N17",
            "emission_objects_with_pm25": int(len(cap_table)),
            "emission_objects_capped": int((cap_table["scale"] < 1).sum())
            if not cap_table.empty
            else 0,
            "entries_capped": int(len(capped)),
            "removed_kg_by_year": {
                str(int(year)): float(kg)
                for year, kg in (
                    cap_table.groupby("year")["removed_kg"].sum().items()
                    if not cap_table.empty
                    else []
                )
            },
            "exempt": [
                " / ".join(map(str, r[[*EMISSION_OBJECT_KEY[1:], "year"]]))
                for _, r in over.iterrows()
            ],
            "capped_outside_read_in_overrides": capped_outside,
        },
        "pm25_fractions": {
            "decision": "N23",
            "file": PM25_FRACTIONS_FILENAME,
            "entries": int(
                written["statuses"]
                .str.split("|")
                .map(lambda found: bool(set(found) & PM25_FRACTION_METHODS))
                .sum()
            ),
        },
        "future_coefficients": int(len(coefficients)),
        "read_in_overrides": {
            "file": READ_IN_OVERRIDES_FILENAME,
            "emission_object_species": int(
                len(read_in_overrides.drop_duplicates([*EMISSION_OBJECT_KEY, "species"]))
            ),
            "entries": int(len(read_in_overrides)),
        },
    }
    (output_dir / variant_file("gcam_kaist_nonco2.metadata.json", variant)).write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    return metadata


def build_parser() -> argparse.ArgumentParser:
    """The ``gcam-nonco2`` command line. Its description is this module's first line."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--activity",
        type=Path,
        help="APHIAM activity folder that includes 2005, 2010, 2015 and 2021 (with "
        "--gcamdata-out: a solved run's folder, for the years after 2021)",
    )
    source.add_argument(
        "--scenarios",
        type=Path,
        help="GCAM scenarios (XML or BaseX) to read with APHIAM's reader, as the build does",
    )
    parser.add_argument(
        "--gcamdata-out",
        type=Path,
        help="a gcamdata build's outputs/ folder: the calibration-year activity and GCAM-KAIST's "
        "own emissions are read from it (needs --gcam-kaist)",
    )
    parser.add_argument(
        "--gcam-kaist",
        type=Path,
        help="the gcam-kaist9 checkout that made --gcamdata-out: its input/gcamdata/xml/ files "
        "of the same build and its commit",
    )
    parser.add_argument(
        "--gcamdata-tables",
        action="store_true",
        help="also write the tables GCAM-KAIST's gcamdata reads, for a pull request: needs "
        "--gcamdata-out from a build made without CAPSS, no --activity or --scenarios, and a "
        "clean checkout at the release tag (docs/gcamdata_tables.md)",
    )
    parser.add_argument("--capss-dir", type=Path, default=CAPSS_RAW_DIR)
    parser.add_argument(
        "--gcam-emissions",
        type=Path,
        help="per-technology extract of GCAM-KAIST's own emissions (make gcam-emissions; "
        f"default {DEFAULT_GCAM_EMISSIONS_DETAIL}); not with --gcamdata-out",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--calibration-scenario", default=DEFAULT_CALIBRATION_SCENARIO)
    # The kepco variant's files end in _kepco.
    add_power_factors_option(parser)
    return parser


def main(argv: list[str] | None = None) -> None:
    """Run ``gcam-nonco2``: read the activity (from a folder, scenarios or a gcamdata build) and
    build."""
    parser = build_parser()
    args = parser.parse_args(argv)
    gcamdata = args.gcamdata_out is not None
    if gcamdata != (args.gcam_kaist is not None):
        parser.error("--gcamdata-out and --gcam-kaist go together")
    if gcamdata and args.gcam_emissions is not None:
        parser.error("--gcamdata-out gives GCAM-KAIST's own emissions: leave out --gcam-emissions")
    if not gcamdata and args.activity is None and args.scenarios is None:
        parser.error("give --activity, --scenarios or --gcamdata-out")
    if args.gcamdata_tables and not gcamdata:
        parser.error("--gcamdata-tables needs --gcamdata-out and --gcam-kaist")
    if args.gcamdata_tables and (args.activity is not None or args.scenarios is not None):
        parser.error(
            "--gcamdata-tables writes the calibration years only: leave out --activity and --scenarios"
        )
    if args.gcamdata_tables:
        # N26 (export-only-at-a-release-tag): refuse before the long build, not after it.
        try:
            check_release()
        except NonCO2FilesError as error:
            raise SystemExit(f"error: {error}") from error
    # Chosen first, so asking for KEPCO's factors without the plug-in stops the run before the
    # scenarios are read.
    try:
        power = load_power_factors(args.power_factors)
    except PowerFactorError as error:
        raise SystemExit(f"error: {error}") from error
    if args.gcamdata_tables and variant_of(power.choice).uncalibrated_factors:
        raise SystemExit(
            "error: the gcamdata tables come from the capss_only build only (N29): use "
            "--power-factors capss_only"
        )
    activity_dir = args.activity
    if args.scenarios is not None:
        from nzk_emissions.run.cli import activity_from_scenarios

        activity_dir = activity_from_scenarios(
            args.scenarios,
            NONCO2_ACTIVITY_DIR,
            NONCO2_ACTIVITY_DIR.with_name("gcam_nonco2_activity_cache"),
            years=NONCO2_ACTIVITY_YEARS,
        )
    gcam_emissions = args.gcam_emissions or DEFAULT_GCAM_EMISSIONS_DETAIL
    if gcamdata:
        # The calibration years from gcamdata, the later years (if any) from the solved run.
        activity_dir, gcam_emissions = write_gcamdata_inputs(
            args.gcamdata_out,
            args.gcam_kaist,
            later_years=activity_dir,
            scenario=args.calibration_scenario,
        )
    try:
        metadata = build_nonco2_files(
            activity_dir,
            capss_dir=args.capss_dir,
            gcam_emissions_path=gcam_emissions,
            output_dir=args.output_dir,
            scenario=args.calibration_scenario,
            variant=power,
            gcamdata_tables=args.output_dir if args.gcamdata_tables else None,
            release=True,
        )
    except PowerFactorError as error:
        raise SystemExit(f"error: {error}") from error
    print(json.dumps(metadata, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()

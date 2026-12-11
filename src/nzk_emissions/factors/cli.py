"""Build the GCAM-KAIST emission factor table by group.

The ``ef-groups`` command (``make ef-groups``, ``make ef-groups-check``, and ``make validate``'s
``--validate-only``) calibrates the factors on one scenario (default ``ref``), applies them to
every scenario in the activity table, and writes every diagnostic and a candidate expected
factor table. The bundle build does not run this. It calibrates each scenario itself
(``projection.national_projection``).

Reads: the grouping tables, the multiplier table and the expected factor table
(``reference/``), the workspace activity table (made by ``make activity``, ``run/activity.py``),
CAPSS 2021 (with the 2022 refinery process rows, C29) and 2015 (``data/raw/capss/``, fetched by
``make inputs``, ``run/input_files.py``), and GCAM-KAIST's own emissions when present (``data/interim/gcam_emissions_by_sector/``, made by
``make gcam-emissions``).
Writes: ``results/diagnostics/ef_groups/`` (``gcam_kaist_ef_*.csv``, the candidate
``gcam_kaist_ef_expected.csv`` and ``gcam_kaist_ef_groups.metadata.json``), read by people
reviewing the factors. To accept a change, the candidate is copied by hand over
``reference/gcam_kaist_ef_expected.csv``. ``gcam_kaist_ef_multipliers_historical_trend.csv`` is
read by ``make trend-sensitivity``.
Decisions: none (it runs the modules that implement them)
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_POLLUTANTS,
    DEFAULT_CALIBRATION_SCENARIO,
)
from nzk_emissions.config.paths import (
    CAPSS_RAW_DIR,
    DEFAULT_CAPSS_PATH,
    INTERIM_DIR,
    REFERENCE_DIR,
    RESULTS_DIAGNOSTICS_DIR,
)
from nzk_emissions.factors.checks import (
    aggregation_check,
    capss_2021_consistency,
    largest_shares,
    out_of_sample_2015,
    pm_order_violations,
)
from nzk_emissions.factors.expected import (
    EXPECTED_FILENAME,
    compare_expected,
    expected_frame,
    groups_missing_from_expected,
    load_expected,
    validate_expected,
)
from nzk_emissions.factors.factor_table import calibrate
from nzk_emissions.factors.mapping import (
    assign_capss,
    gcam_emissions_by_member,
    group_scenarios,
    load_capss,
    map_capss,
    read_gcam_emissions,
)
from nzk_emissions.factors.multipliers import (
    EF_MULTIPLIERS_FILENAME,
    historical_trend_multipliers,
    load_ef_multipliers,
)
from nzk_emissions.factors.power_factors import (
    PowerFactorError,
    PowerFactors,
    add_power_factors_option,
    load_power_factors,
)
from nzk_emissions.factors.projection import project, technology_factors, trajectory_inputs
from nzk_emissions.factors.tables import (
    EMISSION_METHODS,
    TECHNOLOGY_KEY,
    UNCALIBRATED_ROW_STATUSES,
    EFGroupError,
    load_ef_tables,
)
from nzk_emissions.run.activity import load_activity_table

# 2015 is GCAM's previous calibration year. CAPSS did not re-estimate it with the
# 2016-2019 method revision, so drift against it mixes method and real change.
DEFAULT_CAPSS_2015_PATH = CAPSS_RAW_DIR / "capss_2015_sigungu_source_fuel.xlsx"

# GCAM-KAIST's own emissions, as ``make gcam-emissions`` writes them (gcam_nonco2/gcam_db/).
DEFAULT_GCAM_EMISSIONS_PATH = (
    INTERIM_DIR / "gcam_emissions_by_sector" / "gcam_kaist_nonco2_emissions_detail.csv"
)

DEFAULT_OUTPUT_DIR = RESULTS_DIAGNOSTICS_DIR / "ef_groups"


def calibration_scenario(scenarios: list[str], requested: str | None = None) -> str:
    """The scenario the diagnostics calibrate on: the one asked for, else ``ref`` or the only."""
    if requested:
        if requested not in scenarios:
            raise EFGroupError(f"scenario {requested!r} is not in the activity table: {scenarios}")
        return requested
    if DEFAULT_CALIBRATION_SCENARIO in scenarios:
        return DEFAULT_CALIBRATION_SCENARIO
    if len(scenarios) == 1:
        return scenarios[0]
    raise EFGroupError(
        f"several scenarios and none labeled {DEFAULT_CALIBRATION_SCENARIO!r}: {scenarios}; "
        "pick one with --scenario"
    )


def build_ef_groups(  # noqa: PLR0915
    *,
    reference_dir: Path = REFERENCE_DIR,
    activity_path: Path | None = None,
    capss_path: Path = DEFAULT_CAPSS_PATH,
    capss_2015_path: Path | None = DEFAULT_CAPSS_2015_PATH,
    gcam_emissions_path: Path = DEFAULT_GCAM_EMISSIONS_PATH,
    ef_multipliers_path: Path | None = None,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    scenario: str | None = None,
    power_factors: PowerFactors | str | None = None,
) -> dict[str, object]:
    """Run the full grouping and calibration on one scenario and write every diagnostic.

    The factors are calibrated on ``scenario`` (default ``ref``) and applied to every
    scenario in the activity table, which shows how one set of factors moves with the
    activity. The pipeline itself calibrates each scenario on its own base year.
    ``power_factors`` chooses power's factors: calibrated to CAPSS 2021, or KEPCO's
    (``power_factors.py``).
    """
    # 1. The tables: grouping rules, power factors (KEPCO or CAPSS) and multipliers.
    power = load_power_factors(power_factors)
    tables = load_ef_tables(reference_dir, power)
    ef_multipliers_path = ef_multipliers_path or reference_dir / EF_MULTIPLIERS_FILENAME
    ef_multipliers = load_ef_multipliers(ef_multipliers_path, tables.groups)
    activity = load_activity_table(activity_path) if activity_path else load_activity_table()
    scenario = calibration_scenario(sorted(activity["scenario"].unique()), scenario)
    # 2. The activity data: GCAM technologies sorted into groups, activity summed per group.
    grouped = group_scenarios(activity, tables)
    technology_map, members, totals = grouped.technology_map, grouped.members, grouped.totals

    # 3. The numerator: CAPSS 2021 rows sorted into groups, mass summed per group.
    capss = load_capss(capss_path)
    capss_map, unmatched_capss = map_capss(capss, tables.capss_rules)
    assigned_capss, leftover = assign_capss(capss_map.loc[capss_map["rule_id"] != ""])
    capss_by_group = assigned_capss.groupby("group_id", as_index=False)[
        list(CAPSS_POLLUTANTS)
    ].sum()

    # 4. GCAM-KAIST's own 2021 emissions, if present: the gap-fill rates (C11,
    # gcam-coefficients-for-land-fires-and-extraction) and the aggregation check's member rates.
    if gcam_emissions_path.exists():
        gcam_emissions = read_gcam_emissions(gcam_emissions_path)
    else:
        print(
            f"note: no GCAM-KAIST emissions at {gcam_emissions_path} (make gcam-emissions): the "
            "gap-fill groups take their expected-table rates, and the aggregation check has no "
            "member rates",
            file=sys.stderr,
        )
        gcam_emissions = pd.DataFrame()
    member_gcam_emissions = (
        gcam_emissions_by_member(gcam_emissions, technology_map, BASE_YEAR, scenario)
        if not gcam_emissions.empty
        else pd.DataFrame(columns=[*TECHNOLOGY_KEY, "pollutant", "emissions_kg"])
    )
    gcam_emissions_by_group = member_gcam_emissions.groupby(
        ["group_id", "pollutant"], as_index=False
    )["emissions_kg"].sum()

    # 5. The factor table, calibrated on one scenario, then applied to every scenario-year.
    expected = load_expected(reference_dir)
    group_factors, uncalibrated_check = calibrate(
        grouped,
        scenario,
        tables,
        capss_by_group,
        gcam_emissions_by_group=gcam_emissions_by_group if not gcam_emissions.empty else None,
        expected=expected,
    )
    trajectories, open_sea_share = trajectory_inputs(tables.groups, capss, tables.capss_rules)
    projection = project(
        group_factors,
        totals,
        ef_multipliers,
        members=members,
        uncalibrated_mass=grouped.uncalibrated_mass,
        trajectories=trajectories,
        open_sea_share=open_sea_share,
    )
    technology = technology_factors(
        group_factors,
        technology_map,
        grouped.assigned,
        sorted(totals.loc[totals["scenario"] == scenario, "year"].unique()),
        ef_multipliers,
        scenario=scenario,
    )
    # 6. The diagnostics (checks.py). None of them changes a factor.
    aggregation_error = aggregation_check(
        group_factors, members, member_gcam_emissions, projection, scenario=scenario
    )
    material = largest_shares(capss_by_group, projection)
    group_factors = group_factors.merge(material, on="group_id", how="left")

    consistency = capss_2021_consistency(capss_map, assigned_capss, leftover, group_factors)
    if capss_2015_path is not None and capss_2015_path.exists():
        out_of_sample_table, out_of_sample_unmatched = out_of_sample_2015(
            group_factors,
            totals,
            projection,
            tables.capss_rules,
            capss_2015_path,
            scenario=scenario,
        )
    else:
        out_of_sample_table, out_of_sample_unmatched = pd.DataFrame(), pd.DataFrame()
    preset = historical_trend_multipliers(out_of_sample_table, tables.groups)
    summary = group_summary(
        tables.groups, group_factors, aggregation_error, technology_map, capss_map
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "technology_map": technology_map,
        "unmatched_technologies": grouped.unmatched_technologies,
        "capss_map": capss_map,
        "unmatched_capss": unmatched_capss,
        "capss_prorata_unassigned": leftover,
        "group_activity": totals,
        "group_detail": group_factors,
        "uncalibrated_factor_check": uncalibrated_check,
        "technology_factors": technology,
        "projection": projection,
        "aggregation_check": aggregation_error,
        "capss_2021_consistency": consistency,
        "group_summary": summary,
        "out_of_sample_2015": out_of_sample_table,
        "out_of_sample_2015_unmatched_capss": out_of_sample_unmatched,
        "multipliers_historical_trend": preset,
    }
    for name, frame in outputs.items():
        frame.to_csv(output_dir / f"gcam_kaist_ef_{name}.csv", index=False)
    # A candidate expected factor table: copy it over the packaged one to accept a change.
    expected_frame(group_factors).to_csv(output_dir / EXPECTED_FILENAME, index=False)

    emitting = tables.groups["factor_method"].isin(EMISSION_METHODS)
    status_counts = group_factors["group_status"].value_counts().to_dict()
    metadata: dict[str, object] = {
        "dataset": "GCAM-KAIST emission factor groups",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "base_year": BASE_YEAR,
        "calibration_scenario": scenario,
        "capss_source": capss_path.name,
        "active_gcam_technologies": int(len(technology_map[TECHNOLOGY_KEY[1:]].drop_duplicates())),
        "unmatched_gcam_technologies": int(len(grouped.unmatched_technologies)),
        "unmatched_capss_categories": int(len(unmatched_capss)),
        "emission_groups": int(emitting.sum()),
        "bookkeeping_groups": int((~emitting).sum()),
        "group_rows": int(len(group_factors)),
        "status_counts": {str(k): int(v) for k, v in status_counts.items()},
        "power_factors": power.provenance(),
        "uncalibrated_factor_rows": {
            status: int((group_factors["group_status"] == status).sum())
            for status in sorted(UNCALIBRATED_ROW_STATUSES)
        },
        "aggregation_errors_flagged_2050": int(aggregation_error["flag"].sum())
        if not aggregation_error.empty
        else 0,
        "out_of_sample_source": capss_2015_path.name
        if capss_2015_path and capss_2015_path.exists()
        else None,
        "ef_multipliers": {
            "source": ef_multipliers_path.name,
            "multipliers": int(ef_multipliers["multiplier_id"].nunique()),
        },
        "overrides": int(len(tables.overrides)),
        "pm_size_order_violations_2021": pm_order_violations(group_factors),
        "outputs": sorted(f"gcam_kaist_ef_{name}.csv" for name in outputs) + [EXPECTED_FILENAME],
    }
    (output_dir / "gcam_kaist_ef_groups.metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return metadata


def group_summary(
    groups: pd.DataFrame,
    group_factors: pd.DataFrame,
    aggregation_error: pd.DataFrame,
    technology_map: pd.DataFrame,
    capss_map: pd.DataFrame,
) -> pd.DataFrame:
    """One row per emission group: its size, its factors and its flags, to read at a glance."""
    emitting = groups.loc[groups["factor_method"].isin(EMISSION_METHODS)]
    rows = []
    for group in emitting.itertuples(index=False):
        rows_for_group = group_factors.loc[group_factors["group_id"] == group.group_id]
        valued = rows_for_group.loc[rows_for_group["group_ief"].notna()]
        flagged = (
            aggregation_error.loc[
                (aggregation_error["group_id"] == group.group_id) & aggregation_error["flag"],
                "pollutant",
            ]
            if not aggregation_error.empty
            else pd.Series(dtype=str)
        )
        ratios = rows_for_group["capss_to_gcam_ratio"].dropna()
        rows.append(
            {
                "group_id": group.group_id,
                "group_name": group.group_name,
                "factor_method": group.factor_method,
                "activity_unit": group.activity_unit,
                "gcam_technologies": int(
                    technology_map.loc[
                        technology_map["group_id"] == group.group_id, "rule_id"
                    ].size
                ),
                "capss_categories": int(
                    capss_map["group_id"]
                    .map(lambda g, gid=group.group_id: gid in str(g).split("|"))
                    .sum()
                ),
                "pollutants_with_value": int(len(valued)),
                "max_share_any_pollutant_year": float(
                    rows_for_group["max_share_any_pollutant_year"].max()
                ),
                "minor": bool(rows_for_group["minor"].fillna(False).any()),
                "capss_to_gcam_ratio_min": float(ratios.min()) if not ratios.empty else np.nan,
                "capss_to_gcam_ratio_max": float(ratios.max()) if not ratios.empty else np.nan,
                "aggregation_errors_flagged_2050": "|".join(sorted(set(flagged))),
                "known_gaps": group.known_gaps,
            }
        )
    return pd.DataFrame(rows)


def build_parser() -> argparse.ArgumentParser:
    """The ``ef-groups`` command's options."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--validate-only", action="store_true", help="check the tracked tables only"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=f"rebuild and fail if any factor differs from {EXPECTED_FILENAME}",
    )
    parser.add_argument("--capss", type=Path, default=DEFAULT_CAPSS_PATH)
    parser.add_argument("--capss-2015", type=Path, default=DEFAULT_CAPSS_2015_PATH)
    parser.add_argument("--activity", type=Path, default=None)
    parser.add_argument("--gcam-emissions", type=Path, default=DEFAULT_GCAM_EMISSIONS_PATH)
    parser.add_argument(
        "--ef-multipliers",
        type=Path,
        default=None,
        help=f"emission factor multipliers to apply (default: the packaged {EF_MULTIPLIERS_FILENAME})",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--calibration-scenario",
        default=None,
        help=f"calibration scenario (default: {DEFAULT_CALIBRATION_SCENARIO!r})",
    )
    add_power_factors_option(parser, check=True)
    return parser


def main(argv: list[str] | None = None) -> None:
    """Validate the tables (``--validate-only``), build the diagnostics, or check (``--check``)."""
    args = build_parser().parse_args(argv)
    # The expected factor table pins the base model, whose power is calibrated to CAPSS, so
    # --check uses those factors unless told otherwise. The plug-in checks KEPCO's itself.
    choice, source = args.power_factors, "--power-factors"
    if choice is None and args.check:
        choice, source = "capss_only", "--check, as the expected factor table is built on it"
    try:
        power = load_power_factors(choice, source=source)
        tables = load_ef_tables(power_factors=power)
    except PowerFactorError as error:
        sys.exit(f"error: {error}")
    expected_path = REFERENCE_DIR / EXPECTED_FILENAME
    expected = load_expected()
    load_ef_multipliers(REFERENCE_DIR / EF_MULTIPLIERS_FILENAME, tables.groups)
    if args.validate_only or args.check:
        # An inconsistent expected table fails these checks. A plain build only warns, so the
        # table can be rewritten from the build after the group tables change.
        if expected is not None:
            validate_expected(expected, tables.groups)
    elif expected is not None:
        try:
            validate_expected(expected, tables.groups)
        except EFGroupError as error:
            print(f"warning: the expected factor table must be updated:\n{error}")
    if args.validate_only:
        print(
            f"ef group tables valid: {len(tables.groups)} groups, {len(tables.gcam_rules)} GCAM rules, "
            f"{len(tables.capss_rules)} CAPSS rules, {len(tables.overrides)} overrides, "
            f"{len(expected) if expected is not None else 0} expected factor rows"
        )
        new = groups_missing_from_expected(expected, tables.groups) if expected is not None else []
        if new:
            print(f"not in the expected factor table yet: {', '.join(new)}")
        return
    metadata = build_ef_groups(
        activity_path=args.activity,
        capss_path=args.capss,
        capss_2015_path=args.capss_2015,
        gcam_emissions_path=args.gcam_emissions,
        ef_multipliers_path=args.ef_multipliers,
        output_dir=args.output_dir,
        scenario=args.calibration_scenario,
        power_factors=power,
    )
    print(json.dumps(metadata, ensure_ascii=False, indent=2))
    if args.check:
        if expected is None:
            sys.exit(f"{expected_path} does not exist yet")
        built = pd.read_csv(args.output_dir / "gcam_kaist_ef_group_detail.csv")
        differences = compare_expected(expected, built)
        if differences:
            sys.exit(
                f"the rebuilt factors differ from {EXPECTED_FILENAME}:\n  "
                + "\n  ".join(differences[:40])
                + f"\nIf the change is intended, copy {args.output_dir / EXPECTED_FILENAME} over "
                f"{expected_path} and say why in the commit message."
            )
        print(f"the rebuilt factors match {EXPECTED_FILENAME}")


if __name__ == "__main__":
    main()

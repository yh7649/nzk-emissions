"""Checks a GCAM run that loaded the non-CO2 files against the files (``make gcam-nonco2-check``).

``check`` runs every comparison of ``compare`` (and, with ``--config``, the load order and
versions of ``configuration``) per scenario, and ``summarize`` counts what a person reads first.
Its ``problems`` count is zero when the run took the files cleanly.

    python -m nzk_emissions.gcam_nonco2.run_check.cli RUN [--scenario NAME] [--date DATE]
        [--config FILE [--gcam-dir DIR]] [--run-without-files RUN] [--power-factors CHOICE]

It exits 1 when anything needs a look and 2 when the run cannot be checked at all.
docs/how-to/make_gcam_nonco2_files.md says how to run it, and docs/gcam_nonco2.md §5 says what it
compares.

Reads: the GCAM run (``RUN``, outside this repository), ``results/gcam_nonco2/``
(``--nonco2-dir``, from ``make gcam-nonco2``), with ``--config`` the run's configuration, and with
``--run-without-files`` the same scenario run without the files.
Writes: ``results/diagnostics/gcam_nonco2_check/<run or --scenario>[_kepco]/<scenario>/``
(or under ``--output-dir``), for people. The files are ``entry_comparison.csv``,
``kept_comparison.csv``, ``not_in_file.csv``, ``unexpected.csv``, ``totals.csv``,
``pollutant_totals.csv``, ``future.csv``, ``future_vs_run_without_files.csv`` and
``summary.json``, and with ``--config`` also ``load_order.csv`` and ``loaded_versions.csv`` (one
level up).
Decisions: none
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import pandas as pd

from nzk_emissions.config.constants import FUTURE_MODEL_YEARS
from nzk_emissions.config.paths import RESULTS_DIAGNOSTICS_DIR
from nzk_emissions.gcam_nonco2 import settings
from nzk_emissions.gcam_nonco2.run_check.compare import (
    compare_input_emissions,
    compare_kept,
    future_presence,
    future_vs_run_without_files,
    not_in_file,
    pollutant_totals,
    totals,
    unexpected,
)
from nzk_emissions.gcam_nonco2.run_check.configuration import (
    Configuration,
    load_order,
    loaded_versions,
    nonco2_files,
    read_configuration,
    resolve_variant,
)
from nzk_emissions.gcam_nonco2.run_check.read import (
    OBJECT_KEY,
    CheckError,
    read_future,
    read_input_emissions,
    read_run,
)
from nzk_emissions.gcam_nonco2.settings import (
    VARIANTS,
    variant_of,
)

DEFAULT_OUTPUT_DIR = RESULTS_DIAGNOSTICS_DIR / "gcam_nonco2_check"
AFTER_2021 = (
    "After 2021 the run is not compared with the written coefficients (the emissions table has "
    "no drivers): only that each read-in override and read-in coefficient is reported in a period "
    "its technology runs, and, with --run-without-files, that no written 2021 entry leaves the "
    "later periods as they are without the files. Check the coefficients by hand "
    "(docs/how-to/make_gcam_nonco2_files.md)."
)


def _emission_objects_of(frame: pd.DataFrame) -> list[str]:
    """Up to 50 emission objects of a table, as ``sector / subsector / technology``."""
    return sorted({" / ".join(h) for h in frame[OBJECT_KEY].astype(str).to_numpy()})[:50]


def summarize(
    comparison: pd.DataFrame,
    extra: pd.DataFrame,
    order: pd.DataFrame | None,
    *,
    kept: pd.DataFrame | None = None,
    other_emission_objects: pd.DataFrame | None = None,
    national: pd.DataFrame | None = None,
    future: pd.DataFrame | None = None,
    run_without_files: pd.DataFrame | None = None,
    configuration: Configuration | None = None,
    versions: pd.DataFrame | None = None,
    future_periods: list[int] | None = None,
    variant: str | None = None,
) -> dict:
    """Counts a person reads first. ``problems`` is zero when the run took the files cleanly.

    ``variant`` names the non-CO2 files looked for in ``order`` and ``configuration`` (by default
    the variant the configuration loads).
    """
    variant = resolve_variant(variant, configuration)
    core_file, pm_file = nonco2_files(variant)
    status = comparison["status"].value_counts().to_dict()
    # The PM file is optional (N15, pm-species-in-separate-file): if the run reports none of its
    # entries, its rows are left out of every count rather than reported as missing.
    pm_loaded = bool(comparison.loc[comparison["extension"].astype(bool), "gcam_tg"].notna().any())

    def considered_rows(frame: pd.DataFrame) -> pd.DataFrame:
        if pm_loaded or frame.empty or "extension" not in frame.columns:
            return frame
        return frame.loc[~frame["extension"].astype(bool)]

    considered = considered_rows(comparison)
    missing = considered.loc[considered["status"] == "missing"]
    not_taken = considered.loc[considered["status"] == "zero_not_taken"]
    largest = considered["relative_difference"].max(skipna=True)
    summary = {
        "variant": variant,
        "entries_compared": int(len(considered)),
        "pm_file_loaded": pm_loaded,
        "status": {k: int(v) for k, v in status.items()},
        "missing": int(len(missing)),
        "missing_emission_objects": _emission_objects_of(missing),
        "differs": int((considered["status"] == "differs").sum()),
        "zero_not_taken": int(len(not_taken)),
        "zero_not_taken_emission_objects": _emission_objects_of(not_taken),
        "max_relative_difference": float(largest) if pd.notna(largest) else 0.0,
        "not_in_file": int(len(extra)),
    }
    problems = (
        summary["missing"]
        + summary["differs"]
        + summary["zero_not_taken"]
        + summary["not_in_file"]
    )
    if kept is not None:
        kept_considered = considered_rows(kept)
        summary["kept_compared"] = int(len(kept_considered))
        summary["kept_status"] = {
            k: int(v) for k, v in kept_considered["status"].value_counts().items()
        }
        summary["kept_differs"] = int((kept_considered["status"] == "differs").sum())
        summary["kept_missing"] = int((kept_considered["status"] == "missing").sum())
        problems += summary["kept_differs"] + summary["kept_missing"]
    if other_emission_objects is not None:
        summary["unexpected"] = int(len(other_emission_objects))
        summary["unexpected_emission_objects"] = _emission_objects_of(other_emission_objects)
        problems += summary["unexpected"]
    if national is not None:
        off = considered_rows(national)
        off = off.loc[off["off"].astype(bool)]
        summary["totals_off"] = [
            f"{r.species} {int(r.year)}: run {r.gcam_tg:.6g} Tg, expected {r.expected_tg:.6g}"
            for r in off.itertuples(index=False)
        ]
        problems += len(off)
    after = {"note": AFTER_2021, "periods_in_run": future_periods or []}
    if future is not None:
        future_considered = considered_rows(future)
        not_reported = future_considered.loc[future_considered["status"] == "not_reported"]
        for kind in ("read_in_override", "read_in"):
            rows = future_considered.loc[future_considered["kind"] == kind]
            after[f"{kind}_pairs"] = int(len(rows))
            after[f"{kind}_reported"] = int((rows["status"] == "reported").sum())
            after[f"{kind}_technology_not_running"] = int(
                (rows["status"] == "technology_not_running").sum()
            )
            after[f"{kind}_not_reported"] = int((rows["status"] == "not_reported").sum())
        after["not_reported"] = [
            f"{r.kind}: {r.sector} / {r.subsector} / {r.technology} {r.species}"
            for r in not_reported.itertuples(index=False)
        ][:50]
        problems += len(not_reported)
    if run_without_files is not None:
        same = considered_rows(run_without_files)
        same = same.loc[same["same_as_run_without_files"].astype(bool)]
        after["compared_with_run_without_files"] = int(len(considered_rows(run_without_files)))
        after["same_as_run_without_files"] = int(len(same))
        after["same_as_run_without_files_pairs"] = sorted(
            {
                f"{r.sector} / {r.subsector} / {r.technology} {r.species}"
                for r in same.itertuples(index=False)
            }
        )[:50]
        problems += len(same)
    summary["after_2021"] = after
    if order is not None:
        late = order.loc[
            ~order["nonco2_file_loads_after"].astype(bool) & (order["nonco2_file"] == core_file)
        ]
        summary["core_loads_before"] = sorted(set(late["global_file"]) - {""})
        summary["ssp_emission_factor_files"] = sorted(
            set(order.loc[order["ssp_ef_pathway_files"].astype(bool), "global_file"])
        )
        problems += len(late)
        config_problems = []
        if order.loc[order["global_file"] != ""].empty:
            config_problems.append(
                "no global non-CO2 file found in the configuration: the load order is unchecked"
            )
        if configuration is not None:
            summary["batch_mode"] = configuration.batch_mode
            summary["batch_file"] = configuration.batch_file
            if configuration.batch_error:
                config_problems.append(configuration.batch_error)
            loads_pm = pm_file in set(configuration.files["name"])
            if loads_pm and not pm_loaded and comparison["extension"].astype(bool).any():
                config_problems.append(
                    f"the configuration loads {pm_file} but the run reports none of its entries"
                )
        summary["configuration_problems"] = config_problems
        problems += len(config_problems)
    if versions is not None:
        summary["loaded_versions"] = {
            r.file: {
                "loaded": r.loaded_version,
                "compared": r.compared_version,
                "status": r.status,
            }
            for r in versions.itertuples(index=False)
        }
        problems += int((versions["status"] != "same").sum())
    summary["problems"] = int(problems)
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "run", type=Path, help="BaseX database folder, scenario XML or emissions CSV"
    )
    parser.add_argument("--scenario", default=None, help="one scenario in the run (default: all)")
    parser.add_argument(
        "--date", default=None, help="the run date, when a database holds a scenario twice"
    )
    parser.add_argument(
        "--config", type=Path, default=None, help="the run's GCAM configuration file"
    )
    parser.add_argument(
        "--gcam-dir",
        type=Path,
        default=None,
        help="the folder GCAM ran in, for the configuration's relative paths "
        "(default: the configuration's folder)",
    )
    parser.add_argument(
        "--run-without-files",
        type=Path,
        default=None,
        help="the same scenario run without the non-CO2 files, to check the periods after 2021",
    )
    parser.add_argument("--nonco2-dir", type=Path, default=settings.DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--power-factors",
        choices=sorted(VARIANTS),
        default=None,
        help="the power factors the non-CO2 files were built with (default: the variant the "
        "configuration loads, else POWER_FACTORS in config/constants.py)",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    return parser


def _run_without_files_for(
    name: str, run_without_files: pd.DataFrame | None
) -> pd.DataFrame | None:
    """The run without the files for scenario ``name``: the same name, or its only scenario."""
    if run_without_files is None:
        return None
    names = sorted(set(run_without_files["scenario"].astype(str)))
    if name in names:
        return run_without_files.loc[run_without_files["scenario"].astype(str) == name]
    if len(names) == 1:
        return run_without_files
    raise CheckError(
        f"the run without the files has scenarios {names}, none named {name!r}: pass one scenario"
    )


def default_output_dir(run: Path, scenario: str | None, variant: str) -> Path:
    """Where the tables go without ``--output-dir``: the scenario's name, else the run's.

    The variant's suffix follows, so checking one scenario's run with each variant's files
    gives two folders, not one report written over the other.
    """
    return DEFAULT_OUTPUT_DIR / f"{scenario or run.stem}{variant_of(variant).suffix}"


def check(args: argparse.Namespace) -> list[dict]:
    """Run every comparison and write the tables. Returns the summaries, one per scenario."""
    configuration = order = versions = None
    if args.config:
        configuration = read_configuration(args.config, gcam_dir=args.gcam_dir)
    variant = resolve_variant(args.power_factors, configuration)
    input_emissions, kept, checks, metadata = read_input_emissions(args.nonco2_dir, variant)
    read_in_overrides, coefficients = read_future(args.nonco2_dir, variant)
    run = read_run(args.run, scenario=args.scenario, date=args.date)
    run_without_files_frame = read_run(args.run_without_files) if args.run_without_files else None
    output_dir = args.output_dir or default_output_dir(args.run, args.scenario, variant)
    output_dir.mkdir(parents=True, exist_ok=True)
    if configuration is not None:
        order = load_order(configuration, variant=variant)
        versions = loaded_versions(
            configuration, metadata, nonco2_dir=args.nonco2_dir, variant=variant
        )
        order.to_csv(output_dir / "load_order.csv", index=False)
        versions.to_csv(output_dir / "loaded_versions.csv", index=False)
    reports = []
    for name, by_run in run.groupby("scenario"):
        comparison = compare_input_emissions(input_emissions, by_run)
        kept_comparison = compare_kept(kept, by_run)
        extra = not_in_file(input_emissions, kept, by_run)
        others = unexpected(input_emissions, kept, by_run)
        national = totals(input_emissions, kept, by_run)
        by_pollutant = pollutant_totals(national, checks)
        future = future_presence(read_in_overrides, coefficients, by_run)
        run_without_files = _run_without_files_for(str(name), run_without_files_frame)
        against = (
            future_vs_run_without_files(input_emissions, by_run, run_without_files)
            if run_without_files is not None
            else None
        )
        periods = sorted(set(by_run["year"].astype(int)) & set(FUTURE_MODEL_YEARS))
        summary = summarize(
            comparison,
            extra,
            order,
            kept=kept_comparison,
            other_emission_objects=others,
            national=national,
            future=future,
            run_without_files=against,
            configuration=configuration,
            versions=versions,
            future_periods=periods,
            variant=variant,
        )
        summary["scenario"] = str(name)
        summary["nonco2_files_version"] = metadata.get("version", {}).get("version")
        folder = output_dir / str(name)
        folder.mkdir(parents=True, exist_ok=True)
        comparison.to_csv(folder / "entry_comparison.csv", index=False)
        kept_comparison.to_csv(folder / "kept_comparison.csv", index=False)
        extra.to_csv(folder / "not_in_file.csv", index=False)
        others.to_csv(folder / "unexpected.csv", index=False)
        national.to_csv(folder / "totals.csv", index=False)
        by_pollutant.to_csv(folder / "pollutant_totals.csv", index=False)
        future.to_csv(folder / "future.csv", index=False)
        if against is not None:
            against.to_csv(folder / "future_vs_run_without_files.csv", index=False)
        (folder / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
        reports.append(summary)
    return reports


def main(argv: list[str] | None = None) -> int:
    """Run the check. Exit 0 clean, 1 something to look at, 2 nothing could be compared."""
    args = build_parser().parse_args(argv)
    try:
        reports = check(args)
    except CheckError as error:
        print(f"gcam-nonco2-check: {error}", file=sys.stderr)
        return 2
    print(json.dumps(reports, indent=2, ensure_ascii=False))
    if not reports:
        print("gcam-nonco2-check: nothing was compared", file=sys.stderr)
        return 2
    return 1 if any(r["problems"] for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())

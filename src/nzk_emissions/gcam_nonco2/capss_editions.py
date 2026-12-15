"""Read any edition of CAPSS's district x category x fuel table, 1999 onward.

The National Air Emission Inventory and Research Center publishes one workbook per inventory
year (air.go.kr, "대기오염물질 배출량 통계(시군구별 배출원소분류별 연료별)"). The editions share the
2021 layout (seven descriptor columns, then one column per pollutant, in kg) but not its
coverage, and the factor step's reader (``factors.mapping.load_capss``) accepts only the full
nine-pollutant layout. This module reads every edition and says what each one leaves out:

- **Pollutants.** Editions up to 2010 report CO, NOx, SOx, TSP, PM10, VOC and NH3. PM2.5 starts
  in 2011 and BC in 2014. A pollutant an edition does not report is NaN, never zero.
- **CAPSS level-1 categories.** Editions up to 2014 leave fugitive dust (비산먼지) out, and
  2011-2014 also biomass burning (생물성 연소). Each workbook's unit note says so. ``coverage``
  measures, for each emission group and pollutant, how much of the base edition's mass sits in
  level-1 categories (대분류) another edition carries, so a group whose sources are missing is a gap
  rather than an understated number.

Older editions also name categories differently (one shipping category before the 2016
revision, for example). The packaged CAPSS rules match them by pattern. ``category_changes``
lists the categories one edition has and another does not, with the group each one reached, so
the match can be checked by eye.

Reads: ``capss_editions.csv`` (packaged, ``reference/``, with each edition's URL and SHA-256),
the edition workbooks in ``data/raw/capss/`` (downloaded by ``fetch``, ``make capss-editions``)
and the CAPSS rules of the factor step (``factors/``).
Writes: ``data/raw/capss/<edition file>`` (``--fetch``, checked against its SHA-256) and
``results/diagnostics/capss_editions/capss_editions_*.csv`` (``--summary``, with totals, unmatched
categories, group coverage and category changes per edition, for people). In the build,
``cli`` calls ``read_edition``, ``splice_base_edition`` and ``group_mass`` in memory, and
``masses`` calls ``group_mass`` and ``coverage``.
Decisions: N1 (each-year-from-its-own-edition), N2 (editions-as-published), C29
(refinery-categories-capss-2022-removes)
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re

import numpy as np
import pandas as pd
import requests

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_POLLUTANTS,
    CAPSS_SPLICE_EDITION,
    POLLUTANT_COLUMN,
)
from nzk_emissions.config.paths import CAPSS_RAW_DIR, REFERENCE_DIR, RESULTS_DIAGNOSTICS_DIR
from nzk_emissions.factors.mapping import (
    CAPSS_DESCRIPTORS,
    assign_capss,
    map_capss,
    splice_capss,
)
from nzk_emissions.factors.tables import EFGroupError
from nzk_emissions.spatial.sources import sha256

# Header spellings across editions -> the factor step's pollutant names (CAPSS_POLLUTANTS).
HEADER_POLLUTANTS = {
    "CO": "CO",
    "NOX": "NOx",
    "SOX": "SOx",
    "TSP": "TSP",
    "PM10": "PM10",
    "PM25": "PM2.5",
    "VOC": "VOCs",
    "VOCS": "VOCs",
    "NH3": "NH3",
    "BC": "BC",
}
FILE_PATTERN = re.compile(r"capss_(\d{4})_sigungu_source_fuel(_recalculated)?\.(xlsx|csv)$")
# Coverage at or above this share of the base edition's (2021) mass counts as complete. Below
# it the group and pollutant is a gap that year (status ``partial_coverage`` in ``masses``).
COMPLETE_COVERAGE = 0.99
EDITIONS_FILENAME = "capss_editions.csv"
EDITION_COLUMNS = (
    "file",
    "inventory_year",
    "recalculated",
    "article_url",
    "download_url",
    "title",
    "sha256",
    "bytes",
    "pollutants",
    "excludes_fugitive_dust",
    "excludes_biomass_burning",
    "scope_note",
)
DEFAULT_SUMMARY_DIR = RESULTS_DIAGNOSTICS_DIR / "capss_editions"


@dataclass(frozen=True)
class Edition:
    """What one CAPSS workbook reports."""

    year: int
    path: Path
    recalculated: bool
    pollutants: tuple[str, ...]
    capss_level1_categories: tuple[str, ...]
    scope_note: str

    @property
    def missing_pollutants(self) -> tuple[str, ...]:
        return tuple(p for p in CAPSS_POLLUTANTS if p not in self.pollutants)


def edition_path(
    year: int, capss_dir: Path = CAPSS_RAW_DIR, *, recalculated: bool = False
) -> Path:
    """Where ``fetch`` keeps one edition: ``data/raw/capss/capss_<year>_sigungu_source_fuel.xlsx``.

    N1 (each-year-from-its-own-edition): the build reads each calibration year from this path.
    """
    suffix = "_recalculated" if recalculated else ""
    for extension in ("xlsx", "csv"):
        path = capss_dir / f"capss_{year}_sigungu_source_fuel{suffix}.{extension}"
        if path.exists():
            return path
    return capss_dir / f"capss_{year}_sigungu_source_fuel{suffix}.xlsx"


def _header_pollutants(labels: list[object]) -> dict[int, str]:
    """Which pollutant each column header names, by its position among the pollutant columns."""
    found: dict[int, str] = {}
    for offset, label in enumerate(labels):
        # data.go.kr writes the name with the code in brackets: 일산화탄소(CO), 초미세먼지(PM-2_5).
        bracket = re.search(r"\(([^)]*)\)\s*$", str(label))
        key = re.sub(r"[\s\-_.]", "", bracket.group(1) if bracket else str(label)).upper()
        if key in HEADER_POLLUTANTS:
            found[offset] = HEADER_POLLUTANTS[key]
    return found


def read_edition(path: Path) -> tuple[pd.DataFrame, Edition]:
    """One edition as kg per district x category x fuel row, with what it reports.

    The frame has every pollutant column the factor step uses. Those the edition does not
    report are NaN. N2 (editions-as-published): the values are read as published, with no
    adjustment for method changes between editions.
    """
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing; see docs/data_provenance.md")
    match = FILE_PATTERN.search(path.name)
    if not match:
        raise EFGroupError(f"{path.name}: expected capss_<year>_sigungu_source_fuel[...]")
    year, recalculated = int(match.group(1)), bool(match.group(2))
    if path.suffix.lower() == ".csv":
        raw = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        columns = _header_pollutants(list(raw.columns[7:]))
        body = raw
        note = ""
    else:
        raw = pd.read_excel(path, header=None, dtype=str)
        starts = raw.index[raw.iloc[:, 0].astype(str).str.strip() == "시도"]
        if starts.empty:
            raise EFGroupError(f"{path.name}: no header row starting with 시도")
        start = int(starts[0])
        # Pollutant names sit under the 시도 row, or (1999) on it.
        columns = _header_pollutants(list(raw.iloc[start, 7:]))
        if columns:
            body = raw.iloc[start + 1 :]
        else:
            columns = _header_pollutants(list(raw.iloc[start + 1, 7:]))
            body = raw.iloc[start + 2 :]
        notes = [
            str(value)
            for value in raw.iloc[: start + 1].to_numpy().ravel()
            if isinstance(value, str) and "단위" in value
        ]
        note = " ".join(" ".join(n.split()) for n in notes)
    # Refuse a layout we do not recognize rather than guess at it.
    if len(set(columns.values())) != len(columns):
        raise EFGroupError(f"{path.name}: a pollutant column appears twice")
    missing_core = {"NOx", "SOx", "CO"} - set(columns.values())
    if missing_core:
        raise EFGroupError(f"{path.name}: no column for {sorted(missing_core)}; layout changed")
    # The seven descriptor columns: province (시도), district (시군구), the three category
    # levels (대/중/소분류), the fuel and the fuel detail.
    frame = body.iloc[:, :7].copy()
    frame.columns = list(CAPSS_DESCRIPTORS)
    for column in CAPSS_DESCRIPTORS:
        frame[column] = frame[column].fillna("").astype(str).str.strip()
    frame["capss_fuel"] = frame["capss_fuel"].replace("", "-")
    by_name = {name: offset for offset, name in columns.items()}
    # In a pollutant the edition reports, a blank cell is no emission (0 kg). A pollutant it does
    # not report at all is NaN, so it can never be read as zero.
    for pollutant in CAPSS_POLLUTANTS:
        if pollutant in by_name:
            values = body.iloc[:, 7 + by_name[pollutant]].astype(str).str.replace(",", "")
            frame[pollutant] = pd.to_numeric(values, errors="coerce").fillna(0.0).to_numpy()
        else:
            frame[pollutant] = np.nan
    frame = frame.loc[frame["capss_level1"] != ""].reset_index(drop=True)
    reported = tuple(p for p in CAPSS_POLLUTANTS if p in by_name)
    edition = Edition(
        year=year,
        path=path,
        recalculated=recalculated,
        pollutants=reported,
        capss_level1_categories=tuple(sorted(frame["capss_level1"].unique())),
        scope_note=note,
    )
    return frame, edition


def splice_base_edition(frame: pd.DataFrame, edition: Edition) -> pd.DataFrame:
    """The 2021 edition with C29's refinery process rows from the 2022 edition, other years as read.

    C29 (refinery-categories-capss-2022-removes) is the one exception to N2
    (editions-as-published): in ``BASE_YEAR`` the refinery process category takes the
    ``CAPSS_SPLICE_EDITION`` edition's rows (``factors.mapping.splice_capss``), as the factor
    build does. The 2005, 2010 and 2015 editions are not spliced.
    """
    if edition.year != BASE_YEAR or edition.recalculated:
        return frame
    later_path = edition_path(CAPSS_SPLICE_EDITION, edition.path.parent)
    if not later_path.exists():
        raise FileNotFoundError(
            f"{later_path} is missing: CAPSS {BASE_YEAR} takes its refinery process rows from the "
            f"{CAPSS_SPLICE_EDITION} edition (C29). Run `make inputs`."
        )
    later, _ = read_edition(later_path)
    return splice_capss(frame, later)


@dataclass(frozen=True)
class GroupMass:
    """An edition mapped to emission groups."""

    by_class: (
        pd.DataFrame
    )  # kg per group_id x CAPSS level-1 category (capss_level1), unreported pollutants NaN
    unmatched: pd.DataFrame  # categories no rule matched
    leftover: pd.DataFrame  # fuel-less direct-method mass that could not be assigned

    def totals(self) -> pd.DataFrame:
        """kg per group, keeping NaN for pollutants the edition does not report."""
        return self.by_class.groupby("group_id")[list(CAPSS_POLLUTANTS)].sum(min_count=1)


def group_mass(frame: pd.DataFrame, edition: Edition, capss_rules: pd.DataFrame) -> GroupMass:
    """National kg per emission group and CAPSS level-1 category (대분류), unreported pollutants NaN.

    The factor step's CAPSS mapping and the assignment of fuel-less direct-method rows run on
    the reported pollutants. An unreported one is put back to NaN afterwards so it can never
    read as zero.
    """
    # The mapping needs numbers in every pollutant column: fill the unreported ones with 0
    # for the moment, and set them back to NaN below.
    filled = frame.copy()
    for pollutant in edition.missing_pollutants:
        filled[pollutant] = 0.0
    mapped, unmatched = map_capss(filled, capss_rules)
    # Direct-method rows, which carry no fuel, are spread over the fuels of the same category
    # (C4, split-direct-method-rows-by-fuel). What cannot be spread is ``leftover``.
    assigned, leftover = assign_capss(mapped.loc[mapped["rule_id"] != ""])
    by_class = assigned.groupby(["group_id", "capss_level1"], as_index=False)[
        list(CAPSS_POLLUTANTS)
    ].sum()
    for pollutant in edition.missing_pollutants:
        by_class[pollutant] = np.nan
    return GroupMass(by_class, unmatched, leftover)


def coverage(base_edition: GroupMass, edition: Edition) -> pd.DataFrame:
    """Share of each group-pollutant's base-edition mass in level-1 categories the edition carries.

    ``base_edition`` is ``group_mass`` of the base edition (2021). A group the base edition does
    not estimate for a pollutant has NaN coverage, and a pollutant the edition does not report has
    coverage 0.
    """
    long = base_edition.by_class.melt(
        id_vars=["group_id", "capss_level1"],
        value_vars=list(CAPSS_POLLUTANTS),
        var_name="pollutant",
    )
    # A level-1 category (대분류) the edition carries at all counts as carried. For example,
    # editions up to 2014 have no fugitive dust category (비산먼지), so road and construction
    # dust get coverage 0.
    long["carried"] = long["capss_level1"].isin(edition.capss_level1_categories)
    total = long.groupby(["group_id", "pollutant"])["value"].sum()
    carried = long.loc[long["carried"]].groupby(["group_id", "pollutant"])["value"].sum()
    share = (carried.reindex(total.index, fill_value=0.0) / total.where(total > 0)).rename(
        "coverage"
    )
    out = share.reset_index()
    out.loc[~out["pollutant"].isin(edition.pollutants), "coverage"] = 0.0
    out["complete"] = out["coverage"] >= COMPLETE_COVERAGE
    out["year"] = edition.year
    return out


def category_changes(
    frame: pd.DataFrame,
    base_edition: pd.DataFrame,
    capss_rules: pd.DataFrame,
    *,
    year: int,
    base_edition_year: int,
) -> pd.DataFrame:
    """Categories (대/중/소분류) in one edition but not the other, with the group each reached."""
    keys = ["capss_level1", "capss_level2", "capss_level3"]

    def categories(table: pd.DataFrame) -> pd.DataFrame:
        filled = table.copy()
        for pollutant in CAPSS_POLLUTANTS:
            filled[pollutant] = filled[pollutant].fillna(0.0)
        mapped, _ = map_capss(filled, capss_rules)
        totals = filled[["NOx", "VOCs", "PM10"]].sum()
        out = mapped.groupby(keys, as_index=False).agg(
            groups=("group_id", lambda s: "|".join(sorted({g for v in s for g in v.split("|")}))),
            NOx=("NOx", "sum"),
            VOCs=("VOCs", "sum"),
            PM10=("PM10", "sum"),
        )
        for pollutant in ("NOx", "VOCs", "PM10"):
            out[f"{POLLUTANT_COLUMN[pollutant]}_share"] = (
                out[pollutant] / totals[pollutant] if totals[pollutant] else 0
            )
        return out.drop(columns=["NOx", "VOCs", "PM10"])

    mine, theirs = categories(frame), categories(base_edition)
    joined = mine.merge(theirs, on=keys, how="outer", suffixes=("", "_ref"), indicator=True)
    joined = joined.loc[joined["_merge"] != "both"].copy()
    joined["present_in"] = np.where(
        joined["_merge"] == "left_only", str(year), str(base_edition_year)
    )
    joined["groups"] = joined["groups"].fillna(joined["groups_ref"])
    for pollutant in ("NOx", "VOCs", "PM10"):
        column = f"{POLLUTANT_COLUMN[pollutant]}_share"
        joined[column] = joined[column].fillna(joined[f"{column}_ref"])
    joined["year"] = year
    joined["base_edition_year"] = base_edition_year
    columns = [
        "year",
        "base_edition_year",
        "present_in",
        *keys,
        "groups",
        "nox_share",
        "vocs_share",
        "pm10_share",
    ]
    return joined[columns].sort_values(["present_in", *keys]).reset_index(drop=True)


# --------------------------------------------------------------------------- the editions table


def load_editions_table(reference_dir: Path = REFERENCE_DIR) -> pd.DataFrame:
    """The packaged list of editions: where each one downloads from and its SHA-256."""
    table = pd.read_csv(reference_dir / EDITIONS_FILENAME, dtype=str, keep_default_na=False)
    missing = [c for c in EDITION_COLUMNS if c not in table.columns]
    if missing:
        raise EFGroupError(f"{EDITIONS_FILENAME} lacks columns {missing}")
    if table["file"].duplicated().any():
        raise EFGroupError(f"{EDITIONS_FILENAME} lists a file twice")
    bad = [f for f in table["file"] if not FILE_PATTERN.search(f)]
    if bad:
        raise EFGroupError(f"{EDITIONS_FILENAME}: unexpected file names {bad}")
    table["inventory_year"] = table["inventory_year"].astype(int)
    return table


def fetch(
    capss_dir: Path = CAPSS_RAW_DIR,
    *,
    years: list[int] | None = None,
    reference_dir: Path = REFERENCE_DIR,
    download: bool = True,
) -> list[dict[str, str]]:
    """Make sure each listed edition is in ``capss_dir`` with its recorded checksum.

    air.go.kr serves every edition again, so the files are recorded by URL and SHA-256 only
    (docs/data_provenance.md). A file whose checksum no longer matches is never overwritten silently: the
    download goes to ``<name>.new`` and the result says so.
    """
    table = load_editions_table(reference_dir)
    if years:
        table = table.loc[table["inventory_year"].isin(years)]
    capss_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for row in table.itertuples(index=False):
        target = capss_dir / row.file
        if target.exists() and sha256(target) == row.sha256:
            results.append({"file": row.file, "status": "present"})
            continue
        if not download:
            status = "checksum differs" if target.exists() else "missing"
            results.append({"file": row.file, "status": status})
            continue
        partial = target.with_name(target.name + ".part")
        with requests.get(
            row.download_url, stream=True, timeout=600, headers={"User-Agent": "Mozilla/5.0"}
        ) as reply:
            reply.raise_for_status()
            with partial.open("wb") as handle:
                for chunk in reply.iter_content(chunk_size=1 << 20):
                    handle.write(chunk)
        digest = sha256(partial)
        if digest == row.sha256:
            partial.replace(target)
            results.append({"file": row.file, "status": "downloaded"})
        else:
            kept = target.with_name(target.name + ".new")
            partial.replace(kept)
            results.append(
                {"file": row.file, "status": f"source changed: saved as {kept.name} ({digest})"}
            )
    return results


def summarize(
    capss_dir: Path = CAPSS_RAW_DIR,
    *,
    capss_rules: pd.DataFrame,
    base_edition_year: int = 2021,
    output_dir: Path = DEFAULT_SUMMARY_DIR,
    reference_dir: Path = REFERENCE_DIR,
) -> dict[str, pd.DataFrame]:
    """Per edition: totals, unmatched categories, coverage and category changes vs 2021."""
    table = load_editions_table(reference_dir)
    base_edition_frame, base_edition_info = read_edition(
        edition_path(base_edition_year, capss_dir)
    )
    base_edition_mass = group_mass(base_edition_frame, base_edition_info, capss_rules)
    totals, unmatched, coverages, changes = [], [], [], []
    for row in table.itertuples(index=False):
        path = capss_dir / row.file
        if not path.exists():
            continue
        frame, edition = read_edition(path)
        mass = group_mass(frame, edition, capss_rules)
        label = f"{edition.year}{' recalculated' if edition.recalculated else ''}"
        national = frame[list(CAPSS_POLLUTANTS)].sum(min_count=1)
        totals.append(
            {
                "edition": label,
                "file": row.file,
                "rows": len(frame),
                "capss_level1_categories": "|".join(edition.capss_level1_categories),
                **{f"{POLLUTANT_COLUMN[p]}_kg": national[p] for p in CAPSS_POLLUTANTS},
                "unmatched_categories": len(mass.unmatched),
                **{
                    f"unmatched_{POLLUTANT_COLUMN[p]}_share": (
                        mass.unmatched[p].sum() / national[p] if national[p] else np.nan
                    )
                    for p in ("NOx", "SOx", "CO", "VOCs", "PM10")
                },
            }
        )
        if not mass.unmatched.empty:
            unmatched.append(mass.unmatched.assign(edition=label))
        if not edition.recalculated:
            coverages.append(coverage(base_edition_mass, edition).assign(edition=label))
            if edition.year != base_edition_year:
                changes.append(
                    category_changes(
                        frame,
                        base_edition_frame,
                        capss_rules,
                        year=edition.year,
                        base_edition_year=base_edition_year,
                    )
                )
    outputs = {
        "totals": pd.DataFrame(totals),
        "unmatched_categories": pd.concat(unmatched, ignore_index=True)
        if unmatched
        else pd.DataFrame(),
        "group_coverage": pd.concat(coverages, ignore_index=True),
        "category_changes": pd.concat(changes, ignore_index=True) if changes else pd.DataFrame(),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in outputs.items():
        frame.to_csv(output_dir / f"capss_editions_{name}.csv", index=False)
    return outputs


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--fetch", action="store_true", help="download missing editions")
    parser.add_argument("--check-files", action="store_true", help="only check what is present")
    parser.add_argument("--summary", action="store_true", help="write the edition diagnostics")
    parser.add_argument("--years", type=int, nargs="*", default=None)
    parser.add_argument("--capss-dir", type=Path, default=CAPSS_RAW_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_SUMMARY_DIR)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.fetch or args.check_files:
        for result in fetch(args.capss_dir, years=args.years, download=args.fetch):
            print(f"{result['file']}: {result['status']}")
    if args.summary:
        from nzk_emissions.factors.tables import load_ef_tables

        outputs = summarize(
            args.capss_dir,
            capss_rules=load_ef_tables().capss_rules,
            output_dir=args.output_dir,
        )
        print(outputs["totals"][["edition", "rows", "unmatched_categories"]].to_string())


if __name__ == "__main__":
    main()

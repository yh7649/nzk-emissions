Interim text, to be rewritten by the project owner.

# Refresh the gcamdata tables when GCAM-KAIST's energy data change

GCAM-KAIST's data system, gcamdata, writes South Korea's CAPSS air pollutant emissions from
four CSV tables that nzk-emissions makes: `KOR_nonco2_capss_rows.csv`, `_group_mass.csv`,
`_members.csv` and `_activity_basis.csv`. They live in GCAM-KAIST's
`input/gcamdata/inst/extdata/emissions/`. nzk-emissions made them from one particular gcamdata
build, so when GCAM-KAIST's energy data change, the tables go stale. This guide rebuilds them
from scratch. You need no knowledge of how they were made the first time. Everything you need
is listed under "What you need", and every command is below. The README's section
"Refreshing the gcamdata CSVs" is the short version.

[`../gcamdata_tables.md`](../gcamdata_tables.md) describes the four files column by column, and
[`../gcam_nonco2.md`](../gcam_nonco2.md) explains why the method is what it is.

## When you need this

- **gcamdata stops** with a message about the CAPSS tables. An energy row's key that had a
  value when the tables were written no longer exists, an activity recipe no longer reads (for
  example a technology or flow it reads is gone), or a Korean technology has calibration-year activity and
  no row in the members file
  (N24 (drift-check-against-gcamdata)). GCAM-KAIST cannot build with CAPSS
  until you refresh. To build without CAPSS in the meantime, set `gcam.KOREA_NONCO2_CAPSS` to
  `"none"` (step 1 below). Korea then gets CEDS's emissions, as before CAPSS.
- **gcamdata warns** that the activity, or GCAM-KAIST's own emissions on an energy or cap row,
  differ from the tables by
  more than 1e-6 relative. The build goes on, and gcamdata does the arithmetic with its own
  activity, so the entries are still right. Refresh to make the warning go away and the record
  match the build.
- **GCAM-KAIST gets a new energy balance** or recalibrates South Korea, even before gcamdata
  complains.

The tables hold the calibration years only (N28 (gcamdata-tables-calibration-years-only)), so
nothing about GCAM-KAIST's years after 2021 needs a refresh, and no GCAM run is needed.

## How the data flow

```text
gcam-kaist9 checkout, commit X
   │  1. gcamdata driver, with gcam.KOREA_NONCO2_CAPSS = "none"
   ▼
input/gcamdata/outputs/*.csv  and  input/gcamdata/xml/*.xml
   │
   ▼
nzk-emissions at its release tag:  3. make gcamdata-tables  ◄── CAPSS editions (2. make capss-editions)
   │
   ▼
results/gcam_nonco2/KOR_nonco2_capss_*.csv   (the four tables)
   │  4. copy by hand, all four together
   ▼
gcam-kaist9: input/gcamdata/inst/extdata/emissions/
   │  5. gcamdata driver, with gcam.KOREA_NONCO2_CAPSS back to "capss_only": K111 and K299 pass
   ▼
6. one data-only pull request to GCAM-KAIST
```

nzk-emissions reads gcamdata's output tables. gcamdata reads nzk-emissions' CSV tables. Neither
calls the other. A person runs each and copies the files.

## What you need

| What | Where it comes from | Why |
|---|---|---|
| A gcam-kaist9 checkout at the commit you are refreshing against | GCAM-KAIST's repository (`GCAM-KAIST/gcam-kaist9` on GitHub), with R and gcamdata's R packages (gcamdata pins them with renv) | gcamdata's build gives the 2005, 2010, 2015 and 2021 activity and GCAM-KAIST's own emissions |
| Files gcamdata needs that are not in Git | The GCAM-KAIST team. gcamdata's `.gitignore` lists the proprietary ones (IEA energy balances, CEDS emissions) | Only if your build asks for them |
| nzk-emissions at its latest release tag | `git clone https://github.com/yh7649/nzk-emissions.git` | The rules, the CAPSS mapping and the code |
| Python 3.11 or newer, about 1 GB of disk, internet | | `make install` and the CAPSS editions from air.go.kr |

No GCAM run and no KEPCO plug-in are needed. The tables come from the `capss_only` build only
(N29 (gcamdata-tables-capss-only)).

## 1. Build gcamdata without CAPSS

In the gcam-kaist9 checkout, start a branch from the commit you are refreshing against:

```bash
cd <gcam-kaist9>
git switch -c refresh-capss-tables <commit X>
```

Open `input/gcamdata/R/constants_kr.R` and set

```r
gcam.KOREA_NONCO2_CAPSS <- "none"
```

This step matters, and nzk-emissions checks it. With `"capss_only"`, gcamdata writes the old
CAPSS values into the tables nzk-emissions reads GCAM-KAIST's own emissions from, and a build
that stopped in K111 or K299 (the drift check) has already deleted its `outputs/` and `xml/`. In a `"none"`
build, `outputs/K111.nonghg_capss_keys.csv` has a header and no data rows, and
`make gcamdata-tables` refuses any other build from a commit with the CAPSS layer. A clean
checkout of a commit with no CAPSS layer at all (GCAM-KAIST's master before the CAPSS pull
request merges) needs no setting: its build writes no K111 table, and the exporter accepts it.
Then build, in R, from `input/gcamdata/`:

```r
# The first time only: gcamdata's packages, at the versions in its renv.lock. gcamdata's
# Getting Started page (github.com/JGCRI/gcamdata/wiki) has the details.
install.packages(c("renv", "devtools"))
renv::restore()
devtools::load_all()
driver(write_outputs = TRUE, write_xml = TRUE)
```

The build writes every table as a CSV to `input/gcamdata/outputs/` and the XML files to
`input/gcamdata/xml/`. Git ignores both. Check that it got there:

```bash
ls input/gcamdata/outputs/L2233.StubTechProd_elec_cool.csv input/gcamdata/xml/electricity_water.xml
```

Leave the `"none"` setting in place until step 4. nzk-emissions records the checkout's commit
and whether it had uncommitted changes, so the tables' Source line will say "with uncommitted
changes". That one line is the change, and the pull request says so (step 6).

## 2. Get nzk-emissions at its release tag

```bash
git clone https://github.com/yh7649/nzk-emissions.git
cd nzk-emissions
git tag --list 'v*' --sort=-version:refname | head -1   # the latest release, for example v0.5.0
git switch --detach v0.5.0                                # that tag
make install                                              # .venv with the package (about 1 minute)
make capss-editions                                       # every CAPSS edition, 1999-2023 (slow, see below)
```

`make help` must list `gcamdata-tables`. If it does not, the release is older than the
gcamdata tables, so take a later one.

`make capss-editions` downloads each edition from air.go.kr into `data/raw/capss/` and checks
its SHA-256. It takes about a minute an edition. If a download breaks off, run it again, and
the editions already there are kept. If air.go.kr has replaced a file, the check fails, and
[`refresh_an_input_file.md`](refresh_an_input_file.md) says what to do.

Everything the commands write goes under `data/` and `results/` in the clone, which Git
ignores, so the clone stays clean. To write somewhere else, set `NZK_EMISSIONS_HOME` to that
folder for every command.

## 3. Write the tables

From the nzk-emissions clone:

```bash
make gcamdata-tables \
    GCAMDATA_OUT=<gcam-kaist9>/input/gcamdata/outputs \
    GCAM_KAIST=<gcam-kaist9>
```

The command refuses to start unless the clone is clean and at the tag of its own version
(N26 (export-only-at-a-release-tag)). It then reads the gcamdata build, refuses it if it was
made with CAPSS loaded, builds the CAPSS files for the calibration years with power on CAPSS,
checks all four tables against their shape (each activity's recipe included) and writes them to
`results/gcam_nonco2/`. It writes nothing if any check fails.

If it stops with "GCAM technologies no factor-step rule names", GCAM-KAIST has a technology
nzk-emissions has no rule for. Which emission factor group it joins is a modeling choice, so
it needs a change to nzk-emissions itself, described under "When nzk-emissions itself has to
change" below.

## 4. Copy the tables into gcam-kaist9

```bash
cp results/gcam_nonco2/KOR_nonco2_capss_rows.csv \
   results/gcam_nonco2/KOR_nonco2_capss_group_mass.csv \
   results/gcam_nonco2/KOR_nonco2_capss_members.csv \
   results/gcam_nonco2/KOR_nonco2_capss_activity_basis.csv \
   <gcam-kaist9>/input/gcamdata/inst/extdata/emissions/
```

Copy the four together, never one alone. They come from one run, and each names that run's
nzk-emissions version and commit in its Source line. Then put the setting back in
`input/gcamdata/R/constants_kr.R`:

```r
gcam.KOREA_NONCO2_CAPSS <- "capss_only"
```

## 5. Rebuild and check the result

In gcam-kaist9, rebuild and run the tests of the chunks that read the tables. In R, from
`input/gcamdata/`:

```r
devtools::load_all()
driver(write_outputs = TRUE, write_xml = TRUE)
devtools::test(filter = "capss")
```

- **K111 and K299 pass.** The build finishes with no stop and no warning about the CAPSS
  tables. A warning left over most likely means the build you refreshed from is not the one
  you are building now (a different commit, or a setting other than `"none"` in step 1).
- **The shape holds.** nzk-emissions checked every table against its shape before writing it.
  gcamdata's tests check the files you copied, the real ones, with no copies of their own.
- **The numbers look right.** Compare the new files with the old ones in Git:

  ```bash
  git diff --stat -- input/gcamdata/inst/extdata/emissions/
  ```

  - `KOR_nonco2_capss_group_mass.csv` should change little beyond its header. Its values are
    CAPSS's emissions per group, which do not depend on GCAM-KAIST's activity. A group can
    still appear or drop out if its activity starts or stops. If many values moved, find out
    why before you open the pull request.
  - `KOR_nonco2_capss_activity_basis.csv` and `basis_gcam_value` in the rows file are where a
    data refresh shows. Their changes should match what changed in GCAM-KAIST's energy data.
  - `KOR_nonco2_capss_members.csv` changes only if GCAM-KAIST added or removed a technology.
  - nzk-emissions' `results/gcam_nonco2/gcam_kaist_nonco2_checks.csv` has one row per year and
    pollutant. `after_over_capss` is South Korea's total once the CAPSS files are loaded, over
    CAPSS's total. It is above 1 where GCAM-KAIST keeps its own values for sources CAPSS has no
    estimate for. On a December 2026 build it was about 1.00 for PM10 and PM2.5, 1.01 for NH3,
    1.00 to 1.01 for SOx, 1.02 to 1.03 for NOx, 1.06 to 1.08 for VOCs, and 1.15 (2021) and 1.53
    (2015) for BC. CO was 1.03 to 1.04 in 2015 and 2021, and 1.32 to 1.34 in 2005 and 2010.
    Earlier builds gave higher CO, SOx and VOCs, because the check took coal, oil and gas
    production from L111's masses instead of the factors gcamdata writes. A large move from
    these means some source moved between CAPSS and GCAM-KAIST's own values. Find which before
    you open the pull request.

## 6. Open one data-only pull request

When the tables' shape number has not changed (the `shape` in each file's Source line), the
refresh is data only, meaning the four CSV files and nothing in R.

```bash
cd <gcam-kaist9>
git add input/gcamdata/inst/extdata/emissions/KOR_nonco2_capss_*.csv
git status --short        # only those files, and constants_kr.R back to its committed value
git commit -m "Refresh South Korea's CAPSS tables from nzk-emissions v0.5.0"
git push -u origin refresh-capss-tables
```

Open the pull request against GCAM-KAIST's `master`. Say in it:

- the nzk-emissions release it was written with (the tag),
- the gcam-kaist9 commit of the gcamdata build, and that it was built with
  `gcam.KOREA_NONCO2_CAPSS` set to `"none"` (the Source line's "with uncommitted changes"),
- what K111 and K299 said before and after, and what `git diff --stat` shows.

If the shape number changed, the R chunk has to change too. The new files and the R change go
in one pull request, and gcamdata's tests check the real shipped files
(N25 (one-gcam-kaist-pull-request-per-shape-change)).

## When nzk-emissions itself has to change

A refresh needs no change to nzk-emissions when only GCAM-KAIST's data moved, because the latest
release writes the new tables. It needs one when GCAM-KAIST has a technology no rule names, or when a
rule, a CAPSS mapping or the shape changes.

1. Make the change in nzk-emissions. A new technology needs a rule in
   `src/nzk_emissions/reference/gcam_kaist_ef_group_gcam_rules.csv`
   ([`split_an_emission_factor_group.md`](split_an_emission_factor_group.md) shows how rules
   work). Which group it joins is a modeling choice, so record it as a row of
   [`../decisions.csv`](../decisions.csv). Run `make format`, `make lint`, `make test` and
   `make ef-groups-check`.
2. Raise the version in `pyproject.toml`, `src/nzk_emissions/__init__.py` and `CITATION.cff`,
   and commit.
3. Tag that commit and push the tag. Pushing needs write access to the repository. Without it,
   fork the repository, tag in the fork and say so in the pull request.

   ```bash
   git tag -a v0.5.1 -m "nzk-emissions 0.5.1"
   git push origin v0.5.1
   ```

4. Go back to step 2 with the new tag.

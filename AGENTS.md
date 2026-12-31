# nzk-emissions Agent Instructions

This package is South Korea's emissions data package for APHIAM, the region-neutral modeling
framework. APHIAM's Korea configuration installs a tagged release, calls `nzk-emissions build`
(`nzk_emissions.run.cli.build`), and runs InMAP and the health step on the emissions bundle. The
bundle's manifest follows APHIAM's `aphiam/emissions-bundle/2` layout (`BUNDLE_SCHEMA` in
`spatial/bundle.py`). A change to the manifest, the factor table columns, the reference table
schemas or a public function signature is a breaking change for APHIAM. Change APHIAM first,
then this package, and tag a release the configuration can pin.

## Before finishing any task

- Run `make format`, `make lint` and `make test`.
- Keep the docs in step with the code. A moved or renamed file updates its folder README, the
  top README's layout table and `docs/decisions.csv`, and `tests/test_docs_layout.py` checks
  them.
- Delete superseded scripts and outputs (Git keeps history), and say so in the summary.

## Layout

- **Top level by type:** `src/`, `tests/`, `docs/` and these loose files only: `README.md`,
  `LICENSE`, `CITATION.cff`, `pyproject.toml`, `Makefile`, `AGENTS.md`, `.gitignore`. Inside
  packages, `__init__.py` and `__main__.py` may also sit loose. No other loose files at any level.
- **Code by step,** one folder each in `src/nzk_emissions/`: `run/` (the `nzk-emissions build`
  command, activity import, input downloads, provenance), `factors/` (emission factors and the
  national mass), `spatial/` (spatial allocation and the bundle), `gcam_nonco2/` (the non-CO2 input files
  for GCAM-KAIST, with `gcam_db/` and `run_check/`), `config/` (paths and shared constants) and
  `reference/` (the packaged tables).
- **Tests:** one flat `tests/` folder. Each file is named for what it tests,
  `test_<step>_<module>.py`. `test_docs_layout.py` and `test_environment.py` check the
  repository itself, and `conftest.py` holds the shared builders. Data files, if any, go in one
  `tests/fixtures/` folder.
- **Docs:** one explanation per step folder (`docs/factors.md`, `spatial.md`, `gcam_nonco2.md`)
  and one per interface (`docs/bundle.md`, the APHIAM interface). Task guides go in
  `docs/how-to/`. Reference is in `docs/glossary.md`, `docs/decisions.csv`,
  `docs/data_provenance.md` and the folder READMEs, and open work in `docs/roadmap.md`.
  `docs/README.md` lists them all.
- **Names** are lowercase snake_case, say what is inside, and carry no version, "new", "old",
  "final" or figure number. Dates are YYYY-MM-DD.
- **Model-wide constants** (base year, pollutants, units, grid, year lists) live in
  `config/constants.py`. A constant one module uses stays there, with a comment.

## Who writes what

- Agents write code, code comments and module headers. Every module starts with a docstring:
  one line on what it does, then `Reads:`, `Writes:` and `Decisions:` (IDs and short names, or
  `none`).
- Every non-code file (READMEs, `docs/`, `decisions.csv` sentences) is interim until the project
  owner rewrites it in his own words. Once he has, agents suggest changes rather than edit it.
- Every package folder has a `README.md` with these headings, in this order: What this step
  does, Reads, Writes, How the files fit together, Decisions, Start reading at.
- The project owner decides modeling choices. Lay out the options with their numbers, and never
  record a decision in his name.

## Decisions

- Every modeling choice is a row of `docs/decisions.csv`: `decided`, `open` or `withdrawn`, with
  its home folder and the code that implements it. IDs are a topic letter (S scope, G grouping,
  C CAPSS mapping and calibration, K KEPCO power factors, F future model years, P spatial
  allocation, N non-CO2 files) and the next number in that topic. The sentence lives only
  there.
- The README of a decision's home folder lists it in its Decisions table (ID, short name,
  status, where in the code). Other folders that apply it mention it below their table. Code
  cites it as `ID (short-name)`, for example `K1 (power-kepco-factors)`.
- A changed factor value updates the expected factor table (`gcam_kaist_ef_expected.csv`) in the
  same commit, with the reason and, if it follows a decision, its ID. `make ef-groups-check`
  fails when a rebuild moves any factor.

## Modeling rules

- **Activity data, emission factors and spatial allocation stay in separate tables.** A GCAM
  technology supplies the activity data, CAPSS or facility data the factor, a surrogate or listed
  facilities the location. Never collapse them into one column.
- **A missing factor never becomes zero.** It stays blank with its status (`group_status` in the
  factor tables and the emissions summary), which maps to an IPCC notation key: NE, NA or IE. A
  GCAM technology no rule names is listed in `diagnostics/unmatched_gcam_technologies.csv`.
- **Every scenario is calibrated on its own 2021 activity.** The expected factor table records
  what `ref` gives with power on CAPSS. It is a check, not the factors a run uses.
- **KEPCO's power factors are an optional plug-in** (K10 (kepco-as-plugin)). Keep no KEPCO factor
  table here. One setting picks power's factors for every output: `POWER_FACTORS` in
  `config/constants.py` (default `capss_only`), or `--power-factors` for one run. Installing the
  plug-in never changes it. With `capss_only`, power uses its implied emission factor calibrated
  to CAPSS 2021. With `kepco`, power technologies that have a KEPCO emission factor take it per
  MWh, with no CAPSS scaling (K1 (power-kepco-factors)). PM10 and PM2.5 are KEPCO's TSP times
  CAPSS's size ratios (K4 (power-pm-from-kepco-tsp)), and BC is that PM2.5 times CAPSS's BC
  fraction (K6 (power-bc-from-kepco-pm25)). Every other power technology and pollutant keeps the
  implied emission factor. 2021 power is reported against CAPSS, never calibrated back to it. A
  factor not calibrated to CAPSS needs a named source and basis and must be positive
  (K3 (kepco-zeros-are-unmeasured)). Never add an estimated factor.
- **Purchased electricity has no direct factor.** Its emissions are counted at the power plant
  (`none_on_site` group, `electricity_only=true`).
- **GCAM-KAIST's power sectors (`elec_*`) are in scope** as the interim projection of power
  emissions until NZK-APHIAM's MACRO power model is ready (S4 (gcam-power-sectors-until-macro)).
- **This package reads as little of GCAM-KAIST as it must, and what it writes for GCAM-KAIST
  never varies by scenario.** For the APHIAM bundle, the main runs take GCAM-KAIST's own
  emissions per technology from the folder APHIAM passes (an `aphiam/gcam-activity/1` folder),
  hold the ship groups at 2021 (C22, C23) and place the result on the map. The package's factors
  times that activity are the check (S5 (gcam-emissions-for-main-runs)). For
  GCAM-KAIST, the non-CO2 step reads calibration-year activity and GCAM-KAIST's own values from
  one gcamdata build made with `gcam.KOREA_NONCO2_CAPSS = "none"`, or of a GCAM-KAIST commit
  with no CAPSS layer. It reads them only to divide each emission factor group's CAPSS emissions
  among the group's technologies. GCAM then
  applies those factors to each scenario's own activity. Only `gcam_nonco2/gcam_db/` queries
  GCAM databases, for checks.

## Files and data

- No absolute or machine-specific paths. Packaged tables come from
  `nzk_emissions.config.paths.REFERENCE_DIR`, and everything generated goes under the workspace
  root (`NZK_EMISSIONS_HOME`).
- The tables in `src/nzk_emissions/reference/` are tracked inputs, and code never writes them. A
  table a command makes (the expected factor table, the facility table) is copied in by hand
  after review. New tables are documented in `reference/README.md`.
- The repository stays as a fresh clone would look. Untracked, it holds only `.venv/`, `.env`,
  what a run creates (`data/`, `results/`, `model_inputs/`) and the user's `scenarios/`, all of
  them disposable. Remove staging copies such as `dist/` once used.
- Every raw file is recorded by path and SHA-256 in a reference table. A file its source cannot
  serve again unchanged is mirrored on the public `inputs-v1` release, only if its license allows
  and only when the project owner agrees. GCAM-KAIST's scenarios and data shared under a data
  request never go into Git or on a release.
- The repository is public. Third-party data whose license does not allow redistribution stay
  out of Git (record URL and SHA-256). Before adding third-party data to a packaged table, check
  its license and list it in the README's Licenses section.
- Credentials live in `.env`, never in Git, logs or manifests.

## Scope

- This repository holds only the model. Research and analysis live in a separate research
  repository, the KEPCO plant pipeline in nzk-emissions-kepco, and analyses that combine
  emissions with air quality or health in a separate paper repository. Nothing here imports
  them.
- Dependencies the build does not import go in an optional extra, never the required list.
- Use the terms of APHIAM's shared glossary (`docs/glossary.md` there). Changes to a term go to
  APHIAM by pull request.
- nzk-emissions is not a template for other regions. They start from APHIAM's schemas.
- Simpler is better: fewest folders, files, options and conventions.

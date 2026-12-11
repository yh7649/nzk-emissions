# run_check: does a GCAM run that loaded the non-CO2 files report them back?

## What this step does

After GCAM-KAIST (or core GCAM) runs with `korea_nonco2_capss.xml`, its own output should
report every written calibration-year mass back. GCAM skips a sector, subsector or technology
name it does not have without a word (the files use `nocreate`), so an entry missing from the
run means a renamed or removed technology. This step compares the run with the files entry by
entry, in national totals, and in the periods after 2021, and checks the run's configuration
loads the files in the right order. It changes nothing and only reports.

## Reads

- The GCAM run (`RUN=`), either a BaseX database folder or a scenario XML file read with
  APHIAM's reader (the `standalone` extra), or an emissions table APHIAM wrote.
- `results/gcam_nonco2/` from `make gcam-nonco2` (the parent folder), with one variant's written
  and kept calibration-year emissions, checks, read-in overrides, read-in coefficients and
  metadata.
- Optional: the run's GCAM configuration (`CONFIG=`, with `GCAM_DIR=` for relative paths), the
  same scenario run without the files (`RUN_WITHOUT_FILES=`) and `gcam_kaist_nonco2_versions.csv`
  in `reference/`.

## Writes

- `results/diagnostics/gcam_nonco2_check/<run>/<scenario>/`, with one CSV per comparison and
  `summary.json`, whose `problems` count is zero when the run took the files cleanly. With a
  configuration, `load_order.csv` and `loaded_versions.csv` also go one level up. These are for
  people, and no other step reads them.
- The exit code: 0 clean, 1 something to look at, 2 nothing could be compared.

## How the files fit together

1. `read.py` reads the run (through APHIAM's reader) and the tables the build wrote.
2. `configuration.py` reads the run's configuration for the files it loads, in order, and the
   released version of the non-CO2 files it loaded.
3. `compare.py` compares each written and kept calibration-year mass, the values neither covers,
   national totals by species and against CAPSS, and the coefficients after 2021.
4. `cli.py` is `make gcam-nonco2-check`. It runs 1-3 per scenario and writes the tables and the
   summary.

## Decisions

None. This folder checks the files and implements no model decision. The decisions it checks
are listed in [`../README.md`](../README.md).

## Start reading at

`cli.py`, function `summarize`. It shows what counts as a problem, the first thing to look at
in a report. Then read `compare.py` for how each count is made.

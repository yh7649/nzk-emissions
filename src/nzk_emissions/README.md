# nzk_emissions: the package, one folder per step

## What this step does

This folder is the whole model. Each subfolder is one step, and the steps run in this order:

1. [`run/`](run/README.md): the front door, `nzk-emissions build`. It imports the scenarios'
   activity and fetches the raw inputs, then calls steps 2 and 3. Explained in
   [`docs/bundle.md`](../../docs/bundle.md).
   - **Passes on:** the activity table (fuel use and output of every GCAM-KAIST technology, per
     scenario and year) and the raw inputs in `data/raw/`.
2. [`factors/`](factors/README.md): sorts technologies into emission factor groups and gives
   each group one factor per pollutant, calibrated to CAPSS 2021. Factor times activity gives
   national emissions. Explained in [`docs/factors.md`](../../docs/factors.md).
   - **Passes on:** the national mass of every group and pollutant, per scenario and year.
3. [`spatial/`](spatial/README.md): splits each group's national mass over Korea's 250 districts,
   then onto 0.01° grid cells or stacks, and writes the emissions bundle. In the main runs
   (`--mass-source gcam`, S5 (gcam-emissions-for-main-runs)), `gcam_mass.py` takes GCAM-KAIST's own
   masses per technology instead and splits them over the groups, and step 2's masses are the
   check. Explained in [`docs/spatial.md`](../../docs/spatial.md).
   - **Passes on:** the emissions bundle, to APHIAM.

The non-CO2 input files for GCAM-KAIST are a separate product with a separate command:

4. [`gcam_nonco2/`](gcam_nonco2/README.md): reuses step 2's groups to write CAPSS's emissions into
   GCAM-KAIST's own input files for 2005, 2010, 2015 and 2021. A GCAM-KAIST that loads them reports
   CAPSS-based emissions, which the main runs take. Explained in
   [`docs/gcam_nonco2.md`](../../docs/gcam_nonco2.md).
   - **Passes on:** XML files for GCAM-KAIST, and tables for people to check them.

Two folders serve every step. [`config/`](config/README.md) says where files go and holds the
shared constants, and [`reference/`](reference/README.md) holds the packaged tables the steps
read.

## Reads

The activity folder APHIAM writes (or GCAM scenarios, read with APHIAM's reader), CAPSS, the
open map layers and the tables in `reference/`. Each step's README says which it reads.

## Writes

Everything goes under the workspace root (`NZK_EMISSIONS_HOME`, else the current folder), in
`data/raw/` (downloads), `data/interim/` (intermediate tables), `results/` (diagnostics and
the non-CO2 files) and `model_inputs/emissions_bundle/` (the bundle). Nothing is written inside
the package.

## How the files fit together

Steps hand each other their results through function calls. `run/cli.py` calls `spatial/bundle.py`,
which calls `factors/projection.py` for this package's own national masses and, in gcam mode,
`spatial/gcam_mass.py` for GCAM-KAIST's. The only files passed between steps are the raw inputs
(`data/raw/`), the activity table and the map weights (`data/interim/`), so a later run can skip
what is up to date. `gcam_nonco2/` imports the grouping functions of `factors/` and runs on its
own.

## Decisions

None here. Each step folder lists the decisions it implements, and
[`docs/decisions.csv`](../../docs/decisions.csv) lists them all.

## Start reading at

`run/cli.py`, function `build`. Its seventy or so lines run the whole build in order. Follow its
call into `spatial/bundle.py` (`build_bundle`) and from there into `factors/projection.py`
(`national_projection`). In gcam mode, the main runs' mode, `build_bundle` then calls
`spatial/gcam_mass.py` (`group_masses`, `combine`).

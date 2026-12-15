# run: the `nzk-emissions build` command, which runs every step for every scenario

## What this step does

This is the front door of the model. `nzk-emissions build` takes the GCAM-KAIST activity of
one or more scenarios (how much fuel each technology burns or how much it produces, by year),
makes sure the raw inputs are on disk, and then calls the other steps in order: emission
factors (`factors/`), then spatial allocation (`spatial/`). APHIAM calls this command for
South Korea. You can also run it on your own from a folder of GCAM scenarios.

## Reads

- An activity folder (schema `aphiam/gcam-activity/1`) made by APHIAM (`--activity`), or a
  folder of GCAM scenarios (`--scenarios`). This step turns the scenarios into an activity
  folder with APHIAM's own reader, so both routes give the same activity.
- With `--mass-source gcam`, the main runs' mode (S5 (gcam-emissions-for-main-runs)), GCAM's own
  emissions tables in that folder (`<label>.emissions.csv`). APHIAM writes them when asked, and
  `--scenarios` reads them with APHIAM's reader.
- The raw inputs: CAPSS (the Korean national emission inventory) and the OpenStreetMap extract,
  from their publishers or the project's `inputs-v1` release, as listed in
  `reference/gcam_kaist_input_files.csv`. The other map layers are listed in
  `reference/gcam_kaist_spatial_sources.csv`.
- Optional: KEPCO's power factors from the `nzk-emissions-kepco` plug-in, and a table of
  emission factor multipliers (`--ef-multipliers`).

## Writes

- The emissions bundle (schema `aphiam/emissions-bundle/2`) in
  `model_inputs/emissions_bundle/<label>/<year>/`, with its `manifest.json`. APHIAM reads it
  and runs InMAP and the health step on it. The label is the scenario file's name
  (`scenarios/ref.xml` gives `ref`).
- The imported activity table in `data/interim/gcam_activity_by_technology/`, read by
  `factors/` and `spatial/`.
- The raw inputs in `data/raw/`, read by `factors/`, `spatial/` and `gcam_nonco2/`.
- The `producer` record (package version and git commit), which `spatial/` and `gcam_nonco2/`
  write into their outputs so every output names the code that made it.

All of these go under the workspace root (`NZK_EMISSIONS_HOME`, see `config/`).

## How the files fit together

1. `cli.py` is the command itself. It checks the options, then runs steps 2 to 4 and hands over
   to `factors/` and `spatial/`.
2. `input_files.py` downloads missing raw files and checks each against its recorded SHA-256
   (`make inputs`).
3. `activity.py` checks an activity folder and joins its tables into one workspace table
   (`make activity`).
4. `provenance.py` records which code ran (version, commit, uncommitted edits). It takes the
   record once, when a build starts.

## Decisions

None. This step only passes choices on. `--power-factors` selects
[K10 (kepco-as-plugin)](../../../docs/decisions.csv#L63), `--mass-source gcam` gives the main
runs' masses ([S5 (gcam-emissions-for-main-runs)](../../../docs/decisions.csv#L6)), and
`--ef-multipliers` is a sensitivity run of
[F1 (constant-factors-from-2021)](../../../docs/decisions.csv#L64). Each is implemented in
`factors/` or `spatial/`.

## Start reading at

`cli.py`, function `build`. It is short and lists the whole run in order, so you can see where
every other step comes in.

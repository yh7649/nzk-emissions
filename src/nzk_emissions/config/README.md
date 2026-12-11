# config: the folders the model uses and the constants every step shares

## What this step does

This folder holds the settings every step shares. `paths.py` says where the packaged reference
tables are and where every generated file goes. `constants.py` holds the numbers more than one
step needs, such as the region, the years, the pollutants, unit conversions and the emissions
grid. A year or the grid is then changed once, here, for every step.

## Reads

- The environment variable `NZK_EMISSIONS_HOME`, set by the caller (APHIAM or you): the
  workspace root. Without it, the workspace is the folder the command is run from.

## Writes

Nothing. Every step (`run/`, `factors/`, `spatial/` and `gcam_nonco2/`) imports these names.

## How the files fit together

1. `paths.py` names two roots. `REFERENCE_DIR` is the packaged, read-only tables
   (`src/nzk_emissions/reference/`). The workspace root holds everything a run makes, in
   `data/raw/` (downloads), `data/interim/` (intermediate tables), `results/` (diagnostics and
   the non-CO2 files) and `model_inputs/emissions_bundle/` (the bundle APHIAM reads). The
   workspace is disposable, since a run fetches or remakes every file in it.
2. `constants.py` holds the shared constants. These ones carry a modeling choice:
   - `BASE_YEAR = 2021`, the year every factor is calibrated on.
   - `OUT_OF_SAMPLE_YEAR = 2015`, the year the 2021 factors are tested on.
   - `CALIBRATION_YEARS`, the years the non-CO2 files for GCAM-KAIST write from CAPSS.
   - `FUTURE_MODEL_YEARS`, GCAM's periods after 2021, to 2100, GCAM-KAIST's last.
   - `ACTIVITY_YEARS`, the years a standalone build (`--scenarios`) asks APHIAM's GCAM reader
     for: 2015, 2021 and every later period to 2100. A scenario gives the years it has. The
     bundle has no year list of its own. It writes every year of the activity from 2021 on.
   - `CAPSS_POLLUTANTS`, the nine species CAPSS reports.
   - `INMAP_FIELDS`, the five of them InMAP takes (NOx, SOx, NH3, VOCs, PM2.5). The bundle
     writes these five.
   - The `EMISSIONS_GRID_*` values, which set the 0.01-degree emissions grid.
   - `POWER_FACTORS = "capss_only"`, which picks the emission factors power uses in every output
     (`capss_only` or `kepco`, from the optional KEPCO plug-in).

   A constant that only one module uses stays in that module instead.

## Decisions

| Decision | Status | Where in the code |
| --- | --- | --- |
| [F2 (past-source-years-scale-with-population)](../../../docs/decisions.csv#L64) | decided | `constants.py`: `FUTURE_MODEL_YEARS`; `spatial/bundle.py`: `build_bundle` (the population scaling is not built yet) |
| [N3 (years-before-capss-keep-gcam)](../../../docs/decisions.csv#L89) | decided | `constants.py`: `CALIBRATION_YEARS` |

`constants.py` also holds the values of decisions that other folders apply.
[S2 (base-year-2021)](../../../docs/decisions.csv#L3) and
[S3 (capss-2021-match-not-a-test)](../../../docs/decisions.csv#L4) set `BASE_YEAR` and
`OUT_OF_SAMPLE_YEAR`, applied in `factors/`.
[P1 (grid-format-and-boundaries)](../../../docs/decisions.csv#L65) sets the `EMISSIONS_GRID_*`
values, applied in `spatial/`. [K10 (kepco-as-plugin)](../../../docs/decisions.csv#L62) and
[N11 (power-2021-capss-by-default)](../../../docs/decisions.csv#L97) set `POWER_FACTORS`,
applied in `factors/` and `gcam_nonco2/`.

## Start reading at

`paths.py`. It is short, and it tells you where on disk to look for every file the other steps
read and write.

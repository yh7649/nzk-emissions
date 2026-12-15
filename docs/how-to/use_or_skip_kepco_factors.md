Interim text, to be rewritten by the project owner.

# Use or skip the KEPCO power factors

Power plants get one of two sets of factors (K10 (kepco-as-plugin)):

- `capss_only`, the default: the implied emission factors calibrated to CAPSS 2021, like every
  other source.
- `kepco`: the KEPCO emission factors, per MWh, for the power technologies that have one
  (K1 (power-kepco-factors)). PM10 and PM2.5 are KEPCO's TSP times CAPSS's size ratios
  (K4 (power-pm-from-kepco-tsp)), and BC is that PM2.5 times CAPSS's BC fraction
  (K6 (power-bc-from-kepco-pm25)). Every other power technology and pollutant keeps its factor
  calibrated to CAPSS 2021. The KEPCO factors come from the optional package
  nzk-emissions-kepco.

One choice covers every output this package computes: its own masses in the bundle, the factor
table and the non-CO2 XML files for GCAM-KAIST (N11 (power-2021-capss-by-default)). The gcamdata
tables come from the `capss_only` build only (N29 (gcamdata-tables-capss-only)). The main runs take
GCAM-KAIST's own masses (S5 (gcam-emissions-for-main-runs)), so to put their power on KEPCO's
factors, GCAM-KAIST has to take KEPCO's power values, from the `_kepco` XML files or from a later
GCAM-KAIST pull request (N29). The gcamdata tables its pull requests #18 and #19 load keep power on
CAPSS. In the main runs `--power-factors` changes only how GCAM-KAIST's power mass is split over
power's groups, and the pollutants this package fills.

## How a run chooses

`factors/power_factors.py` (`load_power_factors`) takes the choice from, in this order:

1. `--power-factors capss_only` or `--power-factors kepco` on the command (`POWER_FACTORS=` for
   `make`).
2. `POWER_FACTORS` in `config/constants.py`, now `capss_only`.

Installing the plug-in changes nothing by itself. Asking for `kepco` without it stops the run
with an error. Every run prints one line naming its choice and where the choice came from.

`make ef-groups-check` always uses `capss_only`, because the expected factor table pins the
model with `capss_only`.

## Use them

Install the plug-in into the same environment as this package, then ask for it:

```bash
.venv/bin/pip install "nzk-emissions-kepco @ git+https://github.com/yh7649/nzk-emissions-kepco.git@v1.0.0"
make all ACTIVITY=<folder> POWER_FACTORS=kepco
.venv/bin/nzk-emissions build --activity <folder> --power-factors kepco
make gcam-nonco2 SCENARIOS=scenarios POWER_FACTORS=kepco
```

To make `kepco` the default for every run, set `POWER_FACTORS = "kepco"` in
`config/constants.py`.

## Check which were used

The bundle's `manifest.json` has a `power_factors` block with the `choice` (`capss_only` or
`kepco`). For `kepco` it also names the plug-in, its version and the SHA-256 of its table. The
non-CO2 files name their choice in their header, and the `kepco` files add `_kepco` to their
names.

With `kepco`, 2021 power no longer equals CAPSS. `factors/uncalibrated_factor_check.csv` in the
bundle gives the modeled 2021 power mass over CAPSS's, per group and pollutant.

Interim text, to be rewritten by the project owner.

# Change the emission factors for future model years

This package's own masses (the check, and the pollutants GCAM-KAIST does not report) keep every
factor at its 2021 value by default (F1 (constant-factors-from-2021)). To let those factors change,
give the build a table of emission factor multipliers. The main runs take GCAM-KAIST's own
emissions for every pollutant it reports (S5 (gcam-emissions-for-main-runs)), and a multiplier does
not change them. [`../factors.md`](../factors.md) §5 has the background.

## 1. Write the table

Copy the header of `src/nzk_emissions/reference/gcam_kaist_ef_multipliers.csv` into a file of
your own, outside the package, and add rows:

```csv
multiplier_id,scenario,group_id,pollutant,year,multiplier,note
truck_nox,*,trn_truck_liquids,NOx,2030,0.8,Euro VI turnover
truck_nox,*,trn_truck_liquids,NOx,2050,0.5,Euro VI turnover
all_nz,nz,*,*,2050,0.9,a global cleanup in nz only
```

- One `multiplier_id` is one multiplier. Its rows are its points and share the same selectors.
- `scenario`, `group_id` and `pollutant` take a name or `*` for all. Group IDs are in
  `gcam_kaist_ef_groups.csv`.
- The multiplier starts at 1.0 in 2021, is linear between points and flat after the last.
- Multipliers that match the same cell multiply. In `nz` 2050, truck NOx above is
  0.5 × 0.9 = 0.45.
- A proxy group (`proxy_group`, such as hybrid trucks) also takes its source group's multipliers
  (`proxy_source_group_id` in `gcam_kaist_ef_groups.csv`), as it takes its factor.
- A multiplier must be a finite number, zero or more.

## 2. Build with it

```bash
make all ACTIVITY=<folder> EF_MULTIPLIERS=/path/to/my_multipliers.csv OUTPUT_DIR=model_inputs/my_sensitivity
# or
.venv/bin/nzk-emissions build --activity <folder> --ef-multipliers /path/to/my_multipliers.csv \
    --output-dir model_inputs/my_sensitivity
```

Give an output folder (`OUTPUT_DIR=`, `--output-dir`) so the sensitivity case does not overwrite
the bundle in `model_inputs/emissions_bundle/`. The manifest's `ef_multipliers` records the table's
name.

`make ef-groups EF_MULTIPLIERS=...` applies the table only to the diagnostics of the factor
build, not to a bundle.

## 3. The historical-trend sensitivity run

`make ef-groups` writes a ready-made table that continues each combustion group's 2015-2021
decline, floored at 25% of 2021, to
`results/diagnostics/ef_groups/gcam_kaist_ef_multipliers_historical_trend.csv`.
`make trend-sensitivity` builds a bundle with it in `model_inputs/historical_trend_sensitivity/`.
Treat it as a starting point to edit, not a projection, because the 2015-2021 decline includes a
CAPSS method revision.

## Limits

Multipliers do not change the expected factor table, which is always the 2021 factor. With
`--mass-source gcam`, they apply only to pollutants GCAM does not carry, since GCAM's own masses
are used for the rest. The main runs use gcam (S5 (gcam-emissions-for-main-runs)), so there a
multiplier changes only the package check and those pollutants.

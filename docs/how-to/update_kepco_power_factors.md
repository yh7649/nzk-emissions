Interim text, to be rewritten by the project owner.

# Update the KEPCO power factors

KEPCO's factors are not in this repository. They are one table in the nzk-emissions-kepco
plug-in, `data/uncalibrated_power_factors.csv`, built there from KEPCO's plant data
(K10 (kepco-as-plugin)). Updating them is work in that repository. This one only reads the
table.

## 1. In nzk-emissions-kepco

Refresh the table as its own README describes, and release a new version of the plug-in. The
table must keep exactly the columns of `UNCALIBRATED_COLUMNS` in
`src/nzk_emissions/factors/tables.py`, and every row must pass `validate_ef_tables`:

- a power group (`pwr_*`) calibrated to CAPSS
- a positive, finite `factor` in `kg/MWh`, since a reported zero is not a measurement
  (K3 (kepco-zeros-are-unmeasured))
- a `factor_method` of `kepco_annual_ef`, `kepco_tsp_capss_size` or `kepco_pm25_capss_bc`
- a named source (`source_key`, `source_year`) and `basis`

## 2. Here

1. Install the new plug-in release into this package's environment.
2. Run the factor build with it and read the check against CAPSS:

   ```bash
   make ef-groups POWER_FACTORS=kepco
   ```

   `results/diagnostics/ef_groups/` holds the factor table and the 2021 power mass against
   CAPSS 2021 for each group and pollutant. Look at any ratio that moved.
3. `make ef-groups-check` and `make test` should still pass. The expected factor table pins
   power on CAPSS, so KEPCO's values do not touch it.
4. Rebuild the bundle with KEPCO's factors (`make all POWER_FACTORS=kepco`). Its manifest
   records the plug-in's version and the table's SHA-256, so each bundle says which KEPCO
   factors it used.
5. If the non-CO2 files are released, build both variants. Only the `kepco` files change. Add a
   release row for each variant to `src/nzk_emissions/reference/gcam_kaist_nonco2_versions.csv`
   ([`make_gcam_nonco2_files.md`](make_gcam_nonco2_files.md)).

A new KEPCO modeling choice (a new pollutant from KEPCO, a different year) is a decision. Log it
in `docs/decisions.csv` before the plug-in ships it.

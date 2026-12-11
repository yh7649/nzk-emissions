Interim text, to be rewritten by the project owner.

# The emissions bundle: what `nzk-emissions build` writes for APHIAM

The emissions bundle is this package's main product and its interface with APHIAM. For every
scenario and year it holds the two files InMAP reads: a ground-level grid and a file of elevated
stacks. APHIAM's Korea configuration installs a tagged release of nzk-emissions, calls the
build, then runs InMAP and the health impact assessment on the bundle. The code is in
[`src/nzk_emissions/run/`](../src/nzk_emissions/run/README.md) (the command) and
[`src/nzk_emissions/spatial/bundle.py`](../src/nzk_emissions/spatial/README.md) (the writer).

## 1. The command

```bash
NZK_EMISSIONS_HOME=<workspace> nzk-emissions build --activity <activity folder> --output-dir <bundle folder>
```

or, from Python, `nzk_emissions.run.cli.build(activity_dir)`, which returns the path of
`manifest.json`. `make all ACTIVITY=<folder>` runs the same command in a checkout.

| Option | Effect |
|---|---|
| `--activity <folder>` | An APHIAM activity folder: `manifest.json` (schema `aphiam/gcam-activity/1`) and one table per scenario |
| `--scenarios [<folder>]` | Instead of `--activity`: GCAM scenarios (XML files or BaseX folders, default `scenarios/`), read with APHIAM's reader (the `standalone` extra), so the activity is the same as APHIAM's |
| `--output-dir <folder>` | Where the bundle goes (default `model_inputs/emissions_bundle/`) |
| `--years <y> ...` | The years to write (default 2021, then every five years to 2050) |
| `--ef-multipliers <csv>` | An emission factor multiplier table ([`factors.md`](factors.md) §5) |
| `--power-factors capss_only\|kepco` | Power's factors. Without it, `POWER_FACTORS` in `config/constants.py` (now `capss_only`) ([how-to](how-to/use_or_skip_kepco_factors.md)) |
| `--mass-source package\|gcam` | `gcam` allocates GCAM's own emission masses instead of computing them (§5) |
| `--no-fetch` | Do not download missing inputs |

The build runs four steps, and each runs only if its output is missing or out of date. It
fetches the raw inputs (CAPSS, the map layers), imports the activity, builds the map weights,
then calibrates, projects and allocates every scenario-year.

**Scenario labels.** A scenario's label is its table's name in the activity folder, which APHIAM
takes from the scenario file's name (`ref.xml` → `ref`). Every scenario needs 2021 activity,
since it is calibrated on its own 2021. The bundle does not care what a label means.

## 2. What it writes

Under the output folder:

| Path | Content |
|---|---|
| `manifest.json` | The bundle's index (below) |
| `<label>/<year>/grid/emissions.nc` | Ground-level emissions: kg per 0.01° cell per year, COARDS NetCDF-3, fields `VOC`, `NOx`, `NH3`, `SOx`, `PM2_5` |
| `<label>/<year>/points/emissions.shp` | Elevated stacks: kg/year per pollutant, with stack height, diameter, temperature and velocity. `fac_group` is `power` or `industry`. `method` says how the stack was located (`facility`, `same_family_facility`, `surrogate_located`, or `mixed` when groups sharing it were allocated in different ways, and `diagnostics/point_allocation.csv` has each group's) |
| `<label>/<year>/emission_inputs.json` | The two files above, as APHIAM's InMAP runner reads them (both with sector `gcam_kaist`). `path_resolution` (`relative_to_this_file`) applies to `inputs[].path`, while the job's keys copied beside them (`grid`, `points`, `emissions_summary`, `factors`) are relative to the bundle folder, as in the manifest |
| `<label>/<year>/emissions_summary.csv` | Every group and pollutant: national mass, status, and whether it was spatially allocated |
| `factors/<label>.csv` | The factor every GCAM technology used, with the method that gives it (`factor_method`) and its group's status (`group_status`) |
| `factors/<label>_groups.csv` | One row per group and pollutant: factor, status, modeled 2021 mass |
| `diagnostics/` | Mass conservation, base-year activity check, unmatched technologies, CAPSS mass in no group, allocation as specified, 2021 against CAPSS |

The bundle holds 5 of CAPSS's 9 species, the five InMAP takes (`INMAP_FIELDS` in
`config/constants.py`). CO, TSP, PM10 and BC are in the summaries but not the InMAP files.
Masses are annual totals, since InMAP is an annual-average model.

**The manifest** (`schema: aphiam/emissions-bundle/2`) records:

- `producer`: the package version and git commit that ran.
- `activity`: the activity folder's schema, producer and source checksums.
- `jobs`: one per scenario-year, each pointing at its `emission_inputs.json` and summary.
- `power_factors`: `capss_only`, or `kepco` with the plug-in's version and table checksum.
- `ef_multipliers`, `expected_factor_table`, `base_year_activity`, `mass_source`: how the
  masses were made.

A change to the manifest, the factor table columns or `build`'s signature is a breaking change
for APHIAM. Change APHIAM first, then this package, and tag a release for APHIAM to pin.

## 3. Changes from version 1 of the bundle

APHIAM's reader of `aphiam/emissions-bundle/1` must accept these before it can read this
package's output. The first three rows are keys APHIAM reads today. The rest are renamed or
removed files, keys and columns that APHIAM does not read, listed so nothing is a surprise.

| Version 1 | Version 2 |
|---|---|
| `schema: aphiam/emissions-bundle/1` | `schema: aphiam/emissions-bundle/2` |
| `jobs[].manifest` | `jobs[].emission_inputs` |
| `inputs[].sector`: `elevated` (points), `ground` (grid) | `sector`: `gcam_kaist` on both, plus `allocation_geometry`: `point` or `grid` |
| `schema` key in each `emission_inputs.json` | removed (only `manifest.json` carries it) |
| `jobs[].ledger` (`ledger.csv`), key `ledger` in `emission_inputs.json` | `jobs[].emissions_summary` (`emissions_summary.csv`), key `emissions_summary` |
| `output_grid`, `levers`, `district_basis` | `emissions_grid`, `ef_multipliers`, `district_shares` |
| `reviewed_factor_snapshot` (`gcam_kaist_ef_inventory.csv`) | `expected_factor_table` (`gcam_kaist_ef_expected.csv`) |
| (none) | `power_factors`: `choice` (`capss_only` or `kepco`), `plugin`, `plugin_version`, `table`, `table_sha256` |
| Review fields in `manifest.json` (`production_ready`, `review_status`, `analytical_use_permitted`, `blocking_reasons`, `pi_confirmation`, `reviewers`, `item_status`, `review_items`, `review_decisions`, `base_year_activity.<label>.factor_rows_differing_from_reviewed`), in each job (`production_ready`, `review_status`) and in each `emission_inputs.json` (those two and `analytical_use_permitted`) | Removed. Decisions are in [`decisions.csv`](decisions.csv) |
| Point shapefile: field `layer`, ids `standin_<type>_<district>` | field `fac_group`, ids `surrogate_located_<type>_<district>` |
| `emissions_summary.csv` (was `ledger.csv`) columns `layer`, `factor_status`, `placed`, `factor_production_ready`, `factor_review_status` | `allocation_geometry`, `group_status`, `spatially_allocated`. The review columns are removed |
| `factors/<label>.csv` columns `denominator`, `factor_source`, `production_ready`, `review_status` | `driver`, `factor_method` (the method only, since the reason a factor is blank is in `group_status`). The review columns are removed |
| `factors/<label>_groups.csv` columns `ef_value`, `ef_unit`, `status`, `source_group_id`, `capss_base_kg`, `gcam_base_activity`, `base_year_kg`, and review columns | `group_ief`, `group_ief_unit`, `group_status`, `proxy_source_group_id`, `capss_base_year_kg`, `gcam_base_year_activity`, `modeled_base_year_kg`. Review columns removed |
| Factor codes `calibrated`/`capss_calibrated`, `kepco_measured`, `kepco_size_split`, `kepco_bc_split`, `proxy`, `gcam_native_proxy`, `not_estimated_by_gcam_native` | `capss_2021_calibrated`, `kepco_annual_ef`, `kepco_tsp_capss_size`, `kepco_pm25_capss_bc`, `proxy_group`, `gcam_gap_fill`, `not_estimated_by_gcam` |
| `factors/pure_factor_check.csv`, and in `diagnostics/` `placement_quality.csv`, `point_placement.csv`, `mass_reconciliation.csv`, `ledger_2021_vs_capss_2021.csv`, `unmatched_gcam_paths.csv` | `factors/uncalibrated_factor_check.csv`, and in `diagnostics/` `allocation_as_specified.csv`, `point_allocation.csv`, `mass_conservation_check.csv`, `emissions_summary_2021_vs_capss_2021.csv`, `unmatched_gcam_technologies.csv` |
| `diagnostics/` `surrogate_used_by_district.csv`, `point_allocation.csv` (was `point_placement.csv`) and `group_district_mass_<year>.csv`: columns `sido`, `sigungu` | `province`, `district` |

## 4. Using it in InMAP directly

Point the InMAP configuration at one job's files:

```toml
EmissionsShapefiles = [".../ref/2050/points/emissions.shp"]
EmissionUnits = "kg/year"
[aep.InventoryConfig]
InputUnits = "kg"
COARDSYear = 2050
[aep.InventoryConfig.COARDSFiles]
gcam_kaist = [".../ref/2050/grid/emissions.nc"]
```

To use other power-plant points, drop the stack features with `fac_group = power`. All
power-plant mass is there and nowhere else, except the ammonia slip, which is on the grid
(C24 (ammonia-slip)).

## 5. GCAM's own masses instead

By default each group's mass is GCAM activity × the Korean factors. With `--mass-source gcam`
the build takes the masses GCAM itself reports per technology and only allocates them, with the
same groups, district shares and stacks. That is the mode for a GCAM-KAIST that has loaded the
CAPSS-based non-CO2 input files ([`gcam_nonco2.md`](gcam_nonco2.md)). It needs GCAM's emissions
tables in the activity folder (`<label>.emissions.csv`, which APHIAM writes when asked).

A technology's mass is split over its groups in proportion to what this package's factors put
there, and nothing is dropped. Pollutants GCAM does not carry (core GCAM has no PM2.5) keep this
package's masses, never zero. The manifest's `mass_source_by_pollutant` says which is which,
and `diagnostics/gcam_mass_coverage.csv` compares the two. Code: `spatial/gcam_mass.py`.

## 6. Read before using the numbers

- Factors stay constant at 2021 (F1 (constant-factors-from-2021)), which errs high for
  combustion. Report a multiplier sensitivity beside the main run.
- The 2021 district pattern stays constant to 2050 (P3 (constant-district-shares)).
- Power is calibrated to CAPSS 2021 unless the run asked for KEPCO's factors
  (`--power-factors kepco`). The manifest's `power_factors` says which.
- **The PM2.5 field holds primary PM2.5 as CAPSS 2021 counts it.** That includes CAPSS's
  fugitive dust (road, construction and other 비산먼지, 16.5 kt or 29% of 2021 PM2.5) with no
  transport-fraction adjustment. Stationary sources carry filterable PM only, with no condensable
  part (C16 (condensable-pm-missing), open). The bundle holds Korean anthropogenic sources only,
  with no emissions from outside Korea and no natural emissions.
- 2021 reproduces CAPSS 2021 by construction, so it checks nothing. Only three things add
  to it. The gap-fill groups add CO +0.9% and VOC +0.5% of the national total (C11). The 2021
  activity of three proxy groups (biofuels, gasification, DRI steel) adds under 0.1% for any
  pollutant. With `--power-factors kepco`, the KEPCO emission factors (K1) add to it too. Open
  decisions that change the numbers are listed in [`decisions.csv`](decisions.csv) and
  [`roadmap.md`](roadmap.md).

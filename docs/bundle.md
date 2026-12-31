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
| `--years <y> ...` | The years to write (default every year of the activity from 2021 on, to whatever year it ends) |
| `--ef-multipliers <csv>` | An emission factor multiplier table ([`factors.md`](factors.md) §5) |
| `--power-factors capss_only\|kepco` | Power's factors. Without it, `POWER_FACTORS` in `config/constants.py` (now `capss_only`) ([how-to](how-to/use_or_skip_kepco_factors.md)) |
| `--mass-source package\|gcam` | `gcam` allocates GCAM's own emission masses, with the ships held at 2021, instead of computing them (§5). APHIAM's Korea runs use `gcam` |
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
| `factors/<label>.csv` | The factor every GCAM technology used, with the method that gives it (`factor_method`) and its group's status (`group_status`). For the groups held at 2021 (below), factor times activity is not the bundle's mass after 2021. In gcam mode (§5) a pollutant GCAM-KAIST reports takes GCAM-KAIST's own mass, so for it this table gives the check's factors, not the bundle's |
| `factors/<label>_groups.csv` | One row per group and pollutant: factor, status, modeled 2021 mass |
| `diagnostics/` | Mass conservation, base-year activity check, unmatched technologies, CAPSS mass in no group, allocation as specified, 2021 against CAPSS, and `run_options.json` with the stack height scale (P19 (stack-height-sensitivity)) |

The bundle holds 5 of CAPSS's 9 species, the five InMAP takes (`INMAP_FIELDS` in
`config/constants.py`). CO, TSP, PM10 and BC are in the summaries but not the InMAP files.
Masses are annual totals, since InMAP is an annual-average model.

**Two ship groups hold mass at 2021, in both modes.** Every other group's mass follows the year.
It is GCAM-KAIST's own mass in the main runs (gcam mode, §5) and the 2021 factor times the year's
activity in package mode, the check. Fishing and leisure boats (`trn_shipping_fishing_leisure`)
keep their 2021 mass in every scenario and year
(C23 (fishing-and-leisure-boats-on-domestic-fuel)). No fuel in GCAM-KAIST stands for fishing, so
without the hold the boats would fade as cargo ships change fuel. Cargo and passenger ships
(`trn_shipping`) keep their open-sea (바다) part of 2021 on the open sea, and only their coastal and
port part follows GCAM's marine fuel (C22 (ships-and-flights-on-international-fuel)). The 2021 mass
is CAPSS's in package mode, and GCAM-KAIST's own for a pollutant it reports in gcam mode. For these
two groups the per-technology factor table still gives the full 2021 factor, so factor times
activity does not equal the bundle's mass after 2021. The emissions summary has the mass the
bundle used. GCAM-KAIST's own future ship emissions scale with its fuel, so after 2021 the bundle's
ships differ from GCAM-KAIST's. In package mode, emission factor multipliers scale the held mass
too, so in the trend sensitivity (F1) it is not CAPSS 2021.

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
power-plant mass is there and nowhere else. The ammonia slip of NOx controls sits on the same
stacks, so it goes with them (C24 (ammonia-slip)). Only the slip of 단양, which has cement kilns
and no power plant, is on `fac_group = industry` stacks, and districts with neither keep theirs
on the grid.

## 5. GCAM's own masses (the main runs)

The build's default is package: each group's mass is GCAM activity × the Korean factors. With
`--mass-source gcam` the build takes the masses GCAM itself reports per technology, holds the ships
at 2021 as below, and allocates the result with the same groups, district shares and stacks. That
is the mode of the main runs, with package as the check (S5 (gcam-emissions-for-main-runs)). It is
meant for a GCAM-KAIST that loads the CAPSS-based non-CO2 input files
([`gcam_nonco2.md`](gcam_nonco2.md)), and against a GCAM-KAIST without them it gives CEDS-based
emissions. It needs GCAM's emissions tables in the activity folder (`<label>.emissions.csv`, which
APHIAM writes when asked).

A technology's mass is split over its groups in proportion to what this package's factors put
there, and the split drops none of GCAM's mass. Pollutants GCAM does not carry (core GCAM has no
PM2.5) keep this package's masses, never zero. The manifest's `mass_source_by_pollutant` says
which is which, and `diagnostics/gcam_mass_coverage.csv` compares the two. For a pollutant GCAM
carries, the mass this package's factors put on technologies where GCAM reports none of it is
not added, and the coverage table lists it (`package_not_in_gcam_kg`). Code:
`spatial/gcam_mass.py`.

**The ships are held as in package mode (C22, C23).** From 2021 on, fishing and leisure boats keep
GCAM's 2021 mass of the same scenario. Cargo and passenger ships keep the open sea's CAPSS 2021
share of their GCAM 2021 mass, on the open sea, and the rest follows GCAM's mass for the year. The
held mass stays flat whichever pollution-control curve the run loads
(S5 (gcam-emissions-for-main-runs)). A year in which GCAM reports no ship mass still has the held
part. The held part is CAPSS's 2021 mass only when GCAM-KAIST loads the CAPSS-based files. In both
modes the build checks that 2021 keeps CAPSS's split between the open sea and the ports, and in
package mode the kilograms too. If GCAM gives a held group no mass of a pollutant in 2021 but some
in a later year, the build stops, because the hold would drop that mass. If GCAM gives it none in
any year, the group stays at zero.

So after 2021 the bundle's total is not GCAM's. In `diagnostics/gcam_mass_coverage.csv`, `gcam_kg`
is GCAM's total and `bundle_kg` the bundle's, and for a pollutant GCAM carries the holds are the
whole difference. `gcam_mass_by_group.csv` and `gcam_mass_split.csv` keep GCAM's masses as they are
before the holds, and the emissions summary has the masses after them.

## 6. Read before using the numbers

- In package mode, factors stay constant at 2021 (F1 (constant-factors-from-2021)), which errs high
  for combustion. In gcam mode, the main runs' mode, the same holds for the pollutants GCAM-KAIST
  does not report. For the pollutants it reports, once GCAM-KAIST's pollution-control menu (its
  pull request #20) merges and a run loads its files, the curve each run picks sets the factors
  after 2021, except for the held ships (below). Until then GCAM's GDP controls cut only the
  coefficients they are attached to (N21 (keep-gdp-controls)), and every other coefficient stays at
  2021, so gcam mode also errs high for combustion.
- The 2021 district pattern stays constant in every year (P3 (constant-district-shares)). Cargo
  and passenger ships are the exception, since their held open-sea mass stays at sea while the
  rest follows the fuel (C22).
- Two ship groups are held at 2021 (§2), so they add the same mass to every scenario: fishing and
  leisure boats (58.6 kt NOx, 47.0 kt VOC) and the open-sea part of cargo and passenger ships
  (32.9 kt NOx). In package mode that held mass is 91.5 kt of 286.0 kt national NOx in `nz` 2050.
  In gcam mode the held mass is GCAM-KAIST's own 2021 mass, so it is the same 91.5 kt only when
  GCAM-KAIST's 2021 ship mass is CAPSS's. No pollution control GCAM-KAIST applies after 2021
  reaches it.
- In package mode, power is calibrated to CAPSS 2021 unless the run asked for KEPCO's factors
  (`--power-factors kepco`), and the manifest's `power_factors` says which. In gcam mode, power's
  mass of a pollutant GCAM-KAIST reports follows the non-CO2 inputs GCAM-KAIST loaded. The gcamdata
  tables of its pull requests #18 and #19 come from the `capss_only` build only, so with them power
  is on CAPSS (N29 (gcamdata-tables-capss-only)). KEPCO's values would need the `_kepco` XML files
  or a later GCAM-KAIST pull request. `--power-factors` then changes only how that mass is split
  over power's groups, and the pollutants this package fills.
- **The PM2.5 field holds primary PM2.5 as CAPSS 2021 counts it, less the fugitive dust that
  settles near its source.** CAPSS's fugitive dust (road, construction and other 비산먼지) is
  16.5 kt, 29% of 2021 PM2.5. It reaches the grid times the transportable fraction of each
  cell's land cover (P21 (fugitive-dust-transport-fraction)), from 0.05 on tree cover to 0.97
  on bare land. So the grid's PM2.5 total is below `emissions_summary.csv`, which keeps the full
  CAPSS mass. APHIAM sums the grid and stack files, so its totals show the lower figure.
  `diagnostics/mass_conservation_check.csv` gives the difference per job
  (`dust_not_transported_kg`). Stationary sources carry filterable PM only, with no condensable
  part (C16 (condensable-pm-missing)), a known low bias that is largest for gas. The bundle
  holds Korean anthropogenic sources only, with no emissions from outside Korea and no natural
  emissions.
- In package mode, 2021 reproduces CAPSS 2021 by construction, so it checks nothing. The
  refinery process rows of that CAPSS 2021 come from the 2022 edition
  (C29 (refinery-categories-capss-2022-removes)), which lowers 2021 SOx by 42.2 kt (26%), NH3 by
  22.0 kt and VOC by 38.7 kt against the published 2021 edition. Only three things add to it.
  The gap-fill groups add CO +0.9% and VOC +0.5% of the national total (C11). The 2021 activity
  of three proxy groups (biofuels, gasification, DRI steel) adds 0.11% of SOx and under 0.04% of
  every other pollutant (C28 (proxy-groups-with-base-year-activity)). With
  `--power-factors kepco`, the KEPCO emission factors (K1) add to it too. In gcam mode, the main
  runs' mode, 2021 is GCAM-KAIST's own 2021. With the CAPSS-based files loaded, it matches CAPSS
  where they wrote a value and keeps GCAM-KAIST's own value where they kept one
  ([`gcam_nonco2.md`](gcam_nonco2.md)). Without them it is CEDS-based. The decisions behind
  these numbers are in [`decisions.csv`](decisions.csv), and the work still open is in
  [`roadmap.md`](roadmap.md).

# factors: the Korean emission factor for every GCAM-KAIST technology, and the mass it gives

## What this step does

GCAM-KAIST says how much each technology does (fuel burned, cement made, kilometers driven). This
step sorts its technologies into 77 emission factor groups and gives each group one factor per
pollutant. The factor is CAPSS 2021 (the Korean national inventory) divided by the group's 2021
activity, so 2021 reproduces CAPSS. The refinery process rows of CAPSS 2021 come from the 2022
edition (C29). Groups CAPSS does not cover take a related group's implied factor or use
GCAM-KAIST's own rate. In `nzk-emissions build`, every scenario uses `ref`'s rate from the expected
factor table (C27). With `--power-factors kepco` and the KEPCO plug-in, power uses the KEPCO
emission factors instead. Factor times activity gives this package's own national mass per group,
pollutant, scenario and year. Two ship groups hold mass at 2021 instead: fishing and leisure boats
all of it (C23), and cargo and passenger ships the part on the open sea (C22). A missing factor
stays blank with its reason, never zero. The main runs take GCAM-KAIST's own emissions
(S5 (gcam-emissions-for-main-runs)), so these masses are their check, and they fill any pollutant
GCAM-KAIST does not report.

## Reads

- The activity table, imported by `run/` (`make activity`).
- CAPSS 2021, CAPSS 2022 for the refinery process rows (C29), and CAPSS 2015 for the out-of-sample
  check, in `data/raw/capss/` (fetched by `run/`, `make inputs`).
- The packaged tables in `reference/`: the groups, the GCAM and CAPSS grouping rules, the
  not-emitted overrides, the multipliers and the expected factor table.
- Optional: KEPCO's power factors from the `nzk-emissions-kepco` plug-in (with
  `--power-factors kepco`), GCAM-KAIST's own emissions (`gcam_nonco2/gcam_db/`,
  `make gcam-emissions`) and a multiplier table (`--ef-multipliers`).

## Writes

- To `spatial/` (in memory, `projection.national_projection`): the national mass per group,
  pollutant, scenario and year, with each scenario's factors and checks, for the bundle. In package
  mode the bundle allocates this mass. In gcam mode, the main runs' mode, it is the check and fills
  the pollutants GCAM-KAIST does not report, and the factors weight how `spatial/gcam_mass.py`
  splits GCAM-KAIST's masses over the groups.
- To `gcam_nonco2/` (in memory): the grouping of technologies and of CAPSS rows.
- With `make ef-groups` only: diagnostics in `results/diagnostics/ef_groups/` for review, and
  a candidate expected factor table, copied into `reference/` by hand to accept a change.

## How the files fit together

1. `power_factors.py` chooses power's factors, either the implied emission factors calibrated
   to CAPSS 2021 (`capss_only`, the default) or the KEPCO emission factors from the plug-in
   (`kepco`).
2. `tables.py` loads and checks the grouping tables, and holds the shared vocabulary and unit
   scales.
3. `mapping.py` sends GCAM technologies and CAPSS rows to groups and sums activity and mass.
4. `uncalibrated.py` applies KEPCO's per-MWh factors, with no CAPSS scaling, to each power
   technology's output. "Uncalibrated" means not scaled to CAPSS. These are KEPCO's factors,
   preferred where they exist.
5. `factor_table.py` builds the 2021 factor table, with one small function per factor method.
6. `multipliers.py` scales factors after 2021. There are none by default, so factors stay
   constant at 2021.
7. `projection.py` multiplies factor by activity for every scenario and year, and holds the
   groups whose `future_trajectory` says so at 2021. The bundle calls the step here.
8. `expected.py` reads the expected factor table, which a rebuild must reproduce.
9. `checks.py` computes the diagnostics for aggregation error, minor groups, the 2015 test and
   consistency with CAPSS 2021.
10. `cli.py` is `make ef-groups`. It runs 1-9 on one scenario and writes every diagnostic.

## Decisions

| Decision | Status | Where in the code |
| --- | --- | --- |
| [S2 (base-year-2021)](../../../docs/decisions.csv#L3) | decided | `factor_table.py`: `calibrate` (the year is `config/constants.py`: `BASE_YEAR`) |
| [S3 (capss-2021-match-not-a-test)](../../../docs/decisions.csv#L4) | decided | `checks.py`: `out_of_sample_2015` |
| [S4 (gcam-power-sectors-until-macro)](../../../docs/decisions.csv#L5) | decided | `mapping.py`: `expand_gcam_rules` |
| [G1 (five-treatments-for-technologies)](../../../docs/decisions.csv#L7) | decided | `mapping.py`: `expand_gcam_rules`, `group_activity` |
| [G2 (constant-2021-mix-in-mixed-groups)](../../../docs/decisions.csv#L8) | decided | `factor_table.py`: `build_group_factors` |
| [G3 (keep-and-flag-minor-groups)](../../../docs/decisions.csv#L9) | decided | `checks.py`: `largest_shares` |
| [G4 (aggregation-error-thresholds)](../../../docs/decisions.csv#L10) | decided | `checks.py`: `aggregation_check` |
| [G5 (split-industrial-processes)](../../../docs/decisions.csv#L11) | decided | `mapping.py`: `expand_gcam_rules` |
| [G6 (index-driven-groups)](../../../docs/decisions.csv#L12) | decided | `factor_table.py`: `build_group_factors` |
| [G7 (population-scaled-small-sources)](../../../docs/decisions.csv#L13) | decided | `factor_table.py`: `build_group_factors` |
| [G8 (manure-stays-with-livestock)](../../../docs/decisions.csv#L14) | decided | `mapping.py`: `map_capss` |
| [G9 (crop-burning-five-classes)](../../../docs/decisions.csv#L15) | decided | `mapping.py`: `expand_gcam_rules`, `map_capss` |
| [G10 (one-factor-for-specialty-crop-burning)](../../../docs/decisions.csv#L16) | decided | `factor_table.py`: `build_group_factors` |
| [G11 (synthetic-fuels-apart-from-biofuels)](../../../docs/decisions.csv#L17) | decided | `mapping.py`: `expand_gcam_rules` |
| [G12 (one-group-for-cng-buses-and-trucks)](../../../docs/decisions.csv#L18) | decided | `mapping.py`: `expand_gcam_rules`, `map_capss` |
| [G13 (electric-vehicles-keep-road-dust)](../../../docs/decisions.csv#L19) | decided | `mapping.py`: `expand_gcam_rules` |
| [G14 (district-heat-boilers-booked)](../../../docs/decisions.csv#L20) | decided | `mapping.py`: `expand_gcam_rules` (the `dh_booked_*` rules) |
| [G15 (district-heat-buyers-no-on-site-emissions)](../../../docs/decisions.csv#L21) | decided | `mapping.py`: `expand_gcam_rules` (the `*_district_heat*` rules) |
| [G16 (waste-in-biomass-groups)](../../../docs/decisions.csv#L22) | decided | not in the code (the waste shares are in `known_gaps`) |
| [C1 (calibrate-groups-to-capss-2021)](../../../docs/decisions.csv#L23) | decided | `factor_table.py`: `calibrated_to_capss` |
| [C2 (calibrate-each-scenario-on-its-own-2021)](../../../docs/decisions.csv#L24) | decided | `projection.py`: `national_projection`, `base_year_check`; `factor_table.py`: `calibrate` |
| [C3 (district-heat-and-private-plants-as-power)](../../../docs/decisions.csv#L25) | decided | `mapping.py`: `map_capss` |
| [C4 (split-direct-method-rows-by-fuel)](../../../docs/decisions.csv#L26) | decided | `mapping.py`: `assign_capss` |
| [C5 (vans-as-buses)](../../../docs/decisions.csv#L27) | decided | `mapping.py`: `map_capss` |
| [C6 (oil-terminals-as-refining)](../../../docs/decisions.csv#L28) | decided | `mapping.py`: `map_capss` |
| [C7 (farm-boilers-as-industry)](../../../docs/decisions.csv#L29) | decided | `mapping.py`: `map_capss` |
| [C8 (household-vs-industrial-solvents)](../../../docs/decisions.csv#L30) | decided | `mapping.py`: `map_capss` |
| [C9 (industrial-coal-cogeneration-vs-private-plants)](../../../docs/decisions.csv#L31) | decided | `mapping.py`: `map_capss` |
| [C10 (proxy-factors-for-new-technologies)](../../../docs/decisions.csv#L32) | decided | `factor_table.py`: `apply_proxy_factors`; `multipliers.py`: `inherit_proxy_multipliers` |
| [C11 (gcam-coefficients-for-land-fires-and-extraction)](../../../docs/decisions.csv#L33) | decided | `factor_table.py`: `gcam_gap_fill` |
| [C12 (hydrogen-and-biofuels-drop-impossible-species)](../../../docs/decisions.csv#L34) | decided | `factor_table.py`: `apply_not_emitted_overrides` |
| [C13 (not-emitted-overrides)](../../../docs/decisions.csv#L35) | decided | `factor_table.py`: `apply_not_emitted_overrides` |
| [C14 (leave-real-gaps-blank)](../../../docs/decisions.csv#L36) | decided | `factor_table.py`: `build_group_factors`; `expected.py`: `validate_expected` |
| [C15 (no-tire-and-brake-wear)](../../../docs/decisions.csv#L37) | decided | not in the code (a gap by absence) |
| [C17 (construction-machinery-factor)](../../../docs/decisions.csv#L39) | decided | `factor_table.py`: `calibrated_to_capss` |
| [C18 (accept-boundary-mismatches)](../../../docs/decisions.csv#L40) | decided | `factor_table.py`: `calibrated_to_capss` |
| [C19 (rail-diesel-boundary)](../../../docs/decisions.csv#L41) | decided | `factor_table.py`: `calibrated_to_capss` |
| [C21 (cement-kiln-split)](../../../docs/decisions.csv#L43) | decided | `mapping.py`: `expand_gcam_rules`, `map_capss` |
| [C22 (ships-and-flights-on-international-fuel)](../../../docs/decisions.csv#L44) | decided | `factor_table.py`: `calibrated_to_capss`; `projection.py`: `project`, `trajectory_inputs` |
| [C23 (fishing-and-leisure-boats-on-domestic-fuel)](../../../docs/decisions.csv#L45) | decided | `mapping.py`: `expand_gcam_rules`, `map_capss`; `projection.py`: `project`; `tables.py`: `TRAJECTORIES` |
| [C24 (ammonia-slip)](../../../docs/decisions.csv#L46) | decided | `factor_table.py`: `calibrated_to_capss`; `spatial/allocation.py`: `point_allocation` |
| [C25 (deforestation-fires)](../../../docs/decisions.csv#L47) | decided | `factor_table.py`: `gcam_gap_fill` |
| [C27 (gap-fill-factor-per-scenario)](../../../docs/decisions.csv#L49) | decided | `projection.py`: `national_projection`; `factor_table.py`: `gcam_gap_fill` |
| [C28 (proxy-groups-with-base-year-activity)](../../../docs/decisions.csv#L50) | decided | `factor_table.py`: `apply_proxy_factors` |
| [C29 (refinery-categories-capss-2022-removes)](../../../docs/decisions.csv#L51) | decided | `mapping.py`: `load_capss`, `splice_capss` (the category is `config/constants.py`: `CAPSS_2021_SPLICES`) |
| [C30 (orchard-burning-capss-2023-drop)](../../../docs/decisions.csv#L52) | decided | `factor_table.py`: `calibrated_to_capss` |
| [C31 (grass-fire-pm25-from-bc-and-oc)](../../../docs/decisions.csv#L53) | open | not in the code (grass-fire PM2.5 stays blank) |
| [K1 (power-kepco-factors)](../../../docs/decisions.csv#L54) | decided | `uncalibrated.py`: `assign_uncalibrated_factors`, `apply_uncalibrated_factors`; `power_factors.py`: `load_power_factors` |
| [K2 (new-power-technologies-take-kepco-factors)](../../../docs/decisions.csv#L55) | decided | `uncalibrated.py`: `apply_uncalibrated_factors` |
| [K3 (kepco-zeros-are-unmeasured)](../../../docs/decisions.csv#L56) | decided | `tables.py`: `validate_ef_tables` |
| [K7 (yeongdong-biomass-plant-under-kerosene)](../../../docs/decisions.csv#L60) | decided | `mapping.py`: `map_capss` |
| [K10 (kepco-as-plugin)](../../../docs/decisions.csv#L63) | decided | `power_factors.py`: `load_power_factors`, `PowerFactors`, `PLUGIN_TABLE`; `config/constants.py`: `POWER_FACTORS` |
| [F1 (constant-factors-from-2021)](../../../docs/decisions.csv#L64) | decided | `projection.py`: `project`; `multipliers.py`: `historical_trend_multipliers` |

Most grouping and mapping decisions are rows of the rule tables in `reference/`.
`mapping.py` only applies them, first match wins.

[S5 (gcam-emissions-for-main-runs)](../../../docs/decisions.csv#L6), at home in `spatial/`, applies
here too. The masses `projection.py` computes are the check beside the main runs, which take
GCAM-KAIST's own emissions. They also fill any pollutant GCAM-KAIST does not report, and
`spatial/gcam_mass.py` uses this step's factors to split GCAM-KAIST's masses over the groups.

C31 proposes rebuilding grass fire's PM2.5 from GCAM-KAIST's BC and OC. Until the project owner
decides it, that PM2.5 stays a blank gap (C14).

Three of this folder's decisions are also applied elsewhere. `spatial/gcam_mass.py` applies the
holds of C22 and C23 to GCAM-KAIST's own masses, `spatial/allocation.py` puts C22's held mass on the
open sea, and `gcam_nonco2/capss_editions.py` applies C29's splice to the 2021 edition of the
non-CO2 files.

## Start reading at

`projection.py`, function `national_projection`. This one short function runs the whole step
for the bundle in order. Then read `factor_table.py`, where each way of getting a factor is one
short function.

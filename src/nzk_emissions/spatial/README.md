# spatial: allocate each group's national emissions to a map of Korea and write InMAP's input files

## What this step does

`factors/` says how much each emission group emits nationally per scenario and year. This step
says where. It splits each group's national total over the 250 districts (시군구) in the
proportions of that group's CAPSS 2021 emissions. Within a district, a map layer (a surrogate,
such as population, road traffic or industrial land) puts it into 0.01-degree grid cells.
Power plants, refineries, cement kilns and steelworks go to their stacks instead. The result is
the emissions bundle, with one ground-level grid file and one stack file per scenario-year.
These are the files InMAP reads.

## Reads

- National masses per group, pollutant, scenario and year, from `factors/` (its projection).
  For `--mass-source gcam`, GCAM's own emissions instead, passed in by `run/`.
- CAPSS 2021 (the Korean emission inventory) and the open map layers in `data/raw/`, fetched
  by `make inputs` (CAPSS by `run/`, the map layers by `sources.py` here).
- The packaged spatial tables in `reference/`: the spatial allocation rule of each group, the
  surrogates, road traffic weights, the facility list and stack defaults.

## Writes

- The emissions bundle (`aphiam/emissions-bundle/2`) in `model_inputs/emissions_bundle/`,
  read by APHIAM, which runs InMAP on it.
- The surrogate weights in `data/interim/spatial/`, made once and reused by later builds.

## How the files fit together

1. `grid.py` defines the 0.01-degree emissions grid and the 5x finer working grid.
2. `sources.py` downloads the map layers and checks their SHA-256.
3. `districts.py` gives every working-grid pixel its district, coastal water included.
4. `surrogates.py` sums each map layer into weights per district and grid cell. It is slow and
   runs once.
5. `rules.py` loads and checks the spatial tables.
6. `allocation.py` splits one scenario-year's masses by district share, then over grid cells and
   stacks.
7. `gcam_mass.py` splits GCAM's own masses over the groups, for `--mass-source gcam`.
8. `bundle.py` runs 5 to 7 for every scenario-year and writes the bundle.
9. `facilities.py` rebuilds the facility list for review (`make facilities-check`). It is not
   part of the build.

## Decisions

| Decision | Status | Where in the code |
| --- | --- | --- |
| [P1 (grid-format-and-boundaries)](../../../docs/decisions.csv#L63) | decided | `grid.py`: `EMISSIONS_GRID`; `bundle.py`: `write_coards`, `write_points` |
| [P2 (district-shares-from-capss-2021)](../../../docs/decisions.csv#L64) | decided | `allocation.py`: `capss_district_mass`, `district_shares` |
| [P3 (constant-district-shares)](../../../docs/decisions.csv#L65) | decided | `bundle.py`: `build_bundle` |
| [P4 (one-map-vintage)](../../../docs/decisions.csv#L66) | decided | `surrogates.py`: `build_surrogates` |
| [P5 (spatial-surrogates)](../../../docs/decisions.csv#L67) | decided | `surrogates.py`: `build_surrogates`; `allocation.py`: `gridding_matrix` |
| [P6 (road-traffic-weights)](../../../docs/decisions.csv#L68) | decided | `surrogates.py`: `way_traffic`, `_road_layers` |
| [P7 (livestock-on-farmland)](../../../docs/decisions.csv#L69) | decided | `allocation.py`: `district_shares`, `gridding_matrix` |
| [P8 (ships-near-coast-and-at-sea)](../../../docs/decisions.csv#L70) | decided | `districts.py`: `assign_water`; `surrogates.py`: `_ships`, `drop_ais_spikes`, `regrid_by_area`, `snap_to_water`, `water_surface` |
| [P9 (allocation-for-new-technologies)](../../../docs/decisions.csv#L71) | decided | `allocation.py`: `district_shares` |
| [P10 (elevated-sources)](../../../docs/decisions.csv#L72) | decided | `allocation.py`: `point_allocation`, `ground_level_fractions`, `allocate` |
| [P11 (facility-list)](../../../docs/decisions.csv#L73) | decided | `facilities.py`: `build_candidate`, `OSM_RETYPED`; `allocation.py`: `point_allocation` |
| [P12 (surrogate-located-power-point-sources)](../../../docs/decisions.csv#L74) | decided | `allocation.py`: `point_allocation` |
| [P13 (stack-parameters)](../../../docs/decisions.csv#L75) | decided | `rules.py`: `facility_stacks` |
| [P14 (missing-factors-add-nothing)](../../../docs/decisions.csv#L76) | decided | `allocation.py`: `group_mass_table`; `bundle.py`: `build_bundle` |
| [P15 (uniform-coal-stacks)](../../../docs/decisions.csv#L77) | open | not in the code |
| [P16 (shin-seocheon-crea-stacks)](../../../docs/decisions.csv#L78) | open | `facilities.py`: `CREA_PLANTS` |
| [P17 (boryeong-crea-stacks)](../../../docs/decisions.csv#L79) | open | not in the code |
| [P18 (coal-default-per-unit)](../../../docs/decisions.csv#L80) | open | `rules.py`: `facility_stacks` |

`bundle.py` allocates the ammonia slip of [C24 (ammonia-slip)](../../../docs/decisions.csv#L45)
by its rule, on industrial land at ground level. It also records
[C2 (calibrate-each-scenario-on-its-own-2021)](../../../docs/decisions.csv#L23)
and [K10 (kepco-as-plugin)](../../../docs/decisions.csv#L61) in the manifest. `gcam_mass.py` is
the comparison run beside [S1 (own-korean-factors)](../../../docs/decisions.csv#L2).

## Start reading at

`bundle.py`, function `build_bundle`. Its numbered comments walk through the whole step (load,
where things go, how much, allocate and write), and each call leads to the file that does that
part.

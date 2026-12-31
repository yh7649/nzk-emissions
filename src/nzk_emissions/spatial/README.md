# spatial: allocate each group's national emissions to a map of Korea and write InMAP's input files

## What this step does

In the main runs, GCAM-KAIST says how much each technology emits, and `gcam_mass.py` splits that
over the emission groups and holds the ships at 2021 (S5 (gcam-emissions-for-main-runs)). In
package mode, the check, `factors/` says how much each group emits nationally per scenario and year. This step says where.
It splits each group's national total over the 250 districts (시군구) in the proportions of that
group's CAPSS 2021 emissions. Within a district, a map layer (a surrogate, such as population, road
traffic or industrial land) puts it into 0.01-degree grid cells. Power plants, refineries, cement
kilns and steelworks go to their stacks instead. The result is the emissions bundle, with one
ground-level grid file and one stack file per scenario-year. These are the files InMAP reads.

## Reads

- National masses per group, pollutant, scenario and year, from `factors/` (its projection). For
  `--mass-source gcam`, the main runs' mode, GCAM's own emissions per technology instead, passed in
  by `run/`.
- CAPSS 2021 (the Korean emission inventory), with the refinery process rows from CAPSS 2022 (C29),
  and the open map layers in `data/raw/`, fetched by `make inputs` (CAPSS by `run/`, the map
  layers by `sources.py` here).
- The packaged spatial tables in `reference/`: the spatial allocation rule of each group, the
  surrogates, road traffic weights, the facility list, stack defaults, and the category
  placements. These move some CAPSS categories of a group to the ground, to the cement stacks
  or to another surrogate, and mark fugitive dust.

## Writes

- The emissions bundle (`aphiam/emissions-bundle/2`) in `model_inputs/emissions_bundle/`,
  read by APHIAM, which runs InMAP on it. `make stack-sensitivity` writes two more, with every
  stack 30% lower and 30% higher, in `model_inputs/stack_height_sensitivity/`.
- The surrogate weights and each grid cell's dust transportable fraction in
  `data/interim/spatial/`, made once and reused by later builds.

## How the files fit together

1. `grid.py` defines the 0.01-degree emissions grid and the 5x finer working grid.
2. `sources.py` downloads the map layers and checks their SHA-256.
3. `districts.py` gives every working-grid pixel its district, coastal water included.
4. `surrogates.py` sums each map layer into weights per district and grid cell. It is slow and
   runs once.
5. `rules.py` loads and checks the spatial tables.
6. `allocation.py` splits one scenario-year's masses by district share, then over grid cells and
   stacks.
7. `gcam_mass.py` splits GCAM's own masses over the groups and holds the ship groups at 2021, for
   `--mass-source gcam`.
8. `bundle.py` runs 5 to 7 for every scenario-year and writes the bundle.
9. `facilities.py` rebuilds the facility list for review (`make facilities-check`). It is not
   part of the build.

## Decisions

| Decision | Status | Where in the code |
| --- | --- | --- |
| [S5 (gcam-emissions-for-main-runs)](../../../docs/decisions.csv#L6) | decided | `gcam_mass.py`: `group_masses`, `sources_by_pollutant`, `combine`; `bundle.py`: `build_bundle` |
| [P1 (grid-format-and-boundaries)](../../../docs/decisions.csv#L66) | decided | `grid.py`: `EMISSIONS_GRID`; `bundle.py`: `write_coards`, `write_points` |
| [P2 (district-shares-from-capss-2021)](../../../docs/decisions.csv#L67) | decided | `allocation.py`: `capss_district_mass`, `district_shares` |
| [P3 (constant-district-shares)](../../../docs/decisions.csv#L68) | decided | `bundle.py`: `build_bundle` |
| [P4 (one-map-vintage)](../../../docs/decisions.csv#L69) | decided | `surrogates.py`: `build_surrogates` (the SSP population sensitivity is not built yet) |
| [P5 (spatial-surrogates)](../../../docs/decisions.csv#L70) | decided | `surrogates.py`: `build_surrogates`; `allocation.py`: `gridding_matrix` |
| [P6 (road-traffic-weights)](../../../docs/decisions.csv#L71) | decided | `surrogates.py`: `way_traffic`, `_road_layers` |
| [P7 (livestock-on-farmland)](../../../docs/decisions.csv#L72) | decided | `allocation.py`: `district_shares`, `gridding_matrix` |
| [P8 (ships-near-coast-and-at-sea)](../../../docs/decisions.csv#L73) | decided | `districts.py`: `assign_water`; `surrogates.py`: `_ship_layer`, `drop_ais_spikes`, `regrid_by_area`, `snap_to_water`, `water_surface`; `allocation.py`: `placement_fractions` |
| [P9 (allocation-for-new-technologies)](../../../docs/decisions.csv#L74) | decided | `allocation.py`: `district_shares` |
| [P10 (elevated-sources)](../../../docs/decisions.csv#L75) | decided | `allocation.py`: `point_allocation`, `placement_fractions`, `allocate` |
| [P11 (facility-list)](../../../docs/decisions.csv#L76) | decided | `facilities.py`: `build_candidate`, `OSM_RETYPED`, `ADDED_POWER_PLANTS`; `allocation.py`: `point_allocation` |
| [P12 (surrogate-located-power-point-sources)](../../../docs/decisions.csv#L77) | decided | `allocation.py`: `point_allocation` |
| [P13 (stack-parameters)](../../../docs/decisions.csv#L78) | decided | `rules.py`: `facility_stacks` |
| [P14 (missing-factors-add-nothing)](../../../docs/decisions.csv#L79) | decided | `allocation.py`: `group_mass_table`; `bundle.py`: `build_bundle` |
| [P15 (uniform-coal-stacks)](../../../docs/decisions.csv#L80) | decided | `facilities.py`: `CREA_PLANTS` (coal stacks keep the CREA medians of P13) |
| [P16 (shin-seocheon-crea-stacks)](../../../docs/decisions.csv#L81) | decided | `facilities.py`: `CREA_PLANTS` |
| [P17 (boryeong-crea-stacks)](../../../docs/decisions.csv#L82) | decided | `facilities.py`: `CREA_PLANTS`, `CREA_TRANSCRIBED` |
| [P18 (coal-default-per-unit)](../../../docs/decisions.csv#L83) | decided | `rules.py`: `facility_stacks` |
| [P19 (stack-height-sensitivity)](../../../docs/decisions.csv#L84) | decided | `bundle.py`: `build_bundle`, `stack_points` |
| [P20 (rural-burning-off-population)](../../../docs/decisions.csv#L85) | decided | `allocation.py`: `placement_fractions`, `allocate` |
| [P21 (fugitive-dust-transport-fraction)](../../../docs/decisions.csv#L86) | decided | `surrogates.py`: `build_surrogates`, `DUST_TRANSPORT_FRACTION`; `allocation.py`: `allocate`; `bundle.py`: `build_bundle` |
| [P22 (leisure-boats-placement)](../../../docs/decisions.csv#L87) | open | `surrogates.py`: `_ship_layer` (for now on the fishing layer) |

Within the surrogates of [P5 (spatial-surrogates)](../../../docs/decisions.csv#L70), two rows of
the category placement table take charcoal kilns to forest land (or industrial land) and open
burning to cropland ([P20 (rural-burning-off-population)](../../../docs/decisions.csv#L85)).
The rest of `oth_population_scaled` stays on population.

`allocation.py` (`point_allocation`) puts the ammonia slip of
[C24 (ammonia-slip)](../../../docs/decisions.csv#L46) on the stacks of its districts by the rule's
facility chain, `power_coal|cement`: a district's coal stacks, else its other power stacks, else
its cement kilns. A district with none of these keeps its slip on industrial land at ground level.
`bundle.py` also records
[C2 (calibrate-each-scenario-on-its-own-2021)](../../../docs/decisions.csv#L24)
and [K10 (kepco-as-plugin)](../../../docs/decisions.csv#L63) in the manifest. The main runs take
GCAM-KAIST's own masses through `gcam_mass.py` (S5, in the table above), and this package's own
masses are the check.
`gcam_mass.py` (`combine`) holds GCAM-KAIST's ship masses at 2021 as `factors/projection.py` holds
this package's: fishing and leisure boats whole
([C23 (fishing-and-leisure-boats-on-domestic-fuel)](../../../docs/decisions.csv#L45)), and the
open-sea part of cargo and passenger ships
([C22 (ships-and-flights-on-international-fuel)](../../../docs/decisions.csv#L44)). In both modes
`allocation.py` (`open_sea_patterns`, `allocate`) keeps C22's held mass on the open sea (바다) and
puts the rest on the coastal and port districts, so the ships' district pattern changes with the
year. For 2021, `bundle.py` checks that the held mass equals CAPSS 2021's open-sea mass. For a
pollutant from GCAM it checks only that it is CAPSS's open-sea share of GCAM's ship mass, since
GCAM's 2021 is CAPSS's only when GCAM-KAIST loads the CAPSS-based files. The district shares come
from CAPSS 2021 with the refinery process rows from CAPSS 2022
([C29 (refinery-categories-capss-2022-removes)](../../../docs/decisions.csv#L51)), through
`factors/mapping.py`'s `load_capss`. `bundle.py` writes every year of the activity from 2021
on, to whatever year it ends, so the model years run as far as
[F2 (past-source-years-scale-with-population)](../../../docs/decisions.csv#L65) says.

## Start reading at

`bundle.py`, function `build_bundle`. Its numbered comments walk through the whole step (load,
where things go, how much, allocate and write), and each call leads to the file that does that
part.

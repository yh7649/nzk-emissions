# reference: the packaged tables the model reads (its rules, sources and expected values)

## What this step does

This folder holds the tables every step reads, shipped inside the package so APHIAM's install
has them. It is not a pipeline step. The tables hold the model's choices as data (which GCAM
technology and which CAPSS category go to which emission factor group, how each group is
spatially allocated), the files to download with their checksums, and the expected factors a
rebuild must reproduce. They are inputs and never outputs. No code writes here, and a change is
a reviewed commit. Code finds the folder through `nzk_emissions.config.paths.REFERENCE_DIR`.

## Reads

Nothing from another step. The tables are edited by hand, and two of them are made by a
command and copied in by hand after review. `gcam_kaist_ef_expected.csv` comes from
`make ef-groups`. `gcam_kaist_point_facilities.csv` comes from `spatial/facilities.py`, and
`make facilities-check` fails if a rebuild differs. KEPCO's power-plant emission factors are not
here. They ship in the optional nzk-emissions-kepco plug-in, which also keeps CREA's coal stack
table (`kepco_stack_properties.csv`), the source of the coal stack medians here.

## Writes

Nothing. Every step reads these tables (`factors/`, `spatial/`, `run/`, `gcam_nonco2/`), as
listed below. `make validate` checks that they agree with each other.

## How the files fit together

Every table hangs off the groups in `gcam_kaist_ef_groups.csv` by `group_id`.

Emission factors (`factors/`):

1. `gcam_kaist_ef_groups.csv` lists the 77 emission factor groups and how each gets its factor.
2. `gcam_kaist_ef_group_gcam_rules.csv` says which group each GCAM-KAIST technology belongs to.
3. `gcam_kaist_ef_group_capss_rules.csv` says which group each CAPSS category and fuel belongs
   to.
4. `gcam_kaist_ef_overrides.csv` lists species a group cannot emit (`not_emitted`).
5. `gcam_kaist_ef_multipliers.csv` holds factor multipliers over time. It is empty, so factors
   stay at 2021.
6. `gcam_kaist_ef_expected.csv` holds the expected factors every rebuild must reproduce.

Spatial allocation (`spatial/`):

7. `gcam_kaist_spatial_sources.csv` lists every map layer to download, with its checksum.
8. `gcam_kaist_spatial_rules.csv` says how each group's mass is spatially allocated, to stacks or
   grid, and how.
9. `gcam_kaist_spatial_surrogates.csv` lists the map layers that spread mass inside a district.
10. `gcam_kaist_road_class_weights.csv` gives the traffic per road class that weights the road
    surrogates.
11. `gcam_kaist_point_facilities.csv` lists the 108 facilities whose emissions go on stacks.
12. `gcam_kaist_stack_defaults.csv` gives stack parameters per facility type, where none is
    listed.
13. `gcam_kaist_spatial_category_rules.csv` moves some CAPSS categories of a group to the ground
    or to the cement stacks, apart from the rest of the group.

The build command (`run/`):

14. `gcam_kaist_input_files.csv` lists the CAPSS files and OpenStreetMap extract, with
    checksums.

Non-CO2 input files for GCAM-KAIST (`gcam_nonco2/`):

15. `capss_editions.csv` lists every CAPSS edition, 1999-2023, with its URL and checksum.
16. `gcam_kaist_nonco2_edition_splices.csv` lists groups an older CAPSS edition does not
    separate.
17. `gcam_kaist_emission_objects.csv` names the GCAM technology that holds a population group.
18. `gcam_kaist_nonco2_read_in_overrides.csv` says where the 2021 coefficient is written over
    GCAM-KAIST's own read-in coefficients after 2021.
19. `gcam_kaist_nonco2_versions.csv` lists the released versions of the non-CO2 XML files.
20. `gcam_kaist_nonco2_pm25_fractions.csv` gives BC and OC as fractions of a biomass group's
    PM2.5, with their sources.

A missing value is always a blank cell, never a zero. Columns that hold lists separate the
items with `|`. Regular-expression columns are matched in full. Each table's columns, units,
source, license and how it is made are under [Table details](#table-details).

## Decisions

None. The tables hold the data of many decisions, but the code that reads them implements
each one, and that folder's README lists it. The `tables` column of
[`docs/decisions.csv`](../../../docs/decisions.csv) names the tables behind each decision.

## Start reading at

`gcam_kaist_ef_groups.csv`, the 77 groups that every other table refers to. Then read
`gcam_kaist_ef_group_gcam_rules.csv` to see how GCAM-KAIST's technologies fall into them.

## Table details

Module paths are under `src/nzk_emissions/`. Each entry says what the table is for, which code
reads it, its columns with units, its source and license, and how it is made.

### Emission factors

#### `gcam_kaist_ef_groups.csv`

- **For:** the emission factor groups that every GCAM-KAIST technology collapses into (77
  emitting groups, plus the bookkeeping groups `none_on_site`, `market_transfer` and
  `excluded_fgas`), and the method that gives each its factor.
- **Read by:** `factors/tables.py` (`load_ef_tables`), used by every step.
- **Columns:** `group_id`, `sector_group`, `group_name`, `process` (combustion, exhaust,
  nonexhaust, fuel_retail, fertilizer, residue_burning, ...), `activity_unit` (the unit of the
  group's activity: `EJ`, `Mt`, `Mt N`, `Pcal`, `billion pass-km`, `billion ton-km`,
  `thous km2`, `thous` people or `index`. The factor is per that unit, e.g. kg/GJ for `EJ`),
  `aggregation` (`collapse`, `embedded_mix`, `keep`, `proxy_activity`, `none`, `excluded`),
  `factor_method` (`capss_2021_calibrated`, `proxy_group`, `gcam_gap_fill`, `research_gap`,
  or `none`/`excluded` for bookkeeping groups), `proxy_source_group_id` (the calibrated group a
  `proxy_group` takes its factor from), `future_trajectory` (how the group's mass moves after 2021:
  `constant_2021`, the factor times each year's activity, `held_2021_mass`, the 2021 mass in every
  year (C23), or `open_sea_held_2021`, the open-sea part of the 2021 mass held and the rest scaled
  (C22). The main runs apply the two holds to GCAM-KAIST's own masses (S5)), `turnover_multiplier`
  (`pending` where a fleet-turnover multiplier is still to be chosen), `activity_id` (its activity in
  the non-power activity list, a planning table that left the package on 2026-12-10. Git history
  keeps it until the research repository holds a copy), `known_gaps` and `note`.
- **Source and license:** the project's own (MIT).
- **Made:** by hand.

#### `gcam_kaist_ef_group_gcam_rules.csv`

- **For:** which group each GCAM-KAIST technology belongs to, for each process it carries, and
  which of its flows is the group's activity.
- **Read by:** `factors/tables.py`, applied in `factors/mapping.py`.
- **Columns:** `rule_id`, `sector`, `subsector`, `technology` (regular expressions on the GCAM
  path), `process`, `group_id`, `role` (`activity`: its flow counts in the group's activity.
  `booked`: its emissions are included elsewhere (IE). `none`: no emissions on site),
  `activity_flow` (`input` or `output`), `activity_flow_names` (GCAM's names of that flow, or
  `*` for any) and `note`. The first matching rule per technology and process wins.
- **Source and license:** the project's own (MIT), with GCAM names from GCAM-KAIST.
- **Made:** by hand.

#### `gcam_kaist_ef_group_capss_rules.csv`

- **For:** which group each CAPSS category and fuel belongs to, so CAPSS 2021's mass can be
  summed per group.
- **Read by:** `factors/tables.py`, applied in `factors/mapping.py`. `spatial/` uses the same
  mapping for district shares.
- **Columns:** `rule_id`, `capss_level1`, `capss_level2`, `capss_level3` (CAPSS's 대/중/소분류,
  regular expressions), `capss_fuel` (regular expression), `group_id` (one group, or several
  separated by `|` for `prorata`), `assignment` (`direct`, or `prorata`: rows without a fuel
  are spread over the listed groups in proportion to each fuel's emissions in the same
  category) and `note`.
- **Source and license:** the project's own (MIT), with category names from CAPSS (NAIR).
- **Made:** by hand.

#### `gcam_kaist_ef_overrides.csv`

- **For:** species a group cannot emit, marked `not_emitted` where a proxy or blank
  factor would otherwise give them (hydrogen has no carbon or sulfur, for example). This follows
  C12 (hydrogen-and-biofuels-drop-impossible-species) and C13 (not-emitted-overrides). An
  override never replaces calibrated CAPSS mass.
- **Read by:** `factors/tables.py`, applied in `factors/factor_table.py`.
- **Columns:** `group_id`, `pollutant` (one of CAPSS's nine), `action` (`not_emitted`) and
  `reason`.
- **Source and license:** the project's own (MIT).
- **Made:** by hand.

#### `gcam_kaist_ef_multipliers.csv`

- **For:** emission factor multipliers on the 2021 factor over time, for sensitivity runs. Empty
  (header only) by default, which keeps every factor constant at its 2021 value under F1
  (constant-factors-from-2021).
- **Read by:** `factors/multipliers.py`. Any table with these columns can replace it
  (`--ef-multipliers`).
- **Columns:** `multiplier_id` (one multiplier, given as points), `scenario`, `group_id`,
  `pollutant` (selectors, `*` for all), `year`, `multiplier` (dimensionless, 1.0 in 2021, linear
  between points and flat after the last. Multipliers that match the same row multiply) and
  `note`.
- **Source and license:** the project's own (MIT).
- **Made:** by hand. `make ef-groups` writes a historical-trend version to
  `results/diagnostics/ef_groups/` for the sensitivity run.

#### `gcam_kaist_ef_expected.csv`

- **For:** the factors as the build gives them on the reference scenario, which every rebuild
  must reproduce (`make ef-groups-check`). The build also reads the `gcam_gap_fill` rates from
  it when it has no GCAM emissions, and the 2021 activity each scenario is compared with. Power
  rows are on their factors calibrated to CAPSS 2021, since the base model has no KEPCO factors
  under K10 (kepco-as-plugin).
- **Read by:** `factors/expected.py`, used by `factors/projection.py` and `factors/cli.py`.
- **Columns:** `group_id`, `pollutant`, `group_ief` (the factor, in `group_ief_unit`, blank
  when missing), `group_ief_unit` (kg per activity unit, e.g. `kg/GJ`), `activity_unit`,
  `group_status` (e.g. `capss_2021_calibrated`, `proxy_group`, `gcam_gap_fill`, or a gap
  status such as `not_estimated_by_capss`, `research_gap`, `proxy_source_blank`,
  `not_emitted`), `factor_method`, `proxy_source_group_id`, `base_year` (2021),
  `capss_base_year_kg` (kg), `gcam_base_year_activity` (in `activity_unit`) and
  `modeled_base_year_kg` (kg). A gap status keeps the factor blank. A valued status needs a
  positive factor.
- **Source and license:** calibrated on CAPSS 2021 (NAIR, a state agency's published work,
  cited) and GCAM-KAIST's 2021 activity. The `gcam_gap_fill` rows are calibrated on GCAM-KAIST's
  own 2021 emissions (KAIST, license to be confirmed).
- **Made:** by `make ef-groups`, which writes a candidate copy to
  `results/diagnostics/ef_groups/`. Copy it over this one when a change is intended, and say why
  in the commit.

#### `gcam_kaist_spatial_sources.csv`

- **For:** every map layer the spatial step downloads (boundaries, surrogates, masks, facility
  sources), with where it comes from and its checksum.
- **Read by:** `spatial/sources.py` (fetches and checks them), `spatial/surrogates.py`,
  `spatial/districts.py`, `spatial/facilities.py` and `spatial/bundle.py`. `run/input_files.py`
  checks that a mirrored layer matches its row here.
- **Columns:** `file_id`, `provider`, `path` (under `data/raw/spatial/`), `url`, `sha256`,
  `license`, `citation`, `data_version` (the source's own version or date) and `note`.
- **Source and license:** each row names its own (CC BY 4.0, ODbL 1.0, KOGL Type 1 or public
  domain). See [`docs/data_provenance.md`](../../../docs/data_provenance.md).
- **Made:** by hand. `make inputs` downloads the files and notes a file whose SHA-256 differs,
  which it keeps.

#### `gcam_kaist_spatial_rules.csv`

- **For:** how each group's national mass is spatially allocated, to stacks or to the grid, by
  which district pattern and which surrogate.
- **Read by:** `spatial/rules.py`, applied in `spatial/allocation.py`.
- **Columns:** `group_id`, `allocation_geometry` (`point`, `grid` or `none`), `district_basis`
  (`capss`: the group's own CAPSS 2021 district mass. `borrowed_group`: another group's.
  `national`: the surrogate's national pattern. It can also be `none`), `district_pattern_group_id` (for
  `borrowed_group`), `surrogate_id` (how mass is spread inside a district), `facility_type` (for
  `point`. A chain such as `power_coal|cement` tries each type, then its family, in turn, as
  `ind_nh3_slip` does under C24 (ammonia-slip)), `unlisted_allocation` (for districts without a
  listed facility: `surrogate_located` or `grid`) and `note`.
- **Source and license:** the project's own (MIT).
- **Made:** by hand.

#### `gcam_kaist_spatial_surrogates.csv`

- **For:** each surrogate (the map layer that spreads mass inside a district) and the next one
  to try where it is empty. Every gap-filling order ends at `uniform`.
- **Read by:** `spatial/rules.py`, built into weights by `spatial/surrogates.py`.
- **Columns:** `surrogate_id`, `kind` (`raster_sum`, `landcover`, `osm_polygons`, `osm_roads`,
  `osm_lines`, `osm_points`, `ship_density`, `water`, `uniform`), `source_file_ids` (rows of
  `gcam_kaist_spatial_sources.csv`), `selector` (which features or classes to use),
  `gap_fill_surrogate_id` and `description`. A `ship_density` row reads one vessel class's AIS
  layer (P8).
- **Source and license:** the project's own (MIT).
- **Made:** by hand.

#### `gcam_kaist_road_class_weights.csv`

- **For:** how much traffic each OpenStreetMap road class carries, to weight the road
  surrogates.
- **Read by:** `spatial/rules.py`, used by `spatial/surrogates.py`.
- **Columns:** `fclass` (OpenStreetMap road class), `aadt_veh_per_day` (annual average daily
  traffic, vehicles per day), `ldv_share`, `hdv_share`, `bus_share` (fractions of that traffic)
  and `note`.
- **Source and license:** the motorway, trunk and secondary traffic are MOLIT's 2025 survey
  averages (Road Traffic Volume Statistical Yearbook, 도로 교통량 통계연보, index.go.kr
  indicator 1212, table 121202: 52,888, 13,071 and 5,910 vehicles a day), rounded, and so are
  their vehicle shares (same table: cars 70%, 78% and 75%, trucks 28%, 21% and 23%, buses 2%,
  1% and 2%). These are published facts, cited. The other road classes are assumptions.
  The traffic counts both directions, so `spatial/surrogates.py` gives a one-way way (one
  carriageway of a divided road) half of it. The ramp classes (`motorway_link` and the other
  `*_link` classes) are not in the table, so they carry no traffic until a source gives
  theirs. They used to copy their mainline's full traffic (P6 (road-traffic-weights)).
- **Made:** by hand.

#### `gcam_kaist_point_facilities.csv`

- **For:** the 108 power plants, refineries, cement kilns and integrated steelworks whose
  emissions are allocated to stacks, with their location and stack parameters.
- **Read by:** `spatial/rules.py`, used by `spatial/allocation.py`.
- **Columns:** `facility_id`, `facility_type` (e.g. `power_coal`, `cement`), `name`, `province`,
  `district` (the province (시도) and district (시군구) it must fall in, or the build fails),
  `latitude`, `longitude` (degrees, WGS 84), `capacity_mw` (MW, blank if unknown),
  `location_source` (GPPD id or OpenStreetMap element), `stack_height_m` (m), `stack_diameter_m`
  (m), `exit_gas_temperature_k` (K), `exit_gas_velocity_m_s` (m/s), `stack_source` and `note`.
  Leave the four stack columns blank to use the type's default.
- **Source and license:** WRI Global Power Plant Database v1.3.0 (CC BY 4.0) for 52 power-plant rows
  and OpenStreetMap (ODbL 1.0) for the others. Goseong Green Power, which neither lists by name, was
  added by hand from its OpenStreetMap way, found by a Nominatim search (`ADDED_POWER_PLANTS` in
  `spatial/facilities.py`). The stack values of 13 coal plants are the medians of their stacks in
  CREA (2021) appendix 2, Table A2: 10 from `kepco_stack_properties.csv` below (신서천 under P16
  (shin-seocheon-crea-stacks)), Boryeong and Shin Boryeong transcribed by hand from Table A2 under
  P17 (boryeong-crea-stacks), because the plug-in's rows for them are still unmatched, and Goseong
  Green Power's units 1-2. An OpenStreetMap power plant's type comes from its name unless a named
  source (a company page, a government document, a Global Energy Monitor page or news that names the
  plant) states its fuel. Eight rows were retyped that way on 2026-12-10 (`OSM_RETYPED` in
  `spatial/facilities.py`), five to `power_coal`, one to `power_oil` and two to `power_biomass`, and
  each cites its source and URL in `note`. Rows still typed from the name say "Fuel classed from the
  plant name." in `note`.
- **Made:** by `spatial/facilities.py`. `make facilities-check` rebuilds it from the sources and
  fails if the result differs.

#### `gcam_kaist_stack_defaults.csv`

- **For:** the stack parameters a facility type uses where the facility table gives none, under
  P13 (stack-parameters).
- **Read by:** `spatial/rules.py`.
- **Columns:** `facility_type`, `stack_height_m` (m), `stack_diameter_m` (m),
  `exit_gas_temperature_k` (K), `exit_gas_velocity_m_s` (m/s) and `source`.
- **Source and license:** each row names its source. The coal row is the median over the 49
  matched KEPCO units in CREA (2021) appendix 2, Table A2, each unit counted once
  (P18 (coal-default-per-unit), see `kepco_stack_properties.csv` below). Gas is the planned
  Yongin LNG cluster in Greenpeace East Asia (2026), Appendix 2.2, Table 11 (© Greenpeace East
  Asia, four numbers cited). Integrated steel is Hyundai Steel Dangjin in Park et al. (2023),
  Elementa, supplement Table S3 (CC BY 4.0). Cement, refinery, oil and biomass are US proxies:
  US EPA's 2016v1 platform default stacks (`pstk_13nov2018_v1.txt`, public domain) for SCCs
  30500623, 30600201, 10100401 and 10101201. `docs/data_provenance.md` records the files.
- **Made:** by hand.

#### `gcam_kaist_spatial_category_rules.csv`

- **For:** CAPSS categories released apart from the rest of their group. Under P10
  (elevated-sources), a stack group's fugitive rows go to the ground (fuel terminals and
  storage, blast-furnace charging, casting, and coke-oven leaks and quenching except their NOx),
  and the lime and other mineral kilns of the ground-level industrial fuel groups go to the
  district's cement stacks. Passenger ships follow the passenger AIS layer (P8
  (ships-near-coast-and-at-sea)). Charcoal kilns go on forest land and open burning on cropland
  (P20 (rural-burning-off-population)). Fugitive dust is marked so each cell keeps only its
  transportable fraction (P21 (fugitive-dust-transport-fraction)).
- **Read by:** `spatial/rules.py`, applied in `spatial/allocation.py` (`category_placements`,
  `placement_fractions`).
- **Columns:** `rule_id`, `capss_level1`, `capss_level2`, `capss_level3` (patterns that must
  match the whole CAPSS level, as in the CAPSS mapping rules), `pollutants` (`*` or a
  `|`-separated list of CAPSS pollutants), `placement` (`ground`: a point group's rows at ground
  level on its surrogate. `stack`: a grid group's rows on the district's facilities of `target`,
  a facility type or chain, else on its own surrogate. `surrogate`: a grid group's rows on the
  surrogate `target`. `dust`: a grid group's fugitive dust rows on its own surrogate, times each
  cell's transportable fraction), `target` and `note`. The first matching row wins for each
  CAPSS row and pollutant. The build fails if a `ground` row reaches a grid group or a `stack`,
  `surrogate` or `dust` row reaches a point group.
- **Source and license:** the project's own (MIT).
- **Made:** by hand.

#### `kepco_stack_properties.csv` (not here: in nzk-emissions-kepco)

- **Why not here:** CREA's report states no license, so the transcribed table is not
  redistributed. Only the medians derived from it are, under P13 (stack-parameters).
- **What it is:** a transcription of part of CREA (2021), *Time for a Check Up: The Health and
  Economic Cost of Coal Dependence in South Korea's Power Mix*, appendix 2, Table A2 (PDF pp.
  27-29, https://energyandcleanair.org/wp/wp-content/uploads/2021/04/HIA_South-Korea_April-2021.pdf,
  SHA-256 `54531ccbc9d1a028125f531ea2dfa44d31f8836bd136fd49be5d84e822b6ceb1`). Table A2 has 67
  unit rows at 16 plants. CREA imputed some stack values from similar plants (appendix 1, PDF
  p. 24). The transcription has 48 rows (SHA-256
  `24c2e655402cd724e5aa87c743e4a8ddaaab83ee48c082a0b098c1b26a8fc887`). Of these, 45 are
  `matched` rows with values, covering 49 units at 10 KEPCO plants (Yeongheung's 6 units and
  Honam's 2 are kept as pairs with identical values), and 3 are `unmatched` rows that are KEPCO
  reporting units with no values (Boryeong, Shin-Boryeong, Yeongdong).
- **How the medians are made:** `spatial/facilities.py` (`kepco_coal_stacks`, run with
  `--kepco-stacks`) takes, for each plant in `CREA_PLANTS`, the median of its matched rows'
  height, diameter, exit temperature (deg C plus 273.15, to K) and exit velocity. The
  `power_coal` default in `gcam_kaist_stack_defaults.csv` was computed by hand as the median over
  the 49 matched units, in which a row that stands for two units counts twice (150 m, 6.5 m,
  90 deg C, 18.59 m/s), with the temperature rounded to 363 K
  (P18 (coal-default-per-unit)). The median over the 45 rows was 19.13 m/s.

### The build command

#### `gcam_kaist_input_files.csv`

- **For:** the raw inputs `make inputs` fetches besides the open map layers. These are the CAPSS
  district files (2021, 2022 for C29's refinery process rows, and 2015) and the OpenStreetMap
  extract, mirrored on the `inputs-v1` GitHub release because its source only serves a changing
  latest copy.
- **Read by:** `run/input_files.py`.
- **Columns:** `file_id`, `path` (under `data/raw/`), `sha256`, `release_asset` (its name on the
  release, if mirrored), `availability` (`release`, `source` or `private`), `required` (whether the
  build needs it), `needed_by` (the make targets that read it), `source_url`, `license` and `note`.
- **Source and license:** each row names its own (CAPSS from NAIR, cited and not redistributed,
  and OpenStreetMap under ODbL 1.0). See
  [`docs/data_provenance.md`](../../../docs/data_provenance.md).
- **Made:** by hand. `make inputs` fetches the files and fails on a wrong SHA-256.

### Non-CO2 input files for GCAM-KAIST

#### `capss_editions.csv`

- **For:** every edition of CAPSS's district x category x fuel table on air.go.kr (1999 to 2023,
  plus the recalculated 2016 to 2019), which the non-CO2 files read for each calibration year.
- **Read by:** `gcam_nonco2/capss_editions.py` (`make capss-editions`, to fetch and summarize
  the editions). The non-CO2 build finds each edition in `data/raw/capss/` by its file name.
- **Columns:** `file` (name under `data/raw/capss/`), `inventory_year`, `recalculated` (true
  for the 2016-2019 recalculation), `article_url`, `download_url`, `title`, `sha256`, `bytes`,
  `pollutants` (the species it reports), `excludes_fugitive_dust`, `excludes_biomass_burning`
  (true where an edition leaves them out, up to 2014) and `scope_note`.
- **Source and license:** CAPSS (NAIR, air.go.kr), cited and not redistributed (as CAPSS 2021 in
  `gcam_kaist_input_files.csv`).
- **Made:** by hand. `make capss-editions` downloads every edition. A download with another
  SHA-256 is saved beside it as `<file>.new` and reported, and the recorded copy is not replaced.

#### `gcam_kaist_nonco2_edition_splices.csv`

- **For:** groups an older CAPSS edition does not separate. RVs are pooled with passenger cars
  before 2007, so the two share one factor (N13 (cars-and-rvs-pooled-before-2007)). Before 2014
  the one ship class stays with cargo and passenger ships, and fishing and leisure boats are not
  estimated, since a pool would count Domestic Ship fuel twice
  (C23 (fishing-and-leisure-boats-on-domestic-fuel)).
- **Read by:** `gcam_nonco2/masses.py`.
- **Columns:** `splice_id`, `first_year`, `last_year` (the CAPSS editions it applies to),
  `group_id` (the group missing from those editions), `into_group_id` (the group that keeps the
  edition's class), `method` (`pool`: the two share one factor, their pooled mass over their
  pooled activity, or `not_estimated`: `into_group_id` keeps the mass over its own activity and
  `group_id` is not estimated) and `reason`.
- **Source and license:** the project's own (MIT).
- **Made:** by hand.

#### `gcam_kaist_emission_objects.csv`

- **For:** groups whose activity is not a technology GCAM can attach emissions to (population),
  with the GCAM technology that holds their emissions instead, under N14
  (population-sources-on-fire-exting).
- **Read by:** `gcam_nonco2/gcam_emission_objects.py`, used by the non-CO2 build and by
  `nzk-emissions build --mass-source gcam` (so an edit here also changes those bundles).
- **Columns:** `group_id`, `object_sector_type`, `object_sector`, `object_subsector`,
  `object_technology` (the GCAM technology) and `reason`.
- **Source and license:** the project's own (MIT).
- **Made:** by hand. The non-CO2 build fails if a group on a pseudo-technology is missing.

#### `gcam_kaist_nonco2_read_in_overrides.csv`

- **For:** GCAM technologies and species for which GCAM's own inputs read in coefficients for
  future periods (international shipping SO2 under IMO 2020, gas combined cycle from 2025,
  traditional biomass). The files write each one's 2021 coefficient into every future period,
  so the calibration is not undone in 2025, under N22
  (read-in-overrides-for-future-coefficients).
- **Read by:** `gcam_nonco2/read_ins.py`.
- **Columns:** `read_in_override_id`, `object_sector`, `object_subsector`,
  `object_technology`, `species` (regular expressions, with parentheses escaped), `gcam_input`
  (the GCAM input file that reads in the coefficients) and `reason`. The build fails if a row, or any
  species it lists, matches none of the written 2021 calibration-year emissions.
- **Source and license:** the project's own (MIT).
- **Made:** by hand.

#### `gcam_kaist_nonco2_versions.csv`

- **For:** the released versions of the non-CO2 XML files. A build whose file bodies match a
  row of its variant carries that version. Any other build is labeled `<latest>+unreleased`.
- **Read by:** `gcam_nonco2/versions.py`, and through it `gcam_nonco2/run_check/`.
- **Columns:** `version`, `variant` (`capss_only`, or `kepco` with KEPCO's 2021 power
  factors), `date`, `review_state`, `core_sha256`, `extension_sha256` (SHA-256 of each
  file's body, after the header comment) and `changes`. Versions and dates never decrease down the
  table, and every release from 0.6.0 on records both variants.
- **Source and license:** the project's own (MIT).
- **Made:** by hand, one row per variant at each release, from the hashes the build writes into
  its metadata (`version`).

#### `gcam_kaist_nonco2_pm25_fractions.csv`

- **For:** BC and OC on biomass combustion as fractions of the group's CAPSS PM2.5. CAPSS has no
  BC for solid biomass and no OC at all, but in 2021 it has the PM2.5. A listed group whose
  PM2.5 is calibrated in a calibration year (only 2021 today) takes its BC and OC from these
  fractions, unless CAPSS gives its BC, under N23 (biomass-bc-oc-shares-of-pm25). The non-CO2 files
  use them. The factor table does not, so its biomass BC stays blank.
- **Read by:** `gcam_nonco2/masses.py` (`load_pm25_fractions`, `apply_pm25_fractions`).
- **Columns:** `group_id`, a group calibrated to CAPSS. `pollutant`, `BC` or `OC`.
  `fraction_of_pm25`, a mass fraction between 0 and 1. `factor_method`, `capss_pm25_emep_bc` or
  `capss_pm25_speciate_oc`, the status the BC or OC gets in the build's tables. `source`, the
  publication with its link. `source_table`, the table or profile. `page`, the page of the value
  in the chapter's PDF (blank for SPECIATE, a database). `basis`, the value as published, its
  range and what it was measured on. The build fails on a fraction outside 0 to 1, a missing
  source or basis, or a group's BC and OC adding to 1 or more.
- **Source and license:** BC comes from the EMEP/EEA air pollutant emission inventory guidebook
  2023 (EEA Report 06/2023), at 3.3% of PM2.5 for power (chapter 1.A.1, Table 3-8, p. 19), 28%
  for industry (1.A.2, Table 3-5, pp. 16-17) and 28% for commercial buildings (1.A.4, Table
  3-10, p. 38). EEA material is under CC BY (the EEA legal notice), with the EEA acknowledged as
  the source. OC comes from US EPA SPECIATE 5.4, profile 91114 (Wood Fired Boiler - Composite),
  at 35.11% of PM2.5, a US government work in the public domain.
- **Made:** by hand, from the guidebook's PDF chapters and the SPECIATE 5.4 database.

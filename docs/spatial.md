Interim text, to be rewritten by the project owner.

# Spatial allocation: where in Korea the emissions go

The factor step gives national emissions, such as so many tonnes of NOx from trucks in 2040.
InMAP needs to know where they are released. The spatial step
([`src/nzk_emissions/spatial/`](../src/nzk_emissions/spatial/README.md)) allocates each emission
factor group's national mass to a 0.01° grid over Korea, or to the stacks of listed plants.

## 1. The method in three steps

```text
national_kg[g, p, year]                      from the factor step
  × district_share[g, p, d]                  CAPSS 2021 mass of group g in district d / national
  = district_kg[g, p, d]
  → elevated (point) groups:  × facility share     stacks of the listed plants in d
    ground-level (grid) groups: × gridding matrix  surrogate weight of each cell in d / d's total
```

1. **District shares** (P2 (district-shares-from-capss-2021)). CAPSS reports every source by
   district (시군구, si-gun-gu, 250 of them). Each group's national total is split over them in the
   proportions of that group's own CAPSS 2021 emissions, pollutant by pollutant. A pollutant
   CAPSS gives the group nothing of borrows the group's average pattern. Ships' open-sea
   emissions (CAPSS's 바다, "sea") are a 251st district.
2. **Within a district, a surrogate** (P5 (spatial-surrogates)). A surrogate is a map layer that
   says where in the district the activity happens. Homes and shops follow population, vehicles
   follow road traffic, factories follow industrial land, fertilizer and crop burning follow
   cropland, and ships follow AIS ship tracks. Roads are weighted by traffic per road class
   (P6 (road-traffic-weights)). The traffic counts both directions, and OpenStreetMap draws a
   divided road as two one-way ways, so each one-way way takes half. Ramps are left out until
   a source gives their traffic. Livestock goes on cropland plus grassland
   (P7 (livestock-on-farmland)). If a district has none of the surrogate,
   the next surrogate in its gap-filling order is used (industrial → built-up → uniform), so no
   mass is dropped.
3. **Elevated stacks** (P10 (elevated-sources)). Power plants, refineries, cement kilns and
   integrated steelworks are released from their stacks, so InMAP computes plume rise. The 107
   facilities come from WRI's Global Power Plant Database and OpenStreetMap
   (P11 (facility-list)). A district's mass is split over its listed facilities by capacity, or
   equally if any lacks one. A district with CAPSS power emissions but no listed plant of that
   fuel uses another listed plant there, or a surrogate-located stack at the peak cell of
   the district's industrial surrogate (P12 (surrogate-located-power-point-sources)). Industrial
   boilers, incinerators, electric-arc furnaces and chemical plants stay at ground level on
   industrial land, because no facility list exists for them. The refining group's fuel storage, terminal and depot VOC (CAPSS's 에너지수송 및
   저장 and 석유제품 저장 및 취급, about 38 kt of 2021 VOC in the refinery districts) evaporates
   from tanks and loading, so it stays at ground level on industrial land even where the district
   has a refinery stack.

**Worked example.** Suppose `trn_truck_liquids` emits 100 kt of NOx in 2040 and CAPSS 2021 puts
1.2% of truck NOx in one district. That district gets 1.2 kt. Trucks use the `roads_hdv`
surrogate, which is road length times heavy-vehicle traffic per road class. A grid cell holding 5% of the
district's weighted road length gets 60 t.

## 2. Grids, water and boundaries

- **Emissions grid** (P1 (grid-format-and-boundaries)): 0.01°, 800 × 700 cells, 124-132°E and
  32-39°N. Global InMAP's finest cells are coarser (about 1.7 km), so InMAP sets the real
  resolution.
- **Working grid:** 0.002°, 5 × 5 pixels per emissions-grid cell. Districts and surrogates are drawn
  here and summed up, so a cell split by a district border keeps both districts' mass.
- **Boundaries:** the 2021-10-01 행정동 boundaries (Statistics Korea, via admdongkor), dissolved
  to the 250 districts of CAPSS 2021, one to one.
- **Water** (P8 (ships-near-coast-and-at-sea)): water within 12 nautical miles of a district
  takes that district's ship emissions, and CAPSS's 바다 goes to the Korean EEZ inside the grid
  box.
  Both follow AIS ship density, mixed by vessel class. In every vessel class, an AIS pixel
  more than 100 times the largest of its 8 neighbours is taken for a signal that is not ship
  traffic and dropped. The cause of these spikes is not known. In the fishing layer, touching
  spikes are also dropped as one group. Two touching pixels are in one group unless one is
  more than 100 times the other. A group is dropped when each pixel around it is more than 100
  times lower than the group pixel it touches, and a lane whose values fall off gradually is
  kept. In the clipped rasters (which reach China and Japan) this drops 1,559 fishing pixels
  (1,305 alone and 254 in 80 groups of 2 to 51) holding 99.96% of that layer's weight, no
  passenger pixels, and 102,509 commercial pixels holding 6.4%. Inside Korea it removes 99.97%
  of the fishing weight and 6.8% of the commercial weight. The share of each class's activity
  that lies inside the grid, in the surrogate metadata, is measured after the spikes are dropped.
  Each AIS pixel (0.005°) is spread over the working-grid pixels it covers. AIS density on a
  district's coastal land (quays, and the land part of pixels that straddle the coast, within
  1 km of the district's water) moves to the nearest water pixel of the same district. Density
  farther inland is dropped. In 김포시, 98% of the AIS falls on land pixels, nearly all of it
  more than 1 km from the district's water. A district whose water has no AIS (보성군 and
  순천시) spreads its ships evenly over that water (the `water` surrogate), never over its land.
  An inland district has no water of its own and keeps its AIS on the land pixels where it falls.

## 3. Constant in time

- The 2021 district pattern holds in every year (P3 (constant-district-shares)). A coal plant that
  closes in a scenario keeps its district's share of the remaining coal power. A power-plant
  roster per scenario is the planned fix.
- One vintage of every map layer serves 2021-2050 (P4 (one-map-vintage)): OpenStreetMap 2026,
  WorldPop 2020, ESA WorldCover 2021, AIS 2015-2021.
- Technologies with no 2021 location borrow one (P9 (allocation-for-new-technologies)): DRI
  steel at the integrated steelworks, hydrogen and biofuels at refinery districts, hydrogen boilers where gas
  boilers are.

## 4. Stacks

Coal stacks come from CREA (2021), appendix 2, Table A2, whose values CREA partly imputed from
similar plants. 9 of the 15 listed coal plants have their own per-plant medians of the stacks
transcribed from that table. The other 6 take the coal default, the median of the 45 transcribed
rows. Saemangeum and Seagull are not in Table A2. Bukpyung is, but it is not a KEPCO plant and
was not transcribed. Table A2 lists Boryeong and Shin Boryeong, but the transcription has no
values for them. And 신서천's transcribed row (as "Seocheon") is not linked to the facility.

Only the medians are packaged. The transcribed table, whose license is unknown, stays in the
nzk-emissions-kepco plug-in (`kepco_stack_properties.csv`).
`src/nzk_emissions/reference/README.md` says how it was made and `docs/data_provenance.md`
records both by checksum. Replacing the coal values with one uniform default is open
(P15 (uniform-coal-stacks)). Every other facility type uses one assumed default between 60 and
120 m (`gcam_kaist_stack_defaults.csv`, P13 (stack-parameters)). InMAP's plume rise depends on
them, so they matter for ground-level concentrations near the plants.

## 5. Checks

- **Mass conservation.** Grid plus stacks equals the national mass for every scenario, year and
  pollutant, and the build stops if not (`diagnostics/mass_conservation_check.csv`).
- **Allocation as specified.** The share of each group's 2021 mass allocated by its intended
  surrogate or own-type facility (`diagnostics/allocation_as_specified.csv`). Cement and steel
  put 97-100% on their own facilities. Refining puts 72%, and the rest is its storage, terminal
  and depot VOC released at ground level (P10). Coal and gas power put 93-94%. Oil and biomass
  power put less (49% and 17%), because many of their plants are not listed.
- **Facility list.** `make facilities-check` rebuilds the facility table from its sources and
  fails if it differs from the packaged one. It copies the coal stack values rather than
  rebuilding them. With the plug-in's table,
  `python -m nzk_emissions.spatial.facilities --check --kepco-stacks <the plug-in's kepco_stack_properties.csv>`
  rebuilds them too.

## 6. Limitations

- **Constant district shares** (P3) are likely the largest error for health results. Keeping a
  CAPSS edition's pattern for six years misplaces about 14% of NOx and 30% of SOx between
  districts, and the bundle keeps 2021's for 29 years.
- **Ground-level industry** (P10): about 11% of 2021 NOx is released at ground level.
- **Ammonia slip** (C24 (ammonia-slip), open): the NH3 that power-plant NOx controls let
  through (about 7% of national NH3) sits on industrial land at ground level, not on the stacks.
  A user who swaps in other power-plant points (dropping the `fac_group = power` features) leaves
  it behind.
- **Assumed stacks** (P13) and **surrogate-located power stacks** (P12, 52 of them).
- **Four facilities identified by location** rather than name (P11).
- **Fishing AIS is thin.** After the spike rule, the fishing layer keeps 0.04% of its clipped
  weight: ordinary pixels of 1 to 1,822 counts (median 1). Fishing still carries 36% of the
  ship surrogate (by NOx), so a few busy fishing ports stand out. One cell of 부산광역시 사하구
  (35.085N 128.995E) holds 24% of the district's fishing weight and is the second-largest NOx
  cell in ref 2021 (1.1 kt). Fishing also lifted cells of 울산광역시 남구 (35.475N 129.385E),
  인천광역시 서구 (37.555N 126.605E) and 부산광역시 서구 (35.055N 129.005E) into the top ten.
  These may be fishing ports, but they have not been checked against port locations. The
  group rule keeps a group of spikes beside a lane pixel above 1/100 of the spikes' value when
  that lane pixel falls off in steps of under 100 times to empty water. No pixel above 100,000
  counts is left in the fishing layer.
- **Commercial AIS is close to a map of presence.** About half the commercial layer's nonzero
  pixels hold 1 to 6 counts, and pixels of 10 to 100 million counts hold 97% of its weight.
  Only 1,081 pixels lie between 100 and 100,000. So a lane of high values often borders pixels
  of a few counts, and any rule that compares neighbours treats parts of a lane as spikes. The
  single-pixel rule drops 6.8% of the commercial weight inside Korea. The fishing layer's group
  rule would drop 32%, whole lane segments among it. For now commercial keeps the single-pixel
  rule. Whether commercial needs a rule of its own is open (P8).
- **Port hotspots.** Coastal AIS snaps to a district's nearest water pixels, so a port district
  with little water of its own concentrates. 창원시마산회원구 has 13 water pixels and puts
  96% of its ship weight in one cell.
- **No time of day or season.** InMAP is an annual-average model, so masses are annual totals.

## 7. Where in the code

The folder README ([`src/nzk_emissions/spatial/README.md`](../src/nzk_emissions/spatial/README.md))
lists every file. District shares, gridding and stacks are in `allocation.py`
(`district_shares`, `gridding_matrix`, `point_allocation`, `allocate`). The surrogate weights are
in `surrogates.py` (`make surrogates`, run once, about 7 GB of memory), and the loop over
scenario-years and the files in `bundle.py` (`build_bundle`). The rules are data.
`gcam_kaist_spatial_rules.csv` gives each group its geometry, district basis and surrogate, and
`gcam_kaist_spatial_surrogates.csv` gives each surrogate's gap-filling order.

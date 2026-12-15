Interim text, to be rewritten by the project owner.

# Spatial allocation: where in Korea the emissions go

In the main runs GCAM-KAIST gives national emissions per technology, such as so many tonnes of NOx
from trucks in 2040, and `spatial/gcam_mass.py` splits them over the emission factor groups
(S5 (gcam-emissions-for-main-runs)). In package mode, the check, the factor step gives them. InMAP
needs to know where they are released. The spatial step
([`src/nzk_emissions/spatial/`](../src/nzk_emissions/spatial/README.md)) allocates each emission
factor group's national mass to a 0.01° grid over Korea, or to the stacks of listed plants.

## 1. The method in three steps

```text
national_kg[g, p, year]                      GCAM-KAIST's (main runs) or the factor step's (check)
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
   cropland, and ships follow AIS ship tracks. Charcoal kilns (숯가마) go on forest land, or
   industrial land where a district has none, and open burning of household waste (노천 소각)
   goes on cropland (P20 (rural-burning-off-population)). The rest of `oth_population_scaled`
   stays on population. Roads are weighted by traffic per road class
   (P6 (road-traffic-weights)). The traffic counts both directions, and OpenStreetMap draws a
   divided road as two one-way ways, so each one-way way takes half. Ramps are left out until
   a source gives their traffic. Livestock goes on cropland plus grassland
   (P7 (livestock-on-farmland)). If a district has none of the surrogate,
   the next surrogate in its gap-filling order is used (industrial → built-up → uniform), so no
   mass is dropped. Fugitive dust (비산먼지) is the one exception
   (P21 (fugitive-dust-transport-fraction)). It goes on its group's surrogate, and each cell
   keeps it times the transportable fraction of its land cover, from 0.05 on tree cover to 0.97
   on bare land and water. The rest settles near its source and never reaches InMAP.
3. **Elevated stacks** (P10 (elevated-sources)). Power plants, refineries, cement kilns and
   integrated steelworks are released from their stacks, so InMAP computes plume rise. The 108
   facilities come from WRI's Global Power Plant Database and OpenStreetMap, plus Goseong Green
   Power, added by hand (P11 (facility-list)). A district's mass is split over its listed
   facilities by capacity, or equally if any lacks one. A district with CAPSS power emissions but
   no listed plant of that fuel uses another listed plant there, or a surrogate-located stack at
   the peak cell of the district's industrial surrogate
   (P12 (surrogate-located-power-point-sources)). Industrial boilers, incinerators,
   electric-arc furnaces and chemical plants stay at ground level on industrial land, because no
   facility list exists for them.

   Some CAPSS categories inside a group are released differently from the rest of the group. A
   small table, `gcam_kaist_spatial_category_rules.csv`, names them by their CAPSS levels and
   pollutants. Its first matching row wins.
   - **Fugitive parts of stack groups go to the ground.** The refining group's fuel terminal,
     depot and storage VOC (CAPSS's 에너지수송 및 저장 and 석유제품 저장 및 취급, about 27 kt
     of 2021 VOC) evaporates from tanks and loading. The steelworks' blast-furnace charging
     (고로 장입), casting (출선공정), and coke-oven leaks and quenching (코우크스 오븐(누출 및
     소화)) escape from the buildings. All of it goes on industrial land at ground level, even
     where the district has a stack. Coke-oven NOx is the exception: it comes from heating the
     ovens and stays on the stack. In 2021 this moves 3.31 kt PM2.5, 17.57 kt VOC, 1.71 kt NH3,
     7.43 kt SOx and 3.19 kt NOx off the three steel mills' stacks in 광양, 당진 and 포항 남구.
   - **Lime and other mineral kilns go to the cement stacks.** CAPSS books lime kilns (석회
     생산) and other non-metallic mineral kilns under industrial combustion (제조업 연소 /
     공정로), so they sit in the ground-level `ind_comb_*` groups by fuel. In a district with a
     cement kiln they go on its stacks, split like the cement groups. Elsewhere they stay on
     industrial land. In 2021 this puts 0.43 kt NOx, 0.83 kt SOx and 0.26 kt PM2.5 on the two
     단양 kilns and 0.39, 0.57 and 0.14 kt on the 영월 kiln. 정선, 포항 남구 and the other lime
     districts have no cement kiln and keep theirs on the ground.

**Worked example.** Suppose `trn_truck_liquids` emits 100 kt of NOx in 2040 and CAPSS 2021 puts
1.2% of truck NOx in one district. That district gets 1.2 kt. Trucks use the `roads_hdv`
surrogate, which is road length times heavy-vehicle traffic per road class. A grid cell holding 5% of the
district's weighted road length gets 60 t.

## 2. Grids, water and boundaries

- **Emissions grid** (P1 (grid-format-and-boundaries)): 0.01°, 800 × 700 cells, 124-132°E and
  32-39°N. Global InMAP's finest cells are coarser (about 3.5 km over Korea), so InMAP sets the real
  resolution.
- **Working grid:** 0.002°, 5 × 5 pixels per emissions-grid cell. Districts and surrogates are drawn
  here and summed up, so a cell split by a district border keeps both districts' mass.
- **Boundaries:** the 2021-10-01 행정동 boundaries (Statistics Korea, via admdongkor), dissolved
  to the 250 districts of CAPSS 2021, one to one.
- **Water** (P8 (ships-near-coast-and-at-sea)): water within 12 nautical miles of a district takes
  that district's ship emissions, and CAPSS's 바다 goes to the Korean EEZ inside the grid box. Both
  follow AIS ship density, one layer per vessel class. Cargo ships (화물) follow the commercial layer,
  passenger ships (여객) the passenger layer, and fishing boats (어선) the fishing layer. Leisure boats
  (레저) follow the fishing layer for now (P22 (leisure-boats-placement)). Each class takes its CAPSS
  share of its group's mass per district and pollutant. In every vessel class, an AIS pixel more
  than 100 times the largest of its 8 neighbours is taken for a signal that is not ship traffic and
  dropped. The cause of these spikes is not known. In the fishing layer, touching spikes are also
  dropped as one group. Two touching pixels are in one group unless one is more than 100 times the
  other. A group is dropped when each pixel around it is more than 100 times lower than the group
  pixel it touches, and a lane whose values fall off gradually is kept. In the clipped rasters
  (which reach China and Japan) this drops 1,559 fishing pixels (1,305 alone and 254 in 80 groups of
  2 to 51) holding 99.96% of that layer's weight, no passenger pixels, and 102,509 commercial pixels
  holding 6.4%. Inside Korea it removes 99.97% of the fishing weight and 6.8% of the commercial
  weight. The share of each class's activity that lies inside the grid, in the surrogate metadata,
  is measured after the spikes are dropped. Each AIS pixel (0.005°) is spread over the working-grid
  pixels it covers. AIS density on a district's coastal land (quays, and the land part of pixels
  that straddle the coast, within 1 km of the district's water) moves to the nearest water pixel of
  the same district. Density farther inland is dropped. In 김포시, 98% of the AIS falls on land pixels,
  nearly all of it more than 1 km from the district's water. A district whose water has no AIS (보성군
  and 순천시) spreads its ships evenly over that water (the `water` surrogate), never over its land. An
  inland district has no water of its own and keeps its AIS on the land pixels where it falls.

## 3. Constant in time

- The 2021 district pattern holds in every year (P3 (constant-district-shares)). A coal plant that
  closes in a scenario keeps its district's share of the remaining coal power. A power-plant
  roster per scenario is the planned fix. Until then the main runs keep the 2021 plants, and a
  member of the KAIST team who is working on plant locations will be asked first.
- In this package's own masses (the check), cargo and passenger ships (`trn_shipping`) are the one
  group whose district pattern changes with the year. Their open-sea (바다) mass is held at CAPSS
  2021 and stays on the open sea, and the rest scales with GCAM's marine fuel over the coastal and
  port districts (C22 (ships-and-flights-on-international-fuel), `allocation.open_sea_patterns`).
  When the ports' share falls, the open sea's share of the group rises. In 2021 the pattern is
  CAPSS's. In the main runs, a pollutant GCAM-KAIST reports takes GCAM-KAIST's own ship mass,
  nothing is held, and the ships keep their full 2021 district pattern
  (S5 (gcam-emissions-for-main-runs)).
- One vintage of every map layer serves every model year (P4 (one-map-vintage)): OpenStreetMap
  2026, WorldPop 2020, ESA WorldCover 2021, AIS 2015-2021. The main runs hold the maps at today's.
  A run with gridded SSP population maps for the future years is a sensitivity, not built yet.
- Technologies with no 2021 location borrow one (P9 (allocation-for-new-technologies)): DRI
  steel at the integrated steelworks, hydrogen and biofuels at refinery districts, hydrogen boilers where gas
  boilers are.

## 4. Stacks

InMAP's plume rise depends on each stack's height, diameter, exit temperature and exit velocity,
so they matter for ground-level concentrations near the plants (P13 (stack-parameters)).

Coal stacks come from CREA (2021), appendix 2, Table A2, whose values CREA partly imputed from
similar plants. 13 of the 21 listed coal plants have their own per-plant medians from that
table: the 9 KEPCO plants of the plug-in's transcription, 신서천's row
(P16 (shin-seocheon-crea-stacks)), Boryeong and Shin Boryeong (P17 (boryeong-crea-stacks)), and
Goseong Green Power (P11 (facility-list)). The other 8 take the coal default, the median over
the 49 matched KEPCO units, each unit counted once (P18 (coal-default-per-unit)). Saemangeum
and Seagull are not in Table A2. Bukpyung is, but it is not a KEPCO plant and is not linked.
The five coal CHPs retyped in P11 are not in Table A2 either.

Only the medians are packaged. The transcribed table, whose license is unknown, stays in the
nzk-emissions-kepco plug-in (`kepco_stack_properties.csv`).
`src/nzk_emissions/reference/README.md` says how it was made and `docs/data_provenance.md`
records both by checksum. The plug-in has yet to fill its Boryeong and Shin Boryeong rows, so
until it does, a rebuild with `--kepco-stacks` reports those two rows as differences. The coal
stacks keep CREA's medians (P15 (uniform-coal-stacks)), a pick made on the project owner's
delegation. They are the closest to the inventory stacks the One Earth study used. Asking CREA in
writing whether its table may be reused is the project owner's step. If CREA declines, one
assumed value not taken from CREA replaces them.

Every other facility type has one default from a published source
(`gcam_kaist_stack_defaults.csv`):

| Type | Height (m) | Diameter (m) | Exit (K) | Velocity (m/s) | Source |
| --- | --- | --- | --- | --- | --- |
| `power_gas` | 80 | 7.2 | 352.35 | 20.54 | The planned Yongin LNG combined-cycle cluster (Greenpeace East Asia 2026, from its environmental impact assessment) |
| `steel_integrated` | 150 | 8.0 | 412 | 12.0 | Hyundai Steel Dangjin, site average from CAPSS 2016 (Park et al. 2023) |
| `cement` | 40.84 | 2.74 | 406.9 | 13.14 | US proxy: US EPA default stack for a preheater/precalciner kiln |
| `refinery` | 42.28 | 2.16 | 522.6 | 16.22 | US proxy: US EPA default stack for a fluid catalytic cracking unit |
| `power_oil` | 77.08 | 3.08 | 416.5 | 12.98 | US proxy: US EPA default stack for a residual oil boiler |
| `power_biomass` | 69.52 | 2.16 | 427.3 | 20.37 | US proxy: US EPA default stack for a solid waste boiler |

The US proxies come from the US EPA 2016v1 modeling platform's default stacks by source
category (SCC). They are US averages, not Korean stacks. Heights now run from 41 m (cement) to
150 m (coal and steel). Cement fell from an assumed 100 m to 41 m and refineries from 80 m to
42 m, so ground-level concentrations near the kilns and refineries will rise. A surrogate-located
gas stack takes the gas default, 80 m.

How much the results depend on the heights is checked by a sensitivity run
(P19 (stack-height-sensitivity)). `make stack-sensitivity` writes two more bundles, with every
stack's height times 0.7 and times 1.3, in `model_inputs/stack_height_sensitivity/minus_30` and
`plus_30`. They are built with this package's own masses (package mode), so compare them with a
package bundle (`make all`), not with a main run, which takes GCAM-KAIST's own masses
(S5 (gcam-emissions-for-main-runs)). Within that comparison, masses, diameters, temperatures and
velocities do not change, although they drive plume rise too. Each bundle's
`diagnostics/run_options.json` records its scale.

## 5. Checks

- **Mass conservation.** Grid plus stacks plus the fugitive dust that does not reach InMAP
  (P21) equals the national mass for every scenario, year and pollutant, and the build stops if
  not (`diagnostics/mass_conservation_check.csv`, column `dust_not_transported_kg`). In ref
  2021, 9.59 kt of the 16.48 kt of fugitive dust PM2.5 settles, so 6.89 kt (42%) reaches the
  grid.
- **Allocation as specified.** The share of each group's 2021 mass (all five pollutants
  together) allocated by its intended surrogate or own-type facility
  (`diagnostics/allocation_as_specified.csv`). The mass the category placement table moves is
  listed by its placement (`ground_level`, `stack:cement`). In ref 2021 the cement kiln group
  puts 97% on its own facilities. Integrated steel puts 55%, and the other 45% is its fugitive
  rows at ground level (P10). Refining puts 28%, and 72% is its storage, terminal and depot VOC
  at ground level. Coal power puts 98% and gas power 93%. Oil and biomass power put less (61%
  and 21%), because many of their plants are not listed. The industrial coal group sends 10% of
  its mass to the cement stacks (its lime kilns).
- **Facility list.** `make facilities-check` rebuilds the facility table from its sources and
  fails if it differs from the packaged one. It copies the coal stack values rather than
  rebuilding them. With the plug-in's table,
  `python -m nzk_emissions.spatial.facilities --check --kepco-stacks <the plug-in's kepco_stack_properties.csv>`
  rebuilds them too.

## 6. Limitations

- **Constant district shares** (P3) are likely the largest error for health results. Holding
  one CAPSS edition's district pattern for six years misplaces 14.3% of NOx, 29.5% of SOx and
  19.1% of PM2.5 between districts, and for eight years 17.2%, 33.1% and 21.5%. These come from
  the CAPSS 2015 to 2023 editions, every pair that many years apart, measured on 2026-11-11 with
  the research repository's spatial-drift script. The 2015 pattern applied to 2021 gives 17.5%,
  22.7% and 20.2% by district and 10.0%, 18.3% and 12.6% by province (2026-12-10 spatial
  review). The bundle keeps 2021's pattern for 29 years, so read future maps at province level.
- **Ground-level industry** (P10): about 11% of 2021 NOx is released at ground level.
- **Ammonia slip on the stacks** (C24 (ammonia-slip)): the NH3 that NOx controls let through
  (about 7% of national NH3, 18.1 kt in ref 2021) goes on a district's coal stacks, else its
  other power stacks, else its cement kilns. CAPSS's slip also holds cement kilns' SNCR, and
  CFB power units use SNCR too. A district with both a power plant and a kiln gives all its slip
  to power: 영월's 80 t goes to its gas plant, not its kiln. Only 단양's 281 t goes to cement
  kilns. 41 districts with neither keep 271 t on industrial land. Gas, oil and biomass stacks
  that take slip are labelled `mixed` in the points file.
- **Lime kilns on cement stacks.** 단양's lime kilns belong to other companies than its cement
  plants, so their mass sits a few km off, on the cement kilns' coordinates and stacks. Other
  mineral kilns in 단양 that CAPSS books under 제조업 연소 / 기타 (698 t NOx, 128 t PM2.5), and
  lime calcination (석회(탄소제거공정), 764 t SOx in 단양), stay on the ground.
- **Stack defaults** (P13): four of the six non-coal defaults are US proxies, and gas stacks
  use one planned plant's profile. **Surrogate-located power stacks** (P12): 52 of them.
- **Facilities still missing** (P11). The Jangseong cement kiln (고려시멘트, 936 t NOx in
  CAPSS 2021) and a 강서구 district-heating plant in Seoul are not listed, because no named
  source gave their site. The Gwangju archive of the Academy of Korean Studies gives 고려시멘트's
  address (장성읍 영천로 35) with coordinates, but they fall on a town street with no industrial
  land in OpenStreetMap. So Jangseong's kiln mass stays on industrial land at ground level, and
  강서구 keeps its surrogate-located stand-ins, a 150 m coal stack among them.
- **Goseong's capacity split.** Goseong Green Power (2,080 MW) shares 고성군's coal mass with
  Samcheonpo by capacity. GPPD gives Samcheonpo 3,240 MW, but units 1-2 (1,120 MW) retired at
  the end of 2020 and Goseong's units started in 2021, so the split over-weights Goseong for
  2021.
- **Four facilities identified by location** rather than name (P11).
- **Fishing AIS is thin.** After the spike rule, the fishing layer keeps 0.04% of its clipped
  weight: ordinary pixels of 1 to 1,822 counts (median 1). Fishing boats now follow this layer
  alone, so they no longer lift the cargo lanes' cells. With the three layers mixed, cells of
  부산광역시 사하구 (35.085N 128.995E), 울산광역시 남구 (35.475N 129.385E), 인천광역시 서구
  (37.555N 126.605E) and 부산광역시 서구 (35.055N 129.005E) were in ref 2021's top ten NOx cells
  (1.10, 1.03, 0.90 and 0.73 kt). With each class on its own layer they hold 0.14, 0.34, 0.30
  and 0.10 kt.
  The group rule keeps a group of spikes beside a lane pixel above 1/100 of the spikes' value
  when that lane pixel falls off in steps of under 100 times to empty water. No pixel above
  100,000 counts is left in the fishing layer.
- **Leisure boats on the fishing layer.** CAPSS's leisure boats (레저) are 63% of ship VOC and
  20% of ship PM2.5, in 24 coastal districts. World Bank's leisure layer holds only spike-like
  values in Korean waters (10,667 nonzero pixels, median 339,910 counts). The single-pixel spike
  rule drops 66% of its weight and the fishing layer's group rule all of it. Leisure boats stay
  on their group's fishing layer. Whether they should go there or spread evenly over each
  district's water is open for the project owner (P22 (leisure-boats-placement)).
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
- **Fugitive dust transport fractions** (P21). The fractions were derived for mechanically
  raised road dust, and wind-blown dust would have a higher one. EPA also removes dust on rain
  and snow days, which an annual run cannot do, so that part is left out. The fraction belongs
  to the whole cell's land cover, so a road through a forest cell keeps 5% of its dust even
  though the road itself is bare.
- **Charcoal kilns on forest land** (P20). Some Korean kilns run as kiln saunas (숯가마 찜질방)
  at the edge of towns, which forest land misses. With the kilns on population, 64% of their
  PM2.5 landed in cells above 1,000 people per km². On forest land it is 8%.
- **No time of day or season.** InMAP is an annual-average model, so masses are annual totals.

## 7. Where in the code

The folder README ([`src/nzk_emissions/spatial/README.md`](../src/nzk_emissions/spatial/README.md))
lists every file. District shares, gridding and stacks are in `allocation.py`
(`district_shares`, `gridding_matrix`, `point_allocation`, `allocate`). The surrogate weights are
in `surrogates.py` (`make surrogates`, run once, about 5 GB of memory), and the loop over
scenario-years and the files in `bundle.py` (`build_bundle`). The rules are data.
`gcam_kaist_spatial_rules.csv` gives each group its geometry, district basis and surrogate, and
`gcam_kaist_spatial_surrogates.csv` gives each surrogate's gap-filling order.

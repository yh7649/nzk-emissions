Interim text, to be rewritten by the project owner.

# Roadmap: open work

Three modeling decisions in [`decisions.csv`](decisions.csv) are open: where leisure boats go
(P22 (leisure-boats-placement)), whether grass-fire PM2.5 is rebuilt from GCAM-KAIST's BC and OC
(C31 (grass-fire-pm25-from-bc-and-oc)), and whether fishing and leisure boats are not estimated
before the 2014 CAPSS edition, an exception to N6 (edition-zero-is-a-gap) that the code applies
until the project owner decides (N30 (boats-not-estimated-before-2014)). The others are decided
or withdrawn. Three smaller choices are still open inside decided rows: the stack-placement edge
cases (P10 (elevated-sources)), a spike rule for the commercial AIS layer
(P8 (ships-near-coast-and-at-sea)), and what the ship holds do once a run loads GCAM-KAIST's
pollution-control curves (S5 (gcam-emissions-for-main-runs)). This page lists the work around them,
most pressing first.

## Before the numbers are used

- **Review the picks made on the project owner's delegation**: every row of `decisions.csv`
  whose notes say "Claude, on the project owner's delegation". They include holding fishing and
  leisure boats at 2021 (C23 (fishing-and-leisure-boats-on-domestic-fuel)), keeping the ship holds
  of C22 and C23 in the main runs (S5 (gcam-emissions-for-main-runs)), the coal stack
  values (P15 (uniform-coal-stacks), P16 (shin-seocheon-crea-stacks),
  P17 (boryeong-crea-stacks), P18 (coal-default-per-unit)), Goseong Green Power in the facility
  list (P11 (facility-list)), the scope of the refinery splice
  (C29 (refinery-categories-capss-2022-removes)), the US source categories for refinery and
  biomass stacks (P13 (stack-parameters)), and most C, K and N rows decided on 2026-12-10.
- **Ask NAIR two questions about CAPSS 2021**: whether 2021 will be recalculated, as 2016 to
  2019 were, and why orchard burning almost vanishes in the 2023 edition. Until NAIR answers,
  2021 takes its refinery process rows from the 2022 edition
  (C29 (refinery-categories-capss-2022-removes)), and orchard burning keeps CAPSS 2021
  (C30 (orchard-burning-capss-2023-drop)).
- **Review the group mapping**, including the cement and ship splits. The PIs agreed
  S1 (own-korean-factors) tentatively. S5 (gcam-emissions-for-main-runs) replaced it on
  2026-12-15, so tell them.
- **Run the Handbook VII cross-check** before publication (C26 (handbook-cross-check)). It raised
  C9 (industrial-coal-cogeneration-vs-private-plants) and C19 (rail-diesel-boundary).

## Before the public release

- **GCAM-KAIST's values in the expected factor table**: its 2021 activity per group (which the
  implied emission factors calibrated to CAPSS 2021 also reveal) and the gap-fill rates come from
  GCAM-KAIST's unpublished scenarios. Publish them only with KAIST's agreement. CREA and MOLIT
  are settled and cited in the README's Licenses section. For CAPSS, NAIR's copyright policy
  asks users to consult NAIR about material without a KOGL mark, and the CAPSS pages have none.

- **Copy the non-power activity list into the research repository.** This planning table
  (`gcam_kaist_nonpower_activity_list.csv`: 89 activities with planning columns such as priority
  and `included_in_mvp`) left the package on 2026-12-10. The groups keep its `activity_id`, and
  Git history keeps the table until the research repository holds a copy. CAPSS 2023 and
  OurAirports left the input tables the same day, since nothing read them. Register CAPSS 2023
  again if a later calibration uses it.

## Emission factors

- **Choose an emission factor multiplier table** for the groups marked
  `turnover_multiplier=pending` (road, nonroad, rail, aviation, shipping). The mechanism exists,
  but the assumption has not been chosen (F1 (constant-factors-from-2021)). It changes only this
  package's own masses, the check, and the pollutants GCAM-KAIST does not report
  (S5 (gcam-emissions-for-main-runs)). A table that matches GCAM-KAIST's own controls would keep
  the check comparable with the main runs. Those controls are GCAM's GDP controls
  (N21 (keep-gdp-controls)) and, once it merges, GCAM-KAIST's pollution-control menu (its pull
  request #20).
- **Decide what the ship holds do once a run loads GCAM-KAIST's pollution-control curves** (its
  pull request #20). The project owner's note on F1 (constant-factors-from-2021) keeps the ships
  held at 2021 (C22, C23) flat until those curves land. The code has no end to the hold, so the
  held ships would ignore the curve a run picks. They are 91.5 kt of NOx in every year when
  GCAM-KAIST's 2021 ship mass is CAPSS's. The hold can stay flat, take the run's curve, or end. If
  it ends, these ships follow GCAM-KAIST's fuel as well, and in `nz` they fall to almost nothing by
  2050.
- **Uncalibrated factors outside power**: steel, road transport and cement, where net zero moves
  activity between technologies. Each needs a sourced per-technology value in GCAM's units.
- **An AP-42 sensitivity for coal's PM2.5 share** (K5 (coal-pm25-share)), only if a paper
  result uses the KEPCO variant. CAPSS's 0.770 is above AP-42's 0.29 to 0.53.
- **Known gaps**: condensable PM (C16 (condensable-pm-missing)), tire and brake wear
  (C15 (no-tire-and-brake-wear)), PM10 and PM2.5 of CAPSS's direct-method rows, which carry no fuel.

## Spatial allocation

- **Ask CREA in writing whether its Table A2 may be reused** (P15 (uniform-coal-stacks)). This
  is an outward step for the project owner. Coal stacks keep CREA's medians until then, and take
  one assumed value not taken from CREA if CREA declines.
- **Fill Boryeong and Shin Boryeong in the plug-in's stack table** (nzk-emissions-kepco). Until
  then their CREA medians are transcribed by hand in `spatial/facilities.py`
  (P17 (boryeong-crea-stacks)).
- **Find a named site for the Jangseong cement kiln and a 강서구 district-heating plant**
  (P11 (facility-list)). Until then the kiln's mass is on the ground and 강서구 keeps
  surrogate-located power stacks.
- **Decide the stack-placement edge cases** (P10 (elevated-sources)): whether lime
  calcination rows (석회(탄소제거공정)) join the lime kilns on the cement stacks, and whether
  casting SOx and NOx go back on the stack like coke-oven NOx.
- **Decide where leisure boats go** (P22 (leisure-boats-placement)). World Bank's leisure AIS
  layer holds only spike-like values in Korean waters, so leisure boats (레저, 63% of ship VOC)
  stay on the despiked fishing layer. The other option is uniform over each district's water.
- **Review the WorldCover mapping of the dust transportable fractions**
  (P21 (fugitive-dust-transport-fraction)), a pick Claude made on the project owner's delegation.
- **A power-plant roster per scenario** to replace the constant 2021 district shares
  (P3 (constant-district-shares)): retirements, new plants and coal-to-gas conversions by year.
  A member of the KAIST team is working on plant locations. Ask them before building one.
- **Gridded SSP population maps as a sensitivity** (P4 (one-map-vintage)). The main runs hold
  the maps at today's.
- **Capacities for OpenStreetMap power plants**, so a district does not fall back to equal
  shares.
- **Check the grid against another inventory's map** (EDGAR or a gridded CAPSS product).
- **Livestock NH3 on farm locations.** The livestock-manure facility permit data
  (가축분뇨 배출시설 허가) list farms with coordinates. Use them if their licence allows.
- **Fuel-station VOC on Opinet's station list**, if its licence allows.
- **Read WorldCover at full resolution or a finer overview.** The build reads overview level 2
  (8 times coarser than 10 m), which under-samples fragmented grassland.
- **Small-boat activity from V-Pass**, the small-vessel position system, through a data request
  to the agency that runs it. Fishing and leisure boats would then follow their own tracks.

## CAPSS-based non-CO2 input files

- **Load the files in GCAM-KAIST itself** and run `make gcam-nonco2-check`. So far they have been
  tested only in core GCAM 9. The main runs need them (S5 (gcam-emissions-for-main-runs)). Until a
  GCAM-KAIST run loads them (its pull requests #18 and #19), gcam mode gives CEDS-based emissions.
- **Read-ins for technologies outside `ref` and `nz`**, which needs GCAM-KAIST's full list of
  Korean technologies.
- **Cite N30 in the gcamdata tables once it is decided.** The v1.3.0 tables apply N30
  (boats-not-estimated-before-2014) to 12 Domestic Ship entries in 2005 and 2010, but their
  headers do not cite it, since it is open. Under (a) the next release adds it to the decision
  lists of the group mass and rows tables. Under (b) those 12 entries change, and the tables
  are refreshed.

## Interface with APHIAM

- **APHIAM reads bundle version 2.** Its reader must accept the changes in
  [`bundle.md`](bundle.md) §3 before its Korea configuration pins this release.
- **An end-to-end run from a clean clone**, through APHIAM, on the full scenarios.
- **Run to 2100** (F2 (past-source-years-scale-with-population)). The bundle writes every year
  of the activity APHIAM passes, so it reaches 2100 once APHIAM's Korea configuration asks GCAM
  for those years (aphiam-R5 in APHIAM). Two pieces still stop at 2050. The non-CO2 step reads
  activity to 2050 (`NONCO2_ACTIVITY_YEARS`), so a technology that first runs after 2050 keeps
  GCAM-KAIST's own coefficient. The aggregation check (G4) compares groups in 2050. Years past
  a source's own projections scale with GCAM's population, joined as APHIAM's aphiam-H7 says,
  which is not built here yet.
- **Power from MACRO.** GCAM-KAIST's power sectors are the interim source for projected power
  emissions until the NZK-APHIAM MACRO power model is ready (S4 (gcam-power-sectors-until-macro)).

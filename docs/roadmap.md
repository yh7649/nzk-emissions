Interim text, to be rewritten by the project owner.

# Roadmap: open work

Open modeling decisions are the rows of [`decisions.csv`](decisions.csv) with status `open`.
This page lists the work around them, most pressing first.

## Before the numbers are used

- **Update the expected factor table.** It predates the ship split
  (C23 (fishing-and-leisure-boats-on-domestic-fuel)) and lacks `trn_shipping_fishing_leisure`, so
  `make ef-groups-check` reports the ship groups until a reviewed candidate replaces it.
- **Decide the open factor decisions**, starting with those that move national totals:
  C2 (calibrate-each-scenario-on-its-own-2021), C21 (cement-kiln-split), C23, C24 (ammonia-slip)
  and C25 (deforestation-fires).
- **Decide which CAPSS edition holds where later editions break with 2021**: refinery processing
  NH3, SOx and VOC (C29 (refinery-categories-capss-2022-removes)), which drive about 29% of the
  2050 SOx and 35% of the NH3 difference between `ref` and `nz`, and orchard burning
  (C30 (orchard-burning-capss-2023-drop)). Until then, treat SOx, NH3 and secondary PM results
  as provisional. NH3 slip (C24) is most of the rest of the 2050 NH3 difference.
- **Decide whether proxy groups add 2021 mass** (C28 (proxy-groups-with-base-year-activity)).
- **Review the group mapping** (S1 (own-korean-factors) is agreed tentatively), including the
  cement and ship splits.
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
  but the assumption has not been chosen (F1 (constant-factors-from-2021)).
- **Uncalibrated factors outside power**: steel, road transport and cement, where net zero moves
  activity between technologies. Each needs a sourced per-technology value in GCAM's units.
- **KEPCO's remaining questions**: coal's PM2.5 share (K5 (coal-pm25-share)), power BC
  (K6 (power-bc-from-kepco-pm25)), gas zeros (K3 (kepco-zeros-are-unmeasured)), Yeongdong's pellet
  plant booked as kerosene (K7 (yeongdong-biomass-plant-under-kerosene)).
- **Known gaps**: condensable PM (C16 (condensable-pm-missing)), tire and brake wear
  (C15 (no-tire-and-brake-wear)), PM10 and PM2.5 of CAPSS's direct-method rows, which carry no fuel.

## Spatial allocation

- **Decide the coal stack questions**: one uniform value instead of CREA's
  (P15 (uniform-coal-stacks)), 신서천's own CREA row (P16 (shin-seocheon-crea-stacks)), Boryeong
  and Shin Boryeong's CREA values (P17 (boryeong-crea-stacks)) and the coal default counted per
  unit (P18 (coal-default-per-unit)).
- **A power-plant roster per scenario** to replace the constant 2021 district shares
  (P3 (constant-district-shares)): retirements, new plants and coal-to-gas conversions by year.
- **Ammonia slip on the stacks** it comes from, if C24 says so.
- **Capacities for OpenStreetMap power plants**, so a district does not fall back to equal
  shares.
- **Check the grid against another inventory's map** (EDGAR or a gridded CAPSS product).

## CAPSS-based non-CO2 input files

- **Decide N1-N22** (all open except N11). 1.0.0 will be the first version with them decided.
- **Load the files in GCAM-KAIST itself** and run `make gcam-nonco2-check`. So far they have
  been tested only in core GCAM 9.
- **Read-ins for technologies outside `ref` and `nz`**, which needs GCAM-KAIST's full list of
  Korean technologies.
- **Emission factor multipliers as a GCAM file**, so GCAM-KAIST and this package follow the same
  cleanup. Settle N21 (keep-gdp-controls) first, or the cleanup counts twice.

## Interface with APHIAM

- **APHIAM reads bundle version 2.** Its reader must accept the changes in
  [`bundle.md`](bundle.md) §3 before its Korea configuration pins this release.
- **An end-to-end run from a clean clone**, through APHIAM, on the full scenarios.
- **Power from MACRO.** GCAM-KAIST's power sectors are the interim source for projected power
  emissions until the NZK-APHIAM MACRO power model is ready (S4 (gcam-power-sectors-until-macro)).

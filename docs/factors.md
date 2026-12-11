Interim text, to be rewritten by the project owner.

# Emission factors: from GCAM-KAIST activity to national emissions

GCAM-KAIST says how much each of its 685 Korean technologies does in each year: fuel burned,
tonnes of cement made, passenger-km driven. It does not give Korean air pollutant emissions we
can trust. The factor step ([`src/nzk_emissions/factors/`](../src/nzk_emissions/factors/README.md))
supplies them. It sorts the technologies into 77 emission factor groups and gives each group one
emission factor per pollutant, taken from Korea's national inventory, CAPSS. Factor times
activity is the national mass that the spatial step then allocates to the map. Decision
S1 (own-korean-factors) chose this over GCAM-KAIST's own (CEDS-based) emissions.

## The life of a factor

1. A GCAM-KAIST technology, say `elec_coal (conv pul)`, matches a row of the GCAM rule table and
   joins a group, `pwr_coal`. Its fuel input becomes part of the group's activity.
2. CAPSS 2021 rows (category × fuel) match rows of the CAPSS rule table and join the same group.
3. The group's implied emission factor is its CAPSS 2021 mass divided by its 2021 activity.
4. A group with no CAPSS mass takes a related group's implied factor (a proxy emission factor) or uses
   GCAM-KAIST's own rate (a gap fill).
5. A species the process cannot emit is marked "not emitted". Any other missing factor stays
   blank, with its reason.
6. With `--power-factors kepco` and the KEPCO plug-in, power technologies that have a KEPCO
   emission factor take it instead.
7. Each year's mass is factor × that year's activity (× any emission factor multiplier).

## 1. Grouping technologies

We do not need 685 factors. Technologies are grouped when one factor serves them all, following
G1 (five-treatments-for-technologies). Each technology gets one of five treatments:

| Treatment | When | Example |
|---|---|---|
| No emissions | Nothing burns or is processed on site | Electric cars' exhaust, wind, market nodes |
| Collapse | GCAM splits it for reasons that do not change emissions | Ten income deciles in housing, cooling-water options in power |
| Embedded mix | Emissions differ inside the group, but GCAM never changes the mix | Diesel and petrol inside "car liquids" (G2 (constant-2021-mix-in-mixed-groups)) |
| Keep separate | Emissions differ and the scenario moves the mix | Steel routes, crop classes for residue burning |
| Scaled from the inventory | GCAM has no activity for the process, so an index or population drives it | Solvents, landfills (G6 (index-driven-groups), G7 (population-scaled-small-sources)) |

A technology can carry several processes, each in its own group. A petrol car has exhaust, road
dust and refueling evaporation, and a battery car keeps road dust
(G13 (electric-vehicles-keep-road-dust)).

The grouping lives in data, not code. Three tables in
[`src/nzk_emissions/reference/`](../src/nzk_emissions/reference/README.md) hold it:
`gcam_kaist_ef_groups.csv` (the 80 groups: 77 that emit and 3 bookkeeping ones),
`gcam_kaist_ef_group_gcam_rules.csv` (GCAM sector, subsector and technology patterns → group)
and `gcam_kaist_ef_group_capss_rules.csv` (CAPSS category and fuel patterns → group). The first
matching rule wins. Every active GCAM-KAIST technology and every CAPSS 2021 row matches a rule. A
technology no rule names (possible in a scenario from another GCAM build) carries no emissions.
The build warns and lists it in `diagnostics/unmatched_gcam_technologies.csv`. CAPSS mass that
no rule maps, or a fuel-less direct-method row with nothing to split it by, calibrates no factor.
The build warns and lists it in `diagnostics/unassigned_capss.csv`. Most grouping decisions
(G5-G12, C3-C8) are rows of these tables.

## 2. The implied emission factor calibrated to CAPSS 2021

For group *g* and pollutant *p* (C1 (calibrate-groups-to-capss-2021)):

```text
EF[g, p]       = CAPSS_2021[g, p] / activity_2021[g]
mass[g, p, t]  = EF[g, p] × activity_t[g]
```

`CAPSS_2021[g, p]` sums every CAPSS row mapped to the group. `activity_2021[g]` sums the
group's activity flow (fuel input, output, or index) over its member technologies.

**Worked example.** Coal power NOx. CAPSS 2021 puts 25,726 t of NOx in the rows mapped to
`pwr_coal`. GCAM-KAIST's `ref` burns 1.76992 EJ of coal in power plants in 2021. The factor is
25,725,800 kg / 1,769,920,000 GJ = **0.014535 kg/GJ**, the value in the expected factor table.
If a scenario burns 0.5 EJ of coal for power in 2040, coal power emits 0.5 × 10⁹ × 0.014535 kg =
7.3 kt of NOx that year.

The factors are calibrated instead of taken from a handbook. A handbook factor describes typical
equipment in its own units (kg per tonne of fuel, per vehicle-km). Using it would need unit
conversions, each plant's control equipment and the fleet's composition, and the implied
emission factor carries all three from the inventory. The cost is that 2021 equals CAPSS by
construction, so matching 2021 tests nothing (S3 (capss-2021-match-not-a-test)). The base year is 2021, GCAM-KAIST's last calibration
year (S2 (base-year-2021)).

**Each scenario is calibrated on its own 2021 activity**
(C2 (calibrate-each-scenario-on-its-own-2021), open). A scenario from another GCAM build then
still reproduces CAPSS 2021. GCAM-KAIST's `ref` and `nz` share their 2021 activity, so they get
identical factors.

## 3. When CAPSS has no number

| Situation | What the build does | Decision |
|---|---|---|
| A technology new after 2021 (hybrids, hydrogen boilers, DRI steel, biofuels) | Takes a named group's implied factor: a proxy emission factor (`proxy_group`, 10 groups) | C10 (proxy-factors-for-new-technologies) |
| A source CAPSS does not cover (grass and deforestation fires, fossil extraction) | GCAM-KAIST's own 2021 emissions over the same activity (`gcam_gap_fill`, 3 groups) | C11 (gcam-coefficients-for-land-fires-and-extraction) |
| A proxy species the process cannot emit (SOx from hydrogen) | `not_emitted`, with a one-line reason in `gcam_kaist_ef_overrides.csv` (105 rows) | C12 (hydrogen-and-biofuels-drop-impossible-species), C13 (not-emitted-overrides) |
| A species the process does emit, but nobody estimates | Blank, with its reason | C14 (leave-real-gaps-blank) |

**The gap-fill rate is ref's in every scenario.** `nzk-emissions build` does not read GCAM-KAIST's
own emissions, so the three `gcam_gap_fill` groups take the factor `ref` gives, from the expected
factor table (`gcam_kaist_ef_expected.csv`, `factor_origin` `expected_table`), in every scenario.
Every other group is calibrated on each scenario's own 2021 (C2). For `ref` and `nz`, whose 2021
is the same, this changes nothing. Whether a scenario from another GCAM build should get its own
gap-fill rate is open (C27 (gap-fill-factor-per-scenario)).

**A missing factor is never zero.** A blank factor carries a status that says why. In IPCC terms
each status maps to a notation key:

| Status | Meaning | Notation key |
|---|---|---|
| `not_estimated_by_capss`, `not_estimated_by_gcam`, `research_gap`, `proxy_source_blank`, `no_base_year_activity` | Emitted, but no estimate | NE |
| `not_emitted` | Physically not emitted | NA |
| `booked` rule role, `none_on_site` group | Counted in another group: purchased electricity and district heat at the plant (G15 (district-heat-buyers-no-on-site-emissions)), a district-heat boiler in the group that holds CAPSS's district-heating plants (G14 (district-heat-boilers-booked)) | IE |

The bundle writes no mass for a blank factor, and its emissions summary lists every one
(P14 (missing-factors-add-nothing)).

## 4. Power: KEPCO's uncalibrated factors

By default (`capss_only`), power is calibrated to CAPSS like every other group. KEPCO's factors
ship in the optional nzk-emissions-kepco package (K10 (kepco-as-plugin)). With
`--power-factors kepco` and the plug-in, every power technology that has a KEPCO emission
factor takes it per MWh of electricity, with no CAPSS scaling (K1 (power-kepco-factors)).
CAPSS's power total includes plants KEPCO does not run (private plants, district heat), so
scaling to it would not give a power plant's factor. Every
other power technology and pollutant keeps the group's implied emission factor:

```text
mass[g, p, t] = Σ KEPCO[m, p] × MWh_t[m]       technologies m with a KEPCO factor, on electricity output
              + EF[g, p] × Σ activity_t[m']    every other member m', on fuel input
```

KEPCO's NOx, SOx and TSP factors come from the generation subsidiaries' CEMS data. PM10 and
PM2.5 are KEPCO's TSP times CAPSS's PM10/TSP and PM2.5/TSP ratios
(K4 (power-pm-from-kepco-tsp)), and BC is that PM2.5 times CAPSS's BC fraction
(K6 (power-bc-from-kepco-pm25), open). CAPSS has no BC for solid biomass, so this gives biomass
power no BC, and the factor table leaves biomass BC blank (NE) with or without KEPCO. Only the
non-CO2 files for GCAM-KAIST write it, as a named share of CAPSS's PM2.5
(N23 (biomass-bc-oc-shares-of-pm25), [`gcam_nonco2.md`](gcam_nonco2.md)). KEPCO's reported zeros
for gas SOx and TSP count as no factor, so those keep the implied emission factor
(K3 (kepco-zeros-are-unmeasured), open). A technology with a KEPCO factor but no 2021 activity
takes the same per-MWh factor in the years it runs (K2 (new-power-technologies-take-kepco-factors)).
With KEPCO's factors, 2021 power no longer equals CAPSS, and the build reports the ratio
(`uncalibrated_factor_check.csv`). The code calls these "uncalibrated" factors because they are
not scaled to CAPSS. They are still checked.

## 5. Future model years

Every factor stays constant at its 2021 value in every scenario and year
(F1 (constant-factors-from-2021)). That is a fixed air pollution control assumption. The 2015
test (§6) shows combustion factors fell 25-50% between 2015 and 2021, so keeping them constant
errs high and widens the gap between a reference and a net-zero scenario.

An emission factor multiplier table changes that. Each row is one point of a multiplier for a
scenario, group and pollutant (`*` for all), starting at 1.0 in 2021, linear between points and
flat after the last. Matching multipliers multiply: a global 0.8 and a truck NOx 0.5 give truck
NOx 0.4. A proxy group takes its source group's multipliers along with its factor (C10), so
hybrid cars follow the liquid-fuel cars whose factor they take. The packaged table
`gcam_kaist_ef_multipliers.csv` is empty. `make ef-groups` writes a suggested table that
continues each combustion group's 2015-2021 decline, floored at 25% of 2021, and the
historical-trend sensitivity run (`make trend-sensitivity`) uses it.
[`how-to/change_future_emission_factors.md`](how-to/change_future_emission_factors.md) says how
to use one.

## 6. How the factors are checked

- **The expected factor table** (`gcam_kaist_ef_expected.csv`) records every factor `ref`
  gives, with power on CAPSS. Today it lags the rule tables on one open decision. The split of
  fishing and leisure boats from other ships (C23) is applied in the code but not yet in the
  table, so `make ef-groups-check` fails on the `trn_shipping` rows until C23 is decided.
  `make ef-groups-check` rebuilds the factors and fails on any change of status, or a factor or
  2021 mass that moved by more than 0.01%. A change is accepted by copying the build's candidate
  over the table, in a commit that says why.
- **Out of sample, 2015.** The 2021 factors on GCAM's 2015 activity, against CAPSS 2015
  (`checks.out_of_sample_2015`). VOC, CO and NH3 come within about 6-17%. NOx, SOx and PM2.5
  come out about 25-50% low, because real factors fell.
- **Aggregation error.** Splitting a group back into its members, with GCAM-KAIST's own
  relative factors, may move a group's 2050 mass by more than 5% or the national total by more
  than 1%. Those cases are flagged (G4 (aggregation-error-thresholds)). Crop burning was split
  into five classes because of it (G9 (crop-burning-five-classes)).
- **Minor groups** (below 0.5% of every pollutant in every year) are kept and flagged
  (G3 (keep-and-flag-minor-groups)).

## 7. Limitations

- Some implied emission factors absorb boundary mismatches between CAPSS and GCAM. They reproduce
  2021 but scale with the wrong-sized driver: construction machinery (about three times the
  physical limit, C17 (construction-machinery-factor)), buses, international aviation and
  biomass boilers (C18 (accept-boundary-mismatches)), and rail (C19 (rail-diesel-boundary),
  open).
- Ships and international flights carry only the part CAPSS counts in Korea's domain, scaled
  by all of GCAM's marine or jet fuel (C22 (ships-and-flights-on-international-fuel)). Fishing
  and leisure boats follow domestic marine fuel only
  (C23 (fishing-and-leisure-boats-on-domestic-fuel), open).
- Ammonia slip from power-plant NOx controls is one factor per GJ of all power fuel
  (C24 (ammonia-slip), open).
- GCAM-KAIST refines oil only for Korean demand (GCAM does not trade refined products between
  regions), so refinery emissions follow domestic oil use. Crude input falls from 5.13 EJ in
  2021 to 3.94 EJ in `ref` 2050 and 2.59 EJ in `nz` 2050, although Korea exports a large share
  of its refinery output.
- Deforestation fires follow forest area and project almost nothing
  (C25 (deforestation-fires), open).
- No tire or brake wear (C15 (no-tire-and-brake-wear)) and no condensable PM
  (C16 (condensable-pm-missing), open). CAPSS's direct-method rows, which carry no fuel, have TSP
  but no PM10 or PM2.5, about 0.2 kt of PM2.5 missing nationally.
- GCAM-KAIST's biomass includes industrial and municipal waste, because gcamdata maps IEA's
  waste products to biomass. Laying the UN Energy Statistics waste flows over GCAM-KAIST's rows
  (master 97b1dd1 with the Korean district-heat sector) gives waste shares of 9.6% (2021) and 23%
  (2015) for `pwr_biomass`, 84% and 65% for `ind_comb_biomass`, and 87% and 38% for
  `bld_comm_biomass`. Each group's 2021 factor still matches CAPSS, but it is spread over that
  mixed fuel. Whether a technology that burns mostly waste should be booked to `wst_incineration`
  is open (G16 (waste-in-biomass-groups)). The shares are in each group's `known_gaps`.

## 8. Where in the code

The folder README ([`src/nzk_emissions/factors/README.md`](../src/nzk_emissions/factors/README.md))
lists every file. Grouping is in `mapping.py` (`expand_gcam_rules`, `map_capss`). The factor
methods are in `factor_table.py` (`calibrated_to_capss`, `apply_proxy_factors`,
`gcam_gap_fill`, `apply_not_emitted_overrides`, and `calibrate`, which runs them for one
scenario). KEPCO's factors are in `power_factors.py` and `uncalibrated.py`. Future model years
are in `multipliers.py` and `projection.py` (`national_projection`, which the bundle calls), and
the checks in `expected.py` and `checks.py`. `make ef-groups` (`cli.py`) runs the step on one
scenario and writes every diagnostic to `results/diagnostics/ef_groups/`.

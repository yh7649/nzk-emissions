Interim text, to be rewritten by the project owner.

# Emission factors: from GCAM-KAIST activity to national emissions

GCAM-KAIST says how much each of its 685 Korean technologies does in each year: fuel burned, tonnes
of cement made, passenger-km driven. Its own Korean air pollutant emissions come from CEDS unless
it loads this package's CAPSS-based non-CO2 files. The factor step
([`src/nzk_emissions/factors/`](../src/nzk_emissions/factors/README.md)) sorts the technologies
into 77 emission factor groups and gives each group one emission factor per pollutant, taken from
Korea's national inventory, CAPSS. Factor times activity is this package's own national mass. The
main runs take GCAM-KAIST's own emissions, from a GCAM-KAIST that loads the CAPSS-based files, and
this mass is their check and fills any pollutant GCAM-KAIST does not report
(S5 (gcam-emissions-for-main-runs)). In package mode the spatial step allocates this mass to the
map. S5 replaced S1 (own-korean-factors), now withdrawn, which had chosen this mass over
GCAM-KAIST's own (CEDS-based) emissions.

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

**The refinery process rows come from CAPSS 2022** (C29 (refinery-categories-capss-2022-removes)).
The 2022 edition almost removes three refinery rows of 2021: sulfur-recovery SOx (48.94 to
0.91 kt), processing NH3 (22.18 to 0.14 kt) and processing VOC (22.23 to 0 kt). Storage VOC
halves (30.91 to 14.44 kt), and part of the SOx moves from sulfur recovery to processing
(6.43 to 12.30 kt). NAIR's 2022 report credits the change to new emission factors for sulfur
recovery, processing and storage VOC, and TMS stack data for 2024 (0.3 to 1.3 kt SOx per
refinery) agree with 2022. So `load_capss` replaces CAPSS 2021's whole refinery process category
(생산공정 석유제품산업, every pollutant) with the 2022 edition's rows, district by district
(`config/constants.py`: `CAPSS_2021_SPLICES`). Refinery boilers, furnaces and terminals keep CAPSS
2021. `ene_refining`'s 2021 SOx falls from 57.20 to 15.04 kt (0.00293 kg/GJ on 5.13 EJ of crude),
its NH3 from 22.22 to 0.18 kt and its VOC from 65.51 to 26.81 kt. The 2022 edition's own
`ene_refining` SOx is 15.36 kt. National 2021 SOx falls by 42.2 kt (26%), NH3 by 22.0 kt (8%)
and VOC by 38.7 kt (4%). The groups that take the refinery factor as a proxy (biofuels and
synthetic fuels) move with it. The bundle's district
shares and the 2021 non-CO2 files read the same spliced table.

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
(C2 (calibrate-each-scenario-on-its-own-2021)). A scenario from another GCAM build then
still reproduces CAPSS 2021. GCAM-KAIST's `ref` and `nz` share their 2021 activity, so they get
identical factors.

## 3. When CAPSS has no number

| Situation | What the build does | Decision |
|---|---|---|
| A technology new after 2021 (hybrids, hydrogen boilers, DRI steel, biofuels) | Takes a named group's implied factor: a proxy emission factor (`proxy_group`, 10 groups) | C10 (proxy-factors-for-new-technologies) |
| A source CAPSS does not cover (grass and deforestation fires, fossil extraction) | GCAM-KAIST's own 2021 emissions over the same activity (`gcam_gap_fill`, 3 groups) | C11 (gcam-coefficients-for-land-fires-and-extraction) |
| Grass-fire PM2.5, which GCAM-KAIST does not give | Blank (`not_estimated_by_gcam`). Rebuilding it as (BC + 1.8 × OC) × 1.1 of GCAM-KAIST's own 2021 BC and OC, as in the One Earth study's code (Huang and Peng 2025), is proposed and open | C31 (grass-fire-pm25-from-bc-and-oc) |
| A proxy species the process cannot emit (SOx from hydrogen) | `not_emitted`, with a one-line reason in `gcam_kaist_ef_overrides.csv` (105 rows) | C12 (hydrogen-and-biofuels-drop-impossible-species), C13 (not-emitted-overrides) |
| A species the process does emit, but nobody estimates | Blank, with its reason | C14 (leave-real-gaps-blank) |

**The gap-fill rate is ref's in every scenario.** `nzk-emissions build` calibrates no factor on
GCAM-KAIST's own emissions (gcam mode reads them only as the masses to place), so the three
`gcam_gap_fill` groups take the factor `ref` gives, from the expected factor table
(`gcam_kaist_ef_expected.csv`, `factor_origin` `expected_table`), in every scenario. Every other
group is calibrated on each scenario's own 2021 (C2). For `ref` and `nz`, whose 2021 is the same,
this changes nothing. A scenario from another GCAM build also takes `ref`'s gap-fill rate
(C27 (gap-fill-factor-per-scenario)).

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
(K6 (power-bc-from-kepco-pm25)). CAPSS has no BC for solid biomass, so this gives biomass
power no BC, and the factor table leaves biomass BC blank (NE) with or without KEPCO. Only the
non-CO2 files for GCAM-KAIST write it, as a named share of CAPSS's PM2.5
(N23 (biomass-bc-oc-shares-of-pm25), [`gcam_nonco2.md`](gcam_nonco2.md)). KEPCO's reported zeros
for gas SOx and TSP count as no factor, so those keep the implied emission factor
(K3 (kepco-zeros-are-unmeasured)). Burning gas still gives small positive SOx and particles, so
a zero factor would turn a gap into none. A technology with a KEPCO factor but no 2021 activity
takes the same per-MWh factor in the years it runs (K2 (new-power-technologies-take-kepco-factors)).
With KEPCO's factors, 2021 power no longer equals CAPSS, and the build reports the ratio
(`uncalibrated_factor_check.csv`). The code calls these "uncalibrated" factors because they are
not scaled to CAPSS. They are still checked.

## 5. Future model years

This package's own masses keep every factor constant at its 2021 value in every scenario and year
(F1 (constant-factors-from-2021)). That is a fixed air pollution control assumption. The 2015 test
(§6) shows combustion factors fell 25-50% between 2015 and 2021, so keeping them constant errs high
and widens the gap between a reference and a net-zero scenario. These masses are the main runs'
check, and they fill any pollutant GCAM-KAIST does not report.

An emission factor multiplier table lets this package's factors change after 2021. Each row is one
point of a multiplier for a scenario, group and pollutant (`*` for all), starting at 1.0 in 2021,
linear between points and flat after the last. Matching multipliers multiply: a global 0.8 and a
truck NOx 0.5 give truck NOx 0.4. A proxy group takes its source group's multipliers along with its
factor (C10), so hybrid cars follow the liquid-fuel cars whose factor they take. The packaged table
`gcam_kaist_ef_multipliers.csv` is empty. `make ef-groups` writes a suggested table that continues
each combustion group's 2015-2021 decline, floored at 25% of 2021, and the historical-trend
sensitivity run (`make trend-sensitivity`) uses it.
[`how-to/change_future_emission_factors.md`](how-to/change_future_emission_factors.md) says how to
use one.

The main runs take GCAM-KAIST's own emissions (S5 (gcam-emissions-for-main-runs)). Once
GCAM-KAIST's pollution-control menu (its pull request #20) merges and a run loads its files, the
curve each run picks sets the main runs' factors after 2021, except for the held ships (below).
Until then GCAM's GDP controls cut only the coefficients they are attached to
(N21 (keep-gdp-controls)), and every other coefficient stays at 2021, so the main runs err high for
combustion too. A multiplier table does not change a pollutant GCAM-KAIST reports.

A group's `future_trajectory` (`gcam_kaist_ef_groups.csv`) says how its mass moves.
`constant_2021` is the factor times each year's activity. `held_2021_mass` keeps the 2021 mass
in every year (C23), and `open_sea_held_2021` keeps the open-sea part of it (C22). A held part is
the 2021 factor times the scenario's own 2021 activity, from 2021 on. Years before 2021 are not
held, so the 2015 test still tests the factor. Multipliers apply to the held part too. The main
runs hold the same parts of GCAM-KAIST's own 2021 mass ([`bundle.md`](bundle.md) §5). There the
held part takes no multiplier, and no pollution control GCAM-KAIST applies after 2021.

## 6. How the factors are checked

- **The expected factor table** (`gcam_kaist_ef_expected.csv`) records every factor `ref`
  gives, with power on CAPSS. `make ef-groups-check` rebuilds the factors and fails on any
  change of status, or a factor or 2021 mass that moved by more than 0.01%. A change is
  accepted by copying the build's candidate over the table, in a commit that says why.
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
  biomass boilers (C18 (accept-boundary-mismatches)), and rail (C19 (rail-diesel-boundary)).
  Rail is too small for a split or a driver sensitivity to change a headline result.
- Ships and international flights carry only the part CAPSS counts in Korea's domain
  (C22 (ships-and-flights-on-international-fuel)). Cargo and passenger ships hold their open-sea
  (바다) mass at 2021, because most ships in Korean waters are neither fuelled nor regulated by
  Korea. Their coastal and port mass scales with all of GCAM's marine fuel, so only that part falls
  when GCAM moves ships to batteries and fuel cells. Of 101.4 kt of 2021 NOx, 32.9 kt is held and
  68.5 kt follows GCAM. International flights scale with GCAM's jet fuel.
- Fishing and leisure boats are their own group, calibrated on GCAM's Domestic Ship fuel in 2021
  (C23 (fishing-and-leisure-boats-on-domestic-fuel)). No fuel in GCAM-KAIST stands for fishing
  (IEA books it to industry), so without a hold the boats would fade as cargo ships change fuel.
  Their mass is held at 2021 in every scenario and year: 58.6 kt NOx and 47.0 kt VOC. The main runs
  hold ships too (S5 (gcam-emissions-for-main-runs)). For a pollutant GCAM-KAIST reports they hold
  GCAM-KAIST's own 2021 mass, which gives these numbers when its 2021 is CAPSS's.
- Ammonia slip from NOx controls is one factor per GJ of all power fossil fuel, although
  CAPSS's total also holds cement kilns' SNCR (C24 (ammonia-slip)). The bundle puts it on the
  power stacks, or the cement kilns where a district has no power plant.
- GCAM-KAIST refines oil only for Korean demand (GCAM does not trade refined products between
  regions), so refinery emissions follow domestic oil use. Crude input falls from 5.13 EJ in
  2021 to 3.94 EJ in `ref` 2050 and 2.59 EJ in `nz` 2050, although Korea exports a large share
  of its refinery output.
- Deforestation fires follow forest area and project almost nothing
  (C25 (deforestation-fires)). GCAM-KAIST's 2021 value is about 4 kg CO and 0.1 kg NOx, so any
  driver would give about nothing.
- No tire or brake wear (C15 (no-tire-and-brake-wear)) and no condensable PM
  (C16 (condensable-pm-missing)). Leaving condensables out biases PM2.5 low, most for gas. The
  One Earth study's NEI includes them, so a comparison with it should say so. CAPSS's
  direct-method rows, which carry no fuel, have TSP but no PM10 or PM2.5, about 0.2 kt of PM2.5
  missing nationally.
- GCAM-KAIST's biomass includes industrial and municipal waste, because gcamdata maps IEA's
  waste products to biomass. Laying the UN Energy Statistics waste flows over GCAM-KAIST's rows
  (master 97b1dd1 with the Korean district-heat sector) gives waste shares of 9.6% (2021) and 23%
  (2015) for `pwr_biomass`, 84% and 65% for `ind_comb_biomass`, and 87% and 38% for
  `bld_comm_biomass`. Each group's 2021 factor still matches CAPSS, but it is spread over that
  mixed fuel. A technology that burns mostly waste stays in its biomass group rather than
  `wst_incineration` (G16 (waste-in-biomass-groups)). The sums are under 1 kt NOx. The shares
  are in each group's `known_gaps`, and GCAM-KAIST's update of its energy balance may move them.

## 8. Where in the code

The folder README ([`src/nzk_emissions/factors/README.md`](../src/nzk_emissions/factors/README.md))
lists every file. Grouping is in `mapping.py` (`expand_gcam_rules`, `map_capss`). The factor
methods are in `factor_table.py` (`calibrated_to_capss`, `apply_proxy_factors`,
`gcam_gap_fill`, `apply_not_emitted_overrides`, and `calibrate`, which runs them for one
scenario). KEPCO's factors are in `power_factors.py` and `uncalibrated.py`. Future model years
are in `multipliers.py` and `projection.py` (`project`, which holds the C22 and C23 groups,
and `national_projection`, which the bundle calls), and
the checks in `expected.py` and `checks.py`. `make ef-groups` (`cli.py`) runs the step on one
scenario and writes every diagnostic to `results/diagnostics/ef_groups/`.

Interim text, to be rewritten by the project owner.

# Glossary

The words a newcomer meets in this repository, in plain language. They follow the project's
shared glossary, APHIAM's `docs/glossary.md`, which gives each term's source and the words to
avoid. A change to a term goes there first.

## Models and data

**APHIAM**: The region-neutral framework that turns energy scenarios into air quality and
health impacts. It reads the GCAM scenarios, calls this package for Korea's emissions, and runs
InMAP and the health impact assessment.

**GCAM-KAIST**: KAIST's Korea-focused version of GCAM, the Global Change Analysis Model. It is the
source of every scenario's activity and, in the main runs, of the emissions this package places on
the map (S5 (gcam-emissions-for-main-runs)).

**reference scenario `ref` and net-zero scenario `nz`**: The two GCAM-KAIST scenarios used today,
labeled by their database names. They share their 2021 activity.

**label**: A scenario's name in this package, taken from its file (`ref.xml` → `ref`). It
names the scenario's folder in the bundle.

**technology**: GCAM's smallest unit of activity, written sector / subsector / technology,
such as `elec_coal / coal / coal (conv pul)`. GCAM-KAIST has 685 for Korea in the `ref` and `nz`
scenarios, and 521 of them run in `ref` 2021.

**CAPSS**: Korea's national air pollutant emission inventory (Clean Air Policy Support System),
published by NAIR by district, source category and fuel, for nine species: CO, NOx, SOx, TSP,
PM10, PM2.5, VOCs, NH3 and BC.

**KEPCO**: Korea Electric Power Corporation, whose generation subsidiaries report their plants'
stack emissions and generation.

**CEMS**: Continuous emissions monitoring systems on stacks. CAPSS and KEPCO both use their
data for large plants.

**InMAP**: A reduced-complexity air quality model that turns emissions into annual PM2.5
concentrations. It takes five pollutants: NOx, SOx, NH3, VOCs and primary PM2.5.

## Emission factors

**activity data and driver**: The quantity an emission is proportional to: fuel burned, tonnes
produced, passenger-km. In GCAM the activity a technology's emission is tied to is its driver,
a named fuel input or its output.

**emission factor**: Emissions per unit of activity, such as kg of NOx per GJ of coal.

**emission factor group**: A set of GCAM technologies and CAPSS rows that share one factor per
pollutant. There are 77, such as `pwr_coal` or `trn_truck_liquids`.

**implied emission factor calibrated to CAPSS 2021**: A group's CAPSS 2021 emissions divided
by its GCAM-KAIST 2021 activity, so 2021 reproduces CAPSS by construction.

**calibration scenario**: The scenario whose 2021 activity a factor table is calibrated on.
The bundle calibrates every scenario on its own. `make ef-groups` and the non-CO2 files use
`ref`.

**proxy emission factor**: A factor taken from a named group, for a technology CAPSS does
not cover because it barely existed in 2021 (hydrogen boilers take gas boilers' factor).

**gap fill**: Using GCAM-KAIST's implied emission factor (its own emissions over its activity)
where CAPSS has no category (grass and deforestation fires, fossil extraction).

**not emitted**: A species a process physically cannot emit (SOx from hydrogen), written as
such with a reason. Its IPCC notation key is NA.

**blank factor or gap**: A species a process does emit but nobody estimates. It stays blank with
its status, never zero. Its IPCC notation key is NE.

**KEPCO emission factors (uncalibrated factors)**: KEPCO's 2021 factors per MWh, by fuel and
technology, from the generation subsidiaries' CEMS data, applied with no CAPSS scaling to power
plants' electricity. The code calls them "uncalibrated" because they are not scaled to CAPSS,
though they are still checked. They ship in the optional nzk-emissions-kepco plug-in.

**constant 2021 factors**: Every factor kept at its 2021 value in every future model year. It is
the default for this package's own masses (the check), and a fixed air pollution control
assumption. The main runs take GCAM-KAIST's own emissions, whose factors after 2021 depend on the
pollution controls each GCAM-KAIST run loads ([`factors.md`](factors.md) §5).

**emission factor multiplier**: A multiplier on a 2021 factor, by scenario, group, pollutant and
year, linear between its points. A table of them is a sensitivity case, such as the
historical-trend sensitivity run.

**expected factor table**: The packaged record of every factor `ref` gives
(`gcam_kaist_ef_expected.csv`). `make ef-groups-check` fails when a rebuild differs from it.

**out-of-sample test**: Applying the 2021 factors to 2015 activity and comparing with CAPSS
2015, since 2021 itself matches by construction.

## Spatial allocation

**district (시군구)**: One of Korea's 250 si-gun-gu, the units CAPSS reports by. Open-sea ship
emissions are a further pseudo-district, 바다 ("sea").

**district shares**: The share of a group's national emissions in each district, taken from
the group's CAPSS 2021 emissions and constant in every year.

**surrogate**: A map layer that allocates a district's emissions within it, such as population,
road traffic or cropland. When a district has none, the next surrogate in its gap-filling order
is used.

**transportable fraction**: The share of fugitive dust (비산먼지) that escapes the land cover
it is raised over and stays in the air long enough to travel. Most freshly raised dust settles
within metres, more so among trees than over bare land. EPA's modeling platform multiplies
fugitive dust by the fraction of each grid cell's land cover before air quality modeling, and
this package does the same for the InMAP grid (P21 (fugitive-dust-transport-fraction)). The
emissions summary keeps the full inventory mass. *Source:* Countess, R. (2003), Reconciling fugitive
dust emission inventories with ambient measurements, 12th EPA Emission Inventory Conference,
which tabulates Cowherd and Pace's (2002) fractions by land cover. US EPA (2024), Dust emissions
in the 2022v1 emissions modeling platform, which applies the fraction to all fugitive dust.

**elevated stack (point source)**: A source released from a stack, for which InMAP computes
plume rise: power plants, refineries, cement kilns, integrated steelworks. Everything else is
ground level, on the grid.

**InMAP emissions bundle**: This package's output for APHIAM: per scenario and year, a
ground-level grid file and a stack file, listed in `manifest.json` (schema
`aphiam/emissions-bundle/2`).

## Non-CO2 input files for GCAM-KAIST

**calibration-year emissions (`input-emissions`, which GCAM-KAIST's developers call a "tag")**:
The emission mass GCAM holds for a technology, species and calibration year (2005, 2010, 2015,
2021). GCAM divides it by the driver to get a coefficient.

**CAPSS-based non-CO2 input files**: GCAM input files that replace GCAM-KAIST's Korean
calibration-year emissions with CAPSS's, plus coefficients for technologies that first run after
2021.

**non-CO2 emission object**: The object GCAM attaches to a technology for each species. It holds
the calibration-year emissions or an emission coefficient, its driver and any controls. A group's
calibration-year emissions sit on the emission object of the technology that burns the fuel,
except power's, which sit on the `electricity` technology that takes the plant's output. The code
names the technology by the `object_sector`, `object_subsector` and `object_technology` columns.

**variant**: One of two versions of the non-CO2 files kept side by side: `capss_only`, the
default, and `kepco` (2021 power on KEPCO's factors). `--power-factors` picks one.

**GDP control**: GCAM's rule that lowers an emission coefficient as income grows. The non-CO2
files leave GCAM's controls in place.

**BC and OC fractions of PM2.5**: The share of a source's PM2.5 mass that is black carbon (BC) or
organic carbon (OC). Where BC is not measured, inventories give it as a percentage of PM2.5 and
scale it with the PM2.5 estimate. CAPSS has no BC for solid biomass and no OC at all, so the
non-CO2 files take BC and OC on biomass combustion as named fractions of CAPSS's PM2.5
(N23 (biomass-bc-oc-shares-of-pm25)). In the build's tables their status is `capss_pm25_emep_bc` or
`capss_pm25_speciate_oc`, named like `kepco_pm25_capss_bc`: where the PM2.5 comes from, where the
fraction comes from, and the species. *Source:* EMEP/EEA air pollutant emission inventory
guidebook 2023, chapter 1.A.1, p. 10 ("the BC emission factors are expressed as percentage of the
PM2.5 emission"), and chapter 1.A.4, p. 172 ("BC and OC fractions of PM"). Also US EPA SPECIATE
5.4, whose profiles give each species as a weight percent of the PM2.5.

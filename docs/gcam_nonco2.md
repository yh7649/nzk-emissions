Interim text, to be rewritten by the project owner.

# The CAPSS-based non-CO2 input files for GCAM-KAIST

These files make GCAM-KAIST itself report CAPSS's emissions, so its own output can be trusted for
any scenario. The main runs' emissions bundle takes that output, holds fishing and leisure boats
and open-sea ships at 2021, and places it on the map (S5 (gcam-emissions-for-main-runs)). This
package's own masses are the check. This step
([`src/nzk_emissions/gcam_nonco2/`](../src/nzk_emissions/gcam_nonco2/README.md)) writes GCAM input
files that replace GCAM-KAIST's Korean air pollutant emissions with CAPSS's in the calibration
years 2005, 2010, 2015 and 2021. It reuses the factor step's emission factor groups. To build and
test them, see [`how-to/make_gcam_nonco2_files.md`](how-to/make_gcam_nonco2_files.md).

## 1. How GCAM stores non-CO2 emissions

For each technology, species and calibration year, GCAM holds a mass, the calibration-year
emissions (`input-emissions`). It divides the mass by the technology's driver, a fuel input or
its output, to get an emission coefficient, and carries the last calibrated coefficient into
future periods. GCAM-KAIST's Korean values come from CEDS, which maps CAPSS to international
sector codes. Many Korean sectors have none, and coefficients swing between calibration years.

```text
coefficient[tech, species]  = input_emissions[tech, species, 2021] / driver[tech, 2021]
emissions[tech, species, t] = coefficient × driver[tech, t]        for t after 2021
```

**Worked example** (the `capss_only` variant). The factor step puts 25.7 kt of 2021 NOx in
`pwr_coal`. The coal power technologies share it by their coal use, so each one's mass is the
group's implied emission factor (0.014535 kg/GJ) times its own fuel. GCAM keeps power emissions
on the `electricity` technology that takes each plant's output, so the masses of `elec_coal (conv pul)`
and its cooling options are summed onto `electricity / coal / coal (conv pul)`. GCAM divides
that mass by the technology's 2021 electricity and uses the coefficient in every later period.

## 2. The method

**One CAPSS edition per year** (N1 (each-year-from-its-own-edition), N2 (editions-as-published)).
2005, 2010, 2015 and 2021 each come from the CAPSS edition of that year, as published. Method
breaks between editions are reported, not adjusted. The one exception is 2021, which takes its
refinery process rows (생산공정 석유제품산업: sulfur recovery, processing, and storage and
handling) from the 2022 edition, as the factor step does
(C29 (refinery-categories-capss-2022-removes)). The 2005, 2010 and 2015 editions are not
spliced. CAPSS starts in 1999, so 1975 and 1990 keep
GCAM-KAIST's values (N3 (years-before-capss-keep-gcam)). Every edition's categories match the
factor step's CAPSS rules. Two structural changes need a splice
(`gcam_kaist_nonco2_edition_splices.csv`). CAPSS has no RV category before 2007, so cars and
RVs share one factor, their pooled mass over their pooled fuel
(N13 (cars-and-rvs-pooled-before-2007)). It has one ship class before 2014. That class's mass
stays with cargo and passenger ships (`trn_shipping`) over their own fuel, and fishing and
leisure boats are not estimated (NE) in those years
(C23 (fishing-and-leisure-boats-on-domestic-fuel)). A pool would count Domestic Ship fuel twice,
since both groups take it as activity. The boats' NE is an exception to N6
(edition-zero-is-a-gap) and stretches N5 (no-estimate-does-not-block). It was chosen under the
project owner's rule for these fixes (the most realistic values, One Earth first for precedent),
and it is open until he confirms it (N30 (boats-not-estimated-before-2014)). Ship totals stay
CAPSS's (NOx 54.3 kt in 2005 and 83.6 kt in 2010), and Domestic Ship gets 4.6 and 6.8 kt NOx
where the pool gave 8.5 and 12.6. Domestic Ship's NOx then rises from 6.8 kt in 2010 to 64.0 kt
in 2015, and its CO from 0.6 to 52.3 kt, while its fuel falls by a quarter. The jump is the
fishing and leisure boats, which CAPSS has from the 2014 edition: in 2015 they bring 58.6 of
the 64.0 kt of NOx and 51.8 of the 52.3 kt of CO, and the ship class's own share falls from 6.8
to 5.4 kt. N2 (editions-as-published) leaves that break as published.

**From groups to technologies.** Each group's CAPSS mass in that year is shared over its member
technologies by their activity, exactly as the factor step does, so in 2021 the masses equal
the factor step's group by group. Each mass goes to the technology whose emission object holds
it. That is usually the technology itself, but the `electricity` technology for power and
`urban processes / fire_exting` for the population-scaled group
(N14 (population-sources-on-fire-exting)). An emission object's calibration-year emissions are
the sum over its groups.

**Gaps never become zero** (N4 (gap-keeps-gcam-value)). A calibration-year mass is written only
when every group contributing to it is resolved. If one is a gap, GCAM-KAIST keeps its own value and the gap is
listed in `gcam_kaist_nonco2_unresolved.csv`. What counts as a gap:

| A group's contribution | Effect on the written mass |
|---|---|
| Calibrated, KEPCO, proxy | Adds its mass |
| Not emitted | Adds zero |
| CAPSS has no estimate for the process, in that edition and in 2021 | Adds nothing, does not block (N5 (no-estimate-does-not-block)) |
| The edition does not report the pollutant, or covers less than 99% of the group's 2021 sources | Blocks, and GCAM keeps its value |
| The edition puts the group at zero although CAPSS 2021 estimates it | Blocks (N6 (edition-zero-is-a-gap)), except the fishing and leisure boats before 2014, which add nothing (N30 (boats-not-estimated-before-2014), open) |
| GCAM-KAIST's own rate or a research gap | Blocks |

Three refinements apply. PM10 and PM2.5, which GCAM-KAIST does not carry, write the resolved
part and list the gap, since there is no GCAM value to keep (N8 (new-species-write-resolved-part)). A
GCAM-KAIST value whose mass the factor step books in another group is set to zero, so nothing
counts twice (N9 (zero-gcam-values-booked-elsewhere)). BC on a booked technology follows the
booking as OC does. Where the receiving group has no calibrated BC but a calibrated PM2.5, that
PM2.5 counts the BC. The four district-heat boilers are booked this way
(G14 (district-heat-boilers-booked)). A mass written in one year but undecided
in a later one is zeroed there only where GCAM-KAIST has no value either, so GCAM does not copy
the earlier coefficient forward (N7 (later-undecided-year-zeroed)).

**What CAPSS does not have.** CAPSS has no BC for solid biomass and no OC at all. In 2021 it does
have the PM2.5 of biomass combustion, so the files write BC and OC there as named fractions of it
(N23 (biomass-bc-oc-shares-of-pm25)). BC is 3.3% of PM2.5 for power (EMEP/EEA Guidebook 2023,
1.A.1 Table 3-8) and 28% for industry and commercial buildings (1.A.2 Table 3-5 and 1.A.4
Table 3-10). OC is 35.11% in all three (SPECIATE profile 91114, a wood-fired boiler). The
fractions and their sources are in `gcam_kaist_nonco2_pm25_fractions.csv`. In the `kepco`
variant they stay fractions of CAPSS's PM2.5, even where power's written PM2.5 is KEPCO's. On
today's `ref` activity this takes 2021 biomass BC from 12.2 t to 5.3 t and OC from 35.9 t to
17.3 t, against 49.4 t of PM2.5. In 2005 to 2015 CAPSS has no solid-fuel (고형연료) rows, so
biomass PM2.5 is missing in power, industry and commercial buildings, and GCAM-KAIST's CEDS BC
and OC stay there (N16 (biomass-power-bc-from-ceds)). Biomass BC and OC therefore jump between
2015 and 2021, by design. CEDS values also stay for livestock NMVOC
(N18 (livestock-nmvoc-from-ceds)), agricultural soil NOx (N19 (soil-nox-from-ceds)) and
black-liquor NOx (N20 (black-liquor-nox-from-gcam)). Where the files write a technology's PM2.5
and keep GCAM-KAIST's BC or OC beside it, the kept BC and OC are scaled down so BC plus OC never
exceeds it (N17 (bc-and-oc-within-pm25)).

**Drivers.** Each emission object's driver follows the group with the most mass on the
technology. Steel goes by output, as GCAM 9 does, and everything else by fuel input
(N10 (driver-follows-largest-group)).

**After 2021.** GCAM copies each 2021 coefficient forward, and its GDP controls keep reducing
it (N21 (keep-gdp-controls)). A technology that first runs after 2021 gets a read-in coefficient
from its group's 2021 implied emission factor. Where GCAM's own files read in absolute future
coefficients (international shipping SO2, gas combined cycle, traditional biomass), the files write the 2021
coefficient into every period to 2100 so the calibration is not overwritten
(N22 (read-in-overrides-for-future-coefficients)).

## 3. Species, files and variants

| CAPSS | GCAM species | Agriculture | Crop residue burning |
|---|---|---|---|
| NOx, VOCs, CO, NH3, BC | NOx, NMVOC, CO, NH3, BC | `_AGR` forms | `_AWB` forms |
| SOx | SO2_2 (Korea's SO2 region) | SO2_AGR | SO2_2_AWB |
| PM10, PM2.5 | PM10, PM2.5 (new species) | `_AGR` | `_AWB` |
| TSP | not written (GCAM has no TSP, N12 (cement-kiln-on-process-heat)) | | |
| none (CAPSS has no OC) | OC, on biomass combustion in 2021 only, as a fraction of PM2.5 (N23 (biomass-bc-oc-shares-of-pm25)) | | |

Species GCAM-KAIST already carries go in `korea_nonco2_capss.xml`. PM10 and PM2.5 go in
`korea_nonco2_capss_pm.xml`, which GCAM-KAIST may load or not
(N15 (pm-species-in-separate-file)).

There are two variants (N11 (power-2021-capss-by-default)), chosen by `--power-factors` like every
other output. `capss_only`, the default, keeps 2021 power on CAPSS. `kepco` writes 2021 power
from the KEPCO emission factors, needs the KEPCO plug-in, and adds `_kepco` to every file name.
Load one variant's pair, never files of both, because the later file wins entry by entry.

GCAM-KAIST loads the files after every global non-CO2 file, so they win. Each file's header
comment names its version, variant, date and the commit that built it.

GCAM-KAIST's data system (gcamdata), which builds GCAM-KAIST's inputs from CSV tables, can
compute the same entries itself. From a gcamdata build made with
`gcam.KOREA_NONCO2_CAPSS = "none"`, `make gcamdata-tables` writes the tables it reads: each
entry's outcome (write, zero or cap), each group's CAPSS emissions, the technologies in each
group and the activity this build divided by, with a recipe that reads each activity again. They
hold the calibration years only (N28 (gcamdata-tables-calibration-years-only)), so GCAM carries
the 2021 factors forward until gcamdata's own pollution-control settings change them, and they
come from the `capss_only` build only (N29 (gcamdata-tables-capss-only)). R does the arithmetic
with gcamdata's own activity, and checks the tables against it each time it builds. gcamdata
never calls nzk-emissions, and the tables are copied in by hand.
[`gcamdata_tables.md`](gcamdata_tables.md) describes them column by column.

## 4. Where the activity and GCAM-KAIST's values come from

The build needs two inputs from GCAM-KAIST: the activity of every Korean technology in 2005,
2010, 2015 and 2021, and GCAM-KAIST's own Korean emissions in those years (G), which it keeps,
zeroes or caps. They can come from a solved run (an APHIAM activity folder and
`make gcam-emissions`) or straight from a gcamdata build (`make gcam-nonco2 GCAMDATA_OUT=...
GCAM_KAIST=...`, `gcamdata_build.py`). N24 (drift-check-against-gcamdata) asks for the second,
because gcamdata will read the tables this package ships and check them against its own.

From gcamdata, the activity comes from the same tables GCAM calibrates on: power from each
cooling node's output and efficiency, fuel inputs from the `StubTechCalInput` tables, transport
output from fuel x load factor / coefficient, industry inputs from output x coefficient, and so
on (the full list is in the module's header). Five of these tables are not written to
`outputs/`, so they come from the same build's XML files in the gcam-kaist9 checkout. G comes
from the level-1 and level-2 emissions tables before K111. Some of those stop early. Crop
residue burning and forest fires stop after 2005, and grass fires after 2015. GCAM carries each one's
last emission coefficient forward, so the later years here take that year's mass over its
driver times the later year's driver. Crop residue burning BC and OC after 2005 are
`L2112.AWB_BCOC_EmissCoeff` x crop production. Resource production (coal, crude oil and
natural gas) is the one level-1 exception. gcamdata's L112 replaces a fossil resource's emission
factor above its threshold with the median factor of the top producers, so L111's mass is not
what GCAM emits. Its G is the factor gcamdata writes (`L201.nonghg_res`) x the production
instead. For Korea's coal in 2021 that is 1.8 kt of CO, where L111 holds 258 kt. A G value counts
as present only when it is above 0.

Against a February 2026 solved run, about 85% of the shared activity values agree within 1%
(1,702 of 2,001). The rest moved in gcamdata itself since that run: the buildings deciles,
district heat and industrial processes. Two parts of G are not reproduced. Refining's biomass
liquids G is in none of the tables. And for aviation and iron and steel the tables give L111's
values, while GCAM-KAIST keeps what K112 and L201 make of them. The `L212` forest tables hold two
rows for each fire technology, one per forest land item. gcamdata's XML conversion keeps the
last row of a repeated key, so G takes that row too.

gcamdata computes no year after 2021. Give a solved run as well (`ACTIVITY=` or `SCENARIOS=`)
and its years after 2021 are added to every scenario of the XML files. Without one, the XML
files have no future coefficients except the read-in overrides, which need only 2021. The
gcamdata tables never take a solved run (N28).

## 5. Versions

`gcam_kaist_nonco2_versions.csv` records each released version, with the SHA-256 of each file's
body per variant. A build whose content matches a row carries that version. Any other build is
labeled `<latest>+unreleased`, so a file never claims a version it is not. Versions 0.x are
drafts, and 1.0.0 will be the first with the N decisions settled.

## 6. Checked in GCAM

`make gcam-nonco2-check` compares a GCAM run that loaded the files with what they wrote:
every written and kept calibration-year mass, national totals by species, values neither
covers, the load order in the configuration, and whether the future coefficients took effect. In core GCAM 9 (the Korea
inputs of GCAM-KAIST are not public) the files solved every period to 2100 and every written
mass came back within GCAM's reporting precision. After the files, GCAM's Korean NOx and SOx
totals move from about 1.7-2.7 times CAPSS to within 3% of it.

## 7. Limitations

- Most N decisions were made on the project owner's delegation on 2026-12-10 and await his
  review.
- Read-ins cover only technologies the `ref` and `nz` databases run before 2050.
- Older editions leave out sources (fugitive dust and biomass burning before 2015, PM2.5 before
  2011), so GCAM-KAIST keeps more of its own values in 2005 and 2010.
- C13's `not_emitted` for `ind_other_process` NH3 (CAPSS's lime, glass and nonferrous rows) also
  zeroes GCAM-KAIST's own NH3 on `industrial processes / other industrial processes`: 45.4, 33.2,
  39.5 and 42.0 kt in 2005, 2010, 2015 and 2021. National NH3 in 2021 still comes within 0.4% of
  CAPSS, so the NH3 moves between sectors rather than disappearing.
- C29 makes a break in refinery emissions between 2015 and 2021. `ene_refining` has 70.2 kt SOx
  and 23.6 kt NH3 in 2015 (CAPSS 2015, old factors) and 15.0 kt SOx and 0.18 kt NH3 in 2021. Its
  VOC goes from 68.0 to 26.8 kt. Splicing the earlier years too would be an estimate, so the
  break is reported instead. A later step that fits a decline over the calibration years, such
  as GDP-control speeds, would read this break as a cleanup.
- The files hold the calibration years only, so the ship holds after 2021 (C22, C23) do not reach
  GCAM-KAIST. Its own future ship emissions scale with its marine fuel. The bundle applies the holds
  afterwards, in the main runs too (S5 (gcam-emissions-for-main-runs)): fishing and leisure boats
  (C23) and the open-sea part of other ships (C22) keep GCAM-KAIST's 2021 mass. So after 2021 the
  bundle's ship mass is not GCAM-KAIST's.
- Names come from the GCAM-KAIST 9 databases. GCAM ignores a technology it does not have
  (`nocreate`), so rebuild the files if GCAM-KAIST renames one.

## 8. Where in the code

The folder README ([`src/nzk_emissions/gcam_nonco2/README.md`](../src/nzk_emissions/gcam_nonco2/README.md))
lists every file in the order the build runs them. Start at `cli.py` (`build_nonco2_files`). The
gap rules are in `calibration_year_emissions.py` (`input_emission_rows`, `zero_or_keep`,
`copied_forward`), the per-year masses in `masses.py`, the BC and OC cap in `carbon_cap.py`, and
the future coefficients in `read_ins.py`. GCAM-KAIST's own emissions come from `gcam_db/`
(`make gcam-emissions`). The check of a GCAM run is `run_check/` (`make gcam-nonco2-check`).
Reading the activity and GCAM-KAIST's own emissions from a gcamdata build is
`gcamdata_build.py`.

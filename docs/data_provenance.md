Interim text, to be rewritten by the project owner.

# Data provenance: every external source

Every downloaded file is recorded with its URL and SHA-256 in a packaged table. `make inputs`
refuses a CAPSS file or OpenStreetMap extract whose checksum differs from the record, and
reports any map layer that differs. Downloads go to `data/raw/`. You can delete it at any time,
since everything in it can be fetched again.

| Data | What it is used for | From | License | How it is fetched |
|---|---|---|---|---|
| GCAM-KAIST scenarios (`ref`, `nz`) | Activity of every technology | KAIST, through APHIAM | KAIST's model output, not distributed | APHIAM's `make activity`, or `--scenarios` here |
| GCAM-KAIST's own non-CO2 emissions | The main runs' masses (S5 (gcam-emissions-for-main-runs)), the non-CO2 files and gap-fill rates | The same scenarios, through APHIAM's activity folder (`<label>.emissions.csv`) for the main runs and the BaseX databases for the rest | As above | APHIAM's activity step (or `--scenarios` here) for the main runs, `make gcam-emissions` for the rest |
| CAPSS 2021, 2022 and 2015, by district, category and fuel | Factor calibration (2021, with the refinery process rows from 2022 under C29 (refinery-categories-capss-2022-removes)), out-of-sample test (2015), district shares | NAIR, air.go.kr | A state agency's published work (Copyright Act Art. 24-2(1)). Cite NAIR and the inventory year. Not redistributed. Only derived values are packaged. The pages carry no KOGL mark, and NAIR's copyright policy (https://www.air.go.kr/contents/view.do?contentsId=24&menuId=76) asks users to consult NAIR before using unmarked material. Not yet done | `make inputs` (`gcam_kaist_input_files.csv`) |
| CAPSS editions 1999-2023 | Non-CO2 files, one edition per calibration year | NAIR, air.go.kr | As CAPSS 2021 | `make capss-editions` (`capss_editions.csv`) |
| OpenStreetMap extract for South Korea (2026-10-26) | Roads, rail, industrial land, aerodromes, fuel stations, facility polygons | Geofabrik, mirrored on this repository's `inputs-v1` release | ODbL 1.0, © OpenStreetMap contributors | `make inputs`, from the release |
| District (시군구) boundaries, 2021-10-01 | Districts | admdongkor, from Statistics Korea SGIS | CC BY 4.0 and KOGL Type 1 | `make inputs` (`gcam_kaist_spatial_sources.csv`) |
| WorldPop 2020, 100 m, constrained | Population surrogate | WorldPop | CC BY 4.0 | `make inputs` |
| ESA WorldCover 2021, six tiles | Built-up, cropland, grassland, forest, and each grid cell's dust transportable fraction | ESA | CC BY 4.0 | `make inputs` |
| Global Shipping Traffic Density, 2015-2021 | Ship surrogates, one per vessel class: commercial, passenger and fishing (P8) | World Bank and IMF | CC BY 4.0 | `make inputs` |
| Maritime Boundaries v12 | Korean EEZ | Marine Regions | CC BY 4.0 | `make inputs` |
| Natural Earth admin 0, 1:10m | Foreign land mask | Natural Earth | Public domain | `make inputs` |
| Transportable fractions of fugitive dust by land cover | Fugitive dust that reaches InMAP (P21 (fugitive-dust-transport-fraction)): barren and water 0.97, crops 0.85, grasses 0.70, urban 0.40, scrub and sparse vegetation 0.30, forest 0.05 | Cowherd and Pace (2002), as tabulated by Countess (2003), EPA Emission Inventory Conference (https://gaftp.epa.gov/Air/nei/ei_conference/EI12/fugdust/countess.pdf), and applied to all fugitive dust by EPA's 2022v1 modeling platform (https://gaftp.epa.gov/Air/emismod/2022/v1/reports/nonpoint/2022v1_AnthroDust_Summary_12112024.pdf, SHA-256 347183a79873763c8f4c224f38261724a1ad9411deb721080a1c01c32c2408a8) | Published values, cited | Not fetched. In the code (`spatial/surrogates.py`: `DUST_TRANSPORT_FRACTION`) |
| Global Power Plant Database v1.3.0 | Power-plant locations and capacities | WRI | CC BY 4.0 | `make inputs` |
| Coal-plant stack parameters | Stack height, diameter, exit temperature and velocity of coal plants | CREA (2021), *Time for a Check Up: The Health and Economic Cost of Coal Dependence in South Korea's Power Mix*, appendix 2, Table A2 (PDF pp. 27-29, https://energyandcleanair.org/wp/wp-content/uploads/2021/04/HIA_South-Korea_April-2021.pdf, SHA-256 `54531ccbc9d1a028125f531ea2dfa44d31f8836bd136fd49be5d84e822b6ceb1`). CREA imputed some stack values from similar plants (appendix 1, PDF p. 24) | Unknown (no license stated) | Only the medians are packaged (`gcam_kaist_point_facilities.csv`, `gcam_kaist_stack_defaults.csv`). The transcribed table is `kepco_stack_properties.csv` in nzk-emissions-kepco (SHA-256 `24c2e655402cd724e5aa87c743e4a8ddaaab83ee48c082a0b098c1b26a8fc887`) |
| US EPA default stack parameters by source category | `gcam_kaist_stack_defaults.csv`: the cement, refinery, oil and biomass defaults, as US proxies (P13 (stack-parameters)) | US EPA, 2016v1 emissions modeling platform, ancillary data `ge_dat_for_2016v1_other_31oct2019.zip` (https://gaftp.epa.gov/Air/emismod/2016/v1/ancillary_data/ge_dat_for_2016v1_other_31oct2019.zip), member `ge_dat/point/pstk_13nov2018_v1.txt` (SHA-256 `3164ae32d40591a05ca58ab4e553a8c31daa48412d0c8e6524b148d0ce567f42`), SCCs 30500623, 30600201, 10100401 and 10101201 | US government work, public domain | Not fetched. Four rows copied by hand |
| Gas-plant stack parameters | `gcam_kaist_stack_defaults.csv`: the `power_gas` default (P13) | Greenpeace East Asia (2026, April), 허가된 오염의 대가, 보이지 않는 청구서: 용인 LNG 발전소 PM2.5 건강피해 분석과 환경영향평가의 한계, Appendix 2.2, Table 11 (the planned Yongin LNG cluster, from its environmental impact assessment) | © 2026 Greenpeace East Asia, all rights reserved. Four numbers cited | Not fetched. The URL and SHA-256 of the report are not yet recorded |
| Integrated-steelworks stack parameters | `gcam_kaist_stack_defaults.csv`: the `steel_integrated` default (P13) | Park, M. et al. (2023), Evaluation of the emission inventory for large point emission sources in South Korea by applying measured data from the NASA/NIER KORUS-AQ aircraft field campaign, Elementa 11: 00105, https://doi.org/10.1525/elementa.2022.00105, supplement Table S3 (Hyundai Steel Dangjin, site average from CAPSS 2016) | CC BY 4.0 | Not fetched. Four numbers copied by hand |
| Goseong Green Power's site | `gcam_kaist_point_facilities.csv` row `named_goseong_green_power` (P11 (facility-list)) | OpenStreetMap way 1085668265, found by a Nominatim search (2026-12-11). Its stack values are CREA (2021) Table A2's Goseong Hi units 1-2 (see the coal-plant row) | ODbL 1.0, © OpenStreetMap contributors | Not fetched. Copied in `spatial/facilities.py` (`ADDED_POWER_PLANTS`) |
| Road traffic by road class | Road surrogate weights: average daily traffic on expressways (52,888), national roads (13,071) and provincial roads (5,910), rounded, and the vehicle shares on those three road types (cars, trucks and buses). The other road classes are assumptions | MOLIT, Road Traffic Volume Statistical Yearbook (도로 교통량 통계연보), 2025 survey, index.go.kr indicator 1212, table 121202 (https://www.index.go.kr/unify/idx-info.do?idxCd=1212, page updated 2026-05-13) | Published facts, cited (Copyright Act Arts. 2(1) and 24-2) | Packaged (`gcam_kaist_road_class_weights.csv`) |
| BC and OC fractions of PM2.5 for biomass combustion | Non-CO2 files: BC and OC on biomass power, industry and commercial buildings in 2021 (N23 (biomass-bc-oc-shares-of-pm25)) | BC: EMEP/EEA air pollutant emission inventory guidebook 2023 (https://www.eea.europa.eu/publications/emep-eea-guidebook-2023), 1.A.1 Table 3-8, 1.A.2 Table 3-5 and 1.A.4 Table 3-10. OC: US EPA SPECIATE 5.4 (https://www.epa.gov/air-emissions-modeling/speciate), profile 91114 | EEA: CC BY, per the EEA legal notice, acknowledging the EEA. SPECIATE: public domain | Not fetched. The values are packaged by hand (`gcam_kaist_nonco2_pm25_fractions.csv`) |
| KEPCO emission factors | Power factors, with `--power-factors kepco` | KEPCO's generation subsidiaries' CEMS data | Carried by nzk-emissions-kepco | Installing the plug-in |

## Notes on fetching

- **One checksum always differs, harmlessly.** The Marine Regions EEZ reply embeds a timestamp
  (the shapes are unchanged). Any other "checksum differs" means a publisher changed a file, and
  results may not match.
- **Why the OpenStreetMap extract is mirrored.** Geofabrik serves only the latest extract, so
  the pinned one comes from the `inputs-v1` release. `make inputs INPUTS_URL=<folder>` takes it
  from a local copy instead. `make release-inputs` stages it for upload. Upload only with the
  project owner's agreement.
- **CAPSS editions differ in coverage.** 1999-2014 leave out fugitive dust and biomass burning.
  PM2.5 starts in 2011 and BC in 2014, so the editions from 2015 onward are the first with all
  nine species and every source. The 2016-2019 recalculations use a revised method, and 2015 was
  not recalculated.
- **What never goes on a release:** GCAM-KAIST's scenarios and anything shared under a data
  request. They are recorded by checksum only.
- **The facility table** is rebuilt from GPPD and OpenStreetMap by `make facilities-check`. A
  few OpenStreetMap Nominatim searches were used once to find element IDs. The build never calls
  Nominatim.

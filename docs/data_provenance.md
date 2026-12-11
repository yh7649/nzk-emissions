Interim text, to be rewritten by the project owner.

# Data provenance: every external source

Every downloaded file is recorded with its URL and SHA-256 in a packaged table. `make inputs`
refuses a CAPSS file or OpenStreetMap extract whose checksum differs from the record, and
reports any map layer that differs. Downloads go to `data/raw/`. You can delete it at any time,
since everything in it can be fetched again.

| Data | What it is used for | From | License | How it is fetched |
|---|---|---|---|---|
| GCAM-KAIST scenarios (`ref`, `nz`) | Activity of every technology | KAIST, through APHIAM | KAIST's model output, not distributed | APHIAM's `make activity`, or `--scenarios` here |
| GCAM-KAIST's own non-CO2 emissions | Non-CO2 files and gap-fill rates | The same scenario databases (BaseX) | As above | `make gcam-emissions` |
| CAPSS 2021 and 2015, by district, category and fuel | Factor calibration (2021), out-of-sample test (2015), district shares | NAIR, air.go.kr | A state agency's published work (Copyright Act Art. 24-2(1)). Cite NAIR and the inventory year. Not redistributed. Only derived values are packaged. The pages carry no KOGL mark, and NAIR's copyright policy (https://www.air.go.kr/contents/view.do?contentsId=24&menuId=76) asks users to consult NAIR before using unmarked material. Not yet done | `make inputs` (`gcam_kaist_input_files.csv`) |
| CAPSS editions 1999-2023 | Non-CO2 files, one edition per calibration year | NAIR, air.go.kr | As CAPSS 2021 | `make capss-editions` (`capss_editions.csv`) |
| OpenStreetMap extract for South Korea (2026-10-26) | Roads, rail, industrial land, aerodromes, fuel stations, facility polygons | Geofabrik, mirrored on this repository's `inputs-v1` release | ODbL 1.0, © OpenStreetMap contributors | `make inputs`, from the release |
| District (시군구) boundaries, 2021-10-01 | Districts | admdongkor, from Statistics Korea SGIS | CC BY 4.0 and KOGL Type 1 | `make inputs` (`gcam_kaist_spatial_sources.csv`) |
| WorldPop 2020, 100 m, constrained | Population surrogate | WorldPop | CC BY 4.0 | `make inputs` |
| ESA WorldCover 2021, six tiles | Built-up, cropland, grassland, forest | ESA | CC BY 4.0 | `make inputs` |
| Global Shipping Traffic Density, 2015-2021 | Ship surrogate | World Bank and IMF | CC BY 4.0 | `make inputs` |
| Maritime Boundaries v12 | Korean EEZ | Marine Regions | CC BY 4.0 | `make inputs` |
| Natural Earth admin 0, 1:10m | Foreign land mask | Natural Earth | Public domain | `make inputs` |
| Global Power Plant Database v1.3.0 | Power-plant locations and capacities | WRI | CC BY 4.0 | `make inputs` |
| Coal-plant stack parameters | Stack height, diameter, exit temperature and velocity of coal plants | CREA (2021), *Time for a Check Up: The Health and Economic Cost of Coal Dependence in South Korea's Power Mix*, appendix 2, Table A2 (PDF pp. 27-29, https://energyandcleanair.org/wp/wp-content/uploads/2021/04/HIA_South-Korea_April-2021.pdf, SHA-256 `54531ccbc9d1a028125f531ea2dfa44d31f8836bd136fd49be5d84e822b6ceb1`). CREA imputed some stack values from similar plants (appendix 1, PDF p. 24) | Unknown (no license stated) | Only the medians are packaged (`gcam_kaist_point_facilities.csv`, `gcam_kaist_stack_defaults.csv`). The transcribed table is `kepco_stack_properties.csv` in nzk-emissions-kepco (SHA-256 `24c2e655402cd724e5aa87c743e4a8ddaaab83ee48c082a0b098c1b26a8fc887`) |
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

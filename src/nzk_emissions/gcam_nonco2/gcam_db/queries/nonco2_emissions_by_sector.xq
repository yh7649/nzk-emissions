(:
  Extract GCAM-KAIST's own non-CO2 emissions for every sector-bearing element (supplysector,
  AgSupplySector, pass-through-sector, energy-final-demand, resource extraction) in
  a GCAM-KAIST scenario database, at the technology/pollutant/year grain.

  This reads a BaseX-indexed scenario database rather than a flat XML/zip archive.
  nonco2_by_sector.py (`make gcam-emissions`) runs it for the non-CO2 file build and the
  factor build's comparisons; APHIAM reads scenarios for the emissions bundle.

  Setup (one-time): register a scenario export in BaseX's DBPATH, e.g.
    ln -s "/path/to/BaseX Databases/nz"  $(basex -c "XQUERY db:system()" | ...)/nz
  or copy/create it directly with `CREATE DB nz <path-to-xml>`. `basex -c "LIST"`
  confirms what is registered.

  Run (one invocation per scenario database):
    basex -b scenario-label=nz  nonco2_emissions_by_sector.xq > nz_nonco2_by_sector.csv
    basex -b scenario-label=ref nonco2_emissions_by_sector.xq > ref_nonco2_by_sector.csv

  Optionally restrict to specific model years with -b years=2015,2021 (comma-separated,
  no spaces; empty/unset means every year present in the database).

  Output columns:
    scenario, region, sector_type, sector, subsector_type, subsector,
    technology_type, technology, gcam_pollutant, year, gcam_emissions,
    gcam_emissions_unit

  Notes:
  - Units are native (mostly Tg, some Gg for F-gases/SF6, and MTC for CO2_FUG --
    fugitive CO2 tracked under a Non-CO2 element, a different physical quantity from
    the species-mass units and NOT comparable to them without care).
  - `sector_type = "resource"` rows are fugitive emissions from resource extraction
    (e.g. coal-mining CH4), not supplysector output -- kept distinct on purpose.
  - These are GCAM-KAIST's own emissions, used by the non-CO2 file build and as a comparison
    in the factor build. They are not this package's activity-times-factor emissions.
:)

declare variable $region-name external := 'South Korea';
declare variable $scenario-label external;
declare variable $years external := '';

declare function local:nearest-name($node as node(), $elements as xs:string*) as xs:string {
  let $anc := ($node/ancestor::*[local-name() = $elements])[last()]
  return if (exists($anc)) then string($anc/@name) else ''
};
declare function local:nearest-type($node as node(), $elements as xs:string*) as xs:string {
  let $anc := ($node/ancestor::*[local-name() = $elements])[last()]
  return if (exists($anc)) then local-name($anc) else ''
};

let $sector-elements := ('supplysector', 'AgSupplySector', 'pass-through-sector', 'energy-final-demand', 'resource')
let $subsector-elements := ('subsector', 'AgSupplySubsector', 'tranSubsector', 'nesting-subsector',
                         'subresource', 'reserve-subresource', 'sub-renewable-resource')
let $tech-elements := ('technology', 'AgProductionTechnology', 'tranTechnology', 'pass-through-technology',
                    'UnmanagedLandTechnology', 'intermittent-technology', 'resource-reserve-technology')
let $year-filter := if ($years = '') then () else tokenize($years, ',')
let $header := 'scenario,region,sector_type,sector,subsector_type,subsector,technology_type,technology,gcam_pollutant,year,gcam_emissions,gcam_emissions_unit'
let $rows :=
  for $e in collection($scenario-label)//region[@name = $region-name]//Non-CO2/emissions
  let $year := if ($e/@year) then string($e/@year) else string($e/@vintage)
  where empty($year-filter) or $year = $year-filter
  let $pollutant := string($e/../@name)
  let $unit := string($e/@unit)
  let $value := string($e)
  let $sector := local:nearest-name($e, $sector-elements)
  let $sector-type := local:nearest-type($e, $sector-elements)
  let $subsector := local:nearest-name($e, $subsector-elements)
  let $subsector-type := local:nearest-type($e, $subsector-elements)
  let $technology := local:nearest-name($e, $tech-elements)
  let $technology-type := local:nearest-type($e, $tech-elements)
  return string-join((
    $scenario-label, $region-name, $sector-type, $sector, $subsector-type, $subsector,
    $technology-type, $technology, $pollutant, $year, $value, $unit
  ) ! replace(., ',', ';'), ',')
return string-join(($header, $rows), '
')

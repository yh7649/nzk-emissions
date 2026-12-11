"""Reads a GCAM configuration for the files it loads, in order, and the non-CO2 files' version.

The non-CO2 files must load after every global non-CO2 file that sets Korean values
(``MUST_LOAD_BEFORE``), files a batch file adds included. ``loaded_versions`` hashes the non-CO2
files the run loaded as the build hashes them and names their version.

Reads: a GCAM configuration file and its batch file (``--config``, from the GCAM run), the
non-CO2 files it names, and ``gcam_kaist_nonco2_versions.csv`` (packaged, ``reference/``, through
``versions``).
Writes: nothing. It returns the load order and loaded versions to ``cli``, which writes them as
``load_order.csv`` and ``loaded_versions.csv``.
Decisions: none
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
import re
import sys
import xml.etree.ElementTree as ET

import pandas as pd

from nzk_emissions.gcam_nonco2.run_check.read import CheckError
from nzk_emissions.gcam_nonco2.settings import (
    CORE_XML,
    DEFAULT_VARIANT,
    EXTENSION_XML,
    VARIANTS,
    variant_file,
    variant_of,
)
from nzk_emissions.gcam_nonco2.versions import body_sha256, load_versions

# Files whose Korean non-CO2 values the non-CO2 files must override, so they must load first.
MUST_LOAD_BEFORE = (
    r"all_energy_emissions\.xml",
    r"all_unmgd_emissions\.xml",
    r"all_aglu_emissions.*\.xml",
    r"all_protected_unmgd_emissions\.xml",
    r"emission_factor_controls\.xml",
    r"ssp\w*_emissions_factors\w*\.xml",
)
SSP_EF_PATHWAY_FILES = re.compile(r"ssp\w*_emissions_factors\w*\.xml")
ORDER_COLUMNS = [
    "global_file",
    "position",
    "source",
    "nonco2_file",
    "nonco2_file_position",
    "nonco2_file_loads_after",
    "ssp_ef_pathway_files",
]


@dataclass
class Configuration:
    """The files a GCAM configuration loads, in order, batch files included."""

    path: Path
    files: pd.DataFrame  # position, name, path (as written), resolved, source
    batch_mode: bool
    batch_file: str | None
    batch_error: str | None


def _pure(text: str) -> PurePath:
    """A configuration path as written: Windows (backslashes) or POSIX."""
    return PureWindowsPath(text) if "\\" in text else PurePosixPath(text)


def _resolve(text: str, base_dir: Path) -> Path | None:
    """Where a configuration path points from the folder GCAM ran in, or None if not here."""
    pure = _pure(text)
    if not pure.parts:
        return None
    if isinstance(pure, PureWindowsPath):
        if pure.drive or pure.root:
            return Path(text) if os.name == "nt" else None
        local = Path(*pure.parts)
    else:
        local = Path(pure)
    return Path(os.path.normpath(local if local.is_absolute() else base_dir / local))


def _parse(path: Path, what: str) -> ET.Element:
    """An XML file's root element, or a CheckError that names the file."""
    try:
        return ET.parse(path).getroot()
    except (ET.ParseError, OSError) as error:
        raise CheckError(f"cannot read the {what} {path}: {error}") from error


def read_configuration(config: Path, *, gcam_dir: Path | None = None) -> Configuration:
    """Every file a GCAM configuration loads, in load order.

    Relative paths resolve from ``gcam_dir``, the folder GCAM ran in (default: the
    configuration's folder). With ``BatchMode`` 1, GCAM adds each batch ``FileSet`` after the
    configuration's ``ScenarioComponents``. They are listed after them, in the batch file's
    order, so a global file a batch adds counts as loading after the non-CO2 files.
    """
    root = _parse(config, "configuration")
    components = root.find("ScenarioComponents")
    if components is None:
        raise CheckError(f"{config} has no ScenarioComponents")
    base_dir = gcam_dir or config.parent
    entries = [((v.text or "").strip(), "configuration") for v in components.findall("Value")]
    batch_mode = (root.findtext("Bools/Value[@name='BatchMode']") or "").strip() == "1"
    batch_text = (root.findtext("Files/Value[@name='BatchFileName']") or "").strip() or None
    batch_error = None
    if batch_mode:
        batch_path = _resolve(batch_text, base_dir) if batch_text else None
        if batch_text is None:
            batch_error = "BatchMode is 1 but the configuration names no BatchFileName"
        elif batch_path is None or not batch_path.is_file():
            batch_error = (
                f"BatchMode is 1 and the batch file {batch_text} is not under {base_dir}: "
                "pass --gcam-dir, the folder GCAM ran in"
            )
        else:
            batch = _parse(batch_path, "batch file")
            for component_set in batch.iter("ComponentSet"):
                for file_set in component_set.findall("FileSet"):
                    source = f"batch {component_set.get('name', '')}/{file_set.get('name', '')}"
                    entries.extend(
                        ((v.text or "").strip(), source) for v in file_set.findall("Value")
                    )
    rows = []
    for position, (text, source) in enumerate(entries):
        resolved = _resolve(text, base_dir) if text else None
        rows.append(
            {
                "position": position,
                "name": _pure(text).name if text else "",
                "path": text,
                "resolved": str(resolved) if resolved is not None else "",
                "source": source,
            }
        )
    files = pd.DataFrame(rows, columns=["position", "name", "path", "resolved", "source"])
    return Configuration(config, files, batch_mode, batch_text, batch_error)


def nonco2_files(variant: str = DEFAULT_VARIANT) -> tuple[str, str]:
    """A variant's two file names: the core file and the PM file."""
    return variant_file(CORE_XML, variant), variant_file(EXTENSION_XML, variant)


def config_variant(configuration: Configuration) -> str | None:
    """The variant whose non-CO2 files the configuration loads, or None when it loads neither.

    Loading files of both variants is refused, since the tables to compare are then unclear:
    the later file wins entry by entry, so a run that loads both pairs carries whichever loads
    last, and one variant's core file with the other's PM file mixes the two.
    """
    names = set(configuration.files["name"])
    found = sorted(v for v in VARIANTS if names & set(nonco2_files(v)))
    if len(found) > 1:
        raise CheckError(
            f"{configuration.path} loads non-CO2 files of the variants {found}; load one variant's"
        )
    return found[0] if found else None


def resolve_variant(variant: str | None, configuration: Configuration | None) -> str:
    """The variant to check: the one the configuration loads, which ``variant`` must agree with.

    Without a configuration, or one that loads no non-CO2 file, ``variant`` or the default.
    """
    if variant is not None:
        variant_of(variant)
    loaded = config_variant(configuration) if configuration is not None else None
    if variant is not None and loaded is not None and variant != loaded:
        raise CheckError(
            f"the configuration loads the {loaded} non-CO2 files "
            f"({', '.join(nonco2_files(loaded))}), "
            f"not {variant}: drop --power-factors or pass --power-factors {loaded}"
        )
    if variant is not None:
        chosen, source = variant, "--power-factors"
    elif loaded is not None:
        chosen, source = loaded, "the file names the configuration loads"
    else:
        chosen, source = DEFAULT_VARIANT, "POWER_FACTORS in config/constants.py"
    print(f"power factors: {chosen}, from {source}.", file=sys.stderr)
    return chosen


def _configuration(config: Path | Configuration, gcam_dir: Path | None = None) -> Configuration:
    """A configuration as given, or read from its path."""
    if isinstance(config, Configuration):
        return config
    return read_configuration(config, gcam_dir=gcam_dir)


def load_order(
    config: Path | Configuration,
    *,
    gcam_dir: Path | None = None,
    variant: str | None = None,
) -> pd.DataFrame:
    """Where the non-CO2 files sit in a GCAM configuration, against the files they must follow.

    The non-CO2 files are those of ``variant``, by default the variant the configuration loads.
    """
    configuration = _configuration(config, gcam_dir)
    variant = resolve_variant(variant, configuration)
    names = configuration.files["name"].tolist()
    sources = configuration.files["source"].tolist()
    positions = {
        name: [i for i, p in enumerate(names) if p == name] for name in nonco2_files(variant)
    }
    rows = []
    for index, name in enumerate(names):
        pattern = next((p for p in MUST_LOAD_BEFORE if re.fullmatch(p, name)), None)
        if pattern is None:
            continue
        for nonco2_file, places in positions.items():
            rows.append(
                {
                    "global_file": name,
                    "position": index,
                    "source": sources[index],
                    "nonco2_file": nonco2_file,
                    "nonco2_file_position": places[-1] if places else None,
                    "nonco2_file_loads_after": bool(places) and places[-1] > index,
                    "ssp_ef_pathway_files": bool(SSP_EF_PATHWAY_FILES.fullmatch(name)),
                }
            )
    for nonco2_file, places in positions.items():
        if not places:
            rows.append(
                {
                    "global_file": "",
                    "position": None,
                    "source": "",
                    "nonco2_file": nonco2_file,
                    "nonco2_file_position": None,
                    "nonco2_file_loads_after": False,
                    "ssp_ef_pathway_files": False,
                }
            )
    return pd.DataFrame(rows, columns=ORDER_COLUMNS)


def file_body(path: Path) -> str:
    """A non-CO2 file's body, everything after its header comment, as the build hashes it."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    start = text.find("<!--")
    end = text.find("-->\n", start) if start >= 0 else -1
    if end < 0:
        raise CheckError(f"{path} has no header comment: not a file the non-CO2 file build wrote")
    return text[end + len("-->\n") :]


def loaded_versions(
    configuration: Configuration,
    metadata: dict,
    *,
    nonco2_dir: Path | None = None,
    versions: pd.DataFrame | None = None,
    variant: str | None = None,
) -> pd.DataFrame:
    """Which version of each non-CO2 file the run loaded, and the version the check compares with.

    The loaded files are found from the configuration and hashed the way the build hashes them
    (the body after the header comment). ``loaded_version`` names the row of
    ``gcam_kaist_nonco2_versions.csv`` with that body among the rows of the file's variant (by
    default the variant the configuration loads), ``compared_version`` the version of the
    tables in ``--nonco2-dir``. A body recorded only under the other variant is named with that
    variant in brackets. ``status``: ``same``, ``different`` or ``not_found`` (the file the
    configuration names is not here, so the version cannot be confirmed).
    """
    versions = load_versions() if versions is None else versions
    variant = resolve_variant(variant, configuration)
    compared = metadata.get("version") or {}
    files = configuration.files
    rows = []
    core, pm = nonco2_files(variant)
    for name, column in ((core, "core_sha256"), (pm, "extension_sha256")):
        named = files.loc[files["name"] == name]
        if named.empty:
            continue  # not loaded. load_order reports a missing core file
        entry = named.iloc[-1]
        expected = compared.get(column)
        if expected is None and nonco2_dir is not None and (nonco2_dir / name).is_file():
            expected = body_sha256(file_body(nonco2_dir / name))
        row = {
            "file": name,
            "variant": variant,
            "path": entry["path"],
            "resolved": entry["resolved"],
            "compared_version": compared.get("version"),
            "compared_sha256": expected,
            "loaded_version": None,
            "loaded_sha256": None,
        }
        resolved = Path(entry["resolved"]) if entry["resolved"] else None
        if resolved is None or not resolved.is_file():
            row["status"] = "not_found"
        else:
            digest = body_sha256(file_body(resolved))
            match = versions.loc[versions[column] == digest]
            own = match.loc[match["variant"] == variant]
            row["loaded_sha256"] = digest
            if not own.empty:
                row["loaded_version"] = own.iloc[-1]["version"]
            elif not match.empty:
                other = match.iloc[-1]
                row["loaded_version"] = f"{other['version']} ({other['variant']})"
            else:
                row["loaded_version"] = "unrecorded"
            row["status"] = "same" if digest == expected else "different"
        rows.append(row)
    return pd.DataFrame(
        rows,
        columns=[
            "file",
            "variant",
            "path",
            "resolved",
            "compared_version",
            "compared_sha256",
            "loaded_version",
            "loaded_sha256",
            "status",
        ],
    )

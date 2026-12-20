# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT

"""
Shared helper functions used across the workflow scripts.

Covers Snakemake integration (logging setup, scenario configuration,
`mock_snakemake` for running scripts outside the workflow, run-specific
resource paths), loading of costs, cutouts and snapshot definitions, network
utilities such as renaming components and aggregating capacities and costs,
and small conveniences for downloading data and retrying flaky calls.
"""

import atexit
import contextlib
import copy
import logging
import os
import re
import time
from collections.abc import Callable, Iterator
from functools import lru_cache, partial, wraps
from itertools import takewhile
from operator import attrgetter
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Literal

import atlite
import fiona
import geopandas as gpd
import numpy as np
import pandas as pd
import pypsa
import pytz
import xarray as xr
import yaml
from dask.distributed import Client, LocalCluster
from shapely.geometry import LineString, MultiPolygon, Polygon
from snakemake.utils import update_config

from scripts.lib.validation.config import migrate_deprecated_keys
from scripts.lib.validation.config.data import VersionsSchema

logger = logging.getLogger(__name__)

REGION_COLS = ["geometry", "name", "x", "y", "country"]


def strip_if_str(value: Any) -> Any:
    """Return stripped strings while leaving other values unchanged."""

    return value.strip() if isinstance(value, str) else value


def area(gdf: gpd.GeoDataFrame) -> pd.Series:
    """Return the area of GeoDataFrame geometries in square kilometres."""
    return gdf.to_crs(epsg=3035).area.div(1e6)


def concat_gdf(
    gdf_list: list[gpd.GeoDataFrame], crs: str = "EPSG:4326"
) -> gpd.GeoDataFrame:
    """Concatenate GeoDataFrames sharing a common coordinate reference system."""
    return gpd.GeoDataFrame(pd.concat(gdf_list), crs=crs)


def load_bus_regions(onshore_path: str, offshore_path: str) -> gpd.GeoDataFrame:
    """Load on- and offshore bus regions and dissolve them by bus name."""
    offshore_bus_regions = gpd.read_file(offshore_path)
    onshore_bus_regions = gpd.read_file(onshore_path)
    bus_regions = concat_gdf([offshore_bus_regions, onshore_bus_regions])
    return bus_regions.dissolve(by="name", aggfunc="sum")


def create_linestring(row: dict) -> LineString:
    """Create a LineString from a row with OSM-style lon/lat coordinate dicts."""
    coords = [(coord["lon"], coord["lat"]) for coord in row["geometry"]]
    return LineString(coords)


def determine_cutout_xXyY(cutout_name: str) -> list[float]:
    """
    Determine the full extent of a cutout.

    Since the coordinates of the cutout data are given as the
    center of the grid cells, the extent of the cutout is
    calculated by adding/subtracting half of the grid cell size.

    Parameters
    ----------
    cutout_name : str
        Path to the cutout.

    Returns
    -------
    A list of extent coordinates in the order [x, X, y, Y].
    """
    cutout = load_cutout(cutout_name)
    assert cutout.crs.to_epsg() == 4326
    x, X, y, Y = cutout.extent
    dx, dy = cutout.dx, cutout.dy
    return [x - dx / 2.0, X + dx / 2.0, y - dy / 2.0, Y + dy / 2.0]


def sanitize_busmap(busmap: pd.Series) -> pd.Series:
    """Ensure busmap labels are stripped of surrounding whitespace."""

    series = busmap.map(strip_if_str)
    if series.name is None:
        series.name = "busmap"
    series.index.name = "name"
    return series


def rename_network_component(
    network: pypsa.Network, component: str, rename_map: pd.Series
) -> None:
    """
    Rename a PyPSA component across static and dynamic tables in-place.

    Parameters
    ----------
    network : pypsa.Network
        Network instance whose component entries should be renamed.
    component : str
        Component name as used by PyPSA (e.g. ``"Generator"``, ``"Link"``).
    rename_map : pandas.Series
        Series mapping existing component names (index) to their new names (values).

    Raises
    ------
    KeyError
        If the component is not present on the network or any of the keys to
        rename are missing from the static table.
    ValueError
        If duplicate source or target names are detected, or if a target name
        collides with an unrenamed entry.
    """

    if component not in network.component_attrs:
        raise KeyError(f"Component '{component}' not found on network")

    if rename_map.empty:
        return

    rename_map = rename_map.dropna()
    if rename_map.empty:
        return

    if pd.Index(rename_map.index).has_duplicates:
        raise ValueError("Duplicate component names in rename_map index")

    if pd.Index(rename_map.values).has_duplicates:
        raise ValueError("Duplicate target names in rename_map values")

    static_table = network.static(component)

    missing = pd.Index(rename_map.index).difference(static_table.index)
    if not missing.empty:
        missing_text = ", ".join(str(name) for name in missing)
        raise KeyError(
            f"Cannot rename {component} entries; missing keys: {missing_text}"
        )

    existing = static_table.index.difference(rename_map.index)
    conflicts = existing.intersection(pd.Index(rename_map.values))
    if not conflicts.empty:
        conflict_text = ", ".join(str(name) for name in conflicts)
        raise ValueError(
            f"Renaming {component} entries would collide with existing names: {conflict_text}"
        )

    mapping = rename_map.to_dict()

    static_table.rename(index=mapping, inplace=True)

    for dynamic_table in network.dynamic(component).values():
        if isinstance(dynamic_table, pd.DataFrame):
            dynamic_table.rename(columns=mapping, inplace=True)
        elif isinstance(dynamic_table, pd.Series):
            dynamic_table.rename(index=mapping, inplace=True)


def get_temporal_resolution(temporal: dict) -> tuple[str, int | str] | None:
    """
    Return the active temporal aggregation as ``(method, value)`` or ``None``.

    The value is a pandas offset for averaging, an NcM string for chunking,
    and an integer for segmentation or representative snapshots.
    """
    active = {
        method: temporal[method]
        for method in ("averaging", "segmentation", "representative", "chunking")
        if temporal.get(method)
    }
    if not active:
        return None
    ((method, value),) = active.items()
    if method in ("averaging", "chunking"):
        return method, value
    return method, int(value)


def load_run_scenarios(scenario_config: dict, path: Path) -> dict:
    """Load scenario overrides and expand the optional cluster-count sweep."""
    scenarios = yaml.safe_load(path.read_text()) or {}
    for overrides in scenarios.values():
        migrate_deprecated_keys(overrides)

    counts = scenario_config.get("cluster_counts", [])
    if not counts:
        return scenarios

    expanded = {}
    for name, overrides in scenarios.items():
        for count in counts:
            variant = copy.deepcopy(overrides)
            update_config(
                variant, {"clustering": {"cluster_network": {"n_clusters": count}}}
            )
            expanded[f"{name}__c{count}"] = variant
    return expanded


def get_scenarios(run: dict) -> dict:
    scenario_config = run.get("scenarios", {})
    if run["name"] and scenario_config.get("enable"):
        fn = Path(scenario_config["file"])
        if fn.exists():
            scenarios = load_run_scenarios(scenario_config, fn)
            if run["name"] == "all":
                run["name"] = list(scenarios.keys())
            return scenarios
    return {}


def get_rdir(run: dict) -> str:
    scenario_config = run.get("scenarios", {})
    if run["name"] and scenario_config.get("enable"):
        RDIR = "{run}/"
    elif run["name"]:
        RDIR = run["name"] + "/"
    else:
        RDIR = ""

    prefix = run.get("prefix", "")
    if prefix:
        RDIR = f"{prefix}/{RDIR}"

    return RDIR


def get_run_path(
    fn: str,
    dir: str,
    rdir: str,
    shared_resources: str | bool,
    exclude_from_shared: list[str],
) -> str:
    """
    Dynamically provide paths based on shared resources and filename.

    Use this function for snakemake rule inputs or outputs that should be
    optionally shared across runs or created individually for each run.

    Parameters
    ----------
    fn : str
        The filename for the path to be generated.
    dir : str
        The base directory.
    rdir : str
        Relative directory for non-shared resources.
    shared_resources : str or bool
        Specifies which resources should be shared.
        - If string is "base", special handling for shared "base" resources (see notes).
        - If random string other than "base", this folder is used instead of the `rdir` keyword.
        - If boolean, directly specifies if the resource is shared.
    exclude_from_shared: list
        List of filenames to exclude from shared resources. Only relevant if shared_resources is "base".

    Returns
    -------
    str
        Full path where the resource should be stored.

    Notes
    -----
    Special case for "base" allows no wildcards other than "technology", "year"
    and "scope" and excludes filenames starting with "networks/elec" or
    "add_electricity". All other resources are shared.
    """
    if shared_resources == "base":
        pattern = r"\{([^{}]+)\}"
        existing_wildcards = set(re.findall(pattern, fn))
        irrelevant_wildcards = {"technology", "year", "scope", "kind"}
        no_relevant_wildcards = not existing_wildcards - irrelevant_wildcards
        not_shared_rule = (
            not fn.endswith("elec.nc")
            and not fn.startswith("add_electricity")
            and not any(fn.startswith(ex) for ex in exclude_from_shared)
        )
        is_shared = no_relevant_wildcards and not_shared_rule
        shared_files = (
            "networks/clustered.nc",
            "networks/simplified.nc",
            "onshore_regions.geojson",
            "offshore_regions.geojson",
            "onshore_regions_simplified.geojson",
            "offshore_regions_simplified.geojson",
            "busmap_simplify_network.csv",
            "busmap_cluster_network.csv",
            "busmap.csv",
            "linemap_cluster_network.csv",
            "availability_matrix_",
            "determine_availability_matrix_",
            "solar_thermal",
        )
        if any(prefix in fn for prefix in shared_files) or is_shared:
            is_shared = True
        rdir = "" if is_shared else rdir
    elif isinstance(shared_resources, str):
        rdir = shared_resources + "/"
    elif isinstance(shared_resources, bool):
        rdir = "" if shared_resources else rdir
    else:
        raise ValueError(
            "shared_resources must be a boolean, str, or 'base' for special handling."
        )

    return f"{dir}{rdir}{fn}"


def path_provider(
    dir: str,
    rdir: str,
    shared_resources: str | bool,
    exclude_from_shared: list[str],
) -> Callable[[str], str]:
    """
    Returns a partial function that dynamically provides paths based on shared
    resources and the filename.

    Returns
    -------
    partial function
        A partial function that takes a filename as input and
        returns the path to the file based on the shared_resources parameter.
    """
    return partial(
        get_run_path,
        dir=dir,
        rdir=rdir,
        shared_resources=shared_resources,
        exclude_from_shared=exclude_from_shared,
    )


def script_path_provider(project_dir: Path) -> Callable[[str], Path]:
    """
    Returns a function that provides the full path to a script given its name.

    Parameters
    ----------
    project_dir : Path
        The root directory of the project (where the script directory is located).

    Returns
    -------
    Callable[[str], Path]
        A function that takes a script name as input and returns the full path to the script.
    """

    def _get_script_path(script: str) -> Path:
        return Path("file://") / project_dir / "scripts" / script

    return _get_script_path


def get_shadow(run: dict) -> str | None:
    """
    Returns 'shallow' or None depending on the user setting.
    """
    shadow_config = run.get("use_shadow_directory", True)
    if shadow_config:
        return "shallow"
    return None


def get_opt(opts, expr, flags=None):
    """
    Return the first option matching the regular expression.

    The regular expression is case-insensitive by default.
    """
    if flags is None:
        flags = re.IGNORECASE
    for o in opts:
        match = re.match(expr, o, flags=flags)
        if match:
            return match.group(0)
    return None


def find_opt(opts, expr):
    """
    Return if available the float after the expression.
    """
    for o in opts:
        if expr in o:
            m = re.findall(r"m?\d+(?:[\.p]\d+)?", o)
            if len(m) > 0:
                return True, float(m[-1].replace("p", ".").replace("m", "-"))
            else:
                return True, None
    return False, None


def parse_time_chunking_resolution(resolution):
    """
    Parse temporal chunking settings of the form ``12c24``.

    The first number is the number of chunks selected per year and the second
    number is the number of consecutive snapshots per chunk.
    """
    if not isinstance(resolution, str):
        return None

    match = re.fullmatch(r"(\d+)c(\d+)", resolution.lower())
    if match is None:
        return None

    chunks, chunk_length = map(int, match.groups())
    if chunks < 1 or chunk_length < 1:
        raise ValueError(
            f"Invalid temporal chunking resolution {resolution!r}: "
            "number of chunks and chunk length must be positive."
        )

    return chunks, chunk_length


def build_time_chunked_snapshot_weightings(snapshots, snapshot_weightings, resolution):
    """
    Select equally spaced chunks in each year, starting at midnight, and
    scale their weightings.

    For example, ``12c24`` selects 12 chunks of 24 consecutive snapshots in each
    calendar year. The selected snapshots keep their original time-dependent
    values, while snapshot weightings are scaled so every year preserves its
    original total weighting.
    """
    parsed_resolution = parse_time_chunking_resolution(resolution)
    if parsed_resolution is None:
        raise ValueError(
            f"Invalid temporal chunking resolution {resolution!r}: "
            "expected a value like '12c24'."
        )
    chunks, chunk_length = parsed_resolution

    snapshots = pd.DatetimeIndex(snapshots)
    positions = pd.Series(range(len(snapshots)), index=snapshots)
    snapshot_weightings = snapshot_weightings.loc[snapshots]
    chunked_weightings = []

    for year, year_positions in positions.groupby(positions.index.year):
        snapshots_per_year = len(year_positions)
        chunk_period = snapshots_per_year / chunks
        # Chunks start at midnight, so that chained chunks join 23:00 to 00:00.
        starts = [24 * int(i * chunk_period // 24) for i in range(chunks)]
        gaps = [b - a for a, b in zip(starts, starts[1:] + [snapshots_per_year])]

        if chunk_length > min(gaps):
            raise ValueError(
                f"Invalid temporal chunking resolution {resolution!r} for {year}: "
                f"{chunks} chunks of {chunk_length} snapshots would overlap in "
                f"a year with {snapshots_per_year} snapshots."
            )

        selected_positions = [
            pos
            for start in starts
            for pos in year_positions.iloc[start : start + chunk_length]
        ]
        selected_snapshots = snapshots[selected_positions]

        selected_weightings = snapshot_weightings.loc[selected_snapshots].copy()
        year_weightings = snapshot_weightings.loc[year_positions.index]
        scaling = year_weightings.sum() / selected_weightings.sum()
        if isinstance(snapshot_weightings, pd.DataFrame):
            selected_weightings = selected_weightings.mul(scaling, axis=1)
        else:
            selected_weightings *= scaling
        chunked_weightings.append(selected_weightings)

    return pd.concat(chunked_weightings)


# Define a context manager to temporarily mute print statements
@contextlib.contextmanager
def mute_print() -> Iterator[None]:
    with open(os.devnull, "w") as devnull:
        with contextlib.redirect_stdout(devnull):
            yield


def set_scenario_config(snakemake):
    weather = snakemake.config.pop("_weather_runs", {})
    if weather and snakemake.wildcards.get("run") in weather:
        update_config(snakemake.config, weather[snakemake.wildcards.run])
        return
    scenario = snakemake.config["run"].get("scenarios", {})
    if scenario.get("enable") and "run" in snakemake.wildcards.keys():  # noqa: SIM118
        path = Path(scenario["file"])
        if not path.exists():
            path = Path(__file__).resolve().parents[1] / path
        scenario_config = load_run_scenarios(scenario, path)
        overrides = scenario_config[snakemake.wildcards.run]
        update_config(snakemake.config, overrides)


def configure_logging(snakemake, skip_handlers=False):
    """
    Configure the basic behaviour for the logging module.

    Note: Must only be called once from the __main__ section of a script.

    The setup includes printing log messages to STDERR and to a log file defined
    by either (in priority order): snakemake.log.python, snakemake.log[0] or "logs/{rulename}.log".
    Additional keywords from logging.basicConfig are accepted via the snakemake configuration
    file under snakemake.config.logging.

    Parameters
    ----------
    snakemake : snakemake object
        Your snakemake object containing a snakemake.config and snakemake.log.
    skip_handlers : True | False (default)
        Do (not) skip the default handlers created for redirecting output to STDERR and file.
    """
    import logging
    import sys

    kwargs = snakemake.config.get("logging", {}).copy()
    kwargs.setdefault("level", "INFO")
    console_level = kwargs.pop("console_level", "WARNING")
    file_level = kwargs.pop("file_level", None) or kwargs["level"]

    if skip_handlers is False:
        fallback_path = Path(__file__).parent.joinpath(
            "..", "logs", f"{snakemake.rule}.log"
        )
        logfile = snakemake.log.get(
            "python", snakemake.log[0] if snakemake.log else fallback_path
        )
        file_handler = logging.FileHandler(logfile)
        file_handler.setLevel(file_level)
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(console_level)
        kwargs["handlers"] = [file_handler, stream_handler]
    logging.basicConfig(**kwargs)

    # Setup a function to handle uncaught exceptions and include them with their stacktrace into logfiles
    def handle_exception(exc_type, exc_value, exc_traceback):
        # Log the exception
        logger = logging.getLogger()
        logger.error(
            "Uncaught exception", exc_info=(exc_type, exc_value, exc_traceback)
        )

    sys.excepthook = handle_exception


def update_p_nom_max(n: pypsa.Network) -> None:
    # if extendable carriers (solar/onwind/...) have capacity >= 0,
    # e.g. existing assets from GEM are included to the network,
    # the installed capacity might exceed the expansion limit.
    # Hence, we update the assumptions.

    n.generators.p_nom_max = n.generators[["p_nom_min", "p_nom_max"]].max(1)


def get(item: Any, investment_year: int | None = None) -> Any:
    """
    Check whether item depends on investment year.
    """
    if not isinstance(item, dict):
        return item
    elif investment_year in item:
        return item[investment_year]
    else:
        logger.warning(
            f"Investment key {investment_year} not found in dictionary {item}."
        )
        keys = sorted(item.keys())
        if investment_year < keys[0]:
            logger.warning(f"Lower than minimum key. Taking minimum key {keys[0]}")
            return item[keys[0]]
        elif investment_year > keys[-1]:
            logger.warning(f"Higher than maximum key. Taking maximum key {keys[0]}")
            return item[keys[-1]]
        else:
            logger.warning(
                "Interpolate linearly between the next lower and next higher year."
            )
            lower_key = max(k for k in keys if k < investment_year)
            higher_key = min(k for k in keys if k > investment_year)
            lower = item[lower_key]
            higher = item[higher_key]
            return lower + (higher - lower) * (investment_year - lower_key) / (
                higher_key - lower_key
            )


def retry(func: Callable) -> Callable:
    """
    Retry decorator to run retry function on specific exceptions, before raising them.

    Can for example be used for debugging issues which are hard to replicate or
    for for handling retrieval errors.

    Currently catches:
    - fiona.errors.DriverError

    Parameters
    ----------
    retries : int
        Number of retries before raising the exception.
    delay : int
        Delay between retries in seconds.

    Returns
    -------
    callable
        A decorator function that can be used to wrap the function to be retried.
    """
    retries = 3
    delay = 5

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        for attempt in range(retries):
            try:
                return func(*args, **kwargs)
            except fiona.errors.DriverError as e:
                logger.warning(
                    f"Attempt {attempt + 1} failed: {type(e).__name__} - {e}. "
                    f"Retrying..."
                )
                time.sleep(delay)
        raise Exception("Retrieval retries exhausted.")

    return wrapper


def mock_snakemake(
    rulename,
    root_dir=None,
    configfiles=None,
    submodule_dir="workflow/submodules/pypsa-eur",
    **wildcards,
):
    """
    This function is expected to be executed from the 'scripts'-directory of '
    the snakemake project or from one of its subdirectories, e.g.
    'scripts/build_central_heating_temperature_profiles' or 'scripts/build_cop_profiles'.
    It returns a snakemake.script.Snakemake object, based on the Snakefile.

    If a rule has wildcards, you have to specify them in **wildcards.

    Parameters
    ----------
    rulename: str
        name of the rule for which the snakemake object should be generated
    root_dir: str/path-like
        path to the root directory of the snakemake project
    configfiles: list, str
        list of configfiles to be used to update the config
    submodule_dir: str, Path
        in case PyPSA-Eur is used as a submodule, submodule_dir is
        the path of pypsa-eur relative to the project directory.
    **wildcards:
        keyword arguments fixing the wildcards. Only necessary if wildcards are
        needed.
    """
    import os

    import snakemake as sm
    from packaging import version
    from pypsa.definitions.structures import Dict
    from snakemake import __version__ as sm_version
    from snakemake.api import Workflow
    from snakemake.common import SNAKEFILE_CHOICES
    from snakemake.logging import LoggerManager
    from snakemake.script import Snakemake
    from snakemake.settings.types import (
        ConfigSettings,
        DAGSettings,
        OutputSettings,
        ResourceSettings,
        StorageSettings,
        WorkflowSettings,
    )

    script_dir = Path(__file__).parent.resolve()
    cwd = Path.cwd().resolve()
    if root_dir is None:
        root_dir = script_dir.parent
    else:
        root_dir = Path(root_dir).resolve()

    workdir = None
    user_in_script_dir = cwd == script_dir or script_dir in cwd.parents
    if str(submodule_dir) in __file__:
        # the submodule_dir path is only need to locate the project dir
        os.chdir(Path(__file__[: __file__.find(str(submodule_dir))]))
    elif user_in_script_dir:
        os.chdir(root_dir)
    elif cwd != root_dir:
        logger.info(
            "Not in scripts or root directory, will assume this is a separate workdir"
        )
        workdir = cwd

    try:
        for p in SNAKEFILE_CHOICES:
            p = root_dir / p
            if os.path.exists(p):
                snakefile = p
                break
        if configfiles is None:
            configfiles = []
        elif isinstance(configfiles, str):
            configfiles = [configfiles]

        resource_settings = ResourceSettings()
        config_settings = ConfigSettings(configfiles=map(Path, configfiles))
        workflow_settings = WorkflowSettings()
        storage_settings = StorageSettings()
        dag_settings = DAGSettings(rerun_triggers=[])

        workflow_kwargs = {
            "config_settings": config_settings,
            "resource_settings": resource_settings,
            "workflow_settings": workflow_settings,
            "storage_settings": storage_settings,
            "dag_settings": dag_settings,
            "storage_provider_settings": {},
            "overwrite_workdir": workdir,
        }

        # Snakemake version-dependent logger handling
        if version.parse(sm_version) >= version.parse("9.14.6"):
            output_settings = OutputSettings()
            workflow_kwargs["logger_manager"] = LoggerManager(
                logger=logger, settings=output_settings
            )

        workflow = Workflow(**workflow_kwargs)
        workflow.include(snakefile)

        if configfiles:
            for f in configfiles:
                if not os.path.exists(f):
                    raise FileNotFoundError(f"Config file {f} does not exist.")
                workflow.configfile(f)

        workflow.global_resources = {}
        rule = workflow.get_rule(rulename)
        dag = sm.dag.DAG(workflow, rules=[rule])
        wc = Dict(wildcards)
        job = sm.jobs.Job(rule, dag, wc)

        def make_accessable(*ios):
            for io in ios:
                for i, _ in enumerate(io):
                    io[i] = os.path.abspath(io[i])

        make_accessable(job.input, job.output, job.log)
        snakemake = Snakemake(
            job.input,
            job.output,
            job.params,
            job.wildcards,
            job.threads,
            job.resources,
            job.log,
            job.dag.workflow.config,
            job.rule.name,
            None,
        )
        # create log and output dir if not existent
        for path in list(snakemake.log) + list(snakemake.output):
            Path(path).parent.mkdir(parents=True, exist_ok=True)

    finally:
        if user_in_script_dir:
            os.chdir(cwd)
    return snakemake


def generate_periodic_profiles(
    dt_index: pd.DatetimeIndex,
    nodes: pd.Index,
    weekly_profile: np.ndarray | list[float],
    localize: str | None = None,
) -> pd.DataFrame:
    """
    Give a 24*7 long list of weekly hourly profiles, generate this for each
    country for the period dt_index, taking account of time zones and summer
    time.
    """
    weekly_profile = pd.Series(weekly_profile, range(24 * 7))

    week_df = pd.DataFrame(index=dt_index, columns=nodes)

    for node in nodes:
        ct = node[:2] if node[:2] != "XK" else "RS"
        timezone = pytz.timezone(pytz.country_timezones[ct][0])
        tz_dt_index = dt_index.tz_convert(timezone)
        week_df[node] = [24 * dt.weekday() + dt.hour for dt in tz_dt_index]
        week_df[node] = week_df[node].map(weekly_profile)

    week_df = week_df.tz_localize(localize)

    return week_df


def parse(infix):
    """
    Recursively parse a chained wildcard expression into a dictionary or a YAML
    object.

    Parameters
    ----------
    list_to_parse : list
        The list to parse.

    Returns
    -------
    dict or YAML object
        The parsed list.
    """
    if len(infix) == 1:
        return yaml.safe_load(infix[0])
    else:
        return {infix.pop(0): parse(infix)}


def update_config_from_wildcards(config, w, inplace=True):
    """
    Parses configuration settings from wildcards and updates the config.
    """

    if not inplace:
        config = copy.deepcopy(config)

    if w.get("opts"):
        opts = w.opts.split("-")

        if nhours := get_opt(opts, r"^\d+(h|seg)$|^\d+c\d+$"):
            config["clustering"]["temporal"]["resolution_elec"] = nhours

        co2l_enable, co2l_value = find_opt(opts, "Co2L")
        if co2l_enable:
            config["electricity"]["co2limit_enable"] = True
            if co2l_value is not None:
                config["electricity"]["co2limit"] = (
                    co2l_value * config["electricity"]["co2base"]
                )

        gasl_enable, gasl_value = find_opt(opts, "CH4L")
        if gasl_enable:
            config["electricity"]["gaslimit_enable"] = True
            if gasl_value is not None:
                config["electricity"]["gaslimit"] = gasl_value * 1e6

        if "Ept" in opts:
            config["costs"]["emission_prices"]["dynamic"] = True

        ep_enable, ep_value = find_opt(opts, "Ep")
        if ep_enable:
            config["costs"]["emission_prices"]["enable"] = True
            if ep_value is not None:
                config["costs"]["emission_prices"]["co2"] = ep_value

        if "ATK" in opts:
            config["autarky"]["enable"] = True
            if "ATKc" in opts:
                config["autarky"]["by_country"] = True

        attr_lookup = {
            "p": "p_nom_max",
            "e": "e_nom_max",
            "c": "capital_cost",
            "m": "marginal_cost",
        }
        for o in opts:
            flags = ["+e", "+p", "+m", "+c"]
            if all(flag not in o for flag in flags):
                continue
            carrier, component, attr_factor = o.split("+")
            attr = attr_lookup[attr_factor[0]]
            factor = float(attr_factor[1:])
            if not isinstance(config["adjustments"]["electricity"], dict):
                config["adjustments"]["electricity"] = dict()
            update_config(
                config["adjustments"]["electricity"],
                {"factor": {component: {carrier: {attr: factor}}}},
            )

        for o in opts:
            if o.startswith("lv") or o.startswith("lc"):
                config["electricity"]["transmission_limit"] = o[1:]
                break

    if w.get("sector_opts"):
        opts = w.sector_opts.split("-")

        if "T" in opts:
            config["sector"]["transport"] = True

        if "H" in opts:
            config["sector"]["heating"] = True

        if "B" in opts:
            config["sector"]["biomass"] = True

        if "I" in opts:
            config["sector"]["industry"] = True

        if "A" in opts:
            config["sector"]["agriculture"] = True

        if "CCL" in opts:
            config["solving"]["constraints"]["CCL"] = True

        eq_value = get_opt(opts, r"^EQ+\d*\.?\d+(c|)")
        for o in opts:
            if eq_value is not None:
                config["solving"]["constraints"]["EQ"] = eq_value
            elif "EQ" in o:
                config["solving"]["constraints"]["EQ"] = True
            break

        if "BAU" in opts:
            config["solving"]["constraints"]["BAU"] = True

        if "SAFE" in opts:
            config["solving"]["constraints"]["SAFE"] = True

        if nhours := get_opt(opts, r"^\d+(h|sn|seg)$|^\d+c\d+$"):
            config["clustering"]["temporal"]["resolution_sector"] = nhours

        if "decentral" in opts:
            config["sector"]["electricity_transmission_grid"] = False

        if "noH2network" in opts:
            config["sector"]["H2_network"] = False

        if "nowasteheat" in opts:
            config["sector"]["use_fischer_tropsch_waste_heat"] = False
            config["sector"]["use_methanolisation_waste_heat"] = False
            config["sector"]["use_haber_bosch_waste_heat"] = False
            config["sector"]["use_methanation_waste_heat"] = False
            config["sector"]["use_fuel_cell_waste_heat"] = False
            config["sector"]["use_electrolysis_waste_heat"] = False

        if "nodistrict" in opts:
            config["sector"]["district_heating"]["progress"] = 0.0

        dg_enable, dg_factor = find_opt(opts, "dist")
        if dg_enable:
            config["sector"]["electricity_distribution_grid"] = True
            if dg_factor is not None:
                config["sector"]["electricity_distribution_grid_cost_factor"] = (
                    dg_factor
                )

        if "biomasstransport" in opts:
            config["sector"]["biomass_transport"] = True

        _, maxext = find_opt(opts, "linemaxext")
        if maxext is not None:
            config["lines"]["max_extension"] = maxext * 1e3
            config["links"]["max_extension"] = maxext * 1e3

        _, co2l_value = find_opt(opts, "Co2L")
        if co2l_value is not None:
            config["co2_budget"] = float(co2l_value)

        if co2_distribution := get_opt(opts, r"^(cb)\d+(\.\d+)?(ex|be)$"):
            config["co2_budget"] = co2_distribution

        if co2_budget := get_opt(opts, r"^(cb)\d+(\.\d+)?$"):
            config["co2_budget"] = float(co2_budget[2:])

        attr_lookup = {
            "p": "p_nom_max",
            "e": "e_nom_max",
            "c": "capital_cost",
            "m": "marginal_cost",
        }
        for o in opts:
            flags = ["+e", "+p", "+m", "+c"]
            if all(flag not in o for flag in flags):
                continue
            carrier, component, attr_factor = o.split("+")
            attr = attr_lookup[attr_factor[0]]
            factor = float(attr_factor[1:])
            if not isinstance(config["adjustments"]["sector"], dict):
                config["adjustments"]["sector"] = dict()
            update_config(
                config["adjustments"]["sector"],
                {"factor": {component: {carrier: {attr: factor}}}},
            )

        _, sdr_value = find_opt(opts, "sdr")
        if sdr_value is not None:
            config["costs"]["social_discountrate"] = sdr_value / 100

        _, seq_limit = find_opt(opts, "seq")
        if seq_limit is not None:
            config["sector"]["co2_sequestration_potential"] = seq_limit

        # any config option can be represented in wildcard
        for o in opts:
            if o.startswith("CF+"):
                infix = o.split("+")[1:]
                update_config(config, parse(infix))

    if not inplace:
        return config


def get_snapshots(
    snapshots: dict, drop_leap_day: bool = False, freq: str = "h", **kwargs
) -> pd.DatetimeIndex:
    """
    Returns a DateTimeIndex of snapshots, supporting multiple time ranges.

    Parameters
    ----------
    snapshots : dict
        Dictionary with the first ('start') and last ('end') snapshot, both
        included. Both can be strings or lists of strings for multiple date ranges.
    drop_leap_day : bool, default False
        If True, removes February 29th from the DateTimeIndex in leap years.
    freq : str, default "h"
        Frequency string indicating the time step interval (e.g., "h" for hourly)
    **kwargs : dict
        Additional keyword arguments passed to pd.date_range().

    Returns
    -------
    pd.DatetimeIndex
    """
    start = (
        snapshots["start"]
        if isinstance(snapshots["start"], list)
        else [snapshots["start"]]
    )
    end = snapshots["end"] if isinstance(snapshots["end"], list) else [snapshots["end"]]

    assert len(start) == len(end), (
        "Lists of start and end dates must have the same length"
    )

    time_periods = []
    for s, e in zip(start, end, strict=True):
        period = pd.date_range(start=s, end=e, freq=freq, **kwargs)
        time_periods.append(period)

    time = pd.DatetimeIndex([ts for period in time_periods for ts in period])

    if drop_leap_day and time.is_leap_year.any():
        time = time[~((time.month == 2) & (time.day == 29))]

    return time


def sanitize_custom_columns(n: pypsa.Network) -> None:
    """
    Sanitize non-standard columns used throughout the workflow.

    Parameters
    ----------
        n (pypsa.Network): The network object.

    Returns
    -------
        None
    """
    if "reversed" in n.links.columns:
        # Replace NA values with default value False
        n.links.loc[n.links.reversed.isna(), "reversed"] = False
        n.links.reversed = n.links.reversed.astype(bool)


def rename_techs(label: str) -> str:
    """
    Rename technology labels for better readability.

    Removes some prefixes and renames if certain conditions defined in function body are met.

    Parameters
    ----------
    label: str
        Technology label to be renamed

    Returns
    -------
    str
        Renamed label
    """
    prefix_to_remove = [
        "residential ",
        "services ",
        "urban ",
        "rural ",
        "central ",
        "decentral ",
    ]

    rename_if_contains = [
        "CHP",
        "gas boiler",
        "biogas",
        "solar thermal",
        "air heat pump",
        "ground heat pump",
        "resistive heater",
        "Fischer-Tropsch",
    ]

    rename_if_contains_dict = {
        "water tanks": "hot water storage",
        "retrofitting": "building retrofitting",
        # "H2 Electrolysis": "hydrogen storage",
        # "H2 Fuel Cell": "hydrogen storage",
        # "H2 pipeline": "hydrogen storage",
        "battery": "battery storage",
        "H2 for industry": "H2 for industry",
        "land transport fuel cell": "land transport fuel cell",
        "land transport oil": "land transport oil",
        "oil shipping": "shipping oil",
        # "CC": "CC"
    }

    rename = {
        "solar": "solar PV",
        "Sabatier": "methanation",
        "offwind": "offshore wind",
        "offwind-ac": "offshore wind (AC)",
        "offwind-dc": "offshore wind (DC)",
        "offwind-float": "offshore wind (Float)",
        "onwind": "onshore wind",
        "ror": "hydroelectricity",
        "hydro": "hydroelectricity",
        "PHS": "hydroelectricity",
        "NH3": "ammonia",
        "co2 Store": "DAC",
        "co2 stored": "CO2 sequestration",
        "AC": "transmission lines",
        "DC": "transmission lines",
        "B2B": "transmission lines",
    }

    for ptr in prefix_to_remove:
        if label[: len(ptr)] == ptr:
            label = label[len(ptr) :]

    for rif in rename_if_contains:
        if rif in label:
            label = rif

    for old, new in rename_if_contains_dict.items():
        if old in label:
            label = new

    for old, new in rename.items():
        if old == label:
            label = new
    return label


def load_cutout(
    cutout_files: str | list[str],
    time: None | pd.DatetimeIndex = None,
    chunks: Literal["auto"] | dict | None = "auto",
) -> atlite.Cutout:
    """
    Load and optionally combine multiple cutout files.

    Parameters
    ----------
    cutout_files : str or list of str
        Path to a single cutout file or a list of paths to multiple cutout files.
        If a list is provided, the cutouts will be concatenated along the time dimension.
    time : pd.DatetimeIndex, optional
        If provided, select only the specified times from the cutout.

    Returns
    -------
    atlite.Cutout
        Merged cutout with optional time selection applied.
    """
    if isinstance(cutout_files, str):
        cutout = atlite.Cutout(cutout_files, chunks=chunks)
    elif isinstance(cutout_files, list):
        cutout_da = [atlite.Cutout(c, chunks=chunks).data for c in cutout_files]
        combined_data = xr.concat(cutout_da, dim="time", data_vars="minimal")
        cutout = atlite.Cutout(NamedTemporaryFile().name, data=combined_data)

    if time is not None:
        cutout.data = cutout.data.sel(time=time)

    return cutout


def create_placeholder_plot(
    output_path: str, message: str, ylabel: str = "", figsize: tuple = (12, 8)
) -> None:
    """
    Create a placeholder plot when data is missing or empty.

    This is useful for plotting scripts that need to create output files
    even when the underlying data is not available (e.g., carriers missing
    in electricity-only models).

    Parameters
    ----------
    output_path : str
        Path where the placeholder plot should be saved.
    message : str
        Message to display in the center of the plot.
    ylabel : str, optional
        Y-axis label to display. Default is empty string.
    figsize : tuple, optional
        Figure size as (width, height). Default is (12, 8).

    Returns
    -------
    None
        Saves the plot to output_path and closes the figure.

    Examples
    --------
    >>> create_placeholder_plot(
    ...     "results/plot.svg",
    ...     "No gas network in model",
    ...     ylabel="Energy [TWh/a]"
    ... )
    """
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=figsize)
    ax.text(
        0.5,
        0.5,
        message,
        ha="center",
        va="center",
        fontsize=14 if figsize[0] >= 10 else 10,
        transform=ax.transAxes,
    )
    if ylabel:
        ax.set_ylabel(ylabel)
    ax.grid(axis="x")
    ax.axis("off") if not ylabel else None
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)


def setup_dask(nprocesses: int) -> dict:
    if nprocesses > 1:
        cluster = LocalCluster(n_workers=nprocesses, threads_per_worker=1)
        client = Client(cluster)
        atexit.register(client.shutdown)
    else:
        client = None

    return {"scheduler": client}


def load_costs(cost_file: str) -> pd.DataFrame:
    """
    Load prepared cost data from CSV.

    Parameters
    ----------
    cost_file : str
        Path to the CSV file containing cost data

    Returns
    -------
    costs : pd.DataFrame
        DataFrame containing the prepared cost data
    """

    return pd.read_csv(cost_file, index_col=0)


def _simplify_polys(
    polys: Polygon | MultiPolygon | gpd.GeoSeries,
    minarea: float = 100 * 1e6,
    maxdistance: float | None = None,
    tolerance: float | None = None,
    filterremote: bool = True,
) -> Polygon | MultiPolygon | gpd.GeoSeries:  # 100*1e6 = 100 km² if CRS is DISTANCE_CRS
    if isinstance(polys, MultiPolygon):
        polys = sorted(polys.geoms, key=attrgetter("area"), reverse=True)
        mainpoly = polys[0]
        mainlength = np.sqrt(mainpoly.area / (2.0 * np.pi))

        if maxdistance is not None:
            mainlength = maxdistance

        if mainpoly.area > minarea:
            polys = MultiPolygon(
                [
                    p
                    for p in takewhile(lambda p: p.area > minarea, polys)
                    if not filterremote or (mainpoly.distance(p) < mainlength)
                ]
            )
        else:
            polys = mainpoly
    if tolerance is not None:
        polys = polys.simplify(tolerance=tolerance)
    return polys


@lru_cache
def load_data_versions(*files: Path) -> pd.DataFrame:
    """
    Load data versions from multiple CSV or YAML files and combine them into a single DataFrame.

    Parameters
    ----------
    *files : Path
        Paths to the CSV or YAML files containing data version information.

    Returns
    -------
    pd.DataFrame
        Combined DataFrame containing the data version information from all files, with, optionally, columns for each tag.
    """
    data_versions_list = [
        _load_data_version(file).set_index(["dataset", "version", "source"])
        for file in files
    ]
    combined_data_versions = pd.concat(data_versions_list)

    deduplicated_data_versions = (
        combined_data_versions.loc[
            ~combined_data_versions.index.duplicated(keep="last")
        ]
        .sort_index()
        .reset_index()
    )

    # Turn space-separated tags into individual columns
    deduplicated_data_versions["tags"] = deduplicated_data_versions["tags"].str.split()
    exploded = deduplicated_data_versions.explode("tags")
    dummies = pd.get_dummies(exploded["tags"], dtype=bool)
    tags_matrix = dummies.groupby(dummies.index).max()
    deduplicated_data_versions = deduplicated_data_versions.join(tags_matrix)

    return deduplicated_data_versions


def _load_data_version(file: str | Path, validate: bool = True) -> pd.DataFrame:
    """
    Load data versions from a CSV or YAML file.

    Parameters
    ----------
    file : str
        Path to the CSV or YAML file containing data version information.
    validate : bool, default True
        If True, validate the loaded data against the VersionsSchema.

    Returns
    -------
    pd.DataFrame
        DataFrame containing the data version information, with, optionally, columns for each tag.
    """
    if (file_path := Path(file)).suffix.lower() in [".yaml", ".yml"]:
        data_versions = pd.DataFrame(yaml.safe_load(file_path.read_text()))
    else:
        data_versions = pd.read_csv(
            file_path,
            dtype=str,
            na_filter=False,
            delimiter=",",
            comment="#",
        )
    if validate:
        data_versions = VersionsSchema.validate(data_versions)

    return data_versions

# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
# SPDX-License-Identifier: MIT

"""Resolve deterministic weather runs for stochastic networks."""

import re
from copy import deepcopy
from pathlib import Path

import pandas as pd
import yaml
from snakemake.utils import update_config


def weather_network(base, name):
    path = Path(base)
    return str(path.parent.parent / "weather" / name / "networks" / path.name)


def weather_runs(config, scenarios):
    """Keep auxiliary runs out of the parent list expanded by collect rules."""
    names = config["run"]["name"]
    derived = {}
    for parent in names if isinstance(names, list) else [names]:
        overrides = scenarios.get(parent, {})
        settings = {
            **config["stochastic_scenarios"],
            **overrides.get("stochastic_scenarios", {}),
        }
        if not settings.get("enable"):
            continue
        definitions = settings.get("scenarios")
        if definitions is None and settings.get("file"):
            data = yaml.safe_load(Path(settings["file"]).read_text()) or {}
            definitions = data.get("scenarios")
        default = overrides.get("atlite", {}).get(
            "default_cutout", config["atlite"]["default_cutout"]
        )
        for spec in (definitions or {}).values():
            if not isinstance(spec, dict) or "weather" not in spec:
                continue
            if "cutout" in spec:
                raise ValueError("Choose either weather or cutout.network per scenario")
            name = spec["weather"]
            if not isinstance(name, str) or not re.fullmatch(r"[\w-][\w.-]*", name):
                raise ValueError(f"Expected a cutout name without a path, got {name!r}")
            if name == default:
                continue
            if not parent:
                raise ValueError("Set run.name to isolate weather networks")
            child = f"{parent}/weather/{name}"
            if child in derived:
                continue
            if child in scenarios:
                raise ValueError(f"Weather run conflicts with configured run {child}")
            years = re.findall(r"(?<!\d)\d{4}(?!\d)", name)
            if len(years) != 1:
                raise ValueError(f"Expected one weather year in cutout name {name!r}")
            dates = {**config["snapshots"], **overrides.get("snapshots", {})}
            start, end = (pd.Timestamp(dates[k]) for k in ("start", "end"))
            if start.year != end.year:
                raise ValueError("Weather scenarios require a single snapshot year")
            year = int(years[0])
            derived[child] = deepcopy(overrides)
            update_config(
                derived[child],
                {
                    "atlite": {"default_cutout": name},
                    "snapshots": {
                        "start": str(start.replace(year=year)),
                        "end": str(end.replace(year=year)),
                    },
                    "stochastic_scenarios": {"enable": False},
                },
            )
    return derived

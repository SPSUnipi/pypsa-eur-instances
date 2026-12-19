# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT
"""
Export deterministic views from a stochastic PyPSA network solution.

Two modes:
- average: create __avg.nc where scenario-dependent tables are probability-weighted averages
- scenario: create __sc-{scenario}.nc where scenario-dependent tables are sliced at a given scenario

This script is called by Snakemake rules:
- export_stochastic_average
- export_stochastic_scenario
"""

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa
import yaml

import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]  # points to /dati/pampado/pypsa-eur
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts._helpers import configure_logging

logger = logging.getLogger(__name__)

def read_probabilities(path: str) -> dict[str, float]:
    """Read stochastic scenario probabilities from a YAML file."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Stochastic scenarios YAML not found: {p}")

    with p.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    scenarios = data.get("scenarios", data) or {}
    if not isinstance(scenarios, dict) or not scenarios:
        raise ValueError("Stochastic scenario file must contain a non-empty mapping.")

    probs = {}

    for name, spec in scenarios.items():
        if np.isscalar(spec):
            probs[str(name)] = float(spec)
            continue

        if isinstance(spec, dict):
            if "prob" in spec:
                probs[str(name)] = float(spec["prob"])
            elif "probability" in spec:
                probs[str(name)] = float(spec["probability"])
            else:
                raise ValueError(
                    f"Scenario '{name}' is missing 'prob' or 'probability'."
                )
            continue

        raise TypeError(
            f"Invalid scenario specification for '{name}': "
            f"expected scalar or dict, got {type(spec).__name__}."
        )

    total = sum(probs.values())
    if total <= 0:
        raise ValueError("Scenario probabilities must sum to a positive value.")

    if not np.isclose(total, 1.0, atol=1e-9):
        logger.warning(
            "Scenario probabilities sum to %.12g; normalizing to 1.0.",
            total,
        )
        probs = {k: v / total for k, v in probs.items()}

    return probs


def _is_scenario_index(idx: pd.Index) -> bool:
    return isinstance(idx, pd.MultiIndex) and ("scenario" in idx.names) and ("name" in idx.names)


def _is_scenario_columns(cols: pd.Index) -> bool:
    return isinstance(cols, pd.MultiIndex) and ("scenario" in cols.names) and ("name" in cols.names)


def _expected_static(df: pd.DataFrame, probs: dict[str, float]) -> pd.DataFrame:
    """Probability-weighted expected value for static tables (rare, but safe)."""
    if not _is_scenario_index(df.index):
        return df

    scen = df.index.get_level_values("scenario")
    w = scen.map(probs).to_numpy()

    num_cols = df.select_dtypes(include=[np.number]).columns.tolist()
    other_cols = [c for c in df.columns if c not in num_cols]

    out_parts = []

    if other_cols:
        out_other = df[other_cols].groupby(level="name").first()
        out_parts.append(out_other)

    if num_cols:
        out_num = df[num_cols].mul(w, axis=0).groupby(level="name").sum(min_count=1)
        out_parts.append(out_num)

    out = pd.concat(out_parts, axis=1) if out_parts else df.groupby(level="name").first()
    out = out.reindex(columns=[c for c in df.columns if c in out.columns])
    out.index.name = "name"
    return out


def _expected_timeseries(ts: pd.DataFrame, probs: dict[str, float]) -> pd.DataFrame:
    """Probability-weighted expected value for time series tables."""
    # If it's empty, expected is empty; just make it deterministic-consistent
    if ts is None or not isinstance(ts, pd.DataFrame) or ts.shape[1] == 0:
        if isinstance(ts, pd.DataFrame) and isinstance(ts.columns, pd.MultiIndex):
            # Drop scenario level if present (even if empty) to avoid scenario columns in deterministic view
            col_names = list(ts.columns.names)
            if "scenario" in col_names:
                sc_level = "scenario"
            else:
                sc_level = col_names[0] if col_names and col_names[0] is not None else 0

            # If there is at least a second level, keep that as "name"; else just empty Index
            if isinstance(ts.columns, pd.MultiIndex) and ts.columns.nlevels >= 2:
                # Create an empty Index with proper name
                ts = ts.copy()
                ts.columns = pd.Index([], name="name")
            else:
                ts = ts.copy()
                ts.columns = pd.Index([], name="name")
        return ts

    if not _is_scenario_columns(ts.columns):
        return ts

    # --- Identify scenario level name robustly ---
    col_names = list(ts.columns.names)
    if "scenario" in col_names:
        sc_level = "scenario"
        name_level = "name" if "name" in col_names else None
    else:
        sc_level = col_names[0] if col_names and col_names[0] is not None else 0
        name_level = col_names[1] if len(col_names) > 1 and col_names[1] is not None else 1

    scenarios_in_table = pd.Index(ts.columns.get_level_values(sc_level)).unique().tolist()

    def _norm(x) -> str:
        return str(x).strip()

    available = {_norm(s): s for s in scenarios_in_table}

    # --- Normalize/unwrap probs ---
    p = probs or {}
    if isinstance(p, dict) and "scenarios" in p and isinstance(p["scenarios"], dict):
        p = p["scenarios"]

    weights: dict[object, float] = {}
    for k, v in (p.items() if isinstance(p, dict) else []):
        if isinstance(v, dict):
            if "probability" in v:
                v = v["probability"]
            elif "p" in v:
                v = v["p"]
            else:
                continue
        if v is None:
            continue

        nk = _norm(k)
        if nk not in available:
            continue

        try:
            w = float(v)
        except Exception:
            continue

        weights[available[nk]] = w

    # If the table has scenario-columns but none match, do NOT crash if table is effectively empty.
    # Here ts has columns, so it's meaningful: raise to catch config/name mismatches.
    if not weights:
        raise ValueError(
            "No matching scenarios found in time series columns for expected export. "
            f"Available scenarios in table: {scenarios_in_table}. "
            f"Provided probs keys: {list(p.keys()) if isinstance(p, dict) else type(p)}."
        )

    wsum = sum(weights.values())
    if wsum <= 0:
        raise ValueError(f"Scenario probabilities sum to {wsum}, cannot compute expected value.")
    weights = {sc: w / wsum for sc, w in weights.items()}

    out = None
    for sc, w in weights.items():
        part = ts.xs(sc, level=sc_level, axis=1, drop_level=True) * w
        out = part if out is None else out.add(part, fill_value=0.0)

    if isinstance(out.columns, pd.Index):
        out.columns.name = "name"

    return out



def build_view(
    n: pypsa.Network, mode: str, probs: dict[str, float], scenario: str | None
) -> pypsa.Network:
    """Extract one scenario or average the component tables in a deterministic network."""
    if mode == "scenario":
        if not scenario:
            raise ValueError("Scenario mode requires a scenario name.")
        return n.get_scenario(scenario)

    if mode != "average":
        raise ValueError(f"Unknown mode={mode}")

    view = n.get_scenario(n.scenarios[0])
    view.name = n.name
    for name, component in n.components.items():
        target = view.components[name]
        if _is_scenario_index(component.static.index) and not component.static.empty:
            target.static = _expected_static(component.static, probs)
        for attribute, series in component.dynamic.items():
            if _is_scenario_columns(series.columns) and not series.empty:
                target.dynamic[attribute] = _expected_timeseries(series, probs)
    return view


if __name__ == "__main__":
    if "snakemake" not in globals():
        from scripts._helpers import mock_snakemake

        snakemake = mock_snakemake(
            "export_stochastic_average",
            configfiles="config/test/config.stochastic.yaml",
            horizon="2050",
            solver="highs",
        )

    configure_logging(snakemake)
    n = pypsa.Network(snakemake.input.network)

    probs = read_probabilities(snakemake.params.scenarios_file)

    mode = getattr(snakemake.params, "mode", "average")
    scenario = getattr(snakemake.params, "scenario", None)

    logger.info(f"Export mode={mode} scenario={scenario}")
    m = build_view(n, mode=mode, probs=probs, scenario=scenario)

    # Preserve meta if present
    try:
        m.meta = getattr(n, "meta", None)
    except Exception:
        pass

    out = snakemake.output.network

    m.export_to_netcdf(out)
    logger.info(f"Exported deterministic view to {out}")

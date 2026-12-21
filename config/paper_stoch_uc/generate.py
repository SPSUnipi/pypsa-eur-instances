# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
# SPDX-License-Identifier: MIT

"""Generate regional run overrides and stochastic inputs from the repository root."""

from pathlib import Path

import yaml

ROOT = Path("config/paper_stoch_uc")
OUT = ROOT / "generated"


def modifications(demand, prices):
    rules = [
        dict(
            component="Load",
            carrier="electricity",
            attribute="p_set",
            operation="scale",
            value=demand,
        )
    ]
    for fuel, carriers in [("gas", ["CCGT", "OCGT"]), ("oil", ["oil"])]:
        rules.append(
            dict(
                component="Generator",
                attribute="marginal_cost",
                operation="scale_fuel",
                carrier=carriers,
                value=prices[fuel],
            )
        )
    return {"name": "modify_components", "params": {"rules": rules}}


def scenarios(matrix, region, size):
    years = matrix["years"]
    demand = matrix["demand_twh"][region]
    prices = matrix["prices"]
    counts = matrix["demand_counts"][size]
    if (
        len(set(years)) != 10
        or len(years) != 10
        or len(prices) != 5
        or len(demand) != 5
    ):
        raise ValueError(
            "Expected 10 distinct years, 5 demand levels and 5 price pairs"
        )
    if len(counts) != 5 or sum(counts) != size or not all(0 <= c <= 50 for c in counts):
        raise ValueError(f"Invalid demand counts for {size} scenarios")
    result = {}
    for d, count in enumerate(counts):
        # Each level takes a prefix of its own 50 weather/price combinations.
        # Rotate the starting year and price to spread the smaller samples.
        changes = [modifications(demand[d] / demand[2], price) for price in prices]
        for i in range(count):
            turn, offset = divmod(i, 10)
            year = years[(offset + 2 * d) % 10]
            p = (2 * offset + d + turn) % 5
            result[f"w{year}_d{d + 1}_p{p + 1}"] = {
                "prob": 1 / size,
                "weather": f"europe-{year}-era5",
                "structured_scenario": changes[p],
            }
    return result


def write(path, data):
    path.write_text(
        "# Generated from uncertainty.yaml and scenarios.yaml by generate.py\n"
        + yaml.safe_dump(data, sort_keys=False)
    )


def main():
    matrix = yaml.safe_load((ROOT / "uncertainty.yaml").read_text())
    OUT.mkdir(exist_ok=True)
    for region, levels in matrix["demand_twh"].items():
        # Both horizons share the same relative shocks. Only the base load changes.
        for filename, base in [
            (f"runs-{region}.yaml", levels[2]),
            (f"runs-2030-{region}.yaml", matrix["base_2030_twh"][region]),
        ]:
            runs = yaml.safe_load((ROOT / "scenarios.yaml").read_text())
            for run in runs.values():
                resolution = run["clustering"]["temporal"]["chunking"]
                reference = matrix["reference_twh"][region][resolution]
                run["load"] = {"scaling_factor": base / reference}
                settings = run["stochastic_scenarios"]
                if settings["enable"]:
                    settings["file"] = settings["file"].format(region=region)
            write(OUT / filename, runs)
        for size in matrix["demand_counts"]:
            write(
                OUT / f"scenarios-{region}-{size}.yaml",
                {"scenarios": scenarios(matrix, region, size)},
            )


if __name__ == "__main__":
    main()

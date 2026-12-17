# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pandas as pd
import pypsa
import yaml

from scripts._weather import weather_network, weather_runs
from scripts.build_stochastic_network import apply_stochastic_config, resolve_weather


def network(year):
    n = pypsa.Network()
    n.set_snapshots(pd.date_range(f"{year}-03-01", periods=2, freq="h"))
    n.add("Bus", "b")
    n.add("Generator", "gas", bus="b", carrier="CCGT", marginal_cost=10)
    n.add("Generator", "peak", bus="b", carrier="OCGT", marginal_cost=[5, 10])
    n.add("Generator", "pv", bus="b", carrier="solar", p_max_pu=[0.1, 0.2])
    n.add("StorageUnit", "dam", bus="b", carrier="hydro", inflow=[1, 2])
    n.add("Load", "city", bus="b", p_set=[10, 20])
    return n


class TestWeather(TestCase):
    def test_linearized_commitment_preserves_scenarios(self):
        n = self.n
        n.generators.loc["gas", ["committable", "p_nom", "min_up_time"]] = [
            True, 20.0, 2
        ]
        n.set_scenarios({"reference": 0.4, "weather": 0.6})
        model = n.optimize.create_model(
            linearized_unit_commitment=True, include_objective_constant=False
        )
        for attr in ("status", "start_up", "shut_down"):
            variable = model[f"Generator-{attr}"].sel(name="gas")
            self.assertTrue(variable.indexes["scenario"].equals(n.scenarios))
            self.assertTrue(variable.indexes["snapshot"].equals(n.snapshots))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "weather.nc"
        self.n = network(2013)
        self.source = network(2012)
        self.source.generators_t.p_max_pu["pv"] = [0.4, 0.6]
        self.source.storage_units_t.inflow["dam"] = [3, 4]
        self.source.loads_t.p_set["city"] = [50, 60]
        self.source.generators.loc["gas", "marginal_cost"] = 99
        example = Path("config/examples/stochastic.paper_stoch_uc.yaml")
        self.settings = yaml.safe_load(example.read_text())
        self.settings["enable"] = True
        self.case = self.settings["scenarios"]["cold_year"]
        self.case["cutout"]["network"] = str(self.path)

    def build(self):
        self.source.export_to_netcdf(self.path)
        apply_stochastic_config(self.n, {}, self.settings)

    def test_combined(self):
        self.build()
        n = self.n
        self.assertEqual(n.generators_t.p_max_pu["base", "pv"].tolist(), [0.1, 0.2])
        self.assertEqual(
            n.generators_t.p_max_pu["cold_year", "pv"].tolist(), [0.4, 0.6]
        )
        self.assertEqual(n.storage_units_t.inflow["cold_year", "dam"].tolist(), [3, 4])
        self.assertEqual(n.loads_t.p_set["cold_year", "city"].tolist(), [11, 22])
        self.assertEqual(n.loads_t.p_set["base", "city"].tolist(), [10, 20])
        self.assertEqual(n.generators.loc[("cold_year", "gas"), "marginal_cost"], 12)
        self.assertEqual(
            n.generators_t.marginal_cost["cold_year", "peak"].tolist(), [6, 12]
        )

    def test_fuel_only_preserves_non_fuel_cost(self):
        self.n.generators.loc["gas", "fuel_cost"] = 8.0
        self.case["structured_scenario"] = {
            "name": "modify_components",
            "params": {
                "rules": [
                    {
                        "component": "Generator",
                        "attribute": "marginal_cost",
                        "carrier": ["CCGT"],
                        "operation": "scale_fuel",
                        "value": 1.5,
                    }
                ]
            },
        }
        self.build()
        costs = self.n.generators.marginal_cost
        self.assertEqual(costs["base", "gas"], 10)
        self.assertEqual(costs["cold_year", "gas"], 14)

    def test_weather_only(self):
        del self.case["structured_scenario"]
        self.build()
        self.assertEqual(self.n.loads_t.p_set["cold_year", "city"].tolist(), [10, 20])

    def test_missing_hours(self):
        self.source.set_snapshots(self.source.snapshots[:1])
        with self.assertRaisesRegex(ValueError, "Missing calendar hours"):
            self.build()

    def test_weather_shortcut(self):
        config = yaml.safe_load(Path("config/test/config.stochastic.weather.yaml").read_text())
        config["electricity"] = {"renewable_carriers": ["solar"]}
        runs = weather_runs(config, {})
        name = "europe-2014-era5"
        parent = config["run"]["name"]
        self.assertEqual(list(runs), [f"{parent}/weather/{name}"])
        child = runs[f"{parent}/weather/{name}"]
        self.assertFalse(child["stochastic_scenarios"]["enable"])
        self.assertEqual(child["snapshots"]["end"], "2014-03-07 23:00:00")
        self.assertEqual(child["atlite"]["default_cutout"], name)
        base = self.path.parent / parent / "networks/composed_2050.nc"
        target = Path(weather_network(base, name))
        target.parent.mkdir(parents=True)
        self.source.set_snapshots(self.n.snapshots.map(lambda t: t.replace(year=2014)))
        self.source.generators_t.p_max_pu["pv"] = [0.4, 0.6]
        self.source.storage_units_t.inflow["dam"] = [3, 4]
        self.source.export_to_netcdf(target)
        settings = resolve_weather(self.n, config, config["stochastic_scenarios"], base)
        apply_stochastic_config(self.n, config, settings)
        pv = self.n.generators_t.p_max_pu
        self.assertEqual(pv["reference", "pv"].tolist(), [0.1, 0.2])
        for scenario in ["weather_2014", "high_demand"]:
            self.assertEqual(pv[scenario, "pv"].tolist(), [0.4, 0.6])
            self.assertEqual(self.n.storage_units_t.inflow[scenario, "dam"].tolist(), [3, 4])
        self.assertEqual(self.n.loads_t.p_set["high_demand", "city"].tolist(), [11, 22])
        self.assertEqual(self.n.loads_t.p_set["weather_2014", "city"].tolist(), [10, 20])

    def test_nested_weather_inherits_parent(self):
        config = {
            "run": {"name": ["a", "b"]},
            "snapshots": {"start": "2013-01-01", "end": "2013-12-31 23:00"},
            "atlite": {"default_cutout": "europe-2013"},
            "stochastic_scenarios": {"enable": False},
        }
        parents = {
            "a": {
                "clustering": {"cluster_network": {"n_clusters": 5}},
                "stochastic_scenarios": {
                    "enable": True,
                    "scenarios": {"x": {"weather": "europe-2012"}},
                },
            },
            "b": {},
        }
        runs = weather_runs(config, parents)
        self.assertEqual(list(runs), ["a/weather/europe-2012"])
        self.assertEqual(runs["a/weather/europe-2012"]["clustering"], parents["a"]["clustering"])
        self.assertTrue(parents["a"]["stochastic_scenarios"]["enable"])

# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pandas as pd
import pypsa
import yaml

from scripts.build_stochastic_network import apply_stochastic_config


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
        self.assertEqual(n.generators_t.p_max_pu["cold_year", "pv"].tolist(), [0.4, 0.6])
        self.assertEqual(n.storage_units_t.inflow["cold_year", "dam"].tolist(), [3, 4])
        self.assertEqual(n.loads_t.p_set["cold_year", "city"].tolist(), [11, 22])
        self.assertEqual(n.loads_t.p_set["base", "city"].tolist(), [10, 20])
        self.assertEqual(n.generators.loc[("cold_year", "gas"), "marginal_cost"], 12)
        self.assertEqual(n.generators_t.marginal_cost["cold_year", "peak"].tolist(), [6, 12])

    def test_weather_only(self):
        del self.case["structured_scenario"]
        self.build()
        self.assertEqual(self.n.loads_t.p_set["cold_year", "city"].tolist(), [10, 20])

    def test_missing_hours(self):
        self.source.set_snapshots(self.source.snapshots[:1])
        with self.assertRaisesRegex(ValueError, "Missing calendar hours"):
            self.build()

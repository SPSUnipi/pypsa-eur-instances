#!/usr/bin/env bash
# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
# SPDX-License-Identifier: MIT

# From the repository root:
# bash test/run_weather_gurobi.sh
set -euo pipefail

# Use the same test-only 10% CO2 budget for both solves.
configs=(config/test/config.stochastic.weather.yaml config/test/config.stochastic.weather.co2.yaml)
pixi run --locked snakemake -j 4 all "$@" --configfile "${configs[@]}"
pixi run --locked snakemake -j 4 all "$@" --configfile "${configs[@]}" config/test/config.stochastic.weather.noUC.yaml

<!--
SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
SPDX-License-Identifier: CC-BY-4.0
-->

# SMS++ configurations

The files used by the `smspp-*` entries of `solving.solver_options` in
`config/config.default.yaml`, each of which names its `configfile`. A form is
run as any other solver, e.g., on the smallest instances (Italy, 5 nodes,
`th_24c24`):

```bash
# capacity expansion, smspp-ucblock (and gurobi-default with __gurobi.nc)
snakemake --cores 32 \
  --configfile config/instances/capacity-expansion/power-IT-noUC.yaml \
  results/capacity-expansion-power-IT-noUC/th_24c24/networks/base_s_5_elec__smspp.nc

# two-stage stochastic, 10 demand scenarios, smspp-tssb-ib-par
snakemake --cores 32 \
  --configfile config/instances/tssb/power-IT-noUC.yaml \
  --config "run={scenarios: {file: config/instances/scenarios/tssb/scenarios-power.yaml}}" \
  results/capacity-expansion-tssb-power-IT-noUC/th_24c24_demand_10/networks/base_s_5_elec__smspp.nc
```

The expected value is the total cost, i.e., `objective + objective_constant`
of the solved network (SMS++ writes it all in `objective`); the methods stop
at a relative gap of 1e-5, so two forms agree to about that.

| instance | `gurobi-default` | SMS++ form | SMS++ |
|---|---:|---|---:|
| capacity expansion, 5 nodes, `th_24c24` | 16733887343 | `smspp-ucblock` | 16733887343 |
| TSSB, 5 nodes, `th_24c24_demand_10` | 16291535755 | `smspp-tssb-ib-par` | 16291466248 |

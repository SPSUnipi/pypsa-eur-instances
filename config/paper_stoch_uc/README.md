# Paper on stochastic unit commitment

Choose `2030/config.IT.yaml`, `2030/config.EU.yaml`, `2040/config.IT.yaml` or
`2040/config.EU.yaml`. All four use the same `scenarios.yaml` template.
Each defaults to one deterministic 24-day case without UC (5 nodes for Italy).
Set `run.name` to a name, a list, or `all` for all 60 Italian or 30 European runs.
Italy expands each entry with `cluster_counts: [5, 20]`. Europe uses one node
per country. The 2040 prefixes remain `paper-IT` and `paper-EU`. The 2030
prefixes are `paper-2030-IT` and `paper-2030-EU`.

## Assumptions

| Planning horizon | Technology cost year | CO2 price (EUR/t) | ERA5 years |
| --- | --- | --- | --- |
| 2030 | 2030 | 97.5 | 2013–2022 |
| 2040 | 2035 | 297.5 | 2013–2022 |

Neither horizon has an emissions cap or floor. Both use the 2013 demand
profile. The annual targets below use the same relative changes in both
horizons. Each 2030 target equals the 2030 base times the corresponding
2040 target divided by the 2040 base. Only the displayed values are rounded.

| Region | Quantity | D1 | D2 | D3 (base) | D4 | D5 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| IT | Change (%) | -7.417 | -3.708 | 0.000 | 3.708 | 7.417 |
| IT | 2030 (TWh) | 283.304 | 294.652 | 306.000 | 317.348 | 328.696 |
| IT | 2040 (TWh) | 362.000 | 376.500 | 391.000 | 405.500 | 420.000 |
| EU | Change (%) | -8.419 | -4.209 | 0.000 | 4.223 | 8.446 |
| EU | 2030 (TWh) | 2676.003 | 2799.002 | 2922.000 | 3045.393 | 3168.785 |
| EU | 2040 (TWh) | 3394.000 | 3550.000 | 3706.000 | 3862.500 | 4019.000 |

## Running the workflow

| Field | Choices |
| --- | --- |
| Sampled blocks | 24d, 120d |
| Commitment | noUC, UC-agg, UC-unit |
| Uncertainty | det, s12, s54, s128, s250 |
| Italian suffix only | __c5, __c20 |

Run from the repository root. Generate the regional run files before any run, including deterministic cases.
Repeat after editing `uncertainty.yaml` or `scenarios.yaml`.

```bash
paper=config/paper_stoch_uc
year=2030  # or 2040
pixi run --locked python "$paper/generate.py"

pixi run --locked snakemake -n -j 32 compare_solver_outputs --configfile "$paper/$year/config.IT.yaml" \
  --config 'run={name: [24d-UC-unit-s12__c5, 120d-noUC-det__c20]}'

pixi run --locked snakemake -n -j 32 compare_solver_outputs --configfile "$paper/$year/config.EU.yaml" \
  --config 'run={name: 120d-UC-agg-s54}'
```

Remove `-n` to execute. Each region uses one run file per horizon and shares four stochastic inputs across horizons.
Scenario names such as `w2013_d2_p4` use one-based demand and joint price indices.
Each sample is nested in the next and uses equal probabilities. Deterministic
runs and s12 use D3, s54 uses D1/D3/D5, and s128 and s250 use all levels.
The load scaling factor divides D3 by the weighted 2013 reference for the
selected area and resolution. Stochastic factors then scale D3 to the requested
annual TWh. Update the reference totals if the input profiles or sampling change.

In `scenarios.yaml`, YAML anchors reuse configuration sections. All runs cover
electricity only and keep OCGT and CCGT capacities fixed. Only UC-unit keeps
individual plants for the carriers in `data/unit_commitment.csv`. The sampled blocks share a timeline, so
check ramping, minimum up/down times and storage dynamics across block boundaries.

Demand factors scale each bus's aggregate electricity load. Gas and oil factors
use `scale_fuel` on generators selected by carrier. This adds the change in fuel
cost per MWh of electricity to the marginal cost, preserving variable O&M and CO2 costs.
This operation requires static fuel prices and newly composed networks.

Both regions and horizons use the base fuel prices in `fuel_prices.csv`
(75.01 EUR/MWh for gas and 51.77 EUR/MWh for oil). Prices are per MWh of fuel input on a lower heating value (LHV) basis.
The model divides by generator efficiency once. The deterministic case and
P3 use the base prices. P1 through P5 apply joint gas and oil factors of
0.5, 0.75, 1, 3 and 5.

## Solvers

All PyPSA runs use `gurobi-default` with only `TimeLimit` changed to 86400 s.
For stochastic noUC runs, `compare_solver_outputs` requests both Gurobi and
`smspp-tssb-ib-par`. Gurobi
remains the primary solver for plots and summaries. Without ThermalUnitBlock,
`renewable_marginal_cost` covers conventional generators too. The SMS++
parameter list also includes demand, renewable availability and hydro inflows.

TODO: specify SMS++ configurations for UC-agg and UC-unit. These cases
currently run only with Gurobi.

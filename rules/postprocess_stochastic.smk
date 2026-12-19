# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT


if (
    config["stochastic_scenarios"]["export"]["average"]
    or config["stochastic_scenarios"]["postprocess"]["use_average"]
):

    rule export_stochastic_average:
        """Export a probability-weighted view of a stochastic solution."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}.nc",
        output:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__avg.nc",
        log:
            python=RESULTS
            + "logs/export_stochastic_views/solved_{horizon}_{solver}__avg.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/export_stochastic_views/solved_{horizon}_{solver}__avg"
            )
        threads: 1
        resources:
            mem_mb=8000,
        params:
            scenarios_file=config_provider("stochastic_scenarios", "file"),
            mode="average",
        message:
            "Exporting deterministic average view from stochastic solution"
        script:
            scripts("export_stochastic_views.py")


if config["stochastic_scenarios"]["export"]["scenarios"] or RUN_STOCHASTIC_POSTPROCESS:

    rule export_stochastic_scenario:
        """Export a deterministic view of one solved stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}.nc",
        output:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
        log:
            python=RESULTS
            + "logs/export_stochastic_views/solved_{horizon}_{solver}__sc-{stoch_scenario}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/export_stochastic_views/solved_{horizon}_{solver}__sc-{stoch_scenario}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 1
        resources:
            mem_mb=8000,
        params:
            scenarios_file=config_provider("stochastic_scenarios", "file"),
            mode="scenario",
            scenario=lambda w: w.stoch_scenario,
        message:
            "Exporting deterministic scenario view from stochastic solution for {wildcards.stoch_scenario}"
        script:
            scripts("export_stochastic_views.py")


if RUN_STOCHASTIC_POSTPROCESS:

    rule plot_power_network_stochastic_scenario:
        """Plot the power network for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            regions=resources("onshore_regions.geojson"),
        output:
            map=RESULTS
            + "maps/static/stochastic_scenarios/{stoch_scenario}/solved_{solver}-costs-all_{horizon}.pdf",
        log:
            RESULTS
            + "logs/plot_power_network/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_power_network/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 2
        resources:
            mem_mb=10000,
        params:
            plotting=config_provider("plotting"),
            transmission_limit=config_provider("electricity", "transmission_limit"),
        message:
            "Plotting power network for stochastic scenario {wildcards.stoch_scenario}"
        script:
            scripts("plot_power_network.py")


    rule plot_hydrogen_network_stochastic_scenario:
        """Plot the hydrogen network for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            regions=resources("onshore_regions.geojson"),
        output:
            map=RESULTS
            + "maps/static/stochastic_scenarios/{stoch_scenario}/solved_{solver}-h2_network_{horizon}.pdf",
        log:
            RESULTS
            + "logs/plot_hydrogen_network/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_hydrogen_network/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 2
        resources:
            mem_mb=10000,
        params:
            plotting=config_provider("plotting"),
            foresight=config_provider("foresight"),
        message:
            "Plotting hydrogen network for stochastic scenario {wildcards.stoch_scenario}"
        script:
            scripts("plot_hydrogen_network.py")


    rule plot_gas_network_stochastic_scenario:
        """Plot the gas network for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            regions=resources("onshore_regions.geojson"),
        output:
            map=RESULTS
            + "maps/static/stochastic_scenarios/{stoch_scenario}/solved_{solver}-ch4_network_{horizon}.pdf",
        log:
            RESULTS
            + "logs/plot_gas_network/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_gas_network/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 2
        resources:
            mem_mb=10000,
        params:
            plotting=config_provider("plotting"),
        message:
            "Plotting methane network for stochastic scenario {wildcards.stoch_scenario}"
        script:
            scripts("plot_gas_network.py")


    rule plot_balance_map_stochastic_scenario:
        """Plot a static carrier balance map for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            regions=resources("onshore_regions.geojson"),
        output:
            RESULTS
            + "maps/static/stochastic_scenarios/{stoch_scenario}/solved_{horizon}_{solver}-balance_map_{carrier}.pdf",
        log:
            RESULTS
            + "logs/plot_balance_map/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}_{carrier}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_balance_map/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}_{carrier}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 1
        resources:
            mem_mb=8000,
        params:
            plotting=config_provider("plotting"),
            settings=lambda w: config_provider("plotting", "balance_map", w.carrier)(w),
        message:
            "Plotting balance map for stochastic scenario {wildcards.stoch_scenario} and carrier {wildcards.carrier}"
        script:
            scripts("plot_balance_map.py")


    rule plot_balance_map_interactive_stochastic_scenario:
        """Plot an interactive carrier balance map for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            regions=resources("onshore_regions.geojson"),
        output:
            RESULTS
            + "maps/interactive/stochastic_scenarios/{stoch_scenario}/solved_{horizon}_{solver}-balance_map_{carrier}.html",
        log:
            RESULTS
            + "logs/plot_balance_map_interactive/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}_{carrier}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_interactive_map/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}_{carrier}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 1
        resources:
            mem_mb=8000,
        params:
            settings=lambda w: config_provider(
                "plotting", "balance_map_interactive", w.carrier
            )(w),
        message:
            "Plotting interactive balance map for stochastic scenario {wildcards.stoch_scenario} and carrier {wildcards.carrier}"
        script:
            scripts("plot_balance_map_interactive.py")


    rule make_summary_stochastic_scenario:
        """Compute summary statistics for one stochastic scenario."""
        input:
            networks=[
                RESULTS + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc"
            ],
        output:
            nodal_costs=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/nodal_costs_{horizon}_{solver}.csv",
            nodal_capacities=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/nodal_capacities_{horizon}_{solver}.csv",
            nodal_capacity_factors=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/nodal_capacity_factors_{horizon}_{solver}.csv",
            capacity_factors=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/capacity_factors_{horizon}_{solver}.csv",
            costs=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/costs_{horizon}_{solver}.csv",
            capacities=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/capacities_{horizon}_{solver}.csv",
            curtailment=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/curtailment_{horizon}_{solver}.csv",
            energy=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/energy_{horizon}_{solver}.csv",
            energy_balance=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/energy_balance_{horizon}_{solver}.csv",
            nodal_energy_balance=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/nodal_energy_balance_{horizon}_{solver}.csv",
            prices=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/prices_{horizon}_{solver}.csv",
            weighted_prices=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/weighted_prices_{horizon}_{solver}.csv",
            market_values=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/market_values_{horizon}_{solver}.csv",
            metrics=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/metrics_{horizon}_{solver}.csv",
            cumulative_costs=RESULTS
            + "csvs/stochastic_scenarios/{stoch_scenario}/individual/cumulative_costs_{horizon}_{solver}.csv",
        log:
            RESULTS
            + "logs/make_summary/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/make_summary/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 1
        resources:
            mem_mb=8000,
        params:
            foresight=config_provider("foresight"),
            planning_horizons=lambda w: [int(w.horizon)],
        message:
            "Creating summary statistics for stochastic scenario {wildcards.stoch_scenario}"
        script:
            scripts("make_summary.py")


    rule plot_balance_timeseries_stochastic_scenario:
        """Plot balance time series for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            rc="matplotlibrc",
        output:
            directory(
                RESULTS
                + "graphics/stochastic_scenarios/{stoch_scenario}/balance_timeseries/{horizon}_{solver}"
            ),
        log:
            RESULTS
            + "logs/plot_balance_timeseries/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_balance_timeseries/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 16
        resources:
            mem_mb=10000,
        params:
            plotting=config_provider("plotting"),
            snapshots=config_provider("snapshots"),
            drop_leap_day=config_provider("enable", "drop_leap_day"),
        message:
            "Plotting energy balance time series for stochastic scenario {wildcards.stoch_scenario}"
        script:
            scripts("plot_balance_timeseries.py")


    rule plot_heatmap_timeseries_stochastic_scenario:
        """Plot time-series heatmaps for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            rc="matplotlibrc",
        output:
            directory(
                RESULTS
                + "graphics/stochastic_scenarios/{stoch_scenario}/heatmap_timeseries/{horizon}_{solver}"
            ),
        log:
            RESULTS
            + "logs/plot_heatmap_timeseries/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_heatmap_timeseries/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        threads: 16
        resources:
            mem_mb=10000,
        params:
            plotting=config_provider("plotting"),
            snapshots=config_provider("snapshots"),
            drop_leap_day=config_provider("enable", "drop_leap_day"),
        message:
            "Plotting heatmap time series for stochastic scenario {wildcards.stoch_scenario}"
        script:
            scripts("plot_heatmap_timeseries.py")


    rule plot_interactive_bus_balance_stochastic_scenario:
        """Plot interactive bus balances for a stochastic scenario."""
        input:
            network=RESULTS
            + "networks/solved_{horizon}_{solver}__sc-{stoch_scenario}.nc",
            rc="matplotlibrc",
        output:
            directory=directory(
                RESULTS
                + "graphics/stochastic_scenarios/{stoch_scenario}/interactive_bus_balance/{horizon}_{solver}"
            ),
        log:
            RESULTS
            + "logs/plot_interactive_bus_balance/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}.log",
        benchmark:
            (
                RESULTS
                + "benchmarks/plot_interactive_bus_balance/stochastic_scenarios/{stoch_scenario}_solved_{horizon}_{solver}"
            )
        wildcard_constraints:
            stoch_scenario=STOCHASTIC_SCENARIO_PATTERN,
        resources:
            mem_mb=20000,
        params:
            plotting=config_provider("plotting"),
            snapshots=config_provider("snapshots"),
            drop_leap_day=config_provider("enable", "drop_leap_day"),
            bus_name_pattern=config_provider(
                "plotting", "interactive_bus_balance", "bus_name_pattern"
            ),
        message:
            "Plotting interactive bus balance for stochastic scenario {wildcards.stoch_scenario}"
        script:
            scripts("plot_interactive_bus_balance.py")


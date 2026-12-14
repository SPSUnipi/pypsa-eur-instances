# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT


localrules:
    all,
    cluster_networks,


rule process_costs:
    """Collects the processed technology cost tables for all runs and planning horizons."""
    input:
        expand(
            resources("costs_{horizon}_processed.csv"),
            run=config["run"]["name"],
            horizon=config["planning_horizons"],
        ),


rule cluster_networks:
    """Collects the clustered networks and bus maps for all runs."""
    input:
        expand(
            resources("networks/clustered.nc"),
            run=config["run"]["name"],
        ),
        expand(
            resources("busmap.csv"),
            run=config["run"]["name"],
        ),


rule compose_networks:
    """Collects the composed networks for all runs and planning horizons."""
    input:
        expand(
            resources("networks/composed_{horizon}.nc"),
            run=config["run"]["name"],
            horizon=config["planning_horizons"],
        ),


rule solve_networks:
    """Collects the solved networks for all runs at the final planning horizon."""
    input:
        expand(
            RESULTS + "networks/solved_{horizon}.nc",
            run=config["run"]["name"],
            horizon=config["planning_horizons"][-1],
        ),


rule solve_operations_networks:
    """Collects the operational dispatch networks for all runs and planning horizons."""
    input:
        expand(
            RESULTS + "networks/operations_{horizon}.nc",
            run=config["run"]["name"],
            horizon=(
                config["planning_horizons"][-1]
                if config["foresight"] == "perfect"
                else config["planning_horizons"]
            ),
        ),

rule compare_solver_outputs:
    """Collect comparisons of solved networks and benchmark measurements."""
    input:
        expand(
            RESULTS + "csvs/solver_comparison/summary_{horizon}.csv",
            horizon=(
                config["planning_horizons"][-1:]
                if config["foresight"] == "perfect"
                else config["planning_horizons"]
            ),
            run=config["run"]["name"],
        ),


rule solve_stochastic_networks:
    """Collect stochastic solutions for the configured solvers."""
    input:
        expand(
            RESULTS
            + "networks/solved_{horizon}_{solver}.nc",
            horizon=config["planning_horizons"],
            run=config["run"]["name"],
            solver=solver_names(),
        ),
    message:
        "Solving stochastic network problems"

rule solve_stochastic_average_networks:
    """Collect probability-weighted views of stochastic solutions."""
    input:
        expand(
            RESULTS
            + "networks/solved_{horizon}_{solver}__avg.nc",
            horizon=config["planning_horizons"],
            run=config["run"]["name"],
            solver=solver_names(),
        ),
    message:
        "Solving stochastic network problems"


def stochastic_postprocess_paths(w):
    if not RUN_STOCHASTIC_POSTPROCESS:
        return []
    outputs = [
        "csvs/stochastic_scenarios/{stoch_scenario}/individual/costs_{horizon}_{solver}.csv",
        "maps/static/stochastic_scenarios/{stoch_scenario}/solved_{solver}-costs-all_{horizon}.pdf",
        "graphics/stochastic_scenarios/{stoch_scenario}/balance_timeseries/{horizon}_{solver}",
        "graphics/stochastic_scenarios/{stoch_scenario}/heatmap_timeseries/{horizon}_{solver}",
    ]
    return [
        path
        for run_name in ensure_list(config["run"]["name"])
        for path in expand(
            [RESULTS + output for output in outputs],
            run=run_name,
            horizon=config_provider("planning_horizons")({"run": run_name}),
            solver=solver_names({"run": run_name}),
            stoch_scenario=stochastic_scenario_names({"run": run_name}),
        )
    ]


rule postprocess_stochastic_networks:
    """Collect plots and summary tables for individual stochastic scenarios."""
    input:
        stochastic_postprocess_paths,


def balance_map_paths(w, kind=None):
    """Balance map targets; `kind` is "static", "interactive" or None for both."""
    if config["foresight"] == "perfect":
        return []
    kinds = ["static", "interactive"] if kind is None else [kind]
    paths = []
    for k in kinds:
        cfg_key = "balance_map" if k == "static" else "balance_map_interactive"
        ext = "pdf" if k == "static" else "html"
        paths.extend(
            expand(
                RESULTS + f"maps/{k}/balance_map_{{carrier}}_{{horizon}}.{ext}",
                run=config["run"]["name"],
                horizon=config["planning_horizons"],
                carrier=config_provider("plotting", cfg_key, "bus_carriers")(w),
            )
        )
    return paths


def sector_network_plot_paths(w):
    """Hydrogen and methane network map targets if the sector model builds them."""
    if config["foresight"] == "perfect" or not config_provider("sector", "enabled")(w):
        return []
    networks = {"H2_network": "h2", "gas_network": "ch4"}
    return [
        path
        for key, name in networks.items()
        if config_provider("sector", key)(w)
        for path in expand(
            RESULTS + f"maps/static/{name}_network_{{horizon}}.pdf",
            horizon=config["planning_horizons"],
            run=config["run"]["name"],
        )
    ]


rule plot_balance_maps:
    """Collects the static and interactive balance maps for all runs, horizons and carriers."""
    input:
        static=lambda w: balance_map_paths(w, "static"),
        interactive=lambda w: balance_map_paths(w, "interactive"),


rule plot_balance_maps_static:
    """Collects the static balance maps for all runs, horizons and carriers."""
    input:
        lambda w: balance_map_paths(w, "static"),


rule plot_balance_maps_interactive:
    """Collects the interactive balance maps for all runs, horizons and carriers."""
    input:
        lambda w: balance_map_paths(w, "interactive"),


rule plot_power_networks:
    """Collects the clustered power network maps for all runs."""
    input:
        (
            expand(
                resources("maps/clustered_network.pdf"),
                run=config["run"]["name"],
            )
            if config["foresight"] != "perfect"
            else []
        ),

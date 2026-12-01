# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT


localrules:
    all,
    cluster_networks,


rule process_costs:
    input:
        expand(
            resources("costs_{horizon}_processed.csv"),
            run=config["run"]["name"],
            horizon=config["planning_horizons"],
        ),


rule cluster_networks:
    input:
        expand(
            resources("networks/clustered.nc"),
            run=config["run"]["name"],
        ),
        expand(
            resources("busmap.csv"),
            run=config["run"]["name"],
        ),
    message:
        "Collecting clustered network files"


rule compose_networks:
    input:
        expand(
            resources("networks/composed_{horizon}.nc"),
            run=config["run"]["name"],
            horizon=config["planning_horizons"],
        ),
    message:
        "Collecting composed network files"


rule solve_networks:
    input:
        expand(
            RESULTS + "networks/solved_{horizon}.nc",
            run=config["run"]["name"],
            horizon=config["planning_horizons"][-1],
        ),
    message:
        "Collecting solved network files"


rule solve_operations_networks:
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
    message:
        "Collecting operational dispatch network files"

rule compare_solver_outputs:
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
            stoch_scenario=STOCHASTIC_SCENARIOS,
        )
    ]


rule postprocess_stochastic_networks:
    input:
        stochastic_postprocess_paths,


def balance_map_paths(kind, w):
    """
    kind = "static" or "interactive"
    """
    cfg_key = "balance_map" if kind == "static" else "balance_map_interactive"
    ext = "pdf" if kind == "static" else "html"

    if config["foresight"] == "perfect":
        return []

    return expand(
        RESULTS + f"maps/{kind}/balance_map_{{carrier}}_{{horizon}}.{ext}",
        run=config["run"]["name"],
        horizon=config["planning_horizons"],
        carrier=config_provider("plotting", cfg_key, "bus_carriers")(w),
    )


rule plot_balance_maps:
    input:
        static=lambda w: balance_map_paths("static", w),
        interactive=lambda w: balance_map_paths("interactive", w),
    message:
        "Plotting energy balance maps"


rule plot_balance_maps_static:
    input:
        lambda w: balance_map_paths("static", w),


rule plot_balance_maps_interactive:
    input:
        lambda w: balance_map_paths("interactive", w),


rule plot_power_networks:
    input:
        (
            expand(
                resources("maps/clustered_network.pdf"),
                run=config["run"]["name"],
            )
            if config["foresight"] != "perfect"
            else []
        ),
    message:
        "Plotting clustered power network topology"

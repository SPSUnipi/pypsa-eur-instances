# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT

def stochastic_inputs(wildcards):
    """Track scenario definitions and their deterministic weather networks."""
    settings = config_provider("stochastic_scenarios")(wildcards)
    if not settings.get("enable", settings.get("enabled", False)):
        return []
    paths = []
    external = {}
    if filename := settings.get("file"):
        paths.append(filename)
        with open(filename) as stream:
            external = yaml.safe_load(stream) or {}
    scenarios = settings.get("scenarios", external.get("scenarios", {}))
    for spec in scenarios.values():
        if isinstance(spec, dict) and "cutout" in spec:
            paths.append(spec["cutout"]["network"])
    return list(dict.fromkeys(paths))


rule build_stochastic_network:
    """Apply stochastic scenarios to a composed network."""
    input:
        network=resources("networks/composed_{horizon}.nc"),
        scenario_files=stochastic_inputs,
    output:
        network=resources("networks/stochastic_{horizon}.nc"),
        config=RESULTS
        + "configs/config.stochastic_{horizon}.yaml",
    log:
        python=RESULTS
        + "logs/build_stochastic_network/stochastic_{horizon}_python.log",
    benchmark:
        RESULTS
        + "benchmarks/build_stochastic_network/stochastic_{horizon}"
    shadow:
        shadow_config
    threads: 1
    resources:
        mem_mb=config_provider("solving", "mem_mb"),
        runtime=config_provider("solving", "runtime", default="1h"),
    params:
        solving=solving_for_solver,
        foresight=config_provider("foresight"),
        sector=config_provider("sector"),
        co2_sequestration_potential=config_provider(
            "sector", "co2_sequestration_potential", default=200
        ),
        stochastic_scenarios=config_provider("stochastic_scenarios"),
    message:
        "Building stochastic network"
    script:
        scripts("build_stochastic_network.py")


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

# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT

from scripts._weather import weather_network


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
    base = resources("networks/composed_{horizon}.nc").format(**dict(wildcards))
    default = config_provider("atlite", "default_cutout")(wildcards)
    for spec in scenarios.values():
        if isinstance(spec, dict) and "weather" in spec and spec["weather"] != default:
            paths.append(weather_network(base, spec["weather"]))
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


def solve_input_network(w):
    stem = (
        "stochastic"
        if config_provider("stochastic_scenarios", "enable")(w)
        else "composed"
    )
    return resources(f"networks/{stem}_{{horizon}}.nc")


rule solve_network:
    """Optimises investment and dispatch for one planning horizon to minimise total system cost."""
    input:
        network=solve_input_network,
    output:
        network=RESULTS + "networks/solved_{horizon}.nc",
        config=RESULTS + "configs/solved_{horizon}.yaml",
        model=(
            RESULTS + "models/solved_{horizon}.nc"
            if config["solving"]["options"]["store_model"]
            else []
        ),
    log:
        solver=normpath(RESULTS + "logs/solve_network/solver_{horizon}.log"),
        memory=RESULTS + "logs/solve_network/memory_{horizon}.log",
        python=RESULTS + "logs/solve_network/python_{horizon}.log",
        failure_benchmark=RESULTS + "benchmarks/solve_network/solved_{horizon}.failed",
    benchmark:
        RESULTS + "benchmarks/solve_network/solved_{horizon}"
    shadow:
        shadow_config
    threads: solver_threads
    resources:
        mem_mb=config_provider("solving", "mem_mb"),
        runtime=config_provider("solving", "runtime", default="6h"),
    params:
        solving=solving_for_solver,
        smspp_benchmark=lambda w, output: str(
            Path(output.network).parent.parent
            / "benchmarks"
            / "solve_network"
            / (Path(output.network).stem + ".smspp")
        ),
        foresight=config_provider("foresight"),
        planning_horizons=config_provider("planning_horizons"),
        sector=config_provider("sector"),
        co2_sequestration_potential=config_provider(
            "sector", "co2_sequestration_potential"
        ),
        custom_extra_functionality=input_custom_extra_functionality,
    script:
        scripts("solve_network_supervisor.py")


use rule solve_network as solve_network_for_solver with:
    output:
        network=RESULTS + "networks/solved_{horizon}_{solver}.nc",
        config=RESULTS + "configs/solved_{horizon}_{solver}.yaml",
        model=(
            RESULTS + "models/solved_{horizon}_{solver}.nc"
            if config["solving"]["options"]["store_model"]
            else []
        ),
    wildcard_constraints:
        solver=r"(?!.*__(?:avg|sc-))[-+a-zA-Z0-9_.]+",
    log:
        solver=RESULTS + "logs/solve_network/solver_{horizon}_{solver}.log",
        memory=RESULTS + "logs/solve_network/memory_{horizon}_{solver}.log",
        python=RESULTS + "logs/solve_network/python_{horizon}_{solver}.log",
        failure_benchmark=RESULTS + "benchmarks/solve_network/solved_{horizon}_{solver}.failed",
    benchmark:
        RESULTS + "benchmarks/solve_network/solved_{horizon}_{solver}"


rule solve_operations_network:
    """Re-optimises dispatch only, holding the capacities from the solved network fixed."""
    input:
        network=RESULTS + "networks/solved_{horizon}.nc",
    output:
        network=RESULTS + "networks/operations_{horizon}.nc",
    log:
        solver=normpath(RESULTS + "logs/solve_operations_network/solver_{horizon}.log"),
        memory=RESULTS + "logs/solve_operations_network/memory_{horizon}.log",
        python=RESULTS + "logs/solve_operations_network/python_{horizon}.log",
    benchmark:
        (RESULTS + "benchmarks/solve_operations_network_{horizon}.log")
    shadow:
        shadow_config
    threads: solver_threads
    resources:
        mem_mb=config_provider("solving", "mem_mb"),
        runtime=config_provider("solving", "runtime", default="6h"),
    params:
        solving=config_provider("solving"),
        foresight=config_provider("foresight"),
        planning_horizons=config_provider("planning_horizons"),
        sector=config_provider("sector"),
        co2_sequestration_potential=config_provider(
            "sector", "co2_sequestration_potential"
        ),
        custom_extra_functionality=input_custom_extra_functionality,
    script:
        scripts("solve_operations_network.py")

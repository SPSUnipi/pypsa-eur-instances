# SPDX-FileCopyrightText: Contributors to PyPSA-Eur <https://github.com/pypsa/pypsa-eur>
#
# SPDX-License-Identifier: MIT

from types import SimpleNamespace

from pysmspp.smspp_tools import SMSPPSolverTool

from scripts.solve_network import run_smspp_optimization


def test_run_smspp_optimization_keeps_a_run_stopped_by_the_time_limit() -> None:
    result = SMSPPSolverTool("smspp_solver")
    result._status_code = 11
    smspp = SimpleNamespace(
        create_model=lambda **kwargs: None,
        solve_model=lambda **kwargs: ("failed", "Failed (11)"),
        result=result,
    )
    n = SimpleNamespace(optimize=SimpleNamespace(smspp=smspp))

    assert run_smspp_optimization(n, {}) == ("ok", "time_limit")

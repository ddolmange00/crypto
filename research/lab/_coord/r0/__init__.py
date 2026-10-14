"""R0 control-plane package.

Pure orchestration only: worker registry, task queue, dependency DAG,
approvals, handoffs, event log. This package MUST NOT generate alphas,
tune parameters, select backtest results, or run screening engines.
Purity is proven by research/lab/_coord/tests/test_r0_purity.py.
"""

__version__ = "0.1.0"

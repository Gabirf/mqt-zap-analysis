from mqt.qmap.na.zoned import InitialPlacementStrategy, prune_center, prune_periodic

from src.benchmarks import IpsConfig, run_batch
from src import ml, tuner
import optuna
import time

def main():
    benchmarks0 = {
        "qft": ("qft", [10, 20, 30, 40, 50]),
        "graphstate": ("graph", [10, 20, 30, 40, 50, 60, 70]),
    }

    list = [10, 20, 30, 40, 50, 60, 100, 200, 400]
    test = {"graphstate": ("graph", [10, 20, 30, 40, 50])}

    benchmarks1 = {
        "qaoa": ("qaoa", [10, 20, 30, 40, 50, 60, 70]),
        "qft": ("qft", [10, 20, 30, 40, 50, 60, 70]),
        "multiplier": ("arith", [8, 16, 32, 64]),
        "ghz": ("ghz", [10, 20, 30, 40, 50, 60, 70]),
        "graphstate": ("graph", [10, 20, 30, 40, 50, 60, 70]),
    }

    benchmarks2 = {
        "qaoa": ("qaoa", [10, 100, 200, 400]),
        "qft": ("qft", [10, 100, 200, 400, 800]),
        "multiplier": ("arith", [8, 16, 32, 64, 128, 256]),
        "ghz": ("ghz", [10, 100, 200, 400, 800, 1600]),
        "graphstate": ("graph", [10, 100, 200, 400, 800]),
        "3regular": ("3regular", list)
    }

    benchmarks_prune = {
        "qft": ("qft", [10, 100, 200, 400, 800]),
        "ghz": ("ghz", [10, 100, 200, 400, 800, 1600, 2000]),
        "graphstate": ("graph", [10, 100, 200, 400, 800]),
        "3regular": ("3regular", list)
    }

    benchmarks_regular = {
        "3regular": ("3regular", list)
    }
    benchmarks_qft = {
        "qft": ("qft", [10, 100, 200, 400, 800])
    }
    benchmarks_3reg = {
        "3regular": ("3regular", list)
    }

    IPS = InitialPlacementStrategy
    ips_list = [
        IpsConfig(),  # Default
        IpsConfig(IPS.ZAP),
        IpsConfig(IPS.ASP),
        IpsConfig(IPS.VIPER),
        IpsConfig(IPS.COBRA),
    ]

    ips_cobra = [
        IpsConfig(IPS.COBRA),
        IpsConfig(IPS.COBRA, prune=lambda col, ctx: col % 2 == 0)
    ]

    ips_asp = [
        IpsConfig(IPS.ASP),
        IpsConfig(IPS.ASP, prune=prune_periodic())
    ]

    tmp = {"qft": ("qft", [10])}
    ips_tmp = [IpsConfig(IPS.VIPER)]

    # input("Waiting for debugger: press Enter to proceed...")
    # utils.batch_transpiler(tmp2)
    """t0 = time.perf_counter()
    run_batch(
        benchmarks1,
        100,
        ips_list=ips_list,
        architecture="square_architecture.json",
        purpose="test parallel",
        zap=False
    )
    t1 = time.perf_counter()
    run_batch(
        benchmarks1,
        101,
        ips_list=ips_list,
        architecture="square_architecture.json",
        parallel=False,
        purpose="test parallel",
        zap=False
    )
    t2 = time.perf_counter()

    print(f"Parallel time: {t1 - t0}, Sequential time: {t2 - t1}")"""

    benchmarks_smoke = {
        "qft": ("structured", [8]),
        "ae": ("structured", [8]),
        "graphstate": ("irregular", [8]),
        "qaoa": ("irregular", [8]),
        "vqe_real_amp": ("variational", [8]),
        "draper_qft_adder": ("arith", [4]),
        "multiplier": ("arith", [4]),
    }

    t0 = time.perf_counter()
    df = ml.model_data_generator(benchmarks_smoke, "square_architecture.json", batch_id=999, use_cache=True)
    t1 = time.perf_counter()
    print(f"Data generation: {t1 - t0:.2f}s ({len(df)} rows)")

    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=42))
    study.optimize(lambda trial: ml.evaluate_selector_cv(df, tuner.create_rf(trial)), n_trials=5)
    t2 = time.perf_counter()

    print(f"Optuna (5 trials): {t2 - t1:.2f}s")
    print(f"Best score: {study.best_value:.4f}")
    print(f"Best params: {study.best_params}")


if __name__ == "__main__":
    main()

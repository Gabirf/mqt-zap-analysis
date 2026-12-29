from sklearn.ensemble import RandomForestRegressor

from src.ml import model_benchmark_generator, model_data_generator, evaluate_selector_cv
import optuna

TEST_FAMILIES = {"qpeexact", "3regular", "vqe_two_local", "qftentangled"}


def create_rf(trial: optuna.trial.BaseTrial) -> RandomForestRegressor:
    return RandomForestRegressor(
        n_estimators=trial.suggest_int("rf_n_estimators", 50, 200),
        max_depth=trial.suggest_int("rf_max_depth", 2, 32),
        min_samples_leaf=trial.suggest_int("rf_min_samples_leaf", 1, 5),
        n_jobs=-1,
        random_state=42,
    )


def tune(
        size_config: str = "small",
        arch: str = "square_architecture.json",
        batch_id: int = 27,
        n_trials: int = 50,
        bench_path=None,
        use_cache: bool = True,
        test_families: set[str] = TEST_FAMILIES,
):
    benchmarks = model_benchmark_generator(size_config)
    df = model_data_generator(benchmarks, arch, batch_id, bench_path, use_cache)

    mask = df["family"].isin(test_families)
    train_df = df[~mask]
    test_df = df[mask]

    def objective(trial: optuna.Trial) -> float:
        model = create_rf(trial)
        return evaluate_selector_cv(train_df, model)

    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=42))
    study.optimize(objective, n_trials=n_trials)
    return study

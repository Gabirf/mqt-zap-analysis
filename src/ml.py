import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from qiskit.transpiler.passes.analysis import depth
from typing import Any, Protocol, Self, cast
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.model_selection import LeaveOneGroupOut, StratifiedGroupKFold
from sklearn.base import BaseEstimator, clone

from mqt.qmap.na.zoned import InitialPlacementStrategy as IPS

from src.config import ARCH_INPUT, CIRCUIT_INPUT, WORKSPACE_ROOT, MODEL_DIR
from src import utils
from src.benchmarks import IpsConfig, BenchmarkConfig, run_batch, prune_periodic


class Predictor(Protocol):
    def fit(self, X: Any, y: Any) -> Self: ...

    def predict(self, X: Any) -> np.ndarray: ...


# instance_id = bench_nN
META_COLS = ["family", "instance_id", "ips", "reverse"]
FEATURE_COLS = ["fill_ratio", "parallelism", "depth", "avg_degree", "interaction_concentration", "block_width",
                "corridor_width"]
TARGET_COL = "score"  # normalised transitions
REQUIRED_COLS = set(META_COLS + FEATURE_COLS + [TARGET_COL])

IPS_PRESETS = [IPS.Default, IPS.ASP, IPS.VIPER, IPS.COBRA]
PRUNE_PRESETS = [(2, 1), (4, 1), (4, 3), (5, 3), (5, 4), (6, 5), (7, 4), (7, 6), (8, 7), (9, 8)]

type ArmKey = tuple[str, bool]
type HyperModel = dict[ArmKey, Predictor]

default_model = RandomForestRegressor(
    n_estimators=100,  # Number of independent trees in the forest (default is 100)
    max_depth=6,  # Maximum depth of each individual tree (prevents overfitting)
    min_samples_leaf=2,  # Minimum rows required in a leaf node
    n_jobs=-1,  # Uses all available CPU cores to build trees in parallel
    random_state=42,
)


def config_generator() -> list[tuple[IPS, bool, int, int]]:
    return [(ips, reverse, bw, cw) for ips in IPS_PRESETS for reverse in (True, False) for bw, cw in PRUNE_PRESETS]


def print_max_scaled(start: int, step: float, steps: int):
    print(int(start * step ** (steps - 1)))


def mult_scaler(start: int, steps: int, scaler: float) -> list[int]:
    return [int(start * scaler ** n) for n in range(steps)]


def model_benchmark_generator(size_config: str) -> BenchmarkConfig:
    benchmark_categories = {
        "structured": (["qft", "dj", "qpeexact"], (8, 5), (8, 7), 2),  # 8..128 / 8..512
        "irregular": (["graphstate", "qaoa", "3regular"], (8, 6), (8, 7), 2),  # 8..256 / 8..512
        "variational": (["vqe_real_amp", "qnn", "vqe_two_local"], (8, 4), (8, 5), 2),  # 8..64  / 8..128
        "random": (["randomcircuit"], (8, 4), (8, 5), 2),  # 8..64  / 8..128
        "sequential": (["ghz", "wstate"], (16, 4), (32, 5), 2),  # 16..128 / 32..512
        "arith": (["draper_qft_adder", "cdkm_ripple_carry_adder", "multiplier"], (4, 4), (4, 5), 2),  # 8..32  / 8..64
        "combined": (["qftentangled"], (8, 5), (8, 7), 2),  # 8..128 / 8..512
    }

    if size_config == "auto":
        size_config = "big" if (os.cpu_count() or 1) >= 16 else "small"

    config: BenchmarkConfig = {}
    for dir, benchmark in benchmark_categories.items():
        bench_names, small, big, scaler = benchmark
        for bench_name in bench_names:
            config[bench_name] = (dir, mult_scaler(*(small if size_config == "small" else big), scaler))
    return config


def model_data_generator(
        benchmarks: BenchmarkConfig,
        arch: str,
        batch_id: int,
        bench_path: None | Path | str = None,
        use_cache: bool = False) -> pd.DataFrame:
    cache_path = WORKSPACE_ROOT / "batches" / f"batch_{batch_id}" / "ml_data.csv"
    if use_cache and cache_path.is_file():
        return pd.read_csv(cache_path)

    rows = []
    config = config_generator()
    utils.batch_transpiler(benchmarks)

    ips_list = [
        IpsConfig(ips, prune=prune_periodic(bw, cw), name=f"{ips.name} {bw}_{cw}", reverse=rev)
        for ips, rev, bw, cw in config
    ]

    for bench, (dir_name, nums) in benchmarks.items():
        for n in nums:
            circuit_path = CIRCUIT_INPUT / dir_name / f"{bench}_n{n}.qasm"
            ratio, parallelism, columns, avg_degree, interaction_concentration, depth = utils.extract(ARCH_INPUT / arch,
                                                                                                      circuit_path)

            for ips, rev, bw, cw in config:
                rows.append({
                    "category": dir_name,
                    "family": bench,
                    "instance_id": f"{bench}_n{n}",
                    "ips": str(ips),
                    "reverse": rev,
                    "fill_ratio": ratio,
                    "parallelism": parallelism,
                    "block_width": bw,
                    "corridor_width": cw,
                    "avg_degree": avg_degree,
                    "interaction_concentration": interaction_concentration,
                    "depth": depth
                })

    if bench_path:
        oracle = pd.read_csv(bench_path)
    else:
        oracle = run_batch(benchmarks, batch_id, ips_list, architecture=arch, purpose="Training new ML-model",
                           plot=False)
    model_data = pd.DataFrame(rows)
    assert len(model_data) == len(oracle), f"Row mismatch: model_data ({len(model_data)}) != oracle ({len(oracle)})"
    model_data["score"] = oracle["transitions"] / oracle.groupby(["benchmarks", "qubits"])["transitions"].transform(
        "min")

    model_data.to_csv(cache_path, index=False)
    return model_data


def hyper_model_generator(dataframe: pd.DataFrame, base_model: BaseEstimator) \
        -> HyperModel:
    missing = REQUIRED_COLS - set(dataframe.columns)
    hyper_model: dict[ArmKey, Predictor] = {}

    if missing:
        raise ValueError(f"DataFrame is missing required columns: {sorted(missing)}")

    for (ips, rev), arm_data in dataframe.groupby(["ips", "reverse"]):
        arm_model = cast(Predictor, clone(base_model))
        arm_model.fit(arm_data[FEATURE_COLS], arm_data[TARGET_COL])
        hyper_model[str(ips), bool(rev)] = arm_model
    return hyper_model


def save_hyper_model(hyper_model: HyperModel, path: Path) -> Path:
    if path.suffix != ".joblib":
        path = Path(f"{path}.joblib")
    path.parent.mkdir(parents=True, exist_ok=True)

    stem, suffix = path.stem, path.suffix
    candidate = path
    i = 1
    while candidate.exists():
        candidate = path.with_name(f"{stem}_{i}{suffix}")
        i += 1

    joblib.dump(hyper_model, candidate)
    return candidate


def load_hyper_model(path: Path) -> HyperModel:
    return joblib.load(path)


def train_model(benchmarks: BenchmarkConfig,
                arch: str,
                batch_id: int,
                model_name: str,
                bench_path: None | Path | str = None,
                use_cache: bool = False,
                model_type: BaseEstimator = default_model) -> HyperModel:
    model_data = model_data_generator(benchmarks, arch, batch_id, bench_path, use_cache)
    hyper_model = hyper_model_generator(model_data, model_type)
    saved_path = save_hyper_model(hyper_model, MODEL_DIR / model_name)
    print(f"Saved hyper-model to {saved_path}")
    return hyper_model


def ml_parameter_tester(dataframe: pd.DataFrame):
    print("test")
    logo = LeaveOneGroupOut()
    training_feedback_list: list[str] = list()

    missing = REQUIRED_COLS - set(dataframe.columns)
    if missing:
        raise ValueError(f"DataFrame is missing required columns: {sorted(missing)}")

    for train_idx, test_idx in logo.split(dataframe, groups=dataframe["family"]):
        train_data = dataframe.iloc[train_idx]
        test_data = dataframe.iloc[test_idx]
        held_out_family = test_data["family"].iloc[0]
        ArmKey = tuple[str, bool]
        models: dict[ArmKey, RandomForestRegressor] = {}

        for (ips, rev), arm_data in train_data.groupby(["ips", "reverse"]):
            model = RandomForestRegressor(
                n_estimators=100,  # Number of independent trees in the forest (default is 100)
                max_depth=6,  # Maximum depth of each individual tree (prevents overfitting)
                min_samples_leaf=2,  # Minimum rows required in a leaf node
                n_jobs=-1,  # Uses all available CPU cores to build trees in parallel
                random_state=42,
            )

            model.fit(arm_data[FEATURE_COLS], arm_data[TARGET_COL])
            models[str(ips), bool(rev)] = model

        for instance_id, instance_data in test_data.groupby("instance_id"):
            candidates = instance_data[FEATURE_COLS].drop_duplicates().reset_index(drop=True)

            best_pred = np.inf
            best_cfg = None

            for (ips, rev), model in models.items():
                predictions = model.predict(candidates)
                ips_best_idx = int(np.argmin(predictions))
                ips_best_pred = float(predictions[ips_best_idx])
                if ips_best_pred < best_pred:
                    best_pred = ips_best_pred
                    best_cand = candidates.iloc[ips_best_idx]
                    best_cfg = (ips, rev, int(best_cand["block_width"]), int(best_cand["corridor_width"]))

            picked_row = instance_data[
                (instance_data["ips"] == best_cfg[0])
                & (instance_data["reverse"] == best_cfg[1])
                & (instance_data["block_width"] == best_cfg[2])
                & (instance_data["corridor_width"] == best_cfg[3])
                ]
            picked_score = float(picked_row[TARGET_COL].iloc[0])

            oracle_idx = instance_data[TARGET_COL].idxmin()
            oracle_row = instance_data.loc[oracle_idx]
            oracle_cfg = (
                str(oracle_row["ips"]),
                bool(oracle_row["reverse"]),
                int(oracle_row["block_width"]),
                int(oracle_row["corridor_width"]),
            )
            true_score = float(oracle_row[TARGET_COL])
            training_feedback = f"{held_out_family} | {instance_id} | Picked: {best_cfg}, Prediction: {best_pred}, Truth: {picked_score} | Oracle: {oracle_cfg}, Score: {true_score}"
            print(training_feedback)
            training_feedback_list.append(training_feedback)


def evaluate_selector_cv(dataframe: pd.DataFrame, model: BaseEstimator):
    sgkf = StratifiedGroupKFold(n_splits=3)

    scores = []
    for train_idx, val_idx in sgkf.split(dataframe, y=dataframe["category"], groups=dataframe["family"]):
        train_df = dataframe.iloc[train_idx]
        val_df = dataframe.iloc[val_idx].copy()
        hyper_model = hyper_model_generator(train_df, model)

        for (ips, rev), arm_data in val_df.groupby(["ips", "reverse"]):
            val_df.loc[arm_data.index, "predicted"] = hyper_model[str(ips), bool(rev)].predict(arm_data[FEATURE_COLS])

        for _, family_df in val_df.groupby("family", sort=False):
            scores_group = []
            for _, val_group_df in family_df.groupby("instance_id", sort=False):
                winner = val_group_df.loc[val_group_df["predicted"].idxmin()]
                scores_group.append(winner["score"])
            scores.append(np.exp(np.mean(np.log(scores_group))))

    return float(np.exp(np.mean(np.log(scores))))


def selector(
        hyper_model: HyperModel,
        benchmarks: BenchmarkConfig | pd.DataFrame,
        arch: str,
) -> dict[tuple[str, str, int], IpsConfig]:
    best_cfgs = {}
    data = []

    if isinstance(benchmarks, dict):
        utils.batch_transpiler(benchmarks)

        for bench, (dir_name, nums) in benchmarks.items():
            for n in nums:
                circuit_path = CIRCUIT_INPUT / dir_name / f"{bench}_n{n}.qasm"
                arch_path = ARCH_INPUT / arch

                ratio, parallelism, _, avg_degree, interaction_concentration, depth = utils.extract(arch_path,
                                                                                                    circuit_path)

                for bw, cw in PRUNE_PRESETS:
                    data.append({
                        "circuit_key": (dir_name, bench, n),
                        "instance_id": f"{bench}_n{n}",
                        "fill_ratio": ratio,
                        "parallelism": parallelism,
                        "block_width": bw,
                        "corridor_width": cw,
                        "avg_degree": avg_degree,
                        "interaction_concentration": interaction_concentration,
                        "depth": depth
                    })

        dataframe = pd.DataFrame(data)
    else:
        dataframe = benchmarks
    # Run all 8 arm models -> 1 prediction column per (ips, reverse) arm
    predictions = pd.DataFrame(
        {arm: model.predict(dataframe[FEATURE_COLS]) for arm, model in hyper_model.items()},
        index=dataframe.index,
    )
    dataframe["best_arm"] = predictions.idxmin(axis=1)
    dataframe["best_score"] = predictions.min(axis=1)

    # Pick the best (arm + pruning) row for each circuit instance, preserving input order
    winners = dataframe.loc[dataframe.groupby("instance_id", sort=False)["best_score"].idxmin()]

    str_to_ips = {str(ips): ips for ips in IPS_PRESETS}
    for row in winners.itertuples(index=False):
        ips_str, rev = row.best_arm
        bw = int(row.block_width)
        cw = int(row.corridor_width)
        ips = str_to_ips[ips_str]
        best_cfgs[row.circuit_key] = IpsConfig(
            ips, prune=prune_periodic(bw, cw), name=f"{ips.name} {bw}_{cw}", reverse=bool(rev)
        )
    return best_cfgs

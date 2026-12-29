import os
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import nullcontext

from typing import Mapping, Any, NamedTuple

from collections.abc import Callable

import json
from collections import defaultdict
import re
import math
import pandas as pd
from dataclasses import dataclass

# local files
from src.config import *
from src import utils

from mqt.qmap.na.zoned import ZonedNeutralAtomArchitecture, RoutingAwareCompiler, InitialPlacementStrategy, \
    PruningContext, prune_center, prune_periodic
from mqt.core import load

type BenchmarkConfig = dict[str, tuple[str, list[int]]]


@dataclass
class IpsConfig:
    strategy: InitialPlacementStrategy = InitialPlacementStrategy.Default
    prune: Callable[[int, PruningContext], bool] | None = None
    name: str | None = None
    reverse: bool = False

    def __str__(self) -> str:
        base = self.name or f"{self.strategy.name}{' pruned' if self.prune else ''}"
        return f"{base} reverse" if self.reverse else base


# Silence IDE non-TTY warnings before importing term_image
from term_image.image import AutoImage, BlockImage, auto_image_class


# QMAP benchmark
def run_qmap(arch_path: Path, circuit_path: Path,
             ips_config: IpsConfig) \
        -> tuple[str, ZonedNeutralAtomArchitecture]:
    arch = ZonedNeutralAtomArchitecture.from_json_file(str(arch_path))
    compiler = RoutingAwareCompiler(
        arch,
        initial_placement_strategy=ips_config.strategy,
        pruning=ips_config.prune,
        reverse=ips_config.reverse,
        warn_unsupported_gates=True)

    circ = load(circuit_path)
    code = compiler.compile(circ)

    return code, arch


# ZAP benchmark
def run_zap(arch_path: str, circuit_path: Path, output_path: Path) -> None:
    from ZAP.zap.zap import Zap
    with open(str(arch_path), "r") as f:
        architecture = json.load(f)

    zap = Zap(
        benchmark=str(circuit_path),
        architecture=architecture,
        initial_mapping=[],
        output_dir=str(output_path),
        scheduling_strategy="asap_separate",
        placement_strategy="baseline",
        routing_strategy="baseline"
    )

    zap.solve(simulation=False, animation=False)


# ZAP output translation
def json_to_naviz_converter(input_path: Path, output_path: Path) -> None:
    with open(input_path, "r") as f:
        data = json.load(f)

    stages = data["stages"]["stage"]
    gate_lookup = data["gate_lookup"]
    lines = []

    stage_gate_lookups = {}

    for stage_id, stage in stages.items():
        stage_lookup = defaultdict(list)

        # Pair up each inner gate list with its corresponding index
        for gate_pair, idx in zip(stage["gates"], stage["idx"]):
            # Extract the single gate index from the duplicate list [g, g]
            gate_num = gate_pair[0]
            stage_lookup[gate_num].append(idx)

        stage_gate_lookups[stage_id] = stage_lookup

    print(f"test: {stage_gate_lookups.get("0")}")

    for inst in data["instructions"]:
        match inst["type"]:
            case "Init":
                for loc in inst["locs"]:
                    lines.append(f"atom ({loc['x']}, {loc['y']}) atom{loc['id']}\n")
            case "Activate":
                for q_idx in inst["qs"]:
                    lines.append(f"@+ load atom{q_idx}\n")
            case "BigMove" | "Park":
                for q_idx, loc in zip(inst["qs"], inst["locs"]):
                    lines.append(f"@+ move ({loc['x_end']}, {loc['y_end']}) atom{q_idx}\n")
            case "Deactivate":
                for q_idx in inst["qs"]:
                    lines.append(f"@+ store atom{q_idx}\n")
            case "1qGate":
                gate_id_lookup = stage_gate_lookups.get(str(inst["stage"]))
                gate_id_count = defaultdict(int)
                for q_idx, gate_idx in zip(inst["qs"], inst["gates"]):
                    count = gate_id_count[gate_idx]
                    gate_id_count[gate_idx] += 1
                    gate_id = gate_id_lookup[gate_idx][count]
                    gate = gate_lookup[str(gate_id)]["name"]
                    angle = gate_lookup[str(gate_id)]["params"][0]
                    lines.append(f"@+ {gate} {angle:.5f} atom{q_idx}\n")
            case "2qGate":
                lines.append(f"@+ cz zone_cz0\n")
            case "Crosstalk":
                pass
            case unknown:
                raise ValueError(f"Unsupported instruction type: {unknown}")

    with open(output_path, "w") as f:
        f.writelines(lines)


# Helper functions for simulation
def read_multi_line(data):
    lines = []
    for line in data:
        if line.strip() == "]":
            break
        lines.append(line)
    return lines


def zone_check(arch: dict, qubit_id: int, coords: tuple, zone_set: set):
    _, y = coords
    _, y2 = arch["entanglement_zones"][0]["offset"]

    if y >= int(y2):
        zone_set.add(qubit_id)
    else:
        zone_set.discard(qubit_id)


def cz_pairs(ids: set, locs: dict):
    coord_maps = defaultdict(dict)

    for q_id in ids:
        x, y = locs[q_id]
        coord_maps[y][x] = q_id

    for y in coord_maps:
        coord_maps[y] = dict(sorted(coord_maps[y].items()))

    pairs = []
    singles = []
    for coord_map in coord_maps.values():
        items = list(coord_map.items())
        i = 0
        n = len(items)

        while i < n:
            x1, id1 = items[i]

            if i + 1 < n:
                x2, id2 = items[i + 1]
                if (x2 - x1) <= 4:
                    pairs.append((id1, id2))
                    i += 2
                    continue

            singles.append(id1)
            i += 1

    return pairs, singles


def simulation(arch_path: Path, input_path: Path) -> dict[str, float | int]:
    qubit_count = 0
    gate1_count = 0
    gate2_count = 0
    zone_count = 0
    tran_count = 0
    talk_count = 0
    total_time = 0
    transfer_time = 0
    active_time = defaultdict(float)
    qubit_loc = {}
    ent_zone = set()

    with open(arch_path, "r") as f:
        arch = json.load(f)

    clean_chars = str.maketrans("", "", "(),\n@+")

    with open(input_path, "r") as data:
        for line in data:
            cleaned_line = line.translate(clean_chars).strip()

            if not cleaned_line:
                continue

            cmd, *args = cleaned_line.split()

            match cmd:
                case "atom":
                    qubit_count += 1
                    x, y, id = args
                    id = int(re.sub("atom", "", id))

                    qubit_loc[id] = (float(x), float(y))
                case "ry" | "rz":
                    gate1_count += 1
                    _, id = args
                    id = int(re.sub("atom", "", id))

                    active_time[id] += t_1
                    total_time += t_1
                case "cz":
                    zone_count += 1
                    tmp_gate_count = 0

                    pairs, singles = cz_pairs(ent_zone, qubit_loc)

                    for id in singles:
                        active_time[id] += t_2
                        talk_count += 1
                    for id1, id2 in pairs:
                        active_time[id1] += t_2
                        active_time[id2] += t_2
                        tmp_gate_count += 1
                    gate2_count += tmp_gate_count / 2
                    total_time += t_2
                case "load" | "store":
                    if args[0] == "[":
                        ids = []
                        for subline in read_multi_line(data):
                            id = subline.translate(clean_chars).strip()
                            id = int(re.sub("atom", "", id))
                            ids.append(id)

                        tran_count += 1
                        for id in ids:
                            active_time[id] += t_t
                        total_time += t_t
                    else:
                        id = int(re.sub("atom", "", args[0]))

                        tran_count += 1
                        active_time[id] += t_t
                        total_time += t_t
                case "move":
                    if args[0] == "[":
                        ids = []
                        maxtime = 0
                        for subline in read_multi_line(data):
                            cleaned_subline = subline.translate(clean_chars).strip()
                            x, y, id = cleaned_subline.split()
                            id = int(re.sub("atom", "", id))
                            ids.append(id)

                            coord = (float(x), float(y))
                            dist = math.dist(qubit_loc[id], coord)
                            qubit_loc[id] = coord

                            time = 2 * math.sqrt(dist / ACC)
                            maxtime = time if time > maxtime else maxtime

                            zone_check(arch, id, coord, ent_zone)

                        for id in ids:
                            active_time[id] += maxtime
                        total_time += maxtime
                        transfer_time += maxtime

                    else:
                        x, y, id = args
                        id = int(re.sub("atom", "", id))

                        coord = (float(x), float(y))
                        dist = math.dist(qubit_loc[id], coord)
                        qubit_loc[id] = coord
                        zone_check(arch, id, coord, ent_zone)

                        time = 2 * math.sqrt(dist / ACC)

                        active_time[id] += time
                        total_time += time
                        transfer_time += time
                case _:
                    pass

        tmp = 1
        for _, time in active_time.items():
            tmp *= math.exp(- time / 1500000)  # 1.5s straight out of ZAP paper T2
        print(f"f1: {FIDEL_Q1}, g1c: {gate1_count}, f2: {FIDEL_Q2}, g2c: {gate2_count}, ftr: {FIDEL_TRAN},"
              f" fta: {FIDEL_TALK}, tac: {talk_count} , trc: {tran_count}, tmp: {tmp}")

        fidel = FIDEL_Q1 ** gate1_count * FIDEL_Q2 ** gate2_count * FIDEL_TALK ** talk_count * FIDEL_TRAN ** tran_count * tmp
        return {
            "fidelity": fidel,
            "1QGC": gate1_count,
            "2QGC": gate2_count,
            "transitions": tran_count,
            "transfer time": transfer_time,
            "execution time": total_time,
        }


def simulation_header(bench_id: int, circuit_name: str, ips_list: list[IpsConfig], csv_data,
                      arch_path: Path, BENCH_DIR: Path, model_name: str = "N/A", zap: bool = False,
                      executor: ProcessPoolExecutor | None = None):
    bench, qubits = Path(circuit_name).stem.rsplit("_n", 1)
    print([bench, qubits])

    def _record(compiler_label: str, model: str, row: dict[str, float | int]) -> None:
        csv_data["benchmarks"].append(bench)
        csv_data["qubits"].append(qubits)
        csv_data["compiler"].append(compiler_label)
        csv_data["model"].append(model)
        for k, v in row.items():
            csv_data[k].append(v)

    results = []
    arch_paths = []
    input_paths = []
    for ips in ips_list:
        arch_paths.append(arch_path)
        input_paths.append(BENCH_DIR / f"QMAP_{ips}.naviz")

    sim_rows = list((executor.map if executor else map)(simulation, arch_paths, input_paths))

    for ips, row in zip(ips_list, sim_rows):
        _record(f"QMAP {ips}", model_name, row)
        results.append((ips, row["fidelity"]))

    if zap:
        row = simulation(arch_path, BENCH_DIR / "ZAP.naviz")
        _record("ZAP", "N/A", row)
        results.append(("ZAP", row["fidelity"]))

    batch_dir = BENCH_DIR.parent
    utils.ap_markdown(batch_dir, bench_id, arch_path.name, circuit_name, results)

    df = pd.DataFrame(csv_data)
    df.to_csv(batch_dir / "data.csv", index=False)
    Path(batch_dir / "plots").mkdir(parents=True, exist_ok=True)

    return df


class _CompileTask(NamedTuple):
    arch_path: Path
    circuit_path: Path
    ips: IpsConfig
    naviz_path: Path


def _run_single_helper(task: _CompileTask) -> None:
    task.naviz_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"---running QMAP ({task.circuit_path.stem} | IPS: {task.ips}) ---")
    code, _ = run_qmap(task.arch_path, task.circuit_path, task.ips)
    task.naviz_path.write_text(str(code))
    utils.sanitize_naviz_file(task.naviz_path)


# Batch functions
def run_batch(benchmarks_input: BenchmarkConfig, batch_id: int, ips_list: list[IpsConfig],
              zap: bool = False,
              architecture: str = "square_architecture.json", parallel: bool = True, purpose: str = "N/A",
              plot: bool = True):
    # Create Batch directory
    BATCH_DIR = WORKSPACE_ROOT / "batches" / f"batch_{batch_id}"
    csv_data: dict[str, list[float | int | str]] = defaultdict(list)
    utils.print_adaptive_header(ips_list, WORKSPACE_ROOT / "asp_image.png")

    benchmarks: list[tuple[str, str, Path]] = utils.batch_translator(benchmarks_input, architecture)
    utils.batch_transpiler(benchmarks_input)
    utils.init_markdown(BATCH_DIR, batch_id, benchmarks,parallel, purpose)

    tasks = [
        _CompileTask(
            arch_path=ARCH_INPUT / arch_name,
            circuit_path=circuit_path,
            ips=ips,
            naviz_path=BATCH_DIR / f"benchmark_{bench_id}" / f"QMAP_{ips}.naviz"
        )
        for bench_id, (arch_name, circuit_name, circuit_path) in enumerate(benchmarks)
        for ips in ips_list
    ]

    max_cores = max(1, (os.cpu_count() or 2) - 1)
    if parallel and len(tasks) > 1:
        with ThreadPoolExecutor(max_workers=min(len(tasks), max_cores)) as ex:
            list(ex.map(_run_single_helper, tasks))
    else:
        for task in tasks:
            _run_single_helper(task)

    arch = ZonedNeutralAtomArchitecture.from_json_file(str(ARCH_INPUT / architecture))
    nsim_workers = min(len(ips_list), max_cores)
    with (ProcessPoolExecutor(max_workers=nsim_workers) if parallel and len(ips_list) > 1 else nullcontext()) as sim_ex:
        for bench_id, (arch_name, circuit_name, circuit_path) in enumerate(benchmarks):
            arch_path = ARCH_INPUT / arch_name
            BENCH_DIR = BATCH_DIR / f"benchmark_{bench_id}"
            BENCH_DIR.mkdir(parents=True, exist_ok=True)
            arch.to_namachine_file(str(BENCH_DIR / "architecture.namachine"))

            if zap:
                print("---running ZAP---")
                run_zap(arch_path, circuit_path, BENCH_DIR / "ZAP")
                json_filename = Path(circuit_name).with_stem(Path(circuit_name).stem + "_code").with_suffix(".json")
                INPUT_TMP = BENCH_DIR / "ZAP" / "code" / json_filename
                json_to_naviz_converter(INPUT_TMP, BENCH_DIR / "ZAP.naviz")

            print("Initiating simulations...")
            try:
                df = simulation_header(bench_id, circuit_name, ips_list, csv_data, arch_path, BENCH_DIR, zap=zap,
                                       executor=sim_ex)
            except BrokenProcessPool:
                print("Process pool crashed; falling back to single-process simulation.")
                sim_ex = None
                df = simulation_header(bench_id, circuit_name, ips_list, csv_data, arch_path, BENCH_DIR, zap=zap,
                                       executor=None)

    if plot:
        utils.plotter(df, BATCH_DIR / "plots")
    return df


def run_ml_batch(batch_id: int, config: dict[tuple[str, str, int], IpsConfig],
                 BATCHES_DIR: Path = WORKSPACE_ROOT / "batches", architecture: str = "square_architecture.json",
                 model_name: str = "default_model",
                 parallel: bool = True, purpose: str = "N/A"):
    arch_path = ARCH_INPUT / architecture
    BATCH_DIR = BATCHES_DIR / f"batch_{batch_id}"
    csv_data: dict[str, list[float | int | str]] = defaultdict(list)

    utils.init_markdown(BATCH_DIR, batch_id, list(config), parallel, purpose)

    tasks = [
        _CompileTask(
            arch_path=arch_path,
            circuit_path=CIRCUIT_INPUT / dir / f"{circuit}_n{n}.qasm",
            ips=ips_config,
            naviz_path=BATCH_DIR / f"run_{run_id}" / f"QMAP_{ips_config}.naviz",
        )
        for run_id, ((dir, circuit, n), ips_config) in enumerate(config.items())
    ]

    max_cores = max(1, (os.cpu_count() or 2) - 1)
    if parallel and len(tasks) > 1:
        with ThreadPoolExecutor(max_workers=min(len(tasks), max_cores)) as ex:
            list(ex.map(_run_single_helper, tasks))
    else:
        for task in tasks:
            _run_single_helper(task)

    for run_id, ((dir, circuit, n), ips_config) in enumerate(config.items()):
        RUN_DIR = BATCH_DIR / f"run_{run_id}"
        circuit_path = CIRCUIT_INPUT / dir / f"{circuit}_n{n}.qasm"
        df = simulation_header(run_id, circuit_path.name, [ips_config], csv_data, arch_path, RUN_DIR,
                               model_name=model_name)

    utils.plotter(df, BATCH_DIR / "plots")
    if config:
        arch = ZonedNeutralAtomArchitecture.from_json_file(str(arch_path))
        arch.to_namachine_file(str(BATCH_DIR / "architecture.namachine"))

    return df

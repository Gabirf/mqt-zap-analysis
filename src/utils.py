from pathlib import Path
from typing import Any

import psutil
from datetime import datetime
import matplotlib as mpl
import matplotlib.pyplot as plt
import re
import networkx as nx
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
import platform
import shutil
import json
from collections import Counter

from qiskit import QuantumCircuit, qasm2, transpile
from qiskit.circuit.library import SXGate
from qiskit.synthesis import OneQubitEulerDecomposer

from src.config import QMAP_OUTPUT, CIRCUIT_INPUT, WORKSPACE_ROOT

from mqt.qmap.na.zoned import ZonedNeutralAtomArchitecture, InitialPlacementStrategy
from mqt.bench import get_benchmark, BenchmarkLevel


# Replaces u(0,0,y) gates with ry gates
def sanitize_naviz_file(naviz_path: Path | str) -> None:
    naviz_path = Path(naviz_path)
    content = naviz_path.read_text()

    # Matches: u <theta> 0.00000 0.00000 <target>
    # Replaces with: ry <theta> <target>
    pattern = r"\bu\s+([-\d\.]+)\s+0\.00000\s+0\.00000\s+(\S+)"
    updated_content = re.sub(pattern, r"ry \1 \2", content)

    naviz_path.write_text(updated_content)


def qmap_single_output(code: str, arch: ZonedNeutralAtomArchitecture) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d_%H:%M")
    RUN_DIR = QMAP_OUTPUT / f"benchmark_{timestamp}"
    RUN_DIR.mkdir(exist_ok=True)

    arch.to_namachine_file(str(RUN_DIR / "my_chip.namachine"))

    with open(RUN_DIR / "run.naviz", "w") as f:
        f.write(str(code))

    sanitize_naviz_file(RUN_DIR / "run.naviz")


def get_two_qubit_layers(qc: QuantumCircuit) -> list[list[tuple[int, int]]]:
    qubit_to_next_layer = [0] * qc.num_qubits
    layers: list[list[tuple[int, int]]] = []

    for instruction in qc.data:
        if len(instruction.qubits) == 2:
            q1 = qc.find_bit(instruction.qubits[0]).index
            q2 = qc.find_bit(instruction.qubits[1]).index
            layer_idx = max(qubit_to_next_layer[q1], qubit_to_next_layer[q2])

            qubit_to_next_layer[q1] = layer_idx + 1
            qubit_to_next_layer[q2] = layer_idx + 1

            while len(layers) <= layer_idx:
                layers.append([])
            layers[layer_idx].append((q1, q2))

    return layers


def extract(arch_path: Path, circ_path: Path) -> tuple[float, float, int, float, float, float]:
    # Pure arch

    with open(arch_path, "r") as f:
        data = json.load(f)

    storage_zones = data["storage_zones"]
    slot_count = 0
    columns = 0
    for storage_zone in storage_zones:
        slms = storage_zone["slms"]

        for slm in slms:
            r = int(slm["r"])
            c = int(slm["c"])

            columns += c
            slot_count += r * c

    # Hybrid
    qc = QuantumCircuit.from_qasm_file(str(circ_path))
    n_qubits = qc.num_qubits
    ratio = slot_count / n_qubits

    # Pure circuit
    layers = get_two_qubit_layers(qc)

    avg_gate_count = 0
    qubit_interactions: dict[int, Counter[int]] = {q: Counter() for q in range(n_qubits)}
    for layer in layers:
        avg_gate_count += len(layer)
        for q1, q2 in layer:
            qubit_interactions[q1][q2] += 1
            qubit_interactions[q2][q1] += 1

    clustering = [len(interactions) / (n_qubits - 1) for interactions in qubit_interactions.values()]
    avg_degree = sum(clustering) / len(clustering)

    avg_gate_count /= len(layers)
    avg_qubit_count = 2 * avg_gate_count

    hhi_values = [
        sum((qubit_pair_interaction_count / interactions.total()) ** 2
            for qubit_pair_interaction_count in interactions.values())
        for interactions in qubit_interactions.values()
        if interactions.total() > 0
    ]

    interaction_concentration = sum(hhi_values) / len(hhi_values)
    parallelism = avg_qubit_count / n_qubits
    depth = len(layers) / n_qubits

    return ratio, parallelism, columns, avg_degree, interaction_concentration, depth


# Initialises and writes base information of the batch
def init_markdown(dir_path: Path, batch_id: int, benchmarks: list[Any], parallel: bool, purpose: str):
    date = datetime.now().strftime("%d/%m/%Y")
    time = datetime.now().strftime("%H:%M")
    dir_path.mkdir(parents=True, exist_ok=True)
    file_path = dir_path / "BENCHMARK_SPEC.md"

    system_info = {
        "os": f"{platform.system()} {platform.release()}",
        "architecture": platform.machine(),
        "total_ram_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2)
    }

    print("Initialising markdown...")
    markdown_content = f"""# Batch {batch_id}

## Summary
- Batch size: {len(benchmarks)}
- Parallel: {parallel}
- Date: {date}
- Time: {time}

## System Specifications
- **Operating System:** {system_info['os']}
- **Architecture:** {system_info['architecture']}
- **Total RAM:** {system_info['total_ram_gb']} GB

## Purpose
    {purpose}

## Batches
"""

    # 3. Write the content to the markdown file
    file_path.write_text(markdown_content)


# Appends information about each benchmark and its results.
def ap_markdown(dir_path: Path, bench_id: int, arch_name: str, circuit_name: str,
                results_list: list[tuple[str, int | float]]):
    file_path = dir_path / "BENCHMARK_SPEC.md"
    markdown_content = f"""### Benchmark {bench_id}

**Benchmark Specs:**
- Quantum architecture: {arch_name}
- Benchmark name: {circuit_name}

** Benchmark Results: **
"""

    for ips, result in results_list:
        markdown_content += f"- QMAP(IPS: {ips})\n  - Results: {result}\n"

    with open(file_path, "a") as f:
        f.write(markdown_content)


def batch_translator(input: dict[str, tuple[str, list[int]]], arch_name: str) -> list[tuple[str, str, Path]]:
    output: list[tuple[str, str, Path]] = []
    for circuit, (directory, sizes) in input.items():
        for size in sizes:
            circuit_label = f"{circuit}_n{size}.qasm"
            output.append((arch_name, circuit_label, (CIRCUIT_INPUT / directory / circuit_label)))

    return output


def plot_generator(csv_df, combined: bool = False):
    result: list[tuple] = list()
    tex_safe = (lambda s: s.replace("_", r"\_")) if mpl.rcParams.get("text.usetex") else (lambda s: s)
    for benchmark, rest in csv_df.groupby("benchmarks"):
        if combined:
            fig, (ax, ax2, ax3) = plt.subplots(1, 3, figsize=(11, 3.8))
        else:
            fig, ax = plt.subplots(figsize=(5.5, 3.5))
            fig2, ax2 = plt.subplots(figsize=(5.5, 3.5))
            fig3, ax3 = plt.subplots(figsize=(5.5, 3.5))

        if "model" in rest.columns:
            model_bool = rest["model"].isna() | (rest["model"] == "N/A")
            group_key = rest["compiler"].where(
                model_bool,
                rest["model"].astype(str) + " " + rest["benchmarks"].astype(str),
            )
        else:
            group_key = "compiler"

        for compiler, group in rest.groupby(group_key):
            label = tex_safe(str(compiler))
            ax.plot(
                group["qubits"],
                group["transitions"],
                marker="o",
                label=label,
            )
            ax2.plot(
                group["qubits"],
                group["execution time"],
                marker="o",
                label=label,
            )

            ax3.plot(
                group["qubits"],
                group["fidelity"],
                marker="o",
                label=label,
            )

        if benchmark in ("qft", "multiplier", "qaoa"):
            ax3.set_yscale("log")

        title_bench = tex_safe(str(benchmark).upper())
        ax.set_xlabel(r"Qubits ($x$)")
        ax.set_title(f"{title_bench} - Transitions")
        ax.grid(True, linestyle="--", alpha=0.5)
        ax.legend()

        ax2.set_xlabel(r"Qubits ($x$)")
        ax2.set_title(f"{title_bench} - Execution Time (µs)")
        ax2.grid(True, linestyle="--", alpha=0.5)
        ax2.legend()

        ax3.set_xlabel(r"Qubits ($x$)")
        ax3.set_title(f"{title_bench} - Fidelity")
        ax3.grid(True, linestyle="--", alpha=0.5)
        ax3.legend()

        if combined:
            fig.tight_layout()
            result.append((benchmark, fig))
        else:
            result.append((benchmark, fig, fig2, fig3))

    return result


def plotter(csv, output_path: Path):
    # Use the PGF backend
    mpl.use("pgf")
    mpl.rcParams.update(
        {
            "pgf.texsystem": "pdflatex",
            "font.family": "serif",
            "text.usetex": True,
            "pgf.rcfonts": False,
        }
    )

    for benchmark, fig, fig2, fig3 in plot_generator(csv):
        filename = f"plot_{benchmark}_transitions.pgf".replace(" ", "_")
        filename2 = f"plot_{benchmark}_exectime.pgf".replace(" ", "_")
        filename3 = f"plot_{benchmark}_fidelity.pgf".replace(" ", "_")
        fig.savefig(output_path / filename, bbox_inches="tight")
        fig2.savefig(output_path / filename2, bbox_inches="tight")
        fig3.savefig(output_path / filename3, bbox_inches="tight")

        plt.close(fig)
        plt.close(fig2)
        plt.close(fig3)


def _render_monochrome_dots(image_path: Path, width: int = 34, threshold: int = 95) -> list[str]:
    dots = [(0, 0, 1), (0, 1, 2), (0, 2, 4), (0, 3, 64), (1, 0, 8), (1, 1, 16), (1, 2, 32), (1, 3, 128)]
    raw = Image.open(image_path).convert("RGBA")
    bg = Image.new("RGBA", raw.size, (0, 0, 0, 255))
    img = Image.alpha_composite(bg, raw).convert("L")

    bbox = img.point(lambda p: 255 if p > 15 else 0).getbbox()
    if bbox:
        img = img.crop(bbox)

    img = ImageOps.autocontrast(img, cutoff=2)
    img = ImageEnhance.Contrast(img).enhance(1.6).filter(ImageFilter.SHARPEN)

    px_w = width * 2
    px_h = int(width * (img.height / img.width) * 1.8)
    px_w -= px_w % 2
    px_h -= px_h % 4
    img = img.resize((px_w, px_h), Image.Resampling.LANCZOS)

    return [
        "".join(
            chr(0x2800 | sum(bit for dx, dy, bit in dots if img.getpixel((x + dx, y + dy)) > threshold))
            for x in range(0, px_w, 2)
        )
        for y in range(0, px_h, 4)
    ]


def _pad_block_vertical(lines: list[str], target_rows: int, width: int) -> list[str]:
    if len(lines) >= target_rows:
        return lines
    pad_top = (target_rows - len(lines)) // 2
    pad_bottom = target_rows - len(lines) - pad_top
    blank = " " * width
    return [blank] * pad_top + lines + [blank] * pad_bottom


def print_adaptive_header(
        ips_list: list[InitialPlacementStrategy],
        fallback_image: Path,
        art_width: int = 34,
) -> None:
    unique_names = list(dict.fromkeys(str(ips) for ips in ips_list))

    info_lines = [
        "==========================================",
        " ZONED NEUTRAL ATOM BENCHMARK SUITE",
        "==========================================",
        f" Host   : {platform.system()} ({platform.machine()})",
        f" Python : {platform.python_version()}",
        " Engine : MQT QMAP / Qiskit",
        f" Mode   : {'Monochrome TTY'}",
        "------------------------------------------",
    ]

    matched_paths: list[Path] = []
    for name in unique_names:
        candidate = WORKSPACE_ROOT / f"{name.lower()}_image.png"
        if candidate.exists():
            matched_paths.append(candidate)

    # 2. Only use fallback_image if NO special images were found
    if not matched_paths and fallback_image and fallback_image.exists():
        matched_paths.append(fallback_image)

    art_blocks = [_render_monochrome_dots(p, width=art_width) for p in matched_paths]

    if not art_blocks:
        for line in info_lines:
            print(f"  {line}")
        return

    max_art_rows = max(len(block) for block in art_blocks)
    gap = "   "
    art_total_w = len(art_blocks) * art_width + (len(art_blocks) - 1) * 2
    info_max_w = max(len(line) for line in info_lines)
    needed_cols = 2 + art_total_w + len(gap) + info_max_w
    term_cols = shutil.get_terminal_size((120, 40)).columns

    if needed_cols <= term_cols:
        total_rows = max(max_art_rows, len(info_lines))
        padded_blocks = [_pad_block_vertical(b, total_rows, art_width) for b in art_blocks]
        pad_top = (total_rows - len(info_lines)) // 2

        for row in range(total_rows):
            left = "  ".join(b[row] for b in padded_blocks)
            info_idx = row - pad_top
            right = info_lines[info_idx] if 0 <= info_idx < len(info_lines) else ""
            print(f"  {left}{gap}{right}")
    else:
        padded_blocks = [_pad_block_vertical(b, max_art_rows, art_width) for b in art_blocks]
        for row in range(max_art_rows):
            print(f"  {'  '.join(b[row] for b in padded_blocks)}")
        print()
        for line in info_lines:
            print(f"  {line}")


# transpilers
def transpilation(qc: str | QuantumCircuit, output_path: Path, qc_name: str = "") -> None:
    custom_gates = [
        qasm2.CustomInstruction("sx", 0, 1, SXGate, builtin=True)
    ]

    if (output_path / f"{qc_name}.qasm").is_file():
        return

    if type(qc) == str:
        circuit = qasm2.load(str(CIRCUIT_INPUT / f"{qc}.qasm"), custom_instructions=custom_gates)
    else:
        circuit = qc

    intermediate_circuit = transpile(
        circuit,
        basis_gates=["u", "cz"],
        optimization_level=2
    )

    # 2. Decompose every 'u' directly into exact Rz - Ry - Rz rotations
    decomposer = OneQubitEulerDecomposer(basis="ZYZ")
    transpiled_circuit = QuantumCircuit(*intermediate_circuit.qregs, *intermediate_circuit.cregs)

    for instruction in intermediate_circuit.data:
        op = instruction.operation
        qubits = instruction.qubits
        clbits = instruction.clbits

        if op.name == "u":
            # Unrolls U(theta, phi, lambda) into explicit Rz and Ry gates
            decomp_qc = decomposer(op)
            transpiled_circuit.compose(decomp_qc, qubits=qubits, inplace=True)
        else:
            transpiled_circuit.append(op, qubits, clbits)

    transpiled_circuit = transpile(
        transpiled_circuit,
        basis_gates=["cz", "rz", "ry"],
        optimization_level=2
    )
    transpiled_circuit.remove_final_measurements(inplace=True)
    print("Gate counts:", transpiled_circuit.count_ops())

    if type(qc) == str:
        qc_name = qc

    output_path.mkdir(parents=True, exist_ok=True)
    qasm2.dump(transpiled_circuit, output_path / f"{qc_name}.qasm")


def batch_transpiler(benchmarks: dict[str, tuple[str, list[int]]]) -> None:
    for circuit, (directory, sizes) in benchmarks.items():
        for size in sizes:
            circuit_label = f"{circuit}_n{size}"
            if (CIRCUIT_INPUT / directory / f"{circuit_label}.qasm").is_file():
                continue

            if "regular" in circuit:
                qc = generate_3regular_circuit(size)
                circuit_label = f"3regular_n{size}"
                transpilation(qc, CIRCUIT_INPUT / directory, circuit_label)
                continue

            qc = get_benchmark(circuit, BenchmarkLevel.INDEP, size)
            circuit_label = f"{circuit}_n{size}"
            transpilation(qc, CIRCUIT_INPUT / directory, circuit_label)


def generate_3regular_circuit(num_qubits: int, seed: int = 42) -> QuantumCircuit:
    assert num_qubits % 2 == 0, "Number of qubits must be even for a 3-regular graph."

    # 1. Generate an undirected 3-regular graph
    G = nx.random_regular_graph(d=3, n=num_qubits, seed=seed)

    # 2. Instantiate CZ gates along each edge
    qc = QuantumCircuit(num_qubits)
    for u, v in G.edges():
        qc.cz(u, v)

    return qc

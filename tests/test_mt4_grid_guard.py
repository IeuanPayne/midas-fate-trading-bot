"""Execute the MQL4 guard against mocked APIs; this is not a MetaEditor compile."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_second_entry_guard(tmp_path):
    compiler = shutil.which("clang++") or shutil.which("g++")
    if compiler is None:
        pytest.skip("A C++ compiler is required for the MT4 guard harness")
    root = Path(__file__).resolve().parents[1]
    source = (root / "scripts/PB_EMA_MT4_EA_Grid.mq4").read_text()
    guard = source[source.index("bool OrderExistsForMagic"):source.index("// Moves SL to entry")]
    harness = (root / "tests/fixtures/mt4_grid_guard.cpp").read_text()
    cpp = tmp_path / "guard.cpp"
    cpp.write_text(harness.replace("// INSERT_MQL4_GUARD", guard))
    binary = tmp_path / "guard"
    subprocess.run([compiler, "-std=c++17", str(cpp), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)

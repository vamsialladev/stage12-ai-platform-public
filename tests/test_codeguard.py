"""The simulator's code guard: after an in-place update (Streamlit Community Cloud), old and new ``aiplatform``
modules are never mixed. Found live on 2026-12-04: the new page read ``gd.PRESETS`` from an old module."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from simulator import codeguard

ROOT = Path(__file__).resolve().parents[1]


def _src(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    (src / "aiplatform" / "simulator").mkdir(parents=True)
    (src / "aiplatform" / "__init__.py").write_text("", encoding="utf-8")
    (src / "aiplatform" / "simulator" / "demo.py").write_text("OLD = 1\n", encoding="utf-8")
    return src


def test_first_check_drops_modules_loaded_before_the_guard_existed(tmp_path: Path) -> None:
    src = _src(tmp_path)
    modules: dict[str, object] = {"aiplatform": 1, "aiplatform.simulator.demo": 2, "streamlit": 3, "aiplatformx": 4}
    dropped = codeguard.refresh(src, environ={}, modules=modules)
    assert sorted(dropped) == ["aiplatform", "aiplatform.simulator.demo"]
    assert modules == {"streamlit": 3, "aiplatformx": 4}


def test_unchanged_files_keep_the_modules_and_an_edit_drops_them(tmp_path: Path) -> None:
    src = _src(tmp_path)
    environ: dict[str, str] = {}
    codeguard.refresh(src, environ=environ, modules={})
    modules: dict[str, object] = {"aiplatform.simulator.demo": 1}
    assert codeguard.refresh(src, environ=environ, modules=modules) == []
    assert modules == {"aiplatform.simulator.demo": 1}
    demo = src / "aiplatform" / "simulator" / "demo.py"
    demo.write_text("OLD = 1\nNEW = 2\n", encoding="utf-8")
    os.utime(demo, ns=(demo.stat().st_atime_ns, demo.stat().st_mtime_ns + 1_000_000_000))
    assert codeguard.refresh(src, environ=environ, modules=modules) == ["aiplatform.simulator.demo"]


def test_a_new_file_changes_the_stamp(tmp_path: Path) -> None:
    src = _src(tmp_path)
    before = codeguard.code_stamp(src)
    (src / "aiplatform" / "extra.py").write_text("", encoding="utf-8")
    assert codeguard.code_stamp(src) != before


def test_the_live_fault_is_fixed_in_a_real_process(tmp_path: Path) -> None:
    """Replays the live fault: a process holds the old module, the file gains a name, the page reads it."""
    src = _src(tmp_path)
    shutil.copy(ROOT / "simulator" / "codeguard.py", tmp_path / "codeguard.py")
    script = tmp_path / "replay.py"
    script.write_text(
        "import os, sys\n"
        f"sys.path[:0] = [{str(src)!r}, {str(tmp_path)!r}]\n"
        "import codeguard\n"
        f"src = {str(src)!r}\n"
        "codeguard.refresh(src)\n"
        "import aiplatform.simulator.demo as demo\n"
        "path = demo.__file__\n"
        "open(path, 'a', encoding='utf-8').write('NEW = 2\\n')\n"
        "st = os.stat(path); os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))\n"
        "import aiplatform.simulator.demo as stale\n"
        "print('without guard:', hasattr(stale, 'NEW'))\n"
        "codeguard.refresh(src)\n"
        "import aiplatform.simulator.demo as fresh\n"
        "print('with guard:', hasattr(fresh, 'NEW'))\n",
        encoding="utf-8",
    )
    out = subprocess.run(
        [sys.executable, "-B", str(script)], capture_output=True, text=True, check=True, cwd=tmp_path
    ).stdout
    assert "without guard: False" in out
    assert "with guard: True" in out


def test_the_page_runs_the_guard_before_importing_aiplatform() -> None:
    page = (ROOT / "simulator" / "streamlit_app.py").read_text(encoding="utf-8")
    guard = page.index('codeguard.refresh(ROOT / "src")')
    assert guard < page.index("from aiplatform")

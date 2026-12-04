"""Render every tab of the simulator once with Streamlit's AppTest, using only the deploy requirements.

    python scripts/simulator_smoke.py

CI runs it in a clean environment with ``simulator/requirements.txt`` only, the same install Streamlit Community
Cloud does, so a missing dependency fails here and not on the live app. No model call, no key.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "simulator" / "streamlit_app.py"


def main() -> int:
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    steps: list[tuple[str, Callable[[], object]]] = [
        ("first screen", lambda: None),
        ("incumbent", lambda: at.radio(key="gate-role").set_value("incumbent")),
        ("safety set", lambda: at.radio(key="gate-stage").set_value("safety_gate")),
        ("rollout B", lambda: at.radio(key="rollout").set_value("rollout_b")),
        ("jump to rollback", lambda: at.button(key="jump-rollout_b").click()),
        ("no-policy alias", lambda: at.selectbox[0].set_value("notes-default")),
    ]
    for name, action in steps:
        action()
        at.run()
        if at.exception:
            print(f"FAIL at {name}: {at.exception}")
            return 1
        print(f"ok: {name} ({len(at.metric)} metrics, {len(at.markdown)} text blocks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

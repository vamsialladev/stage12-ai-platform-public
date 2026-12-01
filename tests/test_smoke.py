"""The package imports and reports a version."""

from __future__ import annotations

import aiplatform


def test_package_has_a_version() -> None:
    assert aiplatform.__version__ == "0.1.0"

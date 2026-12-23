"""Tests for the package as a whole: what it exports, and that the showcases run."""

import runpy

import pytest

import heatingsystem as hs


def test_the_package_root_exports_the_public_names() -> None:
    assert set(hs.__all__) >= {
        "HeatingMode",
        "Modulator",
        "OUTPUT_MAX",
        "OUTPUT_MIN",
        "PIController",
        "Room",
        "SectionAllocator",
    }
    assert (hs.OUTPUT_MIN, hs.OUTPUT_MAX) == (0.0, 1.0)


@pytest.mark.filterwarnings("ignore:.*found in sys.modules:RuntimeWarning")
@pytest.mark.parametrize(
    "module",
    [
        "_validation",
        "modulator.modulator",
        "pi_controller.pi_controller",
        "allocator.allocator",
    ],
)
def test_the_showcase_runs(module: str, capsys: pytest.CaptureFixture[str]) -> None:
    runpy.run_module(f"heatingsystem.{module}", run_name="__main__")
    assert capsys.readouterr().out

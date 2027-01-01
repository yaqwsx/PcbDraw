"""Tests for component-reference range and regex-filter handling."""

import re

import click
import pytest

from pcbdraw.component_references import (
    build_component_matcher,
    compile_component_patterns,
    expand_reference_ranges,
    split_regex_list,
)
from pcbdraw.ui import (
    CommaList,
    ComponentList,
    RegexList,
    build_plot_components,
    plot,
)


def test_expands_ranges_in_place():
    assert expand_reference_ranges(["C1", "R3-R5", "D2", "U7-U8"]) == [
        "C1", "R3", "R4", "R5", "D2", "U7", "U8",
    ]


def test_preserves_zero_padding():
    assert expand_reference_ranges(["R001-R003"]) == ["R001", "R002", "R003"]


@pytest.mark.parametrize("reference", [
    "R5-R3",
    "R1-C3",
    "1-3",
    "R1-r3",
    "R1-Rx",
    "R1-R2-R3",
])
def test_leaves_non_ranges_unchanged(reference):
    assert expand_reference_ranges([reference]) == [reference]


def test_component_list_strips_commas_and_expands_ranges():
    assert ComponentList().convert("R1-R3, C7", None, None) == [
        "R1", "R2", "R3", "C7",
    ]


def test_component_options_use_range_aware_type():
    options = {parameter.name: parameter for parameter in plot.params}

    assert isinstance(options["filter"].type, ComponentList)
    assert isinstance(options["highlight"].type, ComponentList)
    assert isinstance(options["resistor_flip"].type, ComponentList)
    assert type(options["resistor_values"].type) is CommaList
    assert isinstance(options["ignore_component"].type, RegexList)
    assert options["ignore_component"].multiple is True


def test_split_regex_list_preserves_quantifiers_and_char_classes():
    assert split_regex_list("kibuzzard, mechanical") == [
        "kibuzzard",
        "mechanical",
    ]
    assert split_regex_list(r"^R\d{1,3}$, [A,B]\d+, foo\,bar") == [
        r"^R\d{1,3}$",
        r"[A,B]\d+",
        r"foo\,bar",
    ]


def test_regex_list_compiles_and_rejects_invalid_regex():
    patterns = RegexList().convert(r"kibuzzard, ^TP\d+$", None, None)
    assert [p.pattern for p in patterns] == ["kibuzzard", r"^TP\d+$"]
    assert RegexList().convert(patterns, None, None) == patterns

    with pytest.raises(click.BadParameter, match="Invalid regular expression"):
        RegexList().convert("[unclosed", None, None)


def test_component_matcher_matches_ref_library_and_footprint():
    patterns = compile_component_patterns([
        "kibuzzard",
        r"^MountingHole:",
        r"^TP\d+$",
    ])
    matcher = build_component_matcher(patterns)

    assert matcher("G***", "kibuzzard", "label_1") is True
    assert matcher("H1", "MountingHole", "MountingHole_3.2mm") is True
    assert matcher("TP12", "TestPoint", "TestPoint_Pad") is True
    assert matcher("R1", "Resistor_SMD", "R_0603") is False


def test_build_plot_components_wires_ignore_patterns():
    patterns = compile_component_patterns(["kibuzzard", r"^H\d+$"])
    plot_components = build_plot_components(
        remap=None,
        highlight=[],
        filter=None,
        resistor_flip=[],
        resistor_values_input=[],
        ignore_components=patterns,
    )

    assert plot_components.ignore("G1", "kibuzzard", "text") is True
    assert plot_components.ignore("H3", "MountingHole", "M3") is True
    assert plot_components.ignore("R1", "Resistor_SMD", "R_0805") is False

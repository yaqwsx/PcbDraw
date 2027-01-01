import re
import sys
from dataclasses import dataclass
from typing import Tuple, Optional, Any, List, Pattern, Sequence

import click

from .click_utils import report_kicad_cli_errors
from .component_references import (
    build_component_matcher,
    compile_component_patterns,
    expand_reference_ranges,
    split_regex_list,
)
from .create_template import libtemplate

from . import __version__
from .convert import save
from .plot import (BoardOutlineError, PcbPlotter, PlotComponents, PlotPaste,
                   PlotPlaceholders, PlotSubstrate, PlotVCuts, ResistorValue,
                   load_remapping, mm_to_internal)
from .populate import populate
from .kicad_cli import (
    LAYER_NAMES, KiCadCliError, canonical_layer, is_canonical_layer,
)


class KiCadLayerParam(click.ParamType):
    name = "KiCad layer"

    def convert(self, value: Any, param: Optional[click.Parameter],
                ctx: Optional[click.Context]) -> str:
        if isinstance(value, int):
            try:
                return canonical_layer(value)
            except KiCadCliError:
                return self.fail(f"{value!r} is not a valid layer number", param, ctx)
        if isinstance(value, str):
            if value.isdigit():
                return self.convert(int(value), param, ctx)
            layer = canonical_layer(value)
            if is_canonical_layer(layer):
                return layer
            try:
                legacy_number = {
                    name.replace(".", "_"): number
                    for number, name in LAYER_NAMES.items()
                }[value]
                return canonical_layer(legacy_number)
            except KeyError:
                pass
            return self.fail(f"{value!r} is not a valid layer name", param, ctx)
        return self.fail(f"{value!r} is not of expected type", param, ctx)

class CommaList(click.ParamType):
    name = "Comma separated list"

    def convert(self, value: Any, param: Optional[click.Parameter],
                ctx: Optional[click.Context]) -> List[str]:
        if isinstance(value, list):
            return value
        if not isinstance(value, str):
            self.fail(f"Incorrect type of '{value}': {type(value)}")
        values = [x.strip() for x in value.split(",")]
        return values


class ComponentList(CommaList):
    name = "Comma separated component list"

    def convert(self, value: Any, param: Optional[click.Parameter],
                ctx: Optional[click.Context]) -> List[str]:
        return expand_reference_ranges(super().convert(value, param, ctx))


class RegexList(click.ParamType):
    name = "Comma separated regex list"

    def convert(self, value: Any, param: Optional[click.Parameter],
                ctx: Optional[click.Context]) -> List[Pattern[str]]:
        if isinstance(value, list):
            if all(isinstance(item, re.Pattern) for item in value):
                return value
            raw_patterns = [str(item) for item in value]
        elif isinstance(value, str):
            raw_patterns = split_regex_list(value)
        else:
            self.fail(f"Incorrect type of '{value}': {type(value)}", param, ctx)

        try:
            return compile_component_patterns(raw_patterns)
        except re.error as err:
            self.fail(f"Invalid regular expression: {err}", param, ctx)


@dataclass
class WarningStderrReporter:
    silent: bool

    def __post_init__(self) -> None:
        self.triggered = False

    def __call__(self, tag: str, msg: str) -> None:
        if self.silent:
            return
        sys.stderr.write(msg + "\n")
        self.triggered = True


@click.command()
@click.argument("input", type=click.Path(file_okay=True, dir_okay=False, exists=True))
@click.argument("output", type=click.Path(file_okay=True, dir_okay=False))
@click.option("--style", "-s", type=str, default=None,
    help="A name of built-in style or a path to style file")
@click.option("--libs", "-l", type=CommaList(), default=["KiCAD-base"],
    help="Comma separated list of libraries to use")
@click.option("--placeholders", "-p", is_flag=True,
    help="Render placeholders to show the components origins")
@click.option("--remap", "-m", type=click.Path(file_okay=True, dir_okay=False, exists=True),
    help="JSON file with map from part reference to <lib>:<model> to remap packages")
@click.option("--drill-holes/--no-drill-holes", default=True,
    help="Make drill holes transparent")
@click.option("--side", type=click.Choice(["front", "back"]), default="front",
    help="Specify which side of the PCB to render")
@click.option("--mirror", is_flag=True,
    help="Mirror the board")
@click.option("--highlight", type=ComponentList(), default=[],
    help="Comma separated components or ranges (for example R1-R5) to highlight")
@click.option("--filter", "-f", type=ComponentList(), default=None,
    help="Comma separated components or ranges to show; if omitted, show all")
@click.option("--ignore-component", type=RegexList(), multiple=True, default=(),
    help="Comma separated regular expressions (or repeated option) matching component references, libraries, or footprints to ignore")
@click.option("--vcuts", "-v", type=KiCadLayerParam(), default=None,
    help="If layer specified, renders V-cuts from it")
@click.option("--dpi", type=int, default=300,
    help="DPI for bitmap output")
@click.option("--margin", type=int, default=1.5,
    help="Specify margin of the final image in millimeters")
@click.option("--silent", is_flag=True,
    help="Do not output any warnings")
@click.option("--werror", is_flag=True,
    help="Treat warnings as errors")
@click.option("--resistor-values", type=CommaList(), default=[],
    help="Comma separated list of resistor value remapping. For example, \"R1:10k,R2:470\"")
@click.option("--resistor-flip", type=ComponentList(), default=[],
    help="Comma separated resistors or ranges whose bands should be flipped")
@click.option("--paste", is_flag=True,
    help="Add paste layer")
@click.option("--components/--no-components", default=True,
    help="Render components")
@click.option("--copper/--no-copper", default=True,
    help="Render copper")
@click.option("--outline-width", type=float, default=0.15,
    help="Outline width in mm")
@click.option("--show-lib-paths", is_flag=True,
    help="Show library paths and quit")
@report_kicad_cli_errors
def plot(input: str, output: str, style: Optional[str], libs: List[str],
         placeholders: bool, remap: str, drill_holes: bool, side: str,
         mirror: bool, highlight: List[str], filter: Optional[List[str]],
         ignore_component: Tuple[List[Pattern[str]], ...],
         vcuts: bool, dpi: int, margin: float, silent: bool, werror: bool,
         resistor_values: List[str], resistor_flip: List[str], components: bool,
         copper: bool, paste: bool, outline_width: float, show_lib_paths: bool) -> int:
    """
    Create a stylized drawing of the PCB.
    """

    plotter = PcbPlotter(input)
    plotter.setup_arbitrary_data_path(".")
    plotter.setup_env_data_path()
    plotter.setup_builtin_data_path()
    plotter.setup_global_data_path()

    plotter.yield_warning = WarningStderrReporter(silent=silent)


    plotter.libs = libs
    plotter.render_back = side == "back"
    plotter.mirror = mirror
    plotter.margin = mm_to_internal(margin)

    if show_lib_paths:
        print_lib_paths(plotter)
        return 0

    if style is not None:
        plotter.resolve_style(style)

    plotter.plot_plan = [PlotSubstrate(
                            drill_holes=drill_holes,
                            copper=copper,
                            outline_width=mm_to_internal(outline_width))]
    if paste:
        plotter.plot_plan.append(PlotPaste())
    if vcuts is not None:
        plotter.plot_plan.append(PlotVCuts(layer=vcuts))

    if components:
        ignored_patterns = [
            pattern for group in ignore_component for pattern in group
        ]
        plotter.plot_plan.append(
            build_plot_components(
                remap, highlight, filter, resistor_flip, resistor_values,
                ignore_components=ignored_patterns))
    if placeholders:
        plotter.plot_plan.append(PlotPlaceholders())

    try:
        image = plotter.plot()
    except BoardOutlineError as error:
        raise click.ClickException(str(error)) from error

    if werror and plotter.yield_warning.triggered:
        sys.exit("Warning treated as errors. See output above.")

    save(image, output, dpi)
    return 0

def build_plot_components(remap: str, highlight: List[str], filter: Optional[List[str]],
                          resistor_flip: List[str], resistor_values_input: List[str],
                          ignore_components: Optional[Sequence[Pattern[str]]] = None) \
                          -> PlotComponents:
    remapping = load_remapping(remap)
    def remapping_fun(ref: str, lib: str, name: str) -> Tuple[str, str]:
        if ref in remapping:
            remapped_lib, remapped_name = remapping[ref]
            if name.endswith('.back'):
                return remapped_lib, remapped_name + '.back'
            else:
                return remapped_lib, remapped_name
        return lib, name

    resistor_values = {}
    for mapping in resistor_values_input:
        key, value = tuple(mapping.split(":"))
        resistor_values[key] = ResistorValue(value=value)
    for ref in resistor_flip:
        field = resistor_values.get(ref, ResistorValue())
        field.flip_bands = True
        resistor_values[ref] = field

    plot_components = PlotComponents(
        remapping=remapping_fun,
        resistor_values=resistor_values)

    if filter is not None:
        filter_set = set(filter)
        def filter_fun(ref: str) -> bool:
            return ref in filter_set
        plot_components.filter = filter_fun
    if ignore_components:
        plot_components.ignore = build_component_matcher(ignore_components)
    if highlight is not None:
        highlight_set = set(highlight)
        def highlight_fun(ref: str) -> bool:
            return ref in highlight_set
        plot_components.highlight = highlight_fun
    return plot_components

def print_lib_paths(plotter: PcbPlotter) -> None:
    plotter._build_libs_path()
    print("The following paths are searched when looking for data files:")
    for p in plotter.data_path:
        print(f"- {p}")
    print("")
    print("Following libraries were selected: " + ", ".join(plotter.libs))
    if len(plotter._libs_path) > 0:
        print("Corresponding locations found:")
        for p in plotter._libs_path:
            print(f"- {p}")
    else:
        print("No paths for the libraries were found")

@click.command()
@click.argument("input", type=click.Path(file_okay=True, dir_okay=False, exists=True))
@click.argument("output", type=click.Path(file_okay=True, dir_okay=False))
@click.option("--side", type=click.Choice(["front", "back"]), default="front",
    help="Specify which side to render")
@click.option("--renderer", type=click.Choice(["raytrace", "normal"]), default="raytrace",
    help="Specify what renderer to use")
@click.option("--projection", type=click.Choice(["orthographic", "perspective"]), default="orthographic",
    help="Specify projection")
@click.option("--transparent", is_flag=True,
    help="Make transparent background of the image")
@click.option("--padding", type=int, default=30,
    help="Padding around the board after cropping, in pixels")
@click.option("--width", type=int, default=1600,
    help="Render canvas width in pixels (before cropping)")
@click.option("--height", type=int, default=900,
    help="Render canvas height in pixels (before cropping)")
@report_kicad_cli_errors
def render(input: str, output: str, side: str, renderer: str, projection: str,
           transparent: bool, padding: int, width: int, height: int) -> None:
    """
    Create a rendered image of the PCB using kicad-cli's 3D renderer
    """
    from .renderer import RenderAction, Side, renderBoard

    plan = RenderAction(
        side=Side.FRONT if side == "front" else Side.BACK,
        raytraced=renderer == "raytrace",
        orthographic=projection == "orthographic",
        transparent=transparent,
        padding=padding,
        width=width,
        height=height,
    )
    image = renderBoard(input, plan)
    image.save(output)

@click.group()
@click.version_option(__version__)
def run() -> None:
    """
    PcbDraw generates images of KiCad PCBs
    """
    pass

run.add_command(render)
run.add_command(plot)
run.add_command(populate)
run.add_command(libtemplate)

if __name__ == "__main__":
    run()

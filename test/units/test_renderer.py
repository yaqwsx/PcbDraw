import pytest
from PIL import Image, ImageDraw

from pcbdraw import renderer
from pcbdraw.renderer import RenderAction, _find_board_bbox, renderBoard

BOARD = (40, 30, 160, 90)


def _assert_close(found, expected):
    # The edge detection may be off by a pixel or two
    assert found == pytest.approx(expected, abs=2)


def _draw_board(background, color):
    image = Image.new("RGBA", (200, 120), background)
    draw = ImageDraw.Draw(image)
    draw.rectangle((BOARD[0], BOARD[1], BOARD[2] - 1, BOARD[3] - 1), fill=color)
    # Silkscreen; the edge detection reacts to it even on a dark board
    draw.rectangle((60, 50, 80, 60), fill="white")
    return image


@pytest.mark.parametrize("color", [(18, 18, 18), (34, 68, 49), (240, 240, 240)])
def test_transparent_background_is_cropped_to_board(color):
    _assert_close(_find_board_bbox(_draw_board((0, 0, 0, 0), color)), BOARD)


def test_shadow_is_not_part_of_board():
    image = _draw_board((0, 0, 0, 0), (18, 18, 18))
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rectangle((30, 20, 170, 100), fill=(0, 0, 0, 100))
    _assert_close(_find_board_bbox(Image.alpha_composite(shadow, image)), BOARD)


def test_translucent_component_over_board_edge_is_kept():
    image = _draw_board((0, 0, 0, 0), (18, 18, 18))
    ImageDraw.Draw(image).rectangle((160, 50, 179, 69), fill=(220, 220, 220, 100))
    _assert_close(_find_board_bbox(image), (40, 30, 180, 90))


def test_opaque_background_uses_edges():
    image = _draw_board((200, 200, 225, 255), (18, 18, 18))
    _assert_close(_find_board_bbox(image), BOARD)


def test_empty_image():
    assert _find_board_bbox(Image.new("RGBA", (200, 120), (0, 0, 0, 0))) is None


@pytest.mark.parametrize("version, expected", [
    ((9, 0, 9), False), ((10, 0, 4), False), ((10, 0, 5), True), ((10, 99, 0), True),
])
def test_board_colors_are_requested_when_not_default(monkeypatch, version, expected):
    commands = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        _draw_board((0, 0, 0, 0), (18, 18, 18)).save(cmd[cmd.index("--output") + 1])

    monkeypatch.setattr(renderer, "kicad_version", lambda: version)
    monkeypatch.setattr(renderer, "run_kicad_cli", run)
    renderBoard("board.kicad_pcb", RenderAction())
    assert ("--use-board-stackup-colors" in commands[0]) == expected
    assert commands[0][-1] == "board.kicad_pcb"

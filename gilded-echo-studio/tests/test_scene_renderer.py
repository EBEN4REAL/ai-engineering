
import pytest

from src.scene_renderer import SceneRenderer


def test_zoom_in_filter():

    renderer = SceneRenderer(
        width=1920,
        height=1080,
        fps=30,
    )

    result = renderer.build_animation_filter(
        animation="zoom_in",
        duration=10,
    )

    assert "zoompan=" in result
    assert "d=300" in result
    assert "s=1920x1080" in result
    assert "fps=30" in result


@pytest.mark.parametrize(
    "animation",
    [
        "zoom_in",
        "zoom_out",
        "pan_left",
        "pan_right",
        "static",
    ],
)
def test_supported_animations(animation):

    renderer = SceneRenderer()

    result = renderer.build_animation_filter(
        animation=animation,
        duration=5,
    )

    assert "zoompan=" in result
    assert "d=150" in result


def test_invalid_animation():

    renderer = SceneRenderer()

    with pytest.raises(
        ValueError,
        match="Unsupported animation",
    ):
        renderer.build_animation_filter(
            animation="unknown",
            duration=10,
        )


def test_fractional_duration():

    renderer = SceneRenderer(fps=30)

    result = renderer.build_animation_filter(
        animation="zoom_in",
        duration=10.01,
    )

    assert "d=301" in result

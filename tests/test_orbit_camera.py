# Follows FYTA (github.com/anarthrous-eda/FYTA) tests/test_3d_mouse_nav.py at
# commit b2ab0a4, itself from FYPA. AGPL-3.0-or-later; see NOTICE.
"""Moving the board view: drags and zooms hold the board point under the
cursor, and the board can be seen from below."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QAction, QMouseEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

RIGHT, LEFT = Qt.MouseButton.RightButton, Qt.MouseButton.LeftButton
MIDDLE = Qt.MouseButton.MiddleButton
NONE, SHIFT = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(params=["perspective", "orthographic"])
def canvas(qapp, request):
    from fysa.viewer.canvas import BoardCanvas
    c = BoardCanvas()
    c.resize(400, 300)
    c._copper = SimpleNamespace(bounds=(0.0, 0.0, 100.0, 50.0), layers={})
    c.layer_order = [2, 1]
    c.layer_z = {1: -0.5, 2: -6.5}
    c.visible_layers = {1, 2}
    c.set_view_mode("3d")
    c.set_projection(request.param)
    # A tilted view zoomed in on part of the board.
    c.cam_yaw, c.cam_pitch = 20.0, 50.0
    c.cam_target = np.array([40.0, 20.0, -0.5])
    c.cam_dist = 15.0
    return c


def _screen_of(c, p):
    q = c.mvp() @ np.array([*p, 1.0])
    q = q[:3] / q[3]
    return (q[0] + 1) / 2 * c.width(), (1 - q[1]) / 2 * c.height()


def _drag(c, button, start, end, mods=NONE):
    p = QPointF(*start)
    c.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, p, p, p, button, button, mods))
    for f in (0.25, 0.5, 1.0):
        p = QPointF(start[0] + (end[0] - start[0]) * f, start[1] + (end[1] - start[1]) * f)
        c.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, p, p, p,
                                     Qt.MouseButton.NoButton, button, mods))
    c.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, p, p, p, button,
                                    Qt.MouseButton.NoButton, mods))


def _wheel(c, pos, delta):
    p = QPointF(*pos)
    c.wheelEvent(QWheelEvent(p, p, QPoint(0, 0), QPoint(0, delta), Qt.MouseButton.NoButton,
                             NONE, Qt.ScrollPhase.NoScrollPhase, False))


@pytest.fixture(params=[False, True], ids=["above", "below"])
def side(canvas, request):
    if request.param:
        canvas.flip_board()
    return canvas


def test_pick_lands_on_the_face_towards_the_camera(side):
    p = side.pick_point_3d(210.0, 140.0)
    assert p[2] == pytest.approx(-6.5 if side.from_bottom else -0.5)
    assert _screen_of(side, p) == pytest.approx((210.0, 140.0))


def test_moving_the_target_to_a_point_keeps_the_picture(side):
    probes = [(10.0, 5.0, 0.0), (60.0, 40.0, -2.0), (35.0, 22.0, -1.0)]
    before = [_screen_of(side, p) for p in probes]
    side.rebase_target_to(side.pick_point_3d(330.0, 40.0))
    for p, px in zip(probes, before, strict=True):
        assert _screen_of(side, p) == pytest.approx(px)


def test_pan_keeps_the_grabbed_point_under_the_cursor(side):
    grabbed = side.pick_point_3d(190.0, 120.0)
    _drag(side, RIGHT, (190.0, 120.0), (260.0, 200.0))
    assert _screen_of(side, grabbed) == pytest.approx((260.0, 200.0))


@pytest.mark.parametrize("mods", [NONE, SHIFT], ids=["plain", "shift"])
def test_left_drag_never_moves_the_view(side, mods):
    boxes, clicks = [], []
    side.boxSelected.connect(lambda *a: boxes.append(a))
    side.clicked.connect(lambda *a: clicks.append(a))
    before = side.mvp().copy()
    _drag(side, LEFT, (190.0, 120.0), (260.0, 200.0), mods)
    assert side.mvp() == pytest.approx(before)
    assert not boxes and not clicks                          # 3D has no box
    side.set_view_mode("2d")
    before = side.mvp().copy()
    _drag(side, LEFT, (190.0, 120.0), (260.0, 200.0), mods)
    _drag(side, LEFT, (260.0, 120.0), (190.0, 200.0), mods)
    assert side.mvp() == pytest.approx(before) and not clicks
    # Right to left on screen touches, also where board x runs the other way.
    assert [b[4:] for b in boxes] == [(False, mods == SHIFT, False), (True, mods == SHIFT, False)]
    assert boxes[0][:4] == pytest.approx((*side.screen_to_world(190, 120),
                                          *side.screen_to_world(260, 200)))


def test_a_box_goes_when_its_release_went_elsewhere(canvas):
    canvas.set_view_mode("2d")
    boxes = []
    canvas.boxSelected.connect(lambda *a: boxes.append(a))

    def send(kind, x, button, held):
        p = QPointF(x, 150)
        ev = QMouseEvent(kind, p, p, p, button, held, NONE)
        (canvas.mousePressEvent if kind == QEvent.Type.MouseButtonPress
         else canvas.mouseMoveEvent)(ev)
    send(QEvent.Type.MouseButtonPress, 200, LEFT, LEFT)
    send(QEvent.Type.MouseMove, 260, Qt.MouseButton.NoButton, LEFT)
    assert canvas.box_dragging
    send(QEvent.Type.MouseMove, 280, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton)
    assert not canvas.box_dragging and not boxes


def test_orbit_turns_about_the_point_under_the_cursor(side):
    start = (170.0, 170.0)
    pivot = side.pick_point_3d(*start)
    yaw, pitch = side.view_angles()
    _drag(side, RIGHT, start, (250.0, 130.0), SHIFT)
    assert side.view_angles() == pytest.approx((yaw - 20.0, pitch - 10.0))
    assert _screen_of(side, pivot) == pytest.approx(start)


def test_orbit_stops_straight_above_the_board(canvas):
    pivot = canvas.pick_point_3d(220.0, 100.0)
    _drag(canvas, RIGHT, (220.0, 100.0), (220.0, 2000.0), SHIFT)
    assert canvas.cam_pitch == 90.0
    assert _screen_of(canvas, pivot) == pytest.approx((220.0, 100.0))


@pytest.mark.parametrize("delta", [120, -120], ids=["in", "out"])
def test_wheel_zooms_about_the_cursor(side, delta):
    pivot = side.pick_point_3d(230.0, 110.0)

    def size():
        # What sets the size on screen: the scale, or how far the eye is.
        return (side.cam_dist if side.is_orthographic
                else np.linalg.norm(side.camera_position() - pivot))
    d0 = size()
    _wheel(side, (230.0, 110.0), delta)
    assert _screen_of(side, pivot) == pytest.approx((230.0, 110.0))
    assert size() / d0 == pytest.approx(1 / 1.2 if delta > 0 else 1.2)


def test_zooming_in_stops_short_of_the_board(canvas):
    from fysa.viewer.orbit_camera import CAM_MIN_CLEARANCE_MM
    for _ in range(100):
        _wheel(canvas, (200.0, 150.0), 120)
    # Without perspective, zooming does not bring the camera any nearer.
    least = 1e-3 if canvas.is_orthographic else CAM_MIN_CLEARANCE_MM
    assert canvas.cam_dist == pytest.approx(least)


def test_middle_drag_zooms_about_the_press_point(side):
    start = (180.0, 180.0)
    pivot = side.pick_point_3d(*start)
    dist = side.cam_dist
    _drag(side, MIDDLE, start, (180.0, 70.0))
    assert side.cam_dist < dist
    assert _screen_of(side, pivot) == pytest.approx(start)


def test_drag_off_the_board_works_at_the_targets_depth(canvas):
    canvas._copper = None
    p = canvas.pick_point_3d(200.0, 150.0)
    assert p == pytest.approx(canvas.cam_target)
    _drag(canvas, RIGHT, (200.0, 150.0), (250.0, 150.0))
    assert _screen_of(canvas, p) == pytest.approx((250.0, 150.0))


def test_a_drag_ends_when_its_release_went_elsewhere(canvas):
    p = QPointF(200, 150)
    canvas.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, p, p, p, RIGHT, RIGHT,
                                       NONE))
    before = canvas.cam_target.copy()
    p = QPointF(260, 190)
    canvas.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, p, p, p,
                                      Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, NONE))
    assert canvas.cam_target == pytest.approx(before)


def test_turning_over_keeps_the_close_up_and_turns_back(canvas):
    target, dist, angles = canvas.cam_target.copy(), canvas.cam_dist, canvas.view_angles()
    canvas.flip_board()
    assert canvas.from_bottom and canvas.near_z() == -6.5
    assert canvas.view_angles() == pytest.approx((200, -50))
    assert canvas.cam_target == pytest.approx((40.0, 20.0, -6.5))
    canvas.flip_board()
    assert not canvas.from_bottom
    assert canvas.view_angles() == pytest.approx(angles)
    assert canvas.cam_target == pytest.approx(target)
    assert canvas.cam_dist == dist


def test_standard_views_frame_the_whole_board(canvas):
    from fysa.viewer.orbit_camera import STANDARD_VIEWS
    for name in STANDARD_VIEWS:
        canvas.set_standard_view(name, animate=False)
        for x in (0.0, 100.0):
            for y in (0.0, 50.0):
                for z in (-6.5, -0.5):
                    sx, sy = _screen_of(canvas, (x, y, z))
                    assert 0 <= sx <= 400 and 0 <= sy <= 300, name
    # Seen edge on, turning over goes below.
    canvas.set_standard_view("front", animate=False)
    canvas.flip_board()
    assert canvas.view_angles() == STANDARD_VIEWS["bottom"]


def test_a_view_change_animates_and_a_drag_stops_it(canvas):
    canvas.show()
    canvas.set_standard_view("top")
    assert canvas._anim is not None
    QTest.qWait(450)
    assert canvas._anim is None
    assert canvas.view_angles()[1] == 90.0
    canvas.reset_3d_view()
    assert canvas._anim is not None
    _drag(canvas, RIGHT, (200, 150), (210, 150))
    assert canvas._anim is None
    canvas.close()


def test_2d_from_below_mirrors_the_view_picks_pans_and_zooms(canvas):
    canvas.set_view_mode("2d")
    canvas.cx, canvas.cy, canvas.mpp = 36.0, 20.0, 0.1
    world = (42.0, 16.0)
    assert canvas.world_to_screen(*world) == pytest.approx((260, 190))
    canvas.flip_board()
    px = (140, 190)
    assert canvas.world_to_screen(*world) == pytest.approx(px)
    assert canvas.screen_to_world(*px) == pytest.approx(world)
    assert _screen_of(canvas, (*world, 0.0)) == pytest.approx(px)
    assert canvas.navlib_camera_matrix()[0][0] == pytest.approx(-1)
    _wheel(canvas, px, 120)
    assert canvas.world_to_screen(*world) == pytest.approx(px)
    _drag(canvas, MIDDLE, px, (140, 120))
    assert canvas.world_to_screen(*world) == pytest.approx(px)
    _drag(canvas, RIGHT, px, (190, 170))
    assert canvas.world_to_screen(*world) == pytest.approx((190, 170))
    canvas.flip_board()
    assert canvas.world_to_screen(*world) == pytest.approx((210, 170))


def test_layers_are_drawn_far_side_first_with_the_active_one_last(canvas):
    canvas.layer_order, canvas.visible_layers = [3, 2, 1], {1, 2, 3}
    canvas.layer_z = {1: 0.0, 2: -1.0, 3: -2.0}
    canvas.active_layer = 2
    assert canvas._draw_order() == [3, 2, 1]
    assert canvas.near_first_layers() == [1, 2, 3]
    canvas.set_view_mode("2d")
    assert canvas._draw_order() == [3, 1, 2]
    canvas.flip_board()
    assert canvas._draw_order() == [1, 3, 2]
    assert canvas.near_first_layers() == [3, 2, 1]
    canvas.set_view_mode("3d")
    assert canvas._draw_order() == [1, 2, 3]


@pytest.fixture(params=["cube", "turn"])
def overlay(canvas, request):
    """The view cube or the turn button over the canvas, and a point on it."""
    from fysa.viewer.view_cube import ViewCube
    canvas.show()
    action = QAction(canvas, checkable=True, checked=True)
    cube = ViewCube(SimpleNamespace(canvas=canvas, view3d_act=action,
                                    flip_board=canvas.flip_board))
    w, at = cube, cube._centre().toPoint()
    if request.param == "turn":
        w = cube.flip
        at = w.rect().center()
    start = w.mapTo(canvas, at)
    assert canvas.childAt(start) is w
    yield start
    canvas.close()


@pytest.mark.parametrize(("button", "mods"), [(RIGHT, SHIFT), (RIGHT, NONE), (MIDDLE, NONE)],
                         ids=["orbit", "pan", "zoom"])
def test_a_drag_begun_on_an_overlay_moves_the_view_and_ends(canvas, overlay, button, mods):
    """The board gets the press, so it must get the release too: without it
    the view went on turning with no button held."""
    def pose():
        return (*canvas.view_angles(), *canvas.cam_target, canvas.cam_dist)
    window = canvas.windowHandle()
    QTest.mousePress(window, button, mods, overlay)
    pressed = pose()
    QTest.mouseMove(window, overlay + QPoint(-12, -12))
    QTest.mouseMove(window, QPoint(60, 60))
    QTest.mouseRelease(window, button, mods, QPoint(60, 60))
    dragged = pose()
    assert dragged != pytest.approx(pressed)
    QTest.mouseMove(window, QPoint(200, 140))
    assert pose() == pytest.approx(dragged)


def test_scale_bar_keeps_clear_of_the_legend(canvas):
    assert canvas.scale_bar_layout() is None                 # 3D
    canvas.set_view_mode("2d")
    canvas.mpp = 0.1
    box, bar, label = canvas.scale_bar_layout()
    assert (bar, label) == (pytest.approx(100.0), "10 mm")
    assert box.center().x() == pytest.approx(200.0)
    canvas.legend = [("#ff0000", "A label wide enough to reach towards the middle")]
    # Its width in pixels depends on the fonts of the computer.
    canvas.resize(int(canvas._legend_rect().right() * 1.6), 300)
    box = canvas.scale_bar_layout()[0]
    assert box.left() > canvas._legend_rect().right()
    canvas.show_scale_bar = False
    assert canvas.scale_bar_layout() is None

"""Synthetic regression coverage for CAD text rendering in the Qt viewer."""

import os

# Set before importing Qt so this test also runs in headless test environments.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from gui.app import MainWindow, ScaleCalibrationDialog, _polygon_path


HEIGHTS = (0.002, 0.003, 0.5, 5.0, 12.5)
TEXT_ALIGNMENTS = (
    TextEntityAlignment.LEFT,
    TextEntityAlignment.CENTER,
    TextEntityAlignment.RIGHT,
    TextEntityAlignment.MIDDLE_CENTER,
    TextEntityAlignment.TOP_CENTER,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    yield app


def test_synthetic_text_and_dimension_mtext_keep_cad_scale_and_anchors(qapp, tmp_path):
    """Small DXF text stays proportional and aligned at sub-unit and normal heights."""
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    doc.layers.add("TEXT_SCALE")
    doc.layers.add("DIM_SCALE")
    dimension_handles = {}

    for index, height in enumerate(HEIGHTS):
        x = index * 30.0
        text = msp.add_text(f"T{index}", dxfattribs={"layer": "TEXT_SCALE", "height": height})
        text.set_placement((x, 0.0), align=TEXT_ALIGNMENTS[index])

        style_name = f"DIM_TEXT_{index}"
        doc.dimstyles.new(style_name, dxfattribs={"dimtxt": height, "dimscale": 1.0, "dimlfac": 1.0})
        dimension = msp.add_linear_dim(
            base=(x, 10.0),
            p1=(x, 0.0),
            p2=(x + 20.0, 0.0),
            dimstyle=style_name,
            dxfattribs={"layer": "DIM_SCALE"},
        )
        dimension.render()
        dimension_handles[dimension.dimension.dxf.handle] = height

    dxf_path = tmp_path / "synthetic_text_scale.dxf"
    doc.saveas(dxf_path)

    window = MainWindow(str(dxf_path))
    try:
        qapp.processEvents()
        text_items = window._text_items_by_layer["TEXT_SCALE"]
        dimension_items = window._text_items_by_layer["DIM_SCALE"]
        assert len(text_items) == len(dimension_items) == len(HEIGHTS)

        source_doc = ezdxf.readfile(dxf_path)
        source_msp = source_doc.modelspace()
        expected_dimensions = {}
        for dimension in source_msp.query("DIMENSION"):
            virtual_mtext = [
                entity for entity in dimension.virtual_entities()
                if entity.dxftype() == "MTEXT"
            ]
            assert len(virtual_mtext) == 1
            expected_dimensions[dimension.dxf.handle] = virtual_mtext[0]

        text_by_handle = {item.data(0)["source_handle"]: item for item in text_items}
        source_texts = {entity.dxf.handle: entity for entity in source_msp.query("TEXT[layer==\"TEXT_SCALE\"]")}
        for source_handle, source_text in source_texts.items():
            item = text_by_handle[source_handle]
            height = float(source_text.dxf.height)
            bounds = item.sceneBoundingRect()
            assert item.data(0)["text_height_raw"] == pytest.approx(height)
            assert bounds.height() == pytest.approx(height, rel=1e-9, abs=1e-10)
            alignment_name = TEXT_ALIGNMENTS[HEIGHTS.index(height)].name
            assert item.data(0)["alignment"] == alignment_name

            _, placement, _ = source_text.get_placement()
            source_anchor = source_text.ocs().to_wcs(placement)
            assert item.pos().x() == pytest.approx(source_anchor.x)
            assert item.pos().y() == pytest.approx(-source_anchor.y)
            if alignment_name in {"LEFT", "CENTER", "RIGHT"}:
                assert bounds.bottom() == pytest.approx(-source_anchor.y, abs=1e-10)
            if alignment_name in {"CENTER", "MIDDLE_CENTER", "TOP_CENTER"}:
                assert bounds.center().x() == pytest.approx(source_anchor.x, abs=1e-9)
            if alignment_name == "RIGHT":
                assert bounds.right() == pytest.approx(source_anchor.x, abs=1e-9)
            if alignment_name == "MIDDLE_CENTER":
                assert bounds.center().y() == pytest.approx(-source_anchor.y, abs=1e-9)
            if alignment_name == "TOP_CENTER":
                assert bounds.top() == pytest.approx(-source_anchor.y, abs=1e-9)

        dimension_by_handle = {item.data(0)["source_handle"]: item for item in dimension_items}
        assert set(dimension_by_handle) == set(dimension_handles)
        for source_handle, height in dimension_handles.items():
            item = dimension_by_handle[source_handle]
            virtual_mtext = expected_dimensions[source_handle]
            anchor = virtual_mtext.ocs().to_wcs(virtual_mtext.dxf.insert)
            bounds = item.sceneBoundingRect()
            assert item.data(0)["entity_type"] == "MTEXT"
            assert item.data(0)["text_height_raw"] == pytest.approx(height)
            assert item.data(0)["alignment"] == "ATTACHMENT_5"
            assert bounds.height() == pytest.approx(height, rel=1e-9, abs=1e-10)
            assert item.pos().x() == pytest.approx(anchor.x)
            assert item.pos().y() == pytest.approx(-anchor.y)
            # MTEXT attachment 5 is middle-center, so its visual bounds center on its anchor.
            assert bounds.center().x() == pytest.approx(anchor.x, abs=1e-9)
            assert bounds.center().y() == pytest.approx(-anchor.y, abs=1e-9)
    finally:
        window.close()


def test_custom_scale_dialog_accepts_explicit_reference_and_blocks_conflict(qapp):
    dialog = ScaleCalibrationDialog(initial_unit="cm")
    dialog.point_spins[0][0].setValue(0)
    dialog.point_spins[0][1].setValue(0)
    dialog.point_spins[1][0].setValue(100)
    dialog.point_spins[1][1].setValue(0)
    dialog.distance_spin.setValue(10)
    dialog.source_edit.setText("synthetic reference A")
    dialog.add_reference_button.click()

    assert dialog.result.durum == "TEK_REFERANS"
    assert dialog.apply_button.isEnabled()
    assert dialog.result.olcek_modeli.ham_birim_per_birim == pytest.approx(10)

    dialog.point_spins[0][0].setValue(0)
    dialog.point_spins[0][1].setValue(100)
    dialog.point_spins[1][0].setValue(100)
    dialog.point_spins[1][1].setValue(100)
    dialog.distance_spin.setValue(20)
    dialog.source_edit.setText("contradictory synthetic reference B")
    dialog.add_reference_button.click()

    assert dialog.result.durum == "CELISKILI_REFERANS"
    assert dialog.result.olcek_modeli is None
    assert not dialog.apply_button.isEnabled()
    dialog.close()
    qapp.processEvents()


def test_line_loop_column_overlay_uses_closed_rotated_source_vertices():
    """GUI path follows the exact rotated WCS contour, not a bounding box."""
    points = [(2.0, 3.0), (4.0, 4.0), (3.0, 6.0), (1.0, 5.0)]
    path = _polygon_path(points)
    assert path.elementCount() == 5  # four source corners plus the closing edge
    for index, (x, y) in enumerate(points):
        element = path.elementAt(index)
        assert element.x == pytest.approx(x)
        assert element.y == pytest.approx(-y)
    closing = path.elementAt(4)
    assert (closing.x, closing.y) == pytest.approx((points[0][0], -points[0][1]))
    assert path.contains(QPointF(2.5, -4.5))


def test_opening_new_drawing_clears_stale_analysis_and_layer_mapping(qapp, tmp_path):
    first = ezdxf.new("R2018")
    first.layers.add("PENC4")
    first.modelspace().add_line((0, 0), (10, 0), dxfattribs={"layer": "PENC4"})
    first_path = tmp_path / "first.dxf"
    first.saveas(first_path)

    second = ezdxf.new("R2018")
    second.layers.add("COLUMNAS")
    second.modelspace().add_line((100, 100), (120, 100), dxfattribs={"layer": "COLUMNAS"})
    second_path = tmp_path / "second.dxf"
    second.saveas(second_path)

    window = MainWindow(str(first_path))
    try:
        qapp.processEvents()
        window._last_report = object()
        window._last_axis_report = object()
        window._analysis_layer_selection = {"kolon": ["PENC4"]}
        window._region_selected((0, 0, 10, 10))
        window.open_drawing(str(second_path))
        qapp.processEvents()

        assert window._file_path == str(second_path.resolve())
        assert window._last_report is None
        assert window._last_axis_report is None
        assert window._analysis_layer_selection == {}
        assert window._region_bounds is None
        assert all(selector.currentData() is None for selector in window._analysis_layer_selectors.values())
    finally:
        window.close()
        qapp.processEvents()

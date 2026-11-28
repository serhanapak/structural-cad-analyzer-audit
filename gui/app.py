"""Read-only DXF viewport prototype built with Qt Widgets and Graphics View.

The UI deliberately loads DXF through ezdxf and does not call the structural
analysis engine. Coordinates shown by the viewer are raw drawing coordinates;
header units are displayed as metadata and are not used to infer physical units.
"""

from __future__ import annotations

import argparse
import bisect
import math
import os
import resource
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf import colors
from ezdxf.path import make_path
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QInputDevice, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QLineEdit,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QWidget,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
)


class ScaleCalibrationDialog(QDialog):
    """Small explicit WCS-reference calibration form; never infers a scale."""

    def __init__(self, parent=None, initial_unit="cm"):
        super().__init__(parent)
        from pafta.kalibrasyon import KalibrasyonReferansi, kalibrasyon_hesapla

        self._reference_type = KalibrasyonReferansi
        self._calculate = kalibrasyon_hesapla
        self.result = None
        self.references = []
        self.setWindowTitle("Calibrate drawing scale")
        self.resize(680, 420)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.point_spins = []
        for title in ("WCS point A", "WCS point B"):
            row = QWidget(self)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            spins = []
            for axis in ("X", "Y"):
                spin = QDoubleSpinBox(row)
                spin.setDecimals(9)
                spin.setRange(-1e12, 1e12)
                spin.setKeyboardTracking(False)
                spin.setPrefix(f"{axis} ")
                spin.setToolTip("Raw WCS coordinate in the source drawing")
                spin.valueChanged.connect(self._invalidate)
                row_layout.addWidget(spin)
                spins.append(spin)
            self.point_spins.append(spins)
            form.addRow(title, row)

        self.distance_spin = QDoubleSpinBox(self)
        self.distance_spin.setDecimals(9)
        self.distance_spin.setRange(0, 1e12)
        self.distance_spin.setValue(1)
        self.distance_spin.setKeyboardTracking(False)
        self.distance_spin.valueChanged.connect(self._invalidate)
        self.distance_unit = QComboBox(self)
        self.target_unit = QComboBox(self)
        for combo in (self.distance_unit, self.target_unit):
            for unit in ("mm", "cm", "m"):
                combo.addItem(unit, unit)
            combo.currentIndexChanged.connect(self._invalidate)
        idx = self.target_unit.findData(initial_unit)
        if idx >= 0:
            self.target_unit.setCurrentIndex(idx)
            self.distance_unit.setCurrentIndex(idx)
        distance_row = QWidget(self)
        distance_layout = QHBoxLayout(distance_row)
        distance_layout.setContentsMargins(0, 0, 0, 0)
        distance_layout.addWidget(self.distance_spin)
        distance_layout.addWidget(self.distance_unit)
        form.addRow("Known physical distance", distance_row)

        self.uncertainty_spin = QDoubleSpinBox(self)
        self.uncertainty_spin.setDecimals(9)
        self.uncertainty_spin.setRange(0, 1e12)
        self.uncertainty_spin.setSpecialValueText("Not stated")
        self.uncertainty_spin.setKeyboardTracking(False)
        self.uncertainty_spin.valueChanged.connect(self._invalidate)
        form.addRow("Absolute uncertainty (same unit)", self.uncertainty_spin)
        self.source_edit = QLineEdit(self)
        self.source_edit.setPlaceholderText("Where does this known distance come from?")
        self.source_edit.textChanged.connect(self._invalidate)
        form.addRow("Reference source", self.source_edit)
        layout.addLayout(form)
        layout.addWidget(QLabel("Use the viewport coordinate readout to enter two raw WCS points and a separately known "
                                "physical distance. Metadata or dimension text alone is not calibration evidence."))

        buttons = QHBoxLayout()
        self.add_reference_button = QPushButton("Add reference")
        self.add_reference_button.clicked.connect(self._add_reference)
        buttons.addWidget(self.add_reference_button)
        self.remove_reference_button = QPushButton("Remove selected")
        self.remove_reference_button.clicked.connect(self._remove_reference)
        buttons.addWidget(self.remove_reference_button)
        self.reference_table = QTableWidget(0, 4, self)
        self.reference_table.setHorizontalHeaderLabels(["Raw span", "Physical distance", "Source", "Uncertainty"])
        self.reference_table.horizontalHeader().setStretchLastSection(True)
        self.reference_table.verticalHeader().setVisible(False)
        self.reference_table.setMaximumHeight(110)
        layout.addLayout(buttons)
        layout.addWidget(self.reference_table)
        self.status_label = QLabel("No calibration references entered", self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.target_unit.currentIndexChanged.connect(self._refresh_result)
        self._buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.apply_button = self._buttons.addButton("Apply calibration", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply_button.setEnabled(False)
        self._buttons.rejected.connect(self.reject)
        self._buttons.accepted.connect(self._accept_calibration)
        layout.addWidget(self._buttons)

    def _invalidate(self, *_args):
        self.result = None
        self._refresh_result()

    def _add_reference(self):
        a = tuple(spin.value() for spin in self.point_spins[0])
        b = tuple(spin.value() for spin in self.point_spins[1])
        source = self.source_edit.text().strip()
        if not source:
            self.status_label.setText("Enter the source of the independently known physical distance.")
            return
        try:
            distance = self.distance_spin.value()
            unit = self.distance_unit.currentData()
            uncertainty_value = self.uncertainty_spin.value()
            ref = self._reference_type(a, b, distance, unit, source,
                                       uncertainty_value if uncertainty_value > 0 else None)
            # Validate this input immediately; zero/invalid spans are not stored.
            self._calculate([ref], self.target_unit.currentData())
        except (ValueError, OverflowError) as exc:
            self.status_label.setText(f"Reference not added: {exc}")
            return
        self.references.append(ref)
        row = self.reference_table.rowCount()
        self.reference_table.insertRow(row)
        self.reference_table.setItem(row, 0, QTableWidgetItem(f"{a} → {b}"))
        self.reference_table.setItem(row, 1, QTableWidgetItem(f"{distance:g} {unit}"))
        self.reference_table.setItem(row, 2, QTableWidgetItem(source))
        self.reference_table.setItem(row, 3, QTableWidgetItem("—" if ref.belirsizlik is None else f"±{ref.belirsizlik:g} {unit}"))
        self.source_edit.clear()
        self._refresh_result()

    def _refresh_result(self, *_args):
        if not getattr(self, "references", None):
            if hasattr(self, "status_label"):
                self.status_label.setText("No calibration references entered")
            if hasattr(self, "apply_button"):
                self.apply_button.setEnabled(False)
            return
        try:
            self.result = self._calculate(self.references, self.target_unit.currentData())
        except (ValueError, OverflowError) as exc:
            self.result = None
            self.status_label.setText(f"Calibration invalid: {exc}")
            self.apply_button.setEnabled(False)
            return
        result = self.result
        if result.olcek_modeli is None:
            self.status_label.setText(f"{result.durum}: references conflict or are insufficient. Analysis will not run.")
            self.apply_button.setEnabled(False)
            return
        model = result.olcek_modeli
        note = ("Single reference; not cross-checked." if result.durum == "TEK_REFERANS"
                else f"{result.bagimsiz_referans_adedi} distinct WCS spans; consistency uses numerical round-off only.")
        self.status_label.setText(
            f"{result.durum}: 1 {model.birim} = {model.ham_birim_per_birim:.12g} raw CAD units. "
            f"Geometry remains in raw WCS units. {note}"
        )
        self.apply_button.setEnabled(True)

    def _remove_reference(self):
        row = self.reference_table.currentRow()
        if 0 <= row < len(self.references):
            self.references.pop(row)
            self.reference_table.removeRow(row)
            self._refresh_result()

    def _accept_calibration(self):
        self._refresh_result()
        if self.result is not None and self.result.olcek_modeli is not None:
            self.accept()


def _rss_bytes() -> int:
    """Return process peak RSS; macOS reports bytes, other Unix often KiB."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _contrast_ratio(a: QColor, b: QColor) -> float:
    def luminance(color: QColor) -> float:
        channels = [color.redF(), color.greenF(), color.blueF()]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    first, second = sorted((luminance(a), luminance(b)), reverse=True)
    return (first + 0.05) / (second + 0.05)


def _rgb_for_layer(doc: Any, layer_name: str, dark_background: bool = True) -> QColor:
    try:
        layer = doc.layers.get(layer_name)
        if layer.dxf.hasattr("true_color"):
            rgb = colors.int2rgb(layer.dxf.true_color)
        else:
            rgb = colors.aci2rgb(abs(int(layer.dxf.color)))
        color = QColor(rgb.r, rgb.g, rgb.b)
    except Exception:
        color = QColor(225, 230, 235) if dark_background else QColor(45, 52, 59)

    background = QColor("#212830") if dark_background else QColor("#ffffff")
    target = QColor("#ffffff") if dark_background else QColor("#111820")
    # Preserve the CAD hue where possible; lift/darken only colors that would
    # otherwise disappear against the selected work-area background.
    for _ in range(12):
        if _contrast_ratio(color, background) >= 3.0:
            break
        color = QColor(round(color.red() * 0.78 + target.red() * 0.22),
                       round(color.green() * 0.78 + target.green() * 0.22),
                       round(color.blue() * 0.78 + target.blue() * 0.22))
    return color


def _technical_icon(kind: str, color: QColor) -> QIcon:
    pixmap = QPixmap(20, 20)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    pen = QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.MiterJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "open":
        painter.drawLine(3, 6, 8, 6); painter.drawLine(8, 6, 10, 8)
        painter.drawLine(3, 6, 3, 15); painter.drawLine(3, 15, 17, 15)
        painter.drawLine(17, 15, 17, 8); painter.drawLine(8, 8, 17, 8)
    elif kind == "fit":
        for x, y, sx, sy in ((3, 3, 1, 1), (17, 3, -1, 1), (3, 17, 1, -1), (17, 17, -1, -1)):
            painter.drawLine(x, y, x + sx * 4, y); painter.drawLine(x, y, x, y + sy * 4)
    elif kind in {"zoom_in", "zoom_out"}:
        painter.drawEllipse(3, 3, 10, 10); painter.drawLine(12, 12, 18, 18)
        painter.drawLine(6, 8, 10, 8)
        if kind == "zoom_in": painter.drawLine(8, 6, 8, 10)
    elif kind == "background":
        painter.drawRect(3, 3, 14, 14); painter.drawLine(3, 10, 17, 10)
        painter.drawLine(10, 3, 10, 17)
    elif kind == "region":
        painter.drawRect(3, 4, 13, 11)
        painter.drawLine(6, 7, 6, 12); painter.drawLine(6, 12, 13, 12)
    elif kind == "analyze":
        painter.drawRect(3, 3, 11, 14)
        painter.drawLine(6, 7, 11, 7); painter.drawLine(6, 10, 10, 10)
        painter.drawLine(11, 14, 14, 17); painter.drawLine(11, 14, 14, 11)
    elif kind == "scale":
        painter.drawLine(3, 15, 15, 3)
        painter.drawLine(3, 15, 6, 18); painter.drawLine(15, 3, 18, 6)
        painter.drawLine(7, 11, 9, 13); painter.drawLine(10, 8, 12, 10)
    painter.end()
    return QIcon(pixmap)


def _layer_swatch(color: QColor) -> QIcon:
    pixmap = QPixmap(12, 12)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setPen(QPen(QColor("#66717c"), 1))
    painter.setBrush(color)
    painter.drawRect(1, 1, 9, 9)
    painter.end()
    return QIcon(pixmap)


def _xy(value: Any) -> tuple[float, float]:
    return float(value[0]), float(value[1])


def _finite_bbox(path: QPainterPath) -> QRectF | None:
    box = path.boundingRect()
    vals = (box.left(), box.top(), box.right(), box.bottom())
    return box if all(math.isfinite(v) for v in vals) and not box.isNull() else None


@dataclass
class EntityRecord:
    entity: Any
    entity_type: str
    handle: str
    analysis_handle: str | None
    layer: str
    insert_chain: tuple[str, ...]
    placement_id: str | None
    bounds: QRectF


def _entity_path(entity: Any) -> QPainterPath:
    """Convert a supported DXF curve to a display path in scene Y-down space."""
    dxf_type = entity.dxftype()
    out = QPainterPath()
    if dxf_type == "LINE":
        start, end = entity.dxf.start, entity.dxf.end
        x1, y1 = _xy(start)
        x2, y2 = _xy(end)
        out.moveTo(x1, -y1)
        out.lineTo(x2, -y2)
        return out
    if dxf_type in {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "INSERT", "DIMENSION", "MULTILEADER"}:
        return out

    paths = []
    if dxf_type == "HATCH":
        # Display only boundary paths, never the hatch pattern as filled area.
        from ezdxf.path import from_hatch

        paths = list(from_hatch(entity))
    else:
        paths = [make_path(entity)]

    for source_path in paths:
        first = True
        # This is a viewport approximation, not a vector export. The absolute
        # flattening distance is chosen for screen rendering in raw CAD units.
        for vertex in source_path.flattening(distance=0.35, segments=12):
            x, y = _xy(vertex)
            if first:
                out.moveTo(x, -y)
                first = False
            else:
                out.lineTo(x, -y)
        if source_path.is_closed and not first:
            out.closeSubpath()
    return out


class LayerBatch(QGraphicsPathItem):
    def __init__(self, layer: str, path: QPainterPath, color: QColor):
        super().__init__(path)
        self.set_layer_color(color)
        self.setBrush(Qt.BrushStyle.NoBrush)
        self.setZValue(0)
        self.layer_name = layer

    def set_layer_color(self, color: QColor):
        pen = QPen(color)
        pen.setCosmetic(True)
        pen.setWidth(0)
        self.setPen(pen)


class AnalysisGraphic(QGraphicsPathItem):
    """Selectable overlay for geometry emitted by the existing analysis API."""
    def __init__(self, path: QPainterPath, key: str, category: str, color: QColor, parent=None):
        super().__init__(path, parent)
        self.key = key
        self.category = category
        self.setData(0, {"analysis_key": key, "category": category})
        self.setBrush(Qt.BrushStyle.NoBrush)
        self._base_color = QColor(color)
        self.setZValue(8)
        self.setFlag(QGraphicsPathItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self._set_pen(False)

    def _set_pen(self, selected: bool):
        pen = QPen(QColor("#ffffff") if selected else self._base_color,
                   3.0 if selected else 2.0,
                   Qt.PenStyle.DashLine if self.category.endswith("uncertain") or self.category in {"estimated_axes", "low_evidence_axes"}
                   else Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        pen.setCosmetic(True)
        self.setPen(pen)

    def itemChange(self, change, value):
        if change == QGraphicsPathItem.GraphicsItemChange.ItemSelectedHasChanged:
            self._set_pen(bool(value))
        return super().itemChange(change, value)

    def shape(self):
        from PySide6.QtGui import QPainterPathStroker
        stroker = QPainterPathStroker()
        stroker.setWidth(10.0)
        return stroker.createStroke(self.path())


class CadView(QGraphicsView):
    def __init__(self, scene: QGraphicsScene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        # Zoom anchoring is handled explicitly so scroll-bar rounding cannot
        # make the point under the pointer drift during repeated zoom steps.
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QColor("#212830"))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self._pan = False
        self._pan_pos = QPointF()
        self._pan_remainder = QPointF()
        self._fit_scale = 1.0
        self.cursor_callback = None
        self.select_callback = None
        self.first_paint_callback = None
        self.region_selection_mode = False
        self.region_callback = None
        self._region_start: QPointF | None = None
        self._region_preview: QGraphicsRectItem | None = None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def _zoom_by(self, factor: float, position: QPoint | QPointF | None = None):
        if not math.isfinite(factor) or factor <= 0:
            return
        transform = self.transform()
        current_scale = math.hypot(transform.m11(), transform.m12())
        if not math.isfinite(current_scale) or current_scale <= 0:
            return
        if position is None:
            position = QPointF(self.viewport().rect().center())
        point = QPoint(round(position.x()), round(position.y()))
        base = self._fit_scale if math.isfinite(self._fit_scale) and self._fit_scale > 0 else current_scale
        ratio = current_scale / base
        target_ratio = max(1e-5, min(1e5, ratio * factor))
        factor = target_ratio / ratio
        if not math.isfinite(factor) or abs(factor - 1.0) < 1e-12:
            return

        scene_anchor = self.mapToScene(point)
        self.scale(factor, factor)
        mapped = self.mapFromScene(scene_anchor)
        # Scroll bars are integer-valued; measuring the actual post-transform
        # error keeps the cursor anchor stable even at very small scene scales.
        self.horizontalScrollBar().setValue(
            self.horizontalScrollBar().value() + mapped.x() - point.x())
        self.verticalScrollBar().setValue(
            self.verticalScrollBar().value() + mapped.y() - point.y())

    def _pan_by(self, delta: QPointF):
        sx = -delta.x() + self._pan_remainder.x()
        sy = -delta.y() + self._pan_remainder.y()
        ix = round(sx)
        iy = round(sy)
        self._pan_remainder = QPointF(sx - ix, sy - iy)
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + ix)
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + iy)

    def set_region_selection_mode(self, enabled: bool):
        self.region_selection_mode = enabled
        self._region_start = None
        if self._region_preview is not None:
            self.scene().removeItem(self._region_preview)
            self._region_preview = None
        self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        callback = self.first_paint_callback
        if callback:
            self.first_paint_callback = None
            callback()

    def wheelEvent(self, event):
        pixels = event.pixelDelta()
        device = event.device()
        phase = event.phase()
        phased_scroll = phase in {
            Qt.ScrollPhase.ScrollBegin, Qt.ScrollPhase.ScrollUpdate,
            Qt.ScrollPhase.ScrollEnd, Qt.ScrollPhase.ScrollMomentum,
        }
        if (not pixels.isNull() and
                ((device is not None and device.type() == QInputDevice.DeviceType.TouchPad) or phased_scroll)):
            self._pan_by(QPointF(pixels))
            event.accept()
            return
        angle = event.angleDelta().y()
        if angle:
            # One conventional wheel notch (120 units) gives a 1.2x step;
            # partial/high-resolution wheel events remain smooth.
            factor = math.pow(1.2, max(-20.0, min(20.0, angle / 120.0)))
            self._zoom_by(factor, event.position())
        else:
            if pixels.isNull():
                event.ignore()
                return
            # macOS two-finger scrolling produces pixel deltas. Keep it as pan;
            # pinch gestures are handled separately as native zoom gestures.
            self._pan_by(QPointF(pixels))
        event.accept()

    def event(self, event):
        if event.type() == QEvent.Type.NativeGesture:
            gesture = event.gestureType()
            if gesture == Qt.NativeGestureType.ZoomNativeGesture:
                value = float(event.value())
                if math.isfinite(value):
                    # Native magnification is incremental on macOS. Clamping
                    # limits a single malformed/native event, not drawing scale.
                    factor = max(0.5, min(2.0, 1.0 + value))
                    self._zoom_by(factor, event.position())
                event.accept()
                return True
            if gesture == Qt.NativeGestureType.PanNativeGesture:
                delta = event.delta()
                self._pan_by(QPointF(delta))
                event.accept()
                return True
            if gesture == Qt.NativeGestureType.SmartZoomNativeGesture:
                self.parent().fit_drawing()
                event.accept()
                return True
        return super().event(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._pan = True
            self._pan_pos = event.position()
            self._pan_remainder = QPointF()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.region_selection_mode:
            self._region_start = self.mapToScene(event.position().toPoint())
            if self._region_preview is None:
                self._region_preview = QGraphicsRectItem()
                pen = QPen(QColor("#ff9d00"), 0, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                self._region_preview.setPen(pen)
                self._region_preview.setBrush(Qt.BrushStyle.NoBrush)
                self._region_preview.setZValue(20)
                self.scene().addItem(self._region_preview)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.select_callback:
            self.select_callback(self.mapToScene(event.position().toPoint()))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._region_start is not None:
            current = self.mapToScene(event.position().toPoint())
            self._region_preview.setRect(QRectF(self._region_start, current).normalized())
            event.accept()
        elif self._pan:
            pos = event.position()
            delta = pos - self._pan_pos
            self._pan_pos = pos
            self._pan_by(delta)
        else:
            if self.cursor_callback:
                self.cursor_callback(self.mapToScene(event.position().toPoint()))
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._region_start is not None and event.button() == Qt.MouseButton.LeftButton:
            end = self.mapToScene(event.position().toPoint())
            rect = QRectF(self._region_start, end).normalized()
            self._region_start = None
            if rect.width() > 0 and rect.height() > 0 and self.region_callback:
                self.region_callback((rect.left(), -rect.bottom(), rect.right(), -rect.top()))
            event.accept()
            return
        if self._pan and event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.LeftButton):
            self._pan = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan = False
            self._pan_remainder = QPointF()
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.parent().fit_drawing()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            parent = self.parent()
            if parent is not None and hasattr(parent, "_cancel_active_interaction"):
                parent._cancel_active_interaction()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F:
            self.parent().fit_drawing()
            return
        if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self._zoom_by(1.2)
            return
        if event.key() == Qt.Key.Key_Minus:
            self._zoom_by(1 / 1.2)
            return
        super().keyPressEvent(event)


class AnalysisWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, source: str, region: tuple[float, float, float, float], unit: str | None,
                 parent=None, calibration=None, secimler=None):
        super().__init__(parent)
        self.source, self.region, self.unit = source, region, unit
        self.calibration = calibration
        self.secimler = {key: list(value) for key, value in (secimler or {}).items()}

    def run(self):
        try:
            from tempfile import TemporaryDirectory
            from pafta.kat import KatPaftasi

            reader = "acadsharp" if Path(self.source).suffix.lower() == ".dwg" else None
            with TemporaryDirectory(prefix="structural-cad-analysis-") as temp_dir:
                output = Path(temp_dir) / "structural-output.dxf"
                axis_output = Path(temp_dir) / "axis-output.dxf"
                with KatPaftasi(self.source, secimler=self.secimler, birim_zorla=self.unit,
                                analiz_bolgesi=self.region, dwg_okuyucu=reader,
                                kalibrasyon_sonucu=self.calibration) as drawing:
                    report = drawing.temizle(output)
                    axis_report = drawing.aks_uret(axis_output)
                self.completed.emit((report, axis_report))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    def __init__(self, initial_file: str | None = None,
                 initial_window: tuple[float, float, float, float] | None = None):
        super().__init__()
        self.setWindowTitle("Structural CAD Analyzer")
        self.resize(1450, 900)
        self.scene = QGraphicsScene(self)
        self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.view = CadView(self.scene, self)
        self.setCentralWidget(self.view)
        self.records: list[EntityRecord] = []
        self._record_xmin: list[float] = []
        self._layer_items: dict[str, LayerBatch] = {}
        self._text_items_by_layer: dict[str, list[Any]] = defaultdict(list)
        self._layer_counts: Counter[str] = Counter()
        self._source_counts: Counter[str] = Counter()
        self._selected_item: QGraphicsPathItem | None = None
        self._file_path: str | None = None
        self._drawing_bounds = QRectF()
        self._initial_window = initial_window
        self._initial_view_bounds: QRectF | None = None
        self._unsupported: Counter[str] = Counter()
        self._load_metrics: dict[str, float | int] = {}
        self._unit_code: int | None = None
        self._dxf_version: str = ""
        self._dark_background = True
        self._source_drawing_visible = True
        self._region_bounds: tuple[float, float, float, float] | None = None
        self._region_overlay: QGraphicsRectItem | None = None
        self._reader_tempdir = None
        self._reader_summary: dict | None = None
        self._analysis_worker: AnalysisWorker | None = None
        self._last_report = None
        self._last_axis_report = None
        self._analysis_graphics: dict[str, AnalysisGraphic] = {}
        self._analysis_row_graphics: dict[int, str] = {}
        self._analysis_graphic_rows: dict[str, int] = {}
        self._analysis_controls: dict[str, QCheckBox] = {}
        self._analysis_layer_selectors: dict[str, QComboBox] = {}
        self._analysis_layer_selection: dict[str, list[str]] = {}
        self._analysis_selection_sync = False
        self._calibration_result = None
        self._build_docks()
        self._build_actions()
        self._build_statusbar()
        self.view.cursor_callback = self._cursor_moved
        self.view.select_callback = self._select_at
        self.view.region_callback = self._region_selected
        self.scene.selectionChanged.connect(self._analysis_graphic_selected)
        if initial_file:
            self.open_dxf(initial_file)

    def _build_docks(self):
        self.layer_dock = QDockWidget("Source layers", self)
        self.layer_dock.setObjectName("layersDock")
        self.layer_dock.setMinimumWidth(310)
        layer_panel = QWidget()
        layer_layout = QVBoxLayout(layer_panel)
        layer_layout.setContentsMargins(5, 5, 5, 5)
        layer_layout.setSpacing(5)
        self.layer_filter = QLineEdit()
        self.layer_filter.setPlaceholderText("Filter layers…")
        self.layer_filter.setClearButtonEnabled(True)
        self.layer_filter.setMaximumHeight(26)
        self.layer_filter.textChanged.connect(self._filter_layers)
        layer_layout.addWidget(self.layer_filter)
        self.show_source_checkbox = QCheckBox("Show source drawing")
        self.show_source_checkbox.setChecked(True)
        self.show_source_checkbox.toggled.connect(self._set_source_drawing_visible)
        layer_layout.addWidget(self.show_source_checkbox)
        layer_actions = QHBoxLayout()
        layer_actions.setContentsMargins(0, 0, 0, 0)
        layer_actions.setSpacing(4)
        self.show_all_layers_button = QPushButton("Show All")
        self.hide_all_layers_button = QPushButton("Hide All")
        self.show_all_layers_button.setMaximumHeight(24)
        self.hide_all_layers_button.setMaximumHeight(24)
        self.show_all_layers_button.clicked.connect(lambda: self._set_all_layers_visible(True))
        self.hide_all_layers_button.clicked.connect(lambda: self._set_all_layers_visible(False))
        layer_actions.addWidget(self.show_all_layers_button)
        layer_actions.addWidget(self.hide_all_layers_button)
        layer_layout.addLayout(layer_actions)
        layer_layout.addSpacing(5)
        layer_layout.addWidget(QLabel("Analysis layer inputs"))
        self.analysis_layer_form = QFormLayout()
        self.analysis_layer_form.setContentsMargins(0, 0, 0, 0)
        self.analysis_layer_form.setSpacing(3)
        for role, label in (("KOLON", "Columns"), ("KIRIS", "Beams")):
            selector = QComboBox()
            selector.setMaximumHeight(25)
            selector.addItem("Automatic", None)
            selector.setToolTip(
                f"Select the source layer used by the {label.lower()} analysis. "
                "This is independent of source-layer visibility."
            )
            self.analysis_layer_form.addRow(label, selector)
            self._analysis_layer_selectors[role] = selector
        layer_layout.addLayout(self.analysis_layer_form)
        self.layer_tree = QTreeWidget()
        self.layer_tree.setToolTip(
            "Controls source drawing visibility only. Analysis input layers are selected above; "
            "analysis overlays are controlled separately in the results panel."
        )
        self.layer_tree.setHeaderLabels(["On", "", "Layer", "Objects"])
        self.layer_tree.setColumnWidth(0, 42)
        self.layer_tree.setColumnWidth(1, 23)
        self.layer_tree.setColumnWidth(2, 180)
        self.layer_tree.setUniformRowHeights(True)
        self.layer_tree.itemChanged.connect(self._layer_changed)
        layer_layout.addWidget(self.layer_tree)
        self.layer_dock.setWidget(layer_panel)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.layer_dock)

        self.props_dock = QDockWidget("Properties", self)
        self.props_dock.setObjectName("propertiesDock")
        self.props_dock.setMinimumWidth(245)
        self.properties = QTableWidget(0, 2)
        self.properties.setHorizontalHeaderLabels(["Property", "Value"])
        self.properties.horizontalHeader().setStretchLastSection(True)
        self.properties.verticalHeader().setVisible(False)
        self.properties.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.props_dock.setWidget(self.properties)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.props_dock)

        self.results_dock = QDockWidget("Analysis results", self)
        self.results_dock.setObjectName("analysisResultsDock")
        self.results_table = QTableWidget(0, 5)
        self.results_table.setHorizontalHeaderLabels(["Category", "Result", "Evidence", "Source handle", "Details"])
        self.results_table.horizontalHeader().setStretchLastSection(True)
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.results_table.setAlternatingRowColors(True)
        self.results_table.setWordWrap(False)
        self.results_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.results_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.results_table.itemSelectionChanged.connect(self._result_selection_changed)
        self.results_table.cellDoubleClicked.connect(self._zoom_to_result_row)
        for column, width in enumerate((135, 175, 230, 135)):
            self.results_table.setColumnWidth(column, width)
        results_panel = QWidget()
        results_layout = QVBoxLayout(results_panel)
        results_layout.setContentsMargins(5, 4, 5, 4)
        results_layout.setSpacing(3)
        self.unit_warning_label = QLabel("Unit status: not analyzed")
        self.unit_warning_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        results_layout.addWidget(self.unit_warning_label)
        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(10)
        for key, label in (("columns", "Columns"), ("beams", "Beam geometry"),
                           ("walls", "Wall candidates"), ("source_axes", "Source axes"),
                           ("estimated_axes", "Multi-column axis estimates"),
                           ("low_evidence_axes", "Low-evidence references"),
                           ("uncertain", "Uncertain")):
            checkbox = QCheckBox(label)
            checkbox.setToolTip(f"Show or hide {label.lower()} analysis overlays; source drawing layers are controlled separately")
            checkbox.setChecked(key != "low_evidence_axes")
            checkbox.toggled.connect(lambda visible, category=key: self._set_analysis_category_visible(category, visible))
            controls.addWidget(checkbox)
            self._analysis_controls[key] = checkbox
        controls.addStretch(1)
        results_layout.addLayout(controls)
        results_layout.addWidget(self.results_table)
        self.results_dock.setWidget(results_panel)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.results_dock)
        self.results_dock.hide()

        cancel_action = QAction("Cancel active interaction", self)
        cancel_action.setShortcut(Qt.Key.Key_Escape)
        cancel_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        cancel_action.triggered.connect(self._cancel_active_interaction)
        self.addAction(cancel_action)

    def _build_actions(self):
        file_menu = self.menuBar().addMenu("File")
        open_action = QAction("Open DXF / DWG…", self)
        open_action.setShortcut("Ctrl+O")
        open_action.setIcon(self.style().standardIcon(self.style().StandardPixmap.SP_DialogOpenButton))
        open_action.triggered.connect(self._open_dialog)
        file_menu.addAction(open_action)
        file_menu.addSeparator()
        quit_action = QAction("Quit", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        view_menu = self.menuBar().addMenu("View")
        fit_action = QAction("Fit drawing", self)
        fit_action.setShortcut("F")
        fit_action.setIcon(self.style().standardIcon(self.style().StandardPixmap.SP_TitleBarMaxButton))
        fit_action.triggered.connect(self.fit_drawing)
        view_menu.addAction(fit_action)
        zoom_in = QAction("Zoom in", self)
        zoom_in.setShortcut("+")
        zoom_in.setIcon(self.style().standardIcon(self.style().StandardPixmap.SP_ArrowUp))
        zoom_in.triggered.connect(lambda: self.view._zoom_by(1.2))
        view_menu.addAction(zoom_in)
        zoom_out = QAction("Zoom out", self)
        zoom_out.setShortcut("-")
        zoom_out.setIcon(self.style().standardIcon(self.style().StandardPixmap.SP_ArrowDown))
        zoom_out.triggered.connect(lambda: self.view._zoom_by(1 / 1.2))
        view_menu.addAction(zoom_out)
        background_action = QAction("White work area", self)
        background_action.setCheckable(True)
        background_action.setToolTip("Switch between dark and white CAD work areas")
        background_action.setStatusTip(background_action.toolTip())
        background_action.toggled.connect(self._set_white_background)
        view_menu.addAction(background_action)
        view_menu.addSeparator()
        info_action = QAction("Drawing information…", self)
        info_action.triggered.connect(self._show_drawing_info)
        view_menu.addAction(info_action)
        view_menu.addSeparator()
        view_menu.addAction(self.layer_dock.toggleViewAction())
        view_menu.addAction(self.props_dock.toggleViewAction())
        view_menu.addAction(self.results_dock.toggleViewAction())

        analysis_menu = self.menuBar().addMenu("Analysis")
        self.select_region_action = QAction("Select analysis region…", self)
        self.select_region_action.setCheckable(True)
        self.select_region_action.setToolTip("Drag a rectangle to select a region in world coordinates")
        self.select_region_action.setStatusTip(self.select_region_action.toolTip())
        self.select_region_action.toggled.connect(self.view.set_region_selection_mode)
        analysis_menu.addAction(self.select_region_action)
        self.analyze_action = QAction("Analyze selected region", self)
        self.analyze_action.setToolTip("Run the existing analysis engine without blocking the interface")
        self.analyze_action.setStatusTip(self.analyze_action.toolTip())
        self.analyze_action.triggered.connect(self._start_analysis)
        analysis_menu.addAction(self.analyze_action)
        self.calibrate_action = QAction("Calibrate custom scale…", self)
        self.calibrate_action.setToolTip("Enter one or more known physical distances between raw WCS points")
        self.calibrate_action.triggered.connect(self._open_calibration_dialog)
        analysis_menu.addAction(self.calibrate_action)

        self.unit_combo = QComboBox()
        self.unit_combo.addItem("Auto (safe)", None)
        for unit in ("mm", "cm", "m"):
            self.unit_combo.addItem(unit, unit)
        self.unit_combo.setFixedWidth(108)
        self.unit_combo.setToolTip("Automatic mode stops on unit ambiguity. Explicit units remain identified as user assumptions.")
        self.unit_combo.setStatusTip(self.unit_combo.toolTip())

        toolbar = QToolBar("View tools", self)
        toolbar.setObjectName("viewToolbar")
        toolbar.setMovable(True)
        toolbar.setIconSize(QSize(18, 18))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        icon_color = self.palette().color(self.palette().ColorRole.Text)
        open_action.setIcon(_technical_icon("open", icon_color))
        fit_action.setIcon(_technical_icon("fit", icon_color))
        zoom_in.setIcon(_technical_icon("zoom_in", icon_color))
        zoom_out.setIcon(_technical_icon("zoom_out", icon_color))
        background_action.setIcon(_technical_icon("background", icon_color))
        for action, tip in ((open_action, "Open DXF (Ctrl+O)"), (fit_action, "Fit drawing (F)"),
                            (zoom_in, "Zoom in (+)"), (zoom_out, "Zoom out (−)"),
                            (background_action, "Toggle dark / white work area")):
            action.setToolTip(tip)
            action.setStatusTip(tip)
        toolbar.addAction(open_action)
        toolbar.addAction(fit_action)
        toolbar.addAction(zoom_in)
        toolbar.addAction(zoom_out)
        toolbar.addSeparator()
        toolbar.addAction(background_action)
        self.addToolBar(toolbar)

        analysis_toolbar = QToolBar("Analysis", self)
        analysis_toolbar.setObjectName("analysisToolbar")
        analysis_toolbar.setMovable(True)
        analysis_toolbar.setIconSize(QSize(18, 18))
        analysis_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.select_region_action.setIcon(_technical_icon("region", icon_color))
        self.analyze_action.setIcon(_technical_icon("analyze", icon_color))
        self.calibrate_action.setIcon(_technical_icon("scale", icon_color))
        self.select_region_action.setToolTip("Select analysis region (drag rectangle)")
        analysis_toolbar.addAction(self.select_region_action)
        analysis_toolbar.addAction(self.analyze_action)
        analysis_toolbar.addAction(self.calibrate_action)
        analysis_toolbar.addSeparator()
        analysis_toolbar.addWidget(QLabel("Unit"))
        analysis_toolbar.addWidget(self.unit_combo)
        self.addToolBar(analysis_toolbar)

    def _build_statusbar(self):
        self.coords_label = self._label("X —   Y —   (raw drawing units)")
        self.doc_label = self._label("No drawing")
        self.region_label = self._label("Region: not selected")
        self.unit_status_statusbar = self._label("UNIT: not analyzed")
        self.unit_status_statusbar.setMinimumWidth(260)
        self.unit_status_statusbar.setToolTip("Unit selection and DXF header conflict remain visible here")
        self.statusBar().addPermanentWidget(self.coords_label, 1)
        self.statusBar().addPermanentWidget(self.unit_status_statusbar, 1)
        self.statusBar().addPermanentWidget(self.region_label)
        self.statusBar().addPermanentWidget(self.doc_label)

    @staticmethod
    def _label(text: str):
        from PySide6.QtWidgets import QLabel

        label = QLabel(text)
        return label

    def _open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open CAD drawing", "", "CAD drawings (*.dxf *.dwg)")
        if path:
            self.open_drawing(path)

    def _open_calibration_dialog(self):
        if not self._file_path:
            self.statusBar().showMessage("Open a drawing before calibrating its scale", 5000)
            return
        selected = self.unit_combo.currentData() or "cm"
        dialog = ScaleCalibrationDialog(self, selected)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.result is not None:
            self._calibration_result = dialog.result
            unit = dialog.result.birim
            index = self.unit_combo.findData(unit)
            if index >= 0:
                self.unit_combo.setCurrentIndex(index)
            self.unit_combo.setEnabled(False)
            model = dialog.result.olcek_modeli
            self.unit_status_statusbar.setText(
                f"UNIT: CUSTOM {unit} · {model.ham_birim_per_birim:.8g} raw/unit"
            )
            self.unit_status_statusbar.setToolTip(
                "User-supplied calibration is active. WCS coordinates and geometry remain raw CAD units; "
                "header conflicts are reported during analysis."
            )
            self.statusBar().showMessage("Custom calibration accepted for this drawing; raw WCS geometry is unchanged", 8000)

    def open_drawing(self, file_path: str):
        if self._analysis_worker is not None and self._analysis_worker.isRunning():
            self.statusBar().showMessage(
                "Wait for the current analysis to finish before opening another drawing", 8000
            )
            return
        start = time.perf_counter()
        rss_before = _rss_bytes()
        self.statusBar().showMessage("Reading CAD drawing…")
        QApplication.processEvents()
        reader_owner = None
        reader_summary = None
        try:
            read_path = file_path
            suffix = Path(file_path).suffix.lower()
            if suffix == ".dwg":
                from pafta.dwg_okuyucu import acadsharp_dxf_hazirla
                reader_owner, read_path, reader_summary = acadsharp_dxf_hazirla(Path(file_path))
            elif suffix != ".dxf":
                raise ValueError("Only DXF and DWG drawings are supported")
            doc = ezdxf.readfile(str(read_path))
        except Exception as exc:
            if reader_owner is not None:
                reader_owner.cleanup()
            QMessageBox.critical(self, "CAD drawing could not be opened", f"{type(exc).__name__}: {exc}")
            self.statusBar().showMessage("CAD load failed", 8000)
            return
        same_drawing = bool(self._file_path) and Path(self._file_path).resolve() == Path(file_path).resolve()
        if self._file_path and not same_drawing:
            for selector in self._analysis_layer_selectors.values():
                selector.blockSignals(True)
                selector.setCurrentIndex(0)
                selector.blockSignals(False)
            self._analysis_layer_selection.clear()
            self._initial_view_bounds = None
        old_reader_owner = self._reader_tempdir
        self._reader_tempdir = reader_owner
        self._reader_summary = reader_summary
        self._calibration_result = None
        self._last_report = None
        self._last_axis_report = None
        self.unit_combo.setEnabled(True)
        self.unit_combo.setCurrentIndex(0)
        if old_reader_owner is not None:
            old_reader_owner.cleanup()
        parse_done = time.perf_counter()
        self._doc_for_color = doc
        self.view.set_region_selection_mode(False)
        self.select_region_action.setChecked(False)
        self._region_bounds = None
        self.region_label.setText("Region: not selected")
        self.show_source_checkbox.setChecked(True)
        self._source_drawing_visible = True
        self._region_overlay = None
        self.scene.clear()
        self._selected_item = None
        self.records.clear()
        self._unsupported.clear()
        self._layer_counts.clear()
        self._source_counts.clear()
        self._layer_items.clear()
        self._text_items_by_layer.clear()
        self._analysis_graphics.clear()
        self._analysis_row_graphics.clear()
        self._analysis_graphic_rows.clear()
        self.results_table.setRowCount(0)
        self.results_table.clearSelection()
        self.properties.setRowCount(0)
        self._file_path = os.path.abspath(file_path)
        self._dxf_version = str(doc.dxfversion)
        self._unit_code = doc.header.get("$INSUNITS")
        self._set_unit_status(f"UNIT UNVERIFIED · DXF $INSUNITS={self._unit_code} ({_header_unit(self._unit_code)}); header metadata does not verify physical units")
        per_layer_paths: dict[str, QPainterPath] = defaultdict(QPainterPath)
        model = doc.modelspace()

        def visit(entity: Any, source_entity: Any | None = None, chain: tuple[str, ...] = (),
                  placement: str | None = None, depth: int = 0, block_stack: tuple[str, ...] = (),
                  inherited_layer: str | None = None):
            source = source_entity if source_entity is not None else entity
            dxf_type = entity.dxftype()
            if dxf_type in {"DIMENSION", "MULTILEADER"}:
                try:
                    for virtual in entity.virtual_entities():
                        visit(virtual, source, chain, placement, depth + 1, block_stack, inherited_layer)
                except Exception:
                    self._unsupported[dxf_type] += 1
                return
            if dxf_type == "INSERT" and depth < 8:
                block_name = str(entity.dxf.name)
                if block_name in block_stack:
                    self._unsupported["INSERT cycle"] += 1
                    return
                try:
                    source_layout = doc.blocks.get(block_name)
                    children = [e for e in source_layout if e.dxftype() not in {"ENDBLK"}]
                    insert_layer = str(source.dxf.get("layer", inherited_layer or "0"))
                    if insert_layer == "0" and inherited_layer:
                        insert_layer = inherited_layer
                    if entity.mcount > 1:
                        placements = list(entity.multi_insert())
                    else:
                        placements = [entity]
                    for place_no, placement_insert in enumerate(placements):
                        place_id = f"r{place_no // max(1, int(entity.dxf.column_count or 1)) + 1}c{place_no % max(1, int(entity.dxf.column_count or 1)) + 1}" if entity.mcount > 1 else placement
                        virtual_children = list(placement_insert.virtual_entities())
                        for idx, virtual in enumerate(virtual_children):
                            child_source = children[idx] if idx < len(children) else None
                            parent_handle = str(source.dxf.get("handle", "")) if source.dxf.hasattr("handle") else ""
                            next_chain = chain + ((parent_handle or "(source INSERT handle unavailable)"),)
                            visit(virtual, child_source, next_chain, place_id, depth + 1,
                                  block_stack + (block_name,), insert_layer)
                except Exception as exc:
                    self._unsupported[f"INSERT {type(exc).__name__}"] += 1
                return

            layer = str(source.dxf.get("layer", entity.dxf.get("layer", "0")))
            if layer == "0" and inherited_layer:
                layer = inherited_layer
            handle = str(source.dxf.get("handle", "")) if source.dxf.hasattr("handle") else ""
            analysis_handle = str(entity.dxf.get("handle", "")) if entity.dxf.hasattr("handle") else None
            try:
                if dxf_type in {"TEXT", "MTEXT", "ATTRIB", "ATTDEF"}:
                    self._add_text(entity, source, layer, handle, analysis_handle, chain, placement, per_layer_paths)
                    return
                path = _entity_path(entity)
                bounds = _finite_bbox(path)
                if bounds is None:
                    self._unsupported[dxf_type] += 1
                    return
                rec = EntityRecord(entity, dxf_type, handle, analysis_handle, layer, chain, placement, bounds)
                self.records.append(rec)
                per_layer_paths[layer].addPath(path)
                self._layer_counts[layer] += 1
                self._source_counts[dxf_type] += 1
            except Exception:
                self._unsupported[dxf_type] += 1

        for entity in model:
            visit(entity, entity)

        for layer, path in per_layer_paths.items():
            item = LayerBatch(layer, path, _rgb_for_layer(doc, layer, self._dark_background))
            self.scene.addItem(item)
            self._layer_items[layer] = item
        self._records_index()
        self._populate_layers(doc)
        self._drawing_bounds = self.scene.itemsBoundingRect()
        if self._drawing_bounds.isNull() or not self._drawing_bounds.isValid():
            self._drawing_bounds = QRectF(-100, -100, 200, 200)
        self.scene.setSceneRect(self._drawing_bounds.adjusted(-self._drawing_bounds.width() * .02,
                                                             -self._drawing_bounds.height() * .02,
                                                             self._drawing_bounds.width() * .02,
                                                             self._drawing_bounds.height() * .02))
        if self._initial_window:
            x1, y1, x2, y2 = self._initial_window
            self._initial_view_bounds = QRectF(min(x1, x2), -max(y1, y2), abs(x2 - x1), abs(y2 - y1))
        build_done = time.perf_counter()
        self._built_at = build_done
        if self._initial_view_bounds:
            self.fit_drawing(self._initial_view_bounds)
        else:
            self.fit_drawing()
        end = time.perf_counter()
        self._load_metrics = {
            "parse_seconds": parse_done - start,
            "scene_seconds": build_done - parse_done,
            "first_paint_seconds": None,
            "total_seconds": end - start,
            "rss_delta_bytes": max(0, _rss_bytes() - rss_before),
            "peak_rss_bytes": _rss_bytes(),
            "modelspace_entities": len(model),
            "display_entities": len(self.records),
            "display_layers": len(self._layer_items),
            "unsupported": sum(self._unsupported.values()),
        }
        self.view.first_paint_callback = self._record_first_paint
        unit_text = f"INSUNITS={self._unit_code}" if self._unit_code is not None else "INSUNITS unset"
        reader_text = ""
        if self._reader_summary:
            notices = sum(self._reader_summary.get("warning_counts", {}).values())
            reader_text = f" · ACadSharp · {notices} reader notices"
        self.doc_label.setText(f"{self._dxf_version} · {unit_text} · {len(self.records):,} displayed{reader_text}")
        self.setWindowTitle(f"Structural CAD Analyzer — {Path(self._file_path).name}")
        self._region_bounds = None
        self.region_label.setText("Region: not selected")
        if self._region_overlay is not None:
            self.scene.removeItem(self._region_overlay)
            self._region_overlay = None
        warnings = sum(self._unsupported.values())
        self.statusBar().showMessage(
            f"Loaded read-only · {self._load_metrics['total_seconds']:.2f}s · "
            f"{warnings} unsupported/unrendered entity instances" if warnings else
            f"Loaded read-only · {self._load_metrics['total_seconds']:.2f}s"
        )

    def open_dxf(self, file_path: str):
        """Backward-compatible opener; DXF and DWG sources are accepted."""
        self.open_drawing(file_path)

    def _region_selected(self, region):
        xmin, ymin, xmax, ymax = (float(value) for value in region)
        if xmax <= xmin or ymax <= ymin:
            self.statusBar().showMessage("Region selection is too small", 5000)
            return
        self._region_bounds = (xmin, ymin, xmax, ymax)
        self.region_label.setText(f"WCS region: {xmin:.3f}, {ymin:.3f} — {xmax:.3f}, {ymax:.3f}")
        if self._region_overlay is not None:
            self.scene.removeItem(self._region_overlay)
        self._region_overlay = QGraphicsRectItem(QRectF(xmin, -ymax, xmax - xmin, ymax - ymin))
        pen = QPen(QColor("#ff9d00"), 0, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        self._region_overlay.setPen(pen)
        self._region_overlay.setBrush(Qt.BrushStyle.NoBrush)
        self._region_overlay.setZValue(19)
        self.scene.addItem(self._region_overlay)
        self.select_region_action.setChecked(False)
        self.statusBar().showMessage("Analysis region selected in WCS coordinates", 5000)

    def _start_analysis(self):
        if self._analysis_worker is not None and self._analysis_worker.isRunning():
            return
        if not self._file_path:
            self.statusBar().showMessage("Open a DXF or DWG before analysis", 5000)
            return
        if self._region_bounds is None:
            self.statusBar().showMessage("Select a rectangular analysis region first", 6000)
            return
        calibration = self._calibration_result
        if calibration is not None and calibration.olcek_modeli is None:
            self.statusBar().showMessage("Calibration is inconsistent; analysis stopped", 8000)
            return
        unit = None if calibration is not None else self.unit_combo.currentData()
        self.analyze_action.setEnabled(False)
        self._last_report = None
        self._last_axis_report = None
        self._clear_analysis_graphics()
        self.results_table.setRowCount(0)
        self._append_result_row("Analysis", "Running existing engine…", "No result yet", "",
                                "Source drawing remains read-only; generated DXF output is temporary")
        self.results_dock.show()
        secimler = {
            role: [str(selector.currentData())]
            for role, selector in self._analysis_layer_selectors.items()
            if selector.currentData()
        }
        self._analysis_layer_selection = secimler
        self._analysis_worker = AnalysisWorker(
            self._file_path, self._region_bounds, unit, self,
            calibration=calibration, secimler=secimler,
        )
        self._analysis_worker.completed.connect(self._analysis_completed)
        self._analysis_worker.failed.connect(self._analysis_failed)
        self._analysis_worker.finished.connect(self._analysis_finished)
        self._analysis_worker.start()
        self.statusBar().showMessage("Analysis running in background…")

    def _analysis_finished(self):
        self.analyze_action.setEnabled(True)
        self._analysis_worker = None

    def _analysis_failed(self, message: str):
        self._last_report = None
        self._last_axis_report = None
        self.results_table.setRowCount(0)
        if "BirimBelirsizHatasi" in message and "Kalibrasyon" in message:
            self._append_result_row("Calibration", "Analysis stopped", "CALIBRATION INVALID", "", message)
            self._set_unit_status("UNIT: CALIBRATION INCONSISTENT — analysis stopped")
            self.statusBar().showMessage("Analysis stopped: calibration references conflict or are insufficient", 10000)
        elif "BirimBelirsizHatasi" in message:
            details = ("Automatic unit safety stopped the analysis. Review the source and choose an explicit unit only "
                       "when appropriate; the resulting report will retain the conflict warning. " + message)
            self._append_result_row("Unit safety", "Analysis stopped", "UNIT AMBIGUOUS", "", details)
            self._set_unit_status("UNIT AMBIGUOUS — automatic analysis stopped; no unit was inferred")
            self.statusBar().showMessage("Analysis stopped: unit could not be selected safely", 10000)
        else:
            self._append_result_row("Analysis error", "No analysis result", "ERROR", "", message)
            self._set_unit_status("Unit status unavailable — analysis failed")
            self.statusBar().showMessage("Analysis failed; details are in the results panel", 8000)
        self.results_dock.show()

    def _analysis_completed(self, results):
        report, axis_report = results
        self._last_report = report
        self._last_axis_report = axis_report
        self._clear_analysis_graphics()
        self.results_table.setRowCount(0)
        unit_details = (f"DXF $INSUNITS={report.birim_insunits_kodu} ({report.birim_baslik or 'unrecognized'}); "
                        f"geometric hypothesis: {report.birim_geometrik_adayi or 'unknown'}; "
                        f"analysis unit: {report.birim}; geometry and coordinates remain {report.geometrik_olcu_birimi}")
        if report.kalibrasyon_durumu:
            unit_details += (f"; custom calibration {report.kalibrasyon_durumu}: 1 {report.birim} = "
                             f"{report.olcek_ham_birim_per_birim:.12g} raw CAD units; "
                             "physical scale is user-supplied, not independently verified")
        unit_status = f"{_friendly_code(report.birim_secim_kaynagi)} · {_friendly_code(report.birim_durumu)}"
        self._set_unit_status(f"UNIT: {report.birim} · {unit_status} · {unit_details}")
        self._append_result_row("Unit", report.birim,
                                unit_status, "",
                                unit_details,
                                properties={"Raw INSUNITS": report.birim_insunits_kodu,
                                            "Header unit": report.birim_baslik,
                                            "Selected analysis unit": report.birim,
                                            "Selection source": report.birim_secim_kaynagi,
                                            "Unit status code": report.birim_durumu,
                                            "Geometric unit hypothesis": report.birim_geometrik_adayi,
                                            "Unit confidence details": report.birim_guven_aciklamasi,
                                            "Geometry measurement unit": report.geometrik_olcu_birimi,
                                            "Raw units per physical unit": report.olcek_ham_birim_per_birim,
                                            "Scale source": report.olcek_kaynagi,
                                            "Calibration status": report.kalibrasyon_durumu,
                                            "Calibration references": report.kalibrasyon_referanslari,
                                            "Distinct WCS reference spans": report.kalibrasyon_bagimsiz_referans_adedi,
                                            "Calibration consistency tolerance": report.kalibrasyon_tutarlilik_toleransi})
        layer_names = {"kolon": "Columns", "kiris": "Beams", "perde": "Walls", "aks": "Axes"}
        layer_summary = "; ".join(f"{layer_names.get(str(name).casefold(), name)}: {', '.join(layers) or 'none'}"
                                   for name, layers in report.katmanlar.items())
        selection_summary = "; ".join(
            f"{name}: {', '.join(layers)}" for name, layers in self._analysis_layer_selection.items()
        ) or "Automatic layer detection"
        self._append_result_row(
            "Layers", selection_summary, "Analysis input; independent of visibility", "", layer_summary,
            properties={"Explicit analysis layer mapping": self._analysis_layer_selection,
                        "Engine layer mapping": report.katmanlar,
                        "Source layer visibility is independent": True},
        )
        self._append_result_row(
            "Counters",
            " · ".join((
                f"Vertical classes: columns {report.dikey_sinif_sayilari.get('KOLON', 0)}",
                f"wall candidates {report.dikey_sinif_sayilari.get('PERDE_ADAYI', 0)}",
                f"boundary review {report.dikey_sinif_sayilari.get('SINIRDA_BELIRSIZ', 0)}",
                f"uncertain {report.dikey_sinif_sayilari.get('BELIRSIZ', 0)}",
            )),
            "Classification categories; not verified physical member counts", "",
            f"Vertical geometry paths: {report.kolon_sayisi} column-path records + {report.perde_sayisi} dedicated-wall-path records; "
            f"{report.tekil_dikey_geometri_adedi} unique vertical geometries. "
            f"Beam pairs {report.guvenilir_kiris_sayisi} geometric + {report.belirsiz_kiris_sayisi} uncertain; "
            f"Axis motor separately: {axis_report.dusey_aks_sayisi} vertical / {axis_report.yatay_aks_sayisi} horizontal "
            f"({getattr(axis_report, 'aks_kaynagi', 'not reported')})",
        )
        if report.analiz_bolgesi is not None:
            region = report.analiz_bolgesi
            region_display = ", ".join(_format_number(value) for value in region)
            self._append_result_row("Region", region_display, _friendly_code(report.bolge_politikasi or ""), "",
                                    "WCS coordinates; raw drawing units",
                                    properties={"Original WCS region": region,
                                                "Technical region policy": report.bolge_politikasi})
        source_records = self._source_records_by_handle()
        for candidate_index, candidate in enumerate(report.kiris_adaylari, 1):
            evidence = candidate.get("kanitlar", {})
            label = evidence.get("kaynak_etiket", {})
            geometry = candidate.get("geometri")
            is_axis_symbol = candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI"
            path = (_polygon_path(candidate.get("geometri_noktalari")) if is_axis_symbol
                    else _line_path(geometry) if _valid_line_geometry(geometry) else None)
            status = evidence.get("geometri", {}).get("durum", candidate.get("guven", "BELIRSIZ"))
            raw_section = candidate.get("kesit_olculeri_ham")
            physical_section = None
            if (raw_section and report.olcek_ham_birim_per_birim
                    and report.olcek_ham_birim_per_birim > 0):
                physical_section = {
                    "dimensions": [float(value) / report.olcek_ham_birim_per_birim for value in raw_section],
                    "unit": report.birim,
                }
            properties = {
                "Technical geometry status": status,
                "Technical source-label status": label.get("durum", "BELIRSIZ"),
                "Physical beam verified": candidate.get("fiziksel_kiris_dogrulandi", False),
                "Source handles": candidate.get("kaynak_handle", []),
                "Analysis handles": candidate.get("analiz_handle", []),
                "Raw WCS axis endpoints": geometry,
                "Raw section dimensions": raw_section,
                "Physical section dimensions": physical_section,
                "Source label text": label.get("metin", ""),
                "Source label handle": label.get("kaynak_handle", ""),
                "Source label layer": label.get("katman", ""),
                "Label rejection diagnostics": label.get("ret_nedenleri", []),
                "Section note evidence": evidence.get("kesit_notu", {}),
                "End support evidence": evidence.get("uc_destegi", {}),
                "Source entity INSERT contexts": _source_contexts(candidate.get("kaynak_handle", []), source_records),
                "Source closed-cycle topology": candidate.get("kaynak_topoloji_kaniti", {}),
                "Source topology review": candidate.get("siniflandirma_belirsizlik_gerekcesi", ""),
            }
            self._append_result_row(
                "Axis symbol" if is_axis_symbol else "Beam candidate",
                (f"Closed axis-bubble cycle {candidate_index:03d}" if is_axis_symbol
                 else f"Beam geometry {candidate_index:03d}"),
                ("Source symbol topology · excluded from beam results" if is_axis_symbol else
                 f"{_friendly_code(status)} · source label {_friendly_code(label.get('durum', 'BELIRSIZ'))} · physical member unverified"),
                ", ".join(map(str, candidate.get("kaynak_handle", []))),
                (f"Closed source WCS outline; grid label {candidate.get('kaynak_topoloji_kaniti', {}).get('aks_etiketi', '')} "
                 f"#{candidate.get('kaynak_topoloji_kaniti', {}).get('aks_etiketi_handle', '')}" if is_axis_symbol else
                 f"Axis {_format_line(geometry) if path is not None else 'unavailable'}; source label: {label.get('etiket') or 'unresolved'}"),
                overlay_path=path, overlay_category="uncertain" if is_axis_symbol or status != "GEOMETRIK_CIFT" else "beams",
                properties=properties,
            )
        for symbol_index, symbol in enumerate(getattr(report, "kiris_sembolleri", []), 1):
            topology = symbol.get("kaynak_topoloji_kaniti", {})
            path = (_polygon_path(symbol.get("geometri_noktalari"))
                    if _valid_points(symbol.get("geometri_noktalari"), minimum=3) else None)
            cycle_handles = topology.get("kaynak_handlelar", [])
            pair_handles = symbol.get("kaynak_handle", [])
            label_text = topology.get("aks_etiketi", "")
            label_handle = topology.get("aks_etiketi_handle", "")
            self._append_result_row(
                "Axis symbol",
                f"Closed axis-bubble cycle {symbol_index:03d} · {label_text}",
                "Source topology · excluded from beam candidates",
                ", ".join(map(str, cycle_handles)),
                f"WCS closed outline; paired source LINEs {', '.join(map(str, pair_handles))}; "
                f"grid-label TEXT #{label_handle}; not classified as a beam",
                overlay_path=path,
                overlay_category="uncertain",
                properties={
                    "Source cycle handles": cycle_handles,
                    "Paired source LINE handles": pair_handles,
                    "Grid label": label_text,
                    "Grid label handle": label_handle,
                    "Grid label layer": topology.get("aks_etiketi_katmani", ""),
                    "Grid label WCS": topology.get("aks_etiketi_wcs"),
                    "Topology evidence": topology,
                    "Physical beam verified": False,
                },
            )
        for candidate_index, candidate in enumerate(report.dikey_elemanlar, 1):
            dimensions = candidate.get("kisa_kenar"), candidate.get("uzun_kenar")
            label = candidate.get("etiket_adayi") or {}
            note = candidate.get("olcu_notu_adayi") or {}
            approximate = []
            if label:
                approximate.append(f"label {_friendly_code(label.get('guven', 'YAKINLIK_ADAYI'))}: {label.get('metin', '')} #{label.get('handle', '')}")
            if note:
                approximate.append(f"section note {_friendly_code(note.get('guven', 'YAKINLIK_ADAYI'))} #{note.get('handle', '')}")
            semantic = candidate.get("kaynak_semantik_kaniti") or {}
            if semantic.get("etiket_handle"):
                refs = ", ".join(f"{item.get('metin', '')} #{item.get('handle', '')}"
                                  for item in semantic.get("detay_basliklari", [])) or "no detail heading"
                approximate.append(f"source tag {semantic.get('etiket', '')} #{semantic['etiket_handle']} · detail {refs}")
            source_handle = str(candidate.get("kaynak_handle") or "")
            source_handles = candidate.get("kaynak_handleleri") or ([source_handle] if source_handle else [])
            is_line_loop = candidate.get("geometri_turu") == "LINE_LOOP"
            if is_line_loop:
                # The report carries the exact WCS vertices reconstructed from
                # all four source LINE entities. Render that closed contour;
                # a LINE_LOOP has no single source entity whose path could
                # represent its section.
                path = _polygon_path(candidate.get("geometri_noktalari"))
            else:
                source_record = self._match_source_record(candidate, source_records)
                path = _entity_path(source_record.entity) if source_record is not None else None
            classification = candidate.get("sinif", "BELIRSIZ")
            overlay_category = ("columns" if classification == "KOLON" else
                                "walls" if classification == "PERDE_ADAYI" else
                                "walls_uncertain" if classification == "SINIRDA_BELIRSIZ" else "uncertain")
            properties = {
                "Technical class": classification,
                "Geometric shape": candidate.get("geometrik_sekil", "BELIRSIZ"),
                "Geometric shape confidence": candidate.get("geometrik_sekil_guveni", "BELIRSIZ"),
                "Measurement confidence": candidate.get("olcu_guveni", "BELIRSIZ"),
                "Class confidence": candidate.get("sinif_guveni", "BELIRSIZ"),
                "Reason code / text": candidate.get("gerekce", ""),
                "Source handle": source_handle,
                "Source handles": source_handles,
                "Source geometry type": candidate.get("geometri_turu", ""),
                "Source WCS outline vertices": candidate.get("geometri_noktalari", []),
                "Analysis handle": candidate.get("analiz_handle", ""),
                "Parent INSERT handle": candidate.get("kaynak_insert_handle", ""),
                "INSERT chain": candidate.get("insert_zinciri", []),
                "Placement ID": candidate.get("yerlesim_kimligi", ""),
                "Placement row": candidate.get("yerlesim_satir"),
                "Placement column": candidate.get("yerlesim_sutun"),
                "Layer": candidate.get("katman", ""),
                "Raw dimensions": dimensions,
                "Physical dimensions": candidate.get("fiziksel_olculer"),
                "Measurement unit basis": candidate.get("olcu_birimi", "HAM_CAD_BIRIMI"),
                "Unit": candidate.get("birim", ""),
                "Unit confidence": candidate.get("birim_guveni", ""),
                "Source relations": candidate.get("kaynak_iliskileri", []),
                "Approximate label evidence": label,
                "Approximate section-note evidence": note,
                "Source semantic evidence": semantic,
                "Regulatory status": candidate.get("yonetmelik_uygunlugu", "DEGERLENDIRILMEDI"),
            }
            details = (f"Source geometry {'shown' if path is not None else 'not resolved in viewport'}"
                       f"{' · four source LINEs; closed WCS contour' if is_line_loop else ''}; "
                       f"dimensions {_format_dimensions(dimensions)} raw drawing units; "
                       f"{' · '.join(approximate) or 'no approximate label or note'}")
            self._append_result_row("Vertical geometry", f"Vertical candidate {candidate_index:03d} · {_friendly_code(classification)}",
                                    f"{_friendly_code(candidate.get('olcu_guveni', 'BELIRSIZ'))} · {_friendly_code(classification)}",
                                    ", ".join(map(str, source_handles)) or candidate.get("handle", "unresolved"), details,
                                    overlay_path=path, overlay_category=overlay_category, properties=properties)
        vertical_handles = {str(item.get("kaynak_handle") or "") for item in report.dikey_elemanlar}
        for candidate_index, candidate in enumerate(report.geometrik_perde_adaylari, 1):
            points = candidate.get("koseler")
            path = _polygon_path(points) if _valid_points(points, minimum=3) else None
            handles = [relation.get("kaynak_handle", "") for relation in candidate.get("kaynak_iliskileri", [])]
            if not handles and candidate.get("kaynak_handle"):
                handles = [candidate["kaynak_handle"]]
            duplicate_vertical = bool(set(map(str, handles)) & vertical_handles)
            self._append_result_row(
                "Wall-shape candidate", f"Wall shape {candidate_index:03d} · {_friendly_code(candidate.get('sekil', 'shape candidate'))}",
                "Geometric shape only · physical wall type unverified",
                ", ".join(map(str, handles)),
                "Closed source contour; geometric shape candidate only · raw CAD units",
                overlay_path=None if duplicate_vertical else path, overlay_category="walls",
                properties={"Technical shape code": candidate.get("sekil", ""),
                            "Technical class": candidate.get("sinif", ""),
                            "Physical type": candidate.get("fiziksel_tur", "BELIRSIZ"),
                            "Source entity type": candidate.get("entity_turu", ""),
                            "Source handle": candidate.get("kaynak_handle", ""),
                            "Analysis handle": candidate.get("analiz_handle", ""),
                            "Layer": candidate.get("katman", ""),
                            "Source relations": candidate.get("kaynak_iliskileri", []),
                            "Raw corners WCS": points,
                            "Raw dimensions": candidate.get("yerel_boyutlar"),
                            "Aspect ratio": candidate.get("en_boy_orani"),
                            "Measurement confidence": candidate.get("olcu_guveni", ""),
                            "Unit": candidate.get("olcu_birimi", "HAM_CAD_BIRIMI"),
                            "Reason": candidate.get("gerekce", "")},
            )
        for axis_index, axis in enumerate(getattr(axis_report, "kaynak_akslar", []), 1):
            source_handles = axis.get("kaynak_handlelar", [axis.get("kaynak_handle", axis.get("handle", ""))])
            self._append_result_row("Source axis", f"Source axis {axis_index:03d} · {axis.get('etiket') or 'Unlabeled'}", _friendly_code(axis.get("yon", "")),
                                    ", ".join(map(str, source_handles)),
                                    f"WCS coordinate {_format_number(axis.get('koordinat'))}; source geometry",
                                    overlay_path=_axis_path(axis), overlay_category="source_axes",
                                    properties={"Technical axis record": axis, "Axis origin": "SOURCE CAD geometry"})
        for axis_index, axis in enumerate(getattr(axis_report, "tahmini_akslar", []), 1):
            low_evidence = not axis.get("varsayilan_tam_boy_gorunur", False)
            category = "low_evidence_axes" if low_evidence else "estimated_axes"
            alignment = axis.get("geometrik_hizalanma", {})
            self._append_result_row("Column-center reference", f"Coordinate reference {axis_index:03d} · provisional label {axis.get('etiket_tahmini', 'Unlabeled')}",
                                    "Low evidence · not a source axis" if low_evidence else
                                    f"Estimate · {axis.get('destekleyen_kolon_sayisi', 0)} column centers",
                                    ", ".join(axis.get("kaynak_handlelar", [])) or "Source handles unavailable",
                                    f"WCS coordinate {_format_number(axis.get('koordinat'))}; "
                                    f"supporting columns {axis.get('destekleyen_kolon_sayisi', 0)}; "
                                    f"support spread {_format_number(alignment.get('eksen_boyu_destek_araligi_ham'))}",
                                    overlay_path=_axis_path(axis, getattr(report, "analiz_bolgesi", None)), overlay_category=category,
                                    properties={"Technical axis record": axis,
                                                "Axis origin": "ESTIMATE · not source CAD",
                                                "Evidence class": axis.get("kanit_sinifi"),
                                                "Supporting source handles": axis.get("kaynak_handlelar", []),
                                                "Beam-axis diagnostics": axis.get("kiris_ekseni_kanitlari", []),
                                                "Dimension diagnostics": axis.get("olculendirme_kanitlari", []),
                                                "Source-axis geometry diagnostics": axis.get("kaynak_aks_geometrisi_kanitlari", []),
                                                "Displayed extent": report.analiz_bolgesi,
                                                "Extent meaning": "Analysis-region clipping for display only; the motor supplied a coordinate, not source line endpoints"})
        for candidate in getattr(axis_report, "kaynak_aks_adaylari", []):
            self._append_result_row("Unclassified source-axis geometry", candidate.get("tur", "candidate"),
                                    _friendly_code(candidate.get("durum", "BELIRSIZ")),
                                    ", ".join(map(str, candidate.get("kaynak_handlelar", [])))
                                    or candidate.get("kaynak_handle", ""),
                                    candidate.get("gerekce", "Source geometry has not been classified as an axis"),
                                    overlay_path=_candidate_axis_path(candidate), overlay_category="uncertain",
                                    properties={"Technical axis candidate": candidate})
        for finding in report.bulgular:
            self._append_result_row("Finding", _friendly_code(finding.kod), _friendly_code(finding.siddet), finding.handle or "", _friendly_finding(finding),
                                    properties={"Technical finding code": finding.kod, "Severity": finding.siddet,
                                                "Original message": finding.mesaj, "Details": finding.detay})
        for finding in axis_report.bulgular:
            self._append_result_row("Axis finding", _friendly_code(finding.kod), _friendly_code(finding.siddet), finding.handle or "", _friendly_finding(finding),
                                    properties={"Technical finding code": finding.kod, "Severity": finding.siddet,
                                                "Original message": finding.mesaj, "Details": finding.detay})
        self.results_dock.show()
        self.statusBar().showMessage("Analysis complete · candidate semantics and unit warnings are shown below", 8000)

    def _append_result_row(self, category, result, status, source, details, *,
                           overlay_path: QPainterPath | None = None, overlay_category: str | None = None,
                           properties: dict[str, Any] | None = None):
        row = self.results_table.rowCount()
        self.results_table.insertRow(row)
        for column, value in enumerate((category, result, status, source, details)):
            item = QTableWidgetItem(str(value))
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, properties or {})
            self.results_table.setItem(row, column, item)
        if overlay_path is not None and not overlay_path.isEmpty() and overlay_category:
            key = f"analysis-row-{row}"
            graphic = AnalysisGraphic(overlay_path, key, overlay_category, _analysis_color(overlay_category))
            control = self._analysis_controls.get(_analysis_control_key(overlay_category))
            graphic.setVisible(control.isChecked() if control is not None else True)
            self.scene.addItem(graphic)
            self._analysis_graphics[key] = graphic
            self._analysis_row_graphics[row] = key
            self._analysis_graphic_rows[key] = row

    def _clear_analysis_graphics(self):
        for graphic in self._analysis_graphics.values():
            if graphic.scene() is self.scene:
                self.scene.removeItem(graphic)
        self._analysis_graphics.clear()
        self._analysis_row_graphics.clear()
        self._analysis_graphic_rows.clear()

    def _set_analysis_category_visible(self, category: str, visible: bool):
        for graphic in self._analysis_graphics.values():
            if _analysis_control_key(graphic.category) == category:
                graphic.setVisible(visible)

    def _result_row_selected(self, row: int, _column: int):
        if self._analysis_selection_sync:
            return
        self._show_result_properties(row)
        key = self._analysis_row_graphics.get(row)
        if not key or key not in self._analysis_graphics:
            return
        graphic = self._analysis_graphics[key]
        if not graphic.isVisible():
            control = self._analysis_controls.get(_analysis_control_key(graphic.category))
            if control is not None:
                control.setChecked(True)
        self.scene.clearSelection()
        graphic.setSelected(True)
        self._fit_view_to_bounds(graphic.sceneBoundingRect(), padding_ratio=0.12)

    def _zoom_to_result_row(self, row: int, column: int):
        self._result_row_selected(row, column)

    def _cancel_active_interaction(self):
        self.view._region_start = None
        if self.view._region_preview is not None:
            self.scene.removeItem(self.view._region_preview)
            self.view._region_preview = None
        self.view._pan = False
        self.view._pan_remainder = QPointF()
        self.view.setCursor(Qt.CursorShape.ArrowCursor)
        self.select_region_action.setChecked(False)
        self.scene.clearSelection()
        self.results_table.clearSelection()

    def _fit_view_to_bounds(self, bounds: QRectF, *, padding_ratio: float):
        values = (bounds.left(), bounds.top(), bounds.right(), bounds.bottom())
        if (not all(math.isfinite(value) for value in values)
                or bounds.width() < 0 or bounds.height() < 0
                or (bounds.width() == 0 and bounds.height() == 0)
                or self.view.viewport().width() <= 0):
            return
        span = max(abs(bounds.width()), abs(bounds.height()))
        if not math.isfinite(span) or span <= 0:
            visible = self.view.mapToScene(self.view.viewport().rect()).boundingRect()
            span = max(abs(visible.width()), abs(visible.height()), 1.0)
        pad = span * padding_ratio
        min_span = max(span * 1e-9, 1e-300)
        target = bounds.adjusted(-max(pad, min_span), -max(pad, min_span),
                                 max(pad, min_span), max(pad, min_span))
        self.view.fitInView(target, Qt.AspectRatioMode.KeepAspectRatio)
        transform = self.view.transform()
        scale = math.hypot(transform.m11(), transform.m12())
        if math.isfinite(scale) and scale > 0:
            self.view._fit_scale = scale

    def _analysis_graphic_selected(self):
        selected = [item for item in self.scene.selectedItems()
                    if isinstance(item, AnalysisGraphic) and item.key in self._analysis_graphic_rows]
        if not selected:
            return
        graphic = selected[-1]
        row = self._analysis_graphic_rows.get(graphic.key)
        if row is None:
            return
        self._analysis_selection_sync = True
        self.results_table.selectRow(row)
        self._analysis_selection_sync = False
        self._show_result_properties(row)

    def _result_selection_changed(self):
        if self._analysis_selection_sync:
            return
        row = self.results_table.currentRow()
        if row >= 0:
            self._result_row_selected(row, self.results_table.currentColumn())

    def _show_result_properties(self, row: int):
        item = self.results_table.item(row, 0)
        if item is None:
            return
        properties = dict(item.data(Qt.ItemDataRole.UserRole) or {})
        properties.setdefault("Displayed category", item.text())
        properties.setdefault("Displayed result", self.results_table.item(row, 1).text())
        properties.setdefault("Displayed evidence", self.results_table.item(row, 2).text())
        properties.setdefault("Source handle(s)", self.results_table.item(row, 3).text())
        properties.setdefault("Display details", self.results_table.item(row, 4).text())
        self.properties.setRowCount(0)
        for key, value in properties.items():
            property_row = self.properties.rowCount()
            self.properties.insertRow(property_row)
            self.properties.setItem(property_row, 0, QTableWidgetItem(str(key)))
            self.properties.setItem(property_row, 1, QTableWidgetItem(_format_property(value)))
        self.props_dock.show()

    def _set_unit_status(self, text: str):
        self.unit_warning_label.setText(text)
        lower = text.casefold()
        if "conflict" in lower or "celiskili" in lower:
            compact = text.split(" · DXF ")[0]
        elif "ambiguous" in lower:
            compact = "UNIT AMBIGUOUS · automatic unit selection stopped"
        elif "not analyzed" in lower or "unverified" in lower:
            compact = text.split("; ")[0]
        else:
            compact = text.split(" · DXF ")[0]
        self.unit_status_statusbar.setText(compact)
        self.unit_status_statusbar.setToolTip(text)
        warning = any(token in lower for token in ("conflict", "ambiguous", "celiskili", "unverified", "unresolved"))
        style = ("QLabel { color: #7a1f00; background: #ffd8b5; padding: 3px; }" if warning else
                 "QLabel { color: palette(text); padding: 3px; }")
        self.unit_warning_label.setStyleSheet(style)
        self.unit_status_statusbar.setStyleSheet(style)

    def _source_records_by_handle(self):
        result: dict[str, list[EntityRecord]] = defaultdict(list)
        for record in self.records:
            if record.handle:
                result[record.handle].append(record)
        return result

    @staticmethod
    def _match_source_record(candidate: dict, source_records: dict[str, list[EntityRecord]]) -> EntityRecord | None:
        handle = str(candidate.get("kaynak_handle") or "")
        matches = list(source_records.get(handle, ()))
        if not matches:
            return None
        parent = str(candidate.get("kaynak_insert_handle") or "")
        chain = tuple(str(value) for value in candidate.get("insert_zinciri", ()) if value)
        placement = str(candidate.get("yerlesim_kimligi") or "")
        if parent:
            matches = [record for record in matches if parent in record.insert_chain]
        if chain:
            matches = [record for record in matches if tuple(record.insert_chain[-len(chain):]) == chain]
        if placement:
            matches = [record for record in matches if record.placement_id == placement]
        return matches[0] if len(matches) == 1 else None

    def _record_first_paint(self):
        if self._load_metrics:
            self._load_metrics["first_paint_seconds"] = time.perf_counter() - self._built_at

    def _add_text(self, entity, source, layer, handle, analysis_handle, chain, placement, per_layer_paths):
        try:
            dxf_type = entity.dxftype()
            if dxf_type == "MTEXT":
                text = entity.plain_text()
                anchor = entity.dxf.insert
                height = float(entity.dxf.char_height)
                rotation = float(entity.dxf.get("rotation", 0.0))
                direction = entity.dxf.get("text_direction")
                if direction is not None:
                    rotation = math.degrees(math.atan2(float(direction.y), float(direction.x)))
                width_factor = 1.0
                alignment_name = f"ATTACHMENT_{entity.dxf.get('attachment_point', 1)}"
                oblique = 0.0
                generation = 0
            else:
                text = entity.dxf.text
                placement_info = entity.get_placement()
                alignment, anchor, align_point = placement_info
                height = float(entity.dxf.height)
                rotation = float(entity.dxf.get("rotation", 0.0))
                width_factor = float(entity.dxf.get("width", 1.0))
                alignment_name = alignment.name
                oblique = float(entity.dxf.get("oblique", 0.0))
                generation = int(entity.dxf.get("text_generation_flag", 0))
                if alignment.name in {"ALIGNED", "FIT"} and align_point is not None:
                    dx, dy = align_point.x - anchor.x, align_point.y - anchor.y
                    if math.hypot(dx, dy) > 1e-9:
                        rotation = math.degrees(math.atan2(dy, dx))
            try:
                anchor = entity.ocs().to_wcs(anchor)
            except Exception:
                self._unsupported[f"{dxf_type} OCS"] += 1
                return
            if not text or not math.isfinite(height) or height <= 0:
                self._unsupported[dxf_type] += 1
                return
            item = QGraphicsSimpleTextItem(text)
            font = QFont("Helvetica")
            # QFont pixel sizes are integer device pixels, while DXF text height
            # is a floating-point drawing-unit value.  Using the DXF height as
            # a pixel size (and clamping it to one pixel) makes sub-unit CAD
            # annotations hundreds of times larger than their source geometry.
            # Build glyphs at a stable vector-friendly size, then scale their
            # local bounds back to the entity's actual CAD height.
            font.setPixelSize(100)
            item.setFont(font)
            item.setBrush(_rgb_for_layer(self._doc_for_color, layer, self._dark_background) if hasattr(self, "_doc_for_color") else QColor(225, 230, 235))
            flip = QTransform()
            item_width = item.boundingRect().width() * width_factor
            item_height = item.boundingRect().height()
            if not math.isfinite(item_height) or item_height <= 0:
                self._unsupported[dxf_type] += 1
                return
            glyph_scale = height / item_height
            offset_x = -item_width / 2 if "CENTER" in alignment_name or "MIDDLE" in alignment_name else (
                -item_width if "RIGHT" in alignment_name else 0)
            offset_y = 0.0
            if dxf_type == "MTEXT":
                attachment = int(entity.dxf.get("attachment_point", 1))
                col = (attachment - 1) % 3
                row = (attachment - 1) // 3
                offset_x = (-item_width / 2 if col == 1 else (-item_width if col == 2 else 0))
                offset_y = -item_height * (row / 2)
            else:
                offset_y = (0 if "TOP" in alignment_name else
                            (-item_height / 2 if "MIDDLE" in alignment_name else -item_height))
            # Alignment offsets are measured in the base font's local units;
            # convert them with the same scale as the glyphs before placing the
            # item at its WCS anchor.
            flip.translate(offset_x * glyph_scale, offset_y * glyph_scale)
            flip.shear(math.tan(math.radians(max(-80.0, min(80.0, oblique)))), 0)
            flip.scale((-1.0 if generation & 2 else max(0.05, min(20.0, width_factor))) * glyph_scale,
                       (-1.0 if generation & 4 else 1.0) * glyph_scale)
            item.setTransform(flip)
            item.setRotation(-rotation)
            item.setPos(float(anchor.x), -float(anchor.y))
            item.setZValue(2)
            item.setData(0, {"text": text, "source_handle": handle or "unavailable",
                             "analysis_handle": analysis_handle or "virtual/no handle",
                             "entity_type": dxf_type, "layer": layer,
                             "text_height_raw": height, "rotation_degrees": rotation,
                             "alignment": alignment_name, "width_factor": width_factor,
                             "oblique_degrees": oblique, "generation_flags": generation,
                             "insert_chain": chain, "placement_id": placement or "—"})
            self.scene.addItem(item)
            self._text_items_by_layer[layer].append(item)
            self._layer_counts[layer] += 1
            self._source_counts[dxf_type] += 1
        except Exception:
            self._unsupported[entity.dxftype()] += 1

    def _populate_layers(self, doc):
        self._doc_for_color = doc
        layer_names = sorted((str(layer.dxf.name) for layer in doc.layers), key=str.casefold)
        for selector in self._analysis_layer_selectors.values():
            prior = selector.currentData()
            selector.blockSignals(True)
            selector.clear()
            selector.addItem("Automatic", None)
            for layer_name in layer_names:
                selector.addItem(layer_name, layer_name)
            selected = selector.findData(prior) if prior else 0
            selector.setCurrentIndex(selected if selected >= 0 else 0)
            selector.blockSignals(False)
        self.layer_tree.blockSignals(True)
        self.layer_tree.clear()
        for layer in sorted(self._layer_counts):
            color = _rgb_for_layer(doc, layer, self._dark_background)
            item = QTreeWidgetItem(["", "", layer, f"{self._layer_counts[layer]:,}"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked)
            item.setIcon(1, _layer_swatch(color))
            item.setToolTip(0, f"Show/hide layer {layer}")
            item.setForeground(2, self.layer_tree.palette().brush(self.layer_tree.palette().ColorRole.Text))
            self.layer_tree.addTopLevelItem(item)
        self.layer_tree.blockSignals(False)
        self.layer_tree.setColumnWidth(0, 42)
        self.layer_tree.setColumnWidth(1, 23)
        self.layer_tree.setColumnWidth(2, 180)
        self._filter_layers(self.layer_filter.text())

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_view_bounds:
            QTimer.singleShot(0, lambda: self.fit_drawing(self._initial_view_bounds))

    def _records_index(self):
        self.records.sort(key=lambda r: r.bounds.left())
        self._record_xmin = [r.bounds.left() for r in self.records]
        self._record_xmax = sorted((r.bounds.right(), i) for i, r in enumerate(self.records))
        self._record_xmax_values = [entry[0] for entry in self._record_xmax]

    def _layer_changed(self, item, column):
        if column != 0:
            return
        visible = item.checkState(0) == Qt.CheckState.Checked
        layer = item.text(2)
        self._set_layer_source_visibility(layer, visible)

    def _set_layer_source_visibility(self, layer: str, layer_visible: bool):
        visible = self._source_drawing_visible and layer_visible
        graphic = self._layer_items.get(layer)
        if graphic is not None:
            graphic.setVisible(visible)
        for text_graphic in self._text_items_by_layer.get(layer, ()):
            text_graphic.setVisible(visible)

    def _set_source_drawing_visible(self, visible: bool):
        self._source_drawing_visible = bool(visible)
        for index in range(self.layer_tree.topLevelItemCount()):
            item = self.layer_tree.topLevelItem(index)
            layer = item.text(2)
            layer_visible = item.checkState(0) == Qt.CheckState.Checked
            self._set_layer_source_visibility(layer, layer_visible)

    def _set_all_layers_visible(self, visible: bool):
        state = Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked
        self.layer_tree.blockSignals(True)
        try:
            for index in range(self.layer_tree.topLevelItemCount()):
                self.layer_tree.topLevelItem(index).setCheckState(0, state)
        finally:
            self.layer_tree.blockSignals(False)
        self._set_source_drawing_visible(self.show_source_checkbox.isChecked())

    def _filter_layers(self, query: str):
        needle = query.casefold().strip()
        for index in range(self.layer_tree.topLevelItemCount()):
            item = self.layer_tree.topLevelItem(index)
            item.setHidden(bool(needle) and needle not in item.text(2).casefold())

    def _set_white_background(self, white: bool):
        self._dark_background = not white
        background = QColor("#ffffff") if white else QColor("#212830")
        self.view.setBackgroundBrush(background)
        for layer, graphic in self._layer_items.items():
            graphic.set_layer_color(_rgb_for_layer(self._doc_for_color, layer, self._dark_background))
        for layer, graphics in self._text_items_by_layer.items():
            color = _rgb_for_layer(self._doc_for_color, layer, self._dark_background)
            for graphic in graphics:
                graphic.setBrush(color)
        for index in range(self.layer_tree.topLevelItemCount()):
            item = self.layer_tree.topLevelItem(index)
            layer = item.text(2)
            item.setIcon(1, _layer_swatch(_rgb_for_layer(self._doc_for_color, layer, self._dark_background)))

    def _show_drawing_info(self):
        if not self._file_path:
            return
        type_counts = ", ".join(f"{kind} {count}" for kind, count in self._source_counts.most_common())
        unsupported = ", ".join(f"{kind} {count}" for kind, count in self._unsupported.most_common()) or "None recorded"
        metrics = self._load_metrics
        reader_details = ""
        if self._reader_summary:
            reader_details = (
                f"\nDWG reader: ACadSharp {self._reader_summary.get('source_commit', '')}; "
                f"status {self._reader_summary.get('status', 'unknown')}; "
                f"notices {self._reader_summary.get('warning_counts', {})}; "
                f"review required={self._reader_summary.get('requires_review', False)}\n"
            )
        text = (
            f"File: {Path(self._file_path).name}\nDXF version: {self._dxf_version}\n"
            f"$INSUNITS raw header code: {self._unit_code!r} (metadata only; no unit inference)\n\n"
            f"Modelspace entities: {metrics.get('modelspace_entities', 0):,}\n"
            f"Displayed geometry instances: {metrics.get('display_entities', 0):,}\n"
            f"Displayed layers: {metrics.get('display_layers', 0)}\n"
            f"Load: {metrics.get('parse_seconds', 0):.3f}s parse + {metrics.get('scene_seconds', 0):.3f}s scene build\n"
            f"RSS increase / process peak: {metrics.get('rss_delta_bytes', 0) / 1048576:.1f} / "
            f"{metrics.get('peak_rss_bytes', 0) / 1048576:.1f} MiB\n\n"
            f"{reader_details}\n"
            f"Displayed types: {type_counts}\n\nNot rendered / unsupported counts: {unsupported}\n\n"
            "Display limitations: curve tessellation is approximate; text glyphs use local system font metrics; "
            "entity linetype/lineweight and some annotative/dynamic block behavior are not fully reproduced. "
            "This is a read-only review viewport, not a CAD editor or analysis result."
        )
        QMessageBox.information(self, "Drawing information", text)

    def fit_drawing(self, bounds: QRectF | None = None):
        target = bounds or self._drawing_bounds
        self._fit_view_to_bounds(target, padding_ratio=0.025)

    def _cursor_moved(self, pos: QPointF):
        self.coords_label.setText(f"X {pos.x():,.3f}   Y {-pos.y():,.3f}   (raw drawing units)")

    def _select_at(self, point: QPointF):
        for graphic in self.scene.items(point):
            text_data = graphic.data(0)
            if isinstance(text_data, dict) and "text" in text_data:
                self._show_text_properties(text_data)
                return
        transform = self.view.transform()
        tolerance = max(0.5, 8.0 / max(1e-9, abs(transform.m11())))
        hi = bisect.bisect_right(self._record_xmin, point.x() + tolerance)
        lo_right = bisect.bisect_left(self._record_xmax_values, point.x() - tolerance)
        starts = set(range(hi))
        ends = {entry[1] for entry in self._record_xmax[lo_right:]}
        candidate_indexes = starts & ends
        candidates = []
        for index in candidate_indexes:
            rec = self.records[index]
            box = rec.bounds
            if box.right() < point.x() - tolerance or point.y() < box.top() - tolerance or point.y() > box.bottom() + tolerance:
                continue
            distance = _entity_distance(rec.entity, point)
            if distance <= tolerance:
                candidates.append((distance, rec))
        if candidates:
            self._show_properties(min(candidates, key=lambda x: x[0])[1])

    def _show_text_properties(self, data: dict[str, Any]):
        if self._selected_item is not None:
            self.scene.removeItem(self._selected_item)
            self._selected_item = None
        self.properties.setRowCount(0)
        for key, value in data.items():
            row = self.properties.rowCount()
            self.properties.insertRow(row)
            self.properties.setItem(row, 0, QTableWidgetItem(key.replace("_", " ").title()))
            self.properties.setItem(row, 1, QTableWidgetItem(str(value)))
        self.statusBar().showMessage(f"Selected source text · handle {data.get('source_handle', 'unavailable')}")

    def _show_properties(self, record: EntityRecord):
        if self._selected_item is not None:
            self.scene.removeItem(self._selected_item)
            self._selected_item = None
        selected = _entity_path(record.entity)
        highlight = QPen(QApplication.palette().color(QApplication.palette().ColorRole.Highlight))
        highlight.setCosmetic(True)
        highlight.setWidth(2)
        self._selected_item = QGraphicsPathItem(selected)
        self._selected_item.setPen(highlight)
        self._selected_item.setBrush(Qt.BrushStyle.NoBrush)
        self._selected_item.setZValue(10)
        self.scene.addItem(self._selected_item)
        self.properties.setRowCount(0)
        values = {
            "DXF type": record.entity_type,
            "Source handle": record.handle or "unavailable",
            "Analysis handle": record.analysis_handle or "virtual/no handle",
            "Layer": record.layer,
            "MINSERT placement": record.placement_id or "—",
            "INSERT chain": " → ".join(record.insert_chain) if record.insert_chain else "modelspace",
            "Coordinates": f"bbox {_format_number(record.bounds.left())}, {_format_number(-record.bounds.bottom())} — {_format_number(record.bounds.right())}, {_format_number(-record.bounds.top())} raw units",
        }
        try:
            for key, value in record.entity.dxf.all_existing_dxf_attribs().items():
                if key in {"handle", "owner", "layer"}:
                    continue
                values[f"DXF {key}"] = _format_value(value)
        except Exception:
            pass
        for key, value in values.items():
            row = self.properties.rowCount()
            self.properties.insertRow(row)
            self.properties.setItem(row, 0, QTableWidgetItem(key))
            self.properties.setItem(row, 1, QTableWidgetItem(str(value)))
        self.statusBar().showMessage(f"Selected {record.entity_type} · source handle {record.handle or 'unavailable'}")

    def closeEvent(self, event):
        if self._analysis_worker is not None and self._analysis_worker.isRunning():
            self._analysis_worker.wait()
        if self._reader_tempdir is not None:
            self._reader_tempdir.cleanup()
            self._reader_tempdir = None
        event.accept()


def _path_distance(points: tuple[QPointF, ...], point: QPointF) -> float:
    if len(points) < 2:
        return float("inf")
    best = float("inf")
    for a, b in zip(points, points[1:]):
        dx, dy = b.x() - a.x(), b.y() - a.y()
        denom = dx * dx + dy * dy
        t = 0.0 if denom <= 1e-18 else max(0.0, min(1.0, ((point.x() - a.x()) * dx + (point.y() - a.y()) * dy) / denom))
        px, py = a.x() + t * dx, a.y() + t * dy
        best = min(best, math.hypot(point.x() - px, point.y() - py))
    return best


def _analysis_color(category: str) -> QColor:
    colors_by_category = {
        "columns": "#36c5d8",
        "beams": "#72d572",
        "walls": "#e28cff",
        "walls_uncertain": "#e28cff",
        "source_axes": "#65a9ff",
        "estimated_axes": "#f4bd4f",
        "low_evidence_axes": "#b4a27b",
        "uncertain": "#ff9d42",
    }
    return QColor(colors_by_category.get(category, "#ff9d42"))


def _analysis_control_key(category: str) -> str:
    if category in {"vertical_uncertain", "uncertain"}:
        return "uncertain"
    if category == "low_evidence_axes":
        return "low_evidence_axes"
    if category == "walls_uncertain":
        return "walls"
    return category


def _valid_points(value: Any, minimum: int = 2) -> bool:
    try:
        return len(value) >= minimum and all(
            len(point) >= 2 and math.isfinite(float(point[0])) and math.isfinite(float(point[1]))
            for point in value
        )
    except (TypeError, ValueError, IndexError):
        return False


def _valid_line_geometry(value: Any) -> bool:
    return _valid_points(value, minimum=2) and len(value) == 2


def _line_path(value: Any) -> QPainterPath:
    path = QPainterPath()
    if _valid_line_geometry(value):
        (x1, y1), (x2, y2) = value
        path.moveTo(float(x1), -float(y1))
        path.lineTo(float(x2), -float(y2))
    return path


def _polygon_path(value: Any) -> QPainterPath:
    path = QPainterPath()
    if not _valid_points(value, minimum=3):
        return path
    path.moveTo(float(value[0][0]), -float(value[0][1]))
    for point in value[1:]:
        path.lineTo(float(point[0]), -float(point[1]))
    path.closeSubpath()
    return path


def _axis_path(value: Any, display_region: Any = None) -> QPainterPath | None:
    try:
        direction = str(value.get("yon", "")).upper()
        coordinate = float(value["koordinat"])
        if "baslangic" in value and "bitis" in value:
            start, end = float(value["baslangic"]), float(value["bitis"])
        elif display_region is not None and len(display_region) == 4:
            # Estimated axes expose only a coordinate. Draw the estimate clipped
            # to the selected region and label that extent as display-only.
            xmin, ymin, xmax, ymax = (float(item) for item in display_region)
            start, end = (ymin, ymax) if direction == "D" else (xmin, xmax)
        else:
            return None
        if not all(math.isfinite(number) for number in (coordinate, start, end)) or end <= start:
            return None
        if direction == "D":
            return _line_path(((coordinate, start), (coordinate, end)))
        if direction == "Y":
            return _line_path(((start, coordinate), (end, coordinate)))
    except (KeyError, TypeError, ValueError):
        return None
    return None


def _candidate_axis_path(candidate: dict) -> QPainterPath | None:
    geometry = candidate.get("geometri")
    if _valid_line_geometry(geometry):
        return _line_path(geometry)
    if {"yon", "koordinat", "baslangic", "bitis"} <= set(candidate):
        return _axis_path(candidate)
    return None


def _format_number(value: Any, precision: int = 3) -> str:
    try:
        number = float(value)
        return f"{number:,.{precision}f}" if math.isfinite(number) else "unavailable"
    except (TypeError, ValueError):
        return "unavailable"


def _source_contexts(handles: Any, source_records: dict[str, list[EntityRecord]]) -> list[dict[str, Any]]:
    contexts = []
    for handle in handles or []:
        records = source_records.get(str(handle), ())
        if not records:
            contexts.append({"source_handle": str(handle), "display_context": "unresolved"})
            continue
        for record in records:
            contexts.append({"source_handle": record.handle,
                             "analysis_handle": record.analysis_handle or "",
                             "layer": record.layer,
                             "parent_insert_chain": record.insert_chain,
                             "placement_id": record.placement_id or "",
                             "source_display_bounds_wcs": (record.bounds.left(), -record.bounds.bottom(),
                                                            record.bounds.right(), -record.bounds.top())})
    return contexts


def _header_unit(code: Any) -> str:
    try:
        return {0: "unitless", 1: "inches", 2: "feet", 3: "miles", 4: "mm",
                5: "cm", 6: "m", 7: "km"}.get(int(code), "unsupported code")
    except (TypeError, ValueError):
        return "unset"


def _format_line(value: Any) -> str:
    if not _valid_line_geometry(value):
        return "unavailable"
    return (f"({_format_number(value[0][0])}, {_format_number(value[0][1])}) → "
            f"({_format_number(value[1][0])}, {_format_number(value[1][1])}) raw units")


def _format_dimensions(value: Any) -> str:
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return "unavailable"
    return f"{_format_number(value[0])} × {_format_number(value[1])}"


def _format_property(value: Any) -> str:
    if isinstance(value, dict):
        return "; ".join(f"{key}: {_format_property(item)}" for key, item in value.items())
    if isinstance(value, (tuple, list)):
        return "[" + ", ".join(_format_property(item) for item in value) + "]"
    if hasattr(value, "tolist"):
        try:
            return _format_property(value.tolist())
        except (ValueError, TypeError):
            pass
    if isinstance(value, float):
        return _format_number(value, 6)
    try:
        if hasattr(value, "item"):
            return _format_property(value.item())
    except (ValueError, TypeError):
        pass
    return str(value)


_FRIENDLY_CODES = {
    "KOLON": "Column candidate",
    "PERDE_ADAYI": "Wall-type candidate",
    "KAYNAK_PAFTA_ADAYI": "Source drawing semantic candidate",
    "SINIRDA_BELIRSIZ": "Boundary review required",
    "BELIRSIZ": "Uncertain",
    "KESIN": "Exact geometry measurement",
    "YAKLASIK": "Approximate geometry measurement",
    "GEOMETRIK_CIFT": "Paired line geometry",
    "KAYNAKTA_ESLESTI": "Source drawing label matched",
    "YAZIM_HASSASIYETINDE_BELIRSIZ": "Section note within notation precision; unresolved",
    "KONTROL_EDILEMEDI": "Not checked",
    "DOGRULANDI": "Source relation resolved",
    "YAKINLIK_ADAYI": "Proximity candidate only",
    "D": "Vertical",
    "Y": "Horizontal",
    "BILGI": "Information",
    "UYARI": "Warning",
    "HATA": "Error",
    "DIKEY_ELEMAN_SINIFI_BELIRSIZ": "Vertical-element class requires review",
    "KAYNAK_HANDLE_BELIRSIZ": "Source handle unresolved",
    "BIRIM_SECIM_BASLIK_CELISKISI": "Selected unit conflicts with drawing header",
    "BIRIM_SECIM_GEO_CELISKISI": "Selected unit differs from geometric hypothesis",
    "BIRIM_BASLIK_UYUSMUYOR": "Drawing header and geometry disagree on units",
    "BIRIM_OLCEK_UYARISI": "Drawing scale requires unit review",
    "BOLGE_DISLANAN": "Some geometry was excluded by region policy",
    "KULLANICI_SECIMI": "User-selected unit",
    "OTOMATIK_GEOMETRI": "Automatic geometry-based selection",
    "KULLANICI_SECIMI_BASLIK_CELISKILI": "User-selected unit conflicts with header",
    "KULLANICI_SECIMI_BASLIK_VE_GEOMETRI_CELISKILI": "User-selected unit conflicts with header and geometry hypothesis",
    "KULLANICI_SECIMI_BASLIK_UYUMLU": "User-selected unit agrees with header",
    "KULLANICI_SECIMI_BASLIK_BELIRSIZ": "User-selected unit; header unit unknown",
    "OTOMATIK_GEOMETRI_BASLIK_UYUMLU": "Automatic geometry choice; header recognized",
    "OTOMATIK_GEOMETRI_BASLIK_YOK": "Automatic geometry choice; header unavailable",
    "DIKDORTGEN": "Rectangular contour",
    "L": "L-shaped contour",
    "U": "U-shaped contour",
    "T": "T-shaped contour",
}


def _friendly_code(value: Any) -> str:
    code = str(value or "")
    if code in _FRIENDLY_CODES:
        return _FRIENDLY_CODES[code]
    if code.isupper() and "_" in code:
        return code.replace("_", " ").capitalize()
    return code


def _friendly_finding(finding: Any) -> str:
    code = str(getattr(finding, "kod", ""))
    known = {
        "BIRIM_SECIM_BASLIK_CELISKISI": "The selected analysis unit conflicts with the DXF header. The selected unit was retained; physical units remain unverified.",
        "BIRIM_SECIM_GEO_CELISKISI": "The selected unit differs from the geometry-based hypothesis. No automatic unit override was applied.",
        "BIRIM_BASLIK_UYUSMUYOR": "The header and geometry-based unit hypothesis disagree. Physical units remain unresolved.",
        "DIKEY_ELEMAN_SINIFI_BELIRSIZ": "This vertical geometry is an analysis candidate; its physical structural type is unresolved.",
        "KAYNAK_HANDLE_BELIRSIZ": "The original source entity could not be resolved with sufficient confidence.",
    }
    return known.get(code, _friendly_code(code) + ": review the original source geometry and the technical details panel.")


def _entity_distance(entity: Any, point: QPointF) -> float:
    try:
        path = _entity_path(entity)
        polygons = path.toSubpathPolygons()
        return min((_path_distance(tuple(poly), point) for poly in polygons if len(poly) > 1), default=float("inf"))
    except Exception:
        return float("inf")


def _format_value(value: Any) -> str:
    if hasattr(value, "x") and hasattr(value, "y"):
        return f"({_format_number(value.x)}, {_format_number(value.y)}, {_format_number(getattr(value, 'z', 0))})"
    if isinstance(value, (tuple, list)):
        return ", ".join(_format_value(x) for x in value)
    if isinstance(value, float):
        return _format_number(value)
    return str(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only desktop DXF viewer prototype")
    parser.add_argument("file", nargs="?", help="DXF file to open")
    parser.add_argument("--window", nargs=4, type=float, metavar=("XMIN", "YMIN", "XMAX", "YMAX"),
                        help="Initial raw-coordinate view window")
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Structural CAD Analyzer")
    window = MainWindow(args.file, tuple(args.window) if args.window else None)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

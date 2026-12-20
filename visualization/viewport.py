"""3D viewport adapter. Uses PyVistaQt when installed; otherwise shows a clear placeholder."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from reports.names import export_name
from visualization.pallet_scene import PalletScene
from visualization.strap import STRAP_COLOR, bundle_meshes, straps_visible
from visualization.wooden_pallet import add_pallet
from visualization.view_controls import PNG_BACKGROUND, export_pallet_png, rotate_camera


def _bundle_fill(color: str) -> str:
    """Blend 30% white into 3D fills while keeping the shared 2D palette intact."""
    channels = bytes.fromhex(color.removeprefix("#"))
    return "#" + bytes(round(value + (255 - value) * 0.30) for value in channels).hex()


class LayerSelector(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class Viewport(QFrame):
    def __init__(self, parent=None, *, png_preview=False):
        super().__init__(parent)
        self.png_preview = png_preview
        self.setFrameShape(QFrame.StyledPanel)
        self.setObjectName("palletViewport")
        self.setStyleSheet("QFrame#palletViewport { background:#202833; border:0; border-radius:6px; }")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._label = QLabel("3D-ВИЗУАЛИЗАЦИЯ\n\nТестовая сцена будет доступна после подключения геометрического ядра")
        self._label.setAlignment(Qt.AlignCenter)
        self._label.setStyleSheet("color:#d7e0e9; font-size:14px; background:transparent;")
        self._layout.addWidget(self._label)
        self.plotter = None
        self.full_scene = None
        self.drawn_pallet = None
        self.demo = True
        self.add_controls()
        try:
            from pyvistaqt import QtInteractor
            import pyvista as pv
            self._layout.removeWidget(self._label)
            self._label.deleteLater()
            self.plotter = QtInteractor(self)
            self._layout.addWidget(self.plotter.interactor)
            self._build_demo_scene(pv)
        except ImportError:
            pass

    def add_controls(self):
        self.controls = QWidget(self)
        controls_layout = QVBoxLayout(self.controls)
        controls_layout.setContentsMargins(5, 2, 5, 2)
        top = QHBoxLayout()
        rotate = QHBoxLayout()
        controls_layout.addLayout(top)
        controls_layout.addLayout(rotate)

        self.layer_selector = LayerSelector()
        self.layer_selector.setRange(0, 0)
        self.layer_selector.setSpecialValueText("Все слои")
        self.layer_selector.setAccessibleName("Выбор слоя")
        self.layer_selector.setToolTip("0 — весь груз. Выберите номер, чтобы увидеть только этот слой.")
        self.layer_selector.valueChanged.connect(self.show_layer)
        top.addWidget(QLabel("Слой"))
        top.addWidget(self.layer_selector)
        self.export_button = QPushButton("Экспорт PNG")
        menu = QMenu(self.export_button)
        menu.addAction("Белый фон", partial(self.save_png, False))
        menu.addAction("Прозрачный фон", partial(self.save_png, True))
        self.export_button.setMenu(menu)
        top.addWidget(self.export_button)
        top.addStretch()

        rotate.addWidget(QLabel("Вращение"))
        for axis, axis_name in enumerate("XYZ"):
            for angle, arrow in ((-15, "↶"), (15, "↷")):
                button = QPushButton(f"{axis_name} {arrow}")
                button.setToolTip(f"Поворот вида вокруг мировой оси {axis_name} на {angle:+}°")
                button.setMaximumWidth(56)
                button.clicked.connect(partial(self.rotate_view, axis, angle))
                rotate.addWidget(button)
        reset = QPushButton("Изометрия")
        reset.clicked.connect(self.reset_view)
        rotate.addWidget(reset)
        rotate.addStretch()
        self._layout.insertWidget(0, self.controls)
        self.controls.setVisible(False)

    def rotate_view(self, axis, degrees):
        if self.drawn_pallet is not None:
            rotate_camera(self.plotter, axis, degrees)

    def reset_view(self):
        if self.drawn_pallet is not None:
            self.plotter.view_isometric(render=False)
            self.plotter.reset_camera()

    def show_layer(self, number):
        if self.drawn_pallet is not None:
            self.drawn_pallet.show_layer(self.plotter, number)

    def save_png(self, transparent):
        if self.drawn_pallet is None:
            return
        dialog = QFileDialog(self, "Экспорт 3D-вида", "", "Изображение PNG (*.png)")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setFileMode(QFileDialog.FileMode.AnyFile)
        dialog.setDefaultSuffix("png")
        window = self.window()
        project = getattr(window, "project", None)
        mixed = getattr(window, "mixed_page", None)
        title = f"3D-вид сборной паллеты № {mixed.shown}" if mixed and mixed.view is self else "3D-вид паллеты"
        dialog.selectFile(export_name(project.name if project else "Заказ", title) + ".png")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        filename = Path(dialog.selectedFiles()[0])
        if filename.suffix.lower() != ".png":
            QMessageBox.warning(self, "Экспорт PNG", "Укажите имя файла с расширением .png.")
            return
        try:
            export_pallet_png(self.plotter, filename, transparent=transparent,
                              caption=self.drawn_pallet.caption)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Экспорт PNG", str(exc))

    def _build_demo_scene(self, pv):
        add_pallet(self.plotter, pv, (1200, 800, 144))
        bundle, strap = bundle_meshes(pv, (400, 300, 200), show_strap=straps_visible())
        origin = (80, 80, 144)
        self.plotter.add_mesh(bundle.translate(origin), color=_bundle_fill("#d5dce3"), show_edges=True)
        if strap is not None:
            self.plotter.add_mesh(strap.translate(origin), color=STRAP_COLOR)
        _configure_view(self.plotter, self.png_preview)
        self.plotter.view_isometric()
        self.plotter.reset_camera()

    def refresh_straps(self):
        if self.plotter is None:
            return
        if self.demo:
            import pyvista as pv
            self.plotter.clear()
            self._build_demo_scene(pv)
        elif self.drawn_pallet and any(b.size is not None for b in self.full_scene.batches):
            camera = self.plotter.camera.copy()
            self.drawn_pallet = draw_pallet_scene(self.plotter, self.full_scene, png_preview=self.png_preview)
            if self.layer_selector.value():
                self.show_layer(self.layer_selector.value())
            self.plotter.camera = camera
            self.plotter.render()

    def clear_layout(self):
        self.demo = False
        self.full_scene = None
        self.drawn_pallet = None
        self.controls.setVisible(False)
        if self.plotter is not None:
            self.plotter.clear()
            self.plotter.render()
        else:
            self._label.setText("Схема укладки отсутствует")

    def show_pallet_scene(self, scene):
        self.demo = False
        self.full_scene = scene
        with QSignalBlocker(self.layer_selector):
            self.layer_selector.setRange(0, scene.layers)
            self.layer_selector.setValue(0)
        if self.plotter is None:
            self._label.setText(
                "3D-отображение требует установленного PyVista/VTK.\n"
                f"Пачек: {scene.bundle_count}; слоёв: {scene.layers}"
            )
            return
        self.drawn_pallet = draw_pallet_scene(self.plotter, scene, png_preview=self.png_preview)
        self.controls.setVisible(True)

    def closeEvent(self, event):
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)


@dataclass
class DrawnPallet:
    scene: PalletScene
    pallet: object
    groups: list
    caption: object = None

    def show_layer(self, plotter, number):
        import pyvista as pv

        for batch, points, actors in self.groups:
            visible = True
            if number:
                elevations = batch.origins[:, 2]
                z = (self.scene.elevations[number - 1] if self.scene.elevations else
                     self.scene.pallet_size[2] + (number - 1) * self.scene.bundle_height_mm)
                first = elevations.searchsorted(z)
                last = elevations.searchsorted(z, side="right")
                visible = bool(last > first)
                selected_points = pv.PolyData(batch.origins[first:last], force_float=False) if visible else None
            else:
                selected_points = points
            for actor in actors:
                actor.SetVisibility(visible)
                if visible:
                    actor.GetMapper().SetInputData(selected_points)
        self.pallet.SetVisibility(number == 0)
        if self.caption is not None:
            self.caption.SetVisibility(number == 0)
        plotter.reset_camera()

def _caption_font():
    """VTK's built-in fonts omit Cyrillic glyphs."""
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for path in (windows / "arial.ttf", windows / "segoeui.ttf",
                 Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                 Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf")):
        if path.is_file():
            return str(path)
    return None


def _configure_view(plotter, png_preview):
    if png_preview:
        plotter.set_background(PNG_BACKGROUND)
    else:
        plotter.add_axes()
        plotter.set_background("#202833")


def draw_pallet_scene(plotter, scene, *, show_strap=None, png_preview=False):
    """Submit each orientation as one instanced draw, then present one frame."""
    import pyvista as pv
    from vtkmodules.vtkRenderingCore import vtkActor, vtkGlyph3DMapper

    def bundle_actor(points, mesh, color, *, show_edges=False):
        mapper = vtkGlyph3DMapper()
        mapper.SetInputData(points)
        mapper.SetSourceData(mesh)
        mapper.ScalingOff()
        mapper.OrientOff()
        actor = vtkActor()
        actor.SetMapper(mapper)
        properties = actor.GetProperty()
        properties.SetColor(pv.Color(color).float_rgb)
        properties.SetEdgeVisibility(show_edges)
        properties.SetEdgeColor(pv.Color("#8795a5").float_rgb)
        return actor

    # Build actors before replacing the previous scene.
    if show_strap is None:
        show_strap = straps_visible()
    groups = []
    for batch in scene.batches:
        points = pv.PolyData(batch.origins, force_float=False)
        fill = _bundle_fill(batch.color)
        if batch.size is not None:
            mesh, strap = bundle_meshes(pv, batch.size, show_strap=show_strap)
            actors = [bundle_actor(points, mesh, fill, show_edges=True)]
            if strap is not None:
                actors.append(bundle_actor(points, strap, STRAP_COLOR))
        else:
            vertices, faces, lines = batch.mesh
            actors = [bundle_actor(points, pv.PolyData(vertices, faces), fill),
                      bundle_actor(points, pv.PolyData(vertices, lines=lines), "#8795a5")]
        groups.append((batch, points, actors))

    plotter.clear()
    pallet_actor = add_pallet(plotter, pv, scene.pallet_size)
    for _, _, actors in groups:
        for actor in actors:
            plotter.add_actor(actor, reset_camera=False, render=False)
    caption = None
    if scene.caption and not png_preview:
        caption = plotter.add_text(scene.caption, position="lower_left", font_size=9,
                                   color="white", font_file=_caption_font(), render=False)
    _configure_view(plotter, png_preview)
    plotter.view_isometric(render=False)
    plotter.reset_camera(render=False)
    plotter.render()
    return DrawnPallet(scene, pallet_actor, groups, caption)

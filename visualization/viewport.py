"""3D viewport adapter. Uses PyVistaQt when installed; otherwise shows a clear placeholder."""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout
from PySide6.QtCore import Qt


class Viewport(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet("background:#202833; border:0; border-radius:6px;")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._label = QLabel("3D-ВИЗУАЛИЗАЦИЯ\n\nТестовая сцена будет доступна после подключения геометрического ядра")
        self._label.setAlignment(Qt.AlignCenter)
        self._label.setStyleSheet("color:#d7e0e9; font-size:14px; background:transparent;")
        self._layout.addWidget(self._label)
        self.plotter = None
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

    def _build_demo_scene(self, pv):
        pallet = pv.Box(bounds=(0, 1200, 0, 800, 0, 140))
        bundle = pv.Box(bounds=(80, 480, 80, 380, 140, 340))
        self.plotter.add_mesh(pallet, color="#b88b55", show_edges=True)
        self.plotter.add_mesh(bundle, color="#d5dce3", show_edges=True)
        self.plotter.add_axes()
        self.plotter.set_background("#202833")
        self.plotter.view_isometric()
        self.plotter.reset_camera()


    def clear_layout(self):
        if self.plotter is not None:
            self.plotter.clear()
            self.plotter.render()
        else:
            self._label.setText("Схема укладки отсутствует")

    def show_pallet_scene(self, scene):
        if self.plotter is None:
            self._label.setText(
                "3D-отображение требует установленного PyVista/VTK.\n"
                f"Пачек: {scene.bundle_count}; слоёв: {scene.layers}"
            )
            return
        draw_pallet_scene(self.plotter, scene)

    def closeEvent(self, event):
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)


def draw_pallet_scene(plotter, scene):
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
    actors = []
    for batch in scene.batches:
        points = pv.PolyData(batch.origins, force_float=False)
        if batch.size is not None:
            x, y, z = batch.size
            mesh = pv.Box(bounds=(0, x, 0, y, 0, z))
            actors.append(bundle_actor(points, mesh, "#d5dce3", show_edges=True))
        else:
            vertices, faces, lines = batch.mesh
            actors.append(bundle_actor(points, pv.PolyData(vertices, faces), "#d5dce3"))
            actors.append(bundle_actor(points, pv.PolyData(vertices, lines=lines), "#8795a5"))

    length, width, base = scene.pallet_size
    pallet = pv.Box(bounds=(0, length, 0, width, 0, max(1.0, base)))
    plotter.clear()
    plotter.add_mesh(pallet, color="#b88b55", show_edges=True, render=False)
    for actor in actors:
        plotter.add_actor(actor, reset_camera=False, render=False)
    if scene.caption:
        plotter.add_text(scene.caption, position="lower_left", font_size=9, color="white", render=False)
    plotter.add_axes()
    plotter.set_background("#202833")
    plotter.view_isometric(render=False)
    plotter.reset_camera(render=False)
    plotter.render()

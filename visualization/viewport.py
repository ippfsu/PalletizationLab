"""3D viewport adapter. Uses PyVistaQt when installed; otherwise shows a clear placeholder."""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout
from PySide6.QtCore import Qt
from visualization.placement_transform import centered_load_offset, place_dxf_profile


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


    def set_pallet_layout(self, variant):
        """Display a rectangular layout centred on the pallet, without changing calculation coordinates."""
        bounds = (min(p.x_mm for p in variant.placements),
                  min(p.y_mm for p in variant.placements),
                  max(p.right for p in variant.placements),
                  max(p.top for p in variant.placements))
        dx, dy = centered_load_offset(bounds, variant.pallet_length_mm, variant.pallet_width_mm)
        if self.plotter is None:
            self._label.setText(
                "Расчёт выполнен.\n\n3D-отображение требует установленного PyVista/VTK.\n"
                f"Пачек на слое: {variant.bundles_per_layer}; слоёв: {variant.layers}"
            )
            return
        import pyvista as pv
        self.plotter.clear()
        pallet = pv.Box(bounds=(0, variant.pallet_length_mm, 0, variant.pallet_width_mm,
                                0, max(1.0, variant.base_height_mm)))
        self.plotter.add_mesh(pallet, color="#b88b55", show_edges=True, opacity=0.95)
        display_limit = 500
        displayed = 0
        for layer in range(variant.layers):
            z0 = variant.base_height_mm + layer * variant.bundle_height_mm
            z1 = z0 + variant.bundle_height_mm
            layer_items = variant.layer_placements[layer] if getattr(variant, "layer_placements", None) else variant.placements
            for placement in layer_items:
                if displayed >= display_limit:
                    break
                bundle = pv.Box(bounds=(placement.x_mm+dx, placement.x_mm+placement.length_mm+dx,
                                        placement.y_mm+dy, placement.y_mm+placement.width_mm+dy,
                                        z0, z1))
                self.plotter.add_mesh(bundle, color="#d5dce3", show_edges=True, line_width=1)
                displayed += 1
            if displayed >= display_limit:
                break
        if variant.total_bundles > display_limit:
            self.plotter.add_text(
                f"Упрощённый просмотр: показано {displayed} из {variant.total_bundles} пачек",
                position="upper_left", font_size=10, color="white"
            )
        self.plotter.add_axes()
        self.plotter.set_background("#202833")
        self.plotter.view_isometric()
        self.plotter.reset_camera()


    def set_dxf_rectangular_layout(self, variant, geometry):
        """Place by bounding rectangles but render the imported DXF as an extrusion."""
        from shapely import affinity
        from visualization.polygon_mesh import polygon_prism_mesh_data

        minx, miny, _maxx, _maxy = geometry.bounds
        local_geometry = affinity.translate(geometry, xoff=-minx, yoff=-miny)
        bounds = (min(p.x_mm for p in variant.placements),
                  min(p.y_mm for p in variant.placements),
                  max(p.right for p in variant.placements),
                  max(p.top for p in variant.placements))
        dx, dy = centered_load_offset(bounds, variant.pallet_length_mm, variant.pallet_width_mm)

        if self.plotter is None:
            self._label.setText(
                "Расчёт выполнен по прямоугольным габаритам DXF.\n\n"
                "На 3D-модели пачки отображаются по контуру DXF; для 3D требуется PyVista/VTK.\n"
                f"Пачек на слое: {variant.bundles_per_layer}; слоёв: {variant.layers}"
            )
            return

        import pyvista as pv
        self.plotter.clear()
        pallet = pv.Box(bounds=(0, variant.pallet_length_mm, 0, variant.pallet_width_mm,
                                0, max(1.0, variant.base_height_mm)))
        self.plotter.add_mesh(pallet, color="#b88b55", show_edges=True, opacity=0.95)
        display_limit = 250
        displayed = 0
        for layer in range(variant.layers):
            z0 = variant.base_height_mm + layer * variant.bundle_height_mm
            z1 = z0 + variant.bundle_height_mm
            layer_items = variant.layer_placements[layer] if getattr(variant, "layer_placements", None) else variant.placements
            for placement in layer_items:
                if displayed >= display_limit:
                    break
                shape = place_dxf_profile(local_geometry, placement, dx, dy)
                points, faces, lines = polygon_prism_mesh_data(shape, z0, z1)
                solid = pv.PolyData(points, faces)
                self.plotter.add_mesh(solid, color="#d5dce3", show_edges=False, smooth_shading=True)
                boundary = pv.PolyData(points, lines=lines)
                self.plotter.add_mesh(boundary, color="#8795a5", line_width=1,
                                      render_lines_as_tubes=False)
                displayed += 1
            if displayed >= display_limit:
                break
        if variant.total_bundles > display_limit:
            self.plotter.add_text(
                f"Упрощённый просмотр: показано {displayed} из {variant.total_bundles} пачек",
                position="upper_left", font_size=10, color="white"
            )
        self.plotter.add_text("Раскладка рассчитана по габаритным прямоугольникам DXF",
                              position="lower_left", font_size=9, color="white")
        self.plotter.add_axes()
        self.plotter.set_background("#202833")
        self.plotter.view_isometric()
        self.plotter.reset_camera()

    def closeEvent(self, event):
        if self.plotter is not None:
            self.plotter.close()
        super().closeEvent(event)

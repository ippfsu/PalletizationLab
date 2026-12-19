"""Off-screen rendering check for the packaged application."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
from shapely.geometry import Polygon

from optimization.rectangular import optimize_rectangular
from optimization.search_control import SearchControl
from optimization.truck import LoadedPallet, optimize_truck
from visualization.truck_report import compose_report, render_pallet, save_report
from visualization.pallet_scene import prepare_pallet_scene
from visualization.viewport import draw_pallet_scene
from visualization.view_controls import export_pallet_png, rotate_camera


def check_pallet_rendering(report):
    """Check that the full instance data reaches VTK and affects the frame."""
    import pyvista as pv

    layout = optimize_rectangular(
        pallet_length_mm=1200, pallet_width_mm=800, base_height_mm=144,
        max_total_height_mm=1800, bundle_length_mm=40, bundle_width_mm=30,
        bundle_height_mm=100, boxes_per_bundle=10,
    )[0]
    profile = Polygon([(0, 0), (40, 0), (40, 30), (0, 30)],
                      holes=[[(5, 5), (10, 5), (10, 12), (5, 12)]])
    for name, geometry in (("Rectangular", None), ("DXF with hole", profile)):
        scene = prepare_pallet_scene(layout, geometry=geometry, control=SearchControl())
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        try:
            drawn = draw_pallet_scene(plotter, scene, show_strap=True)
            plotter.show(auto_close=False)
            actors = [
                actor for actor in plotter.renderer.actors.values()
                if hasattr(actor, "GetMapper") and actor.GetMapper()
                and actor.GetMapper().IsA("vtkGlyph3DMapper")
            ]
            submitted = sum(actor.GetMapper().GetInput().GetNumberOfPoints() for actor in actors)
            # Rectangles have body + strap, DXF has material + outline.
            expected = 12800 * 2
            if scene.bundle_count != 12800 or submitted != expected:
                raise RuntimeError(f"{name}: only {submitted} of {expected} instances were submitted.")

            with_load = plotter.screenshot().copy()
            for actor in actors:
                actor.SetVisibility(False)
            plotter.render()
            pallet_only = plotter.screenshot()
            changed = np.count_nonzero(np.any(with_load != pallet_only, axis=2))
            if changed < 1000:
                raise RuntimeError(f"{name}: the cargo changed only {changed} pixels.")
            report(f"{name}: {scene.bundle_count} bundles; {changed} foreground pixels.")
            drawn.show_layer(plotter, scene.layers)
            visible = sum(group[0].GetMapper().GetInput().GetNumberOfPoints()
                          for _, _, group in drawn.groups if group[0].GetVisibility())
            if visible != scene.bundles_per_layer or drawn.pallet.GetVisibility():
                raise RuntimeError(f"{name}: the isolated layer contains {visible} bundles.")
            position = np.asarray(plotter.camera.position)
            for axis in range(3):
                rotate_camera(plotter, axis, 15)
                if not np.isclose(plotter.camera.position[axis], position[axis]):
                    raise RuntimeError(f"{name}: rotation changed the fixed coordinate on axis {axis}.")
                rotate_camera(plotter, axis, -15)
                if not np.allclose(plotter.camera.position, position):
                    raise RuntimeError(f"{name}: inverse rotation did not restore the camera.")
            with TemporaryDirectory() as directory:
                for transparent in (False, True):
                    path = Path(directory) / "Вид.png"
                    export_pallet_png(plotter, path, transparent=transparent, caption=drawn.caption)
                    with Image.open(path) as image:
                        if transparent:
                            valid = image.mode == "RGBA" and image.getchannel("A").getextrema() == (0, 255)
                        else:
                            valid = image.mode == "RGB" and image.getpixel((0, 0)) == (255, 255, 255)
                        if not valid:
                            raise RuntimeError(f"{name}: invalid PNG background (transparent={transparent}).")
            drawn.show_layer(plotter, 0)
            if not all(actor.GetVisibility() for actor in actors) or not drawn.pallet.GetVisibility():
                raise RuntimeError(f"{name}: full load was not restored after selecting a layer.")
            report(f"{name}: layer isolation, X/Y/Z rotation and both PNG backgrounds passed.")
            if geometry is None:
                plain = draw_pallet_scene(plotter, scene, show_strap=False)
                if any(len(group) != 1 for _, _, group in plain.groups):
                    raise RuntimeError("Strap actors still present when disabled.")
                delta = np.count_nonzero(np.any(with_load != plotter.screenshot(), axis=2))
                if not delta:
                    raise RuntimeError("Straps did not affect the rendered image.")
                report(f"{name}: hiding straps changed {delta} pixels.")
        finally:
            plotter.close()

        # Verify the packaged PNG writer with both rectangular and DXF cargo.
        load = LoadedPallet(1200, 800, layout.total_height_mm, layout.total_boxes)
        result = optimize_truck(length_mm=2400, width_mm=800, height_mm=2000, count=2, pallet=load)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Загрузка.png"
            plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
            try:
                image = compose_report(name, (2400, 800, 2000), result, [0, 0], [load],
                                       lambda _: render_pallet(plotter, scene))
                save_report(image, path)
            finally:
                plotter.close()
            with Image.open(path) as png:
                crop = png.crop((850, png.height-450, 1250, png.height-120))
                if np.count_nonzero(np.asarray(crop)[:, :, :3] < 235) < 1000:
                    raise RuntimeError(f"{name}: truck PNG is missing the 3D load.")
            report(f"{name}: truck PNG passed.")


def check_production_documents():
    """Round-trip a synthetic production card in the packaged Qt runtime."""
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QTextLayout, QImage
    from PySide6.QtPdf import QPdfDocument

    from reports.data import truck_data
    from reports.names import export_name
    from reports.pdf import save_pdf
    from reports.styles import font
    from reports.truck import truck_card

    name = "Проверка заказа"
    load = LoadedPallet(1200, 800, 1744, 1280)
    layout = optimize_truck(length_mm=2420, width_mm=800, height_mm=2000,
                            count=3, pallet=load, gap_mm=20)
    card = truck_card(truck_data(name, (2420, 800, 2000), 20, layout, pallet=load))
    text = QTextLayout(name + card.title, font())
    text.beginLayout()
    text.createLine().setLineWidth(5000)
    text.endLayout()
    glyphs = [g for run in text.glyphRuns() for g in run.glyphIndexes()]
    if not glyphs or 0 in glyphs:
        raise RuntimeError("Нет кириллического шрифта для карты загрузки.")
    with TemporaryDirectory() as directory:
        stem = Path(directory) / export_name(name, card.title)
        png = stem.with_suffix(".png")
        expected = card.image(0, dpi=96)
        save_report(expected, png)
        actual = QImage(str(png))
        if actual.convertToFormat(expected.format()) != expected:
            raise RuntimeError("Ошибка проверки карты загрузки PNG.")
        path = stem.with_suffix(".pdf")
        save_pdf(path, [card])
        # On Windows Qt may hold a filename open beyond QPdfDocument.close().
        source = QBuffer()
        source.setData(path.read_bytes())
        source.open(QIODevice.ReadOnly)
        pdf = QPdfDocument()
        try:
            pdf.load(source)
            if pdf.status() != QPdfDocument.Status.Ready or pdf.pageCount() != len(card.pages):
                raise RuntimeError("Ошибка открытия карты загрузки PDF.")
            image = pdf.render(0, pdf.pagePointSize(0).toSize())
            if image.isNull() or not any(image.pixelColor(x, y).green() < 150
                                         for y in range(0, image.height(), 4)
                                         for x in range(0, image.width(), 4)):
                raise RuntimeError("Пустая карта загрузки PDF.")
        finally:
            pdf.close()

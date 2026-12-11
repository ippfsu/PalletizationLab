"""Off-screen rendering check for the packaged application."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
from shapely.geometry import Polygon

from optimization.rectangular import optimize_rectangular
from optimization.search_control import SearchControl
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
            drawn = draw_pallet_scene(plotter, scene)
            plotter.show(auto_close=False)
            actors = [
                actor for actor in plotter.renderer.actors.values()
                if hasattr(actor, "GetMapper") and actor.GetMapper()
                and actor.GetMapper().IsA("vtkGlyph3DMapper")
            ]
            submitted = sum(actor.GetMapper().GetInput().GetNumberOfPoints() for actor in actors)
            expected = 12800 * (1 if geometry is None else 2)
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
        finally:
            plotter.close()

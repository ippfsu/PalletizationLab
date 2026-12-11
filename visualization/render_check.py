"""Off-screen rendering check for the packaged application."""

import numpy as np
from shapely.geometry import Polygon

from optimization.rectangular import optimize_rectangular
from optimization.search_control import SearchControl
from visualization.pallet_scene import prepare_pallet_scene
from visualization.viewport import draw_pallet_scene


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
            draw_pallet_scene(plotter, scene)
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
        finally:
            plotter.close()

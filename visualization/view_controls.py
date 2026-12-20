"""Camera and PNG operations on the current VTK scene."""

from math import cos, radians, sin

import numpy as np


PNG_BACKGROUND = "white"


def rotate_camera(plotter, axis, degrees):
    """Orbit the camera about a fixed world axis through the focal point."""
    camera = plotter.camera
    center = np.asarray(camera.focal_point)
    vector = np.eye(3)[axis]
    angle = radians(degrees)

    def rotate(value):
        return (value * cos(angle) + np.cross(vector, value) * sin(angle)
                + vector * np.dot(vector, value) * (1 - cos(angle)))

    camera.position = tuple(center + rotate(np.asarray(camera.position) - center))
    camera.up = tuple(rotate(np.asarray(camera.up)))
    plotter.renderer.reset_camera_clipping_range()
    plotter.render()


def export_pallet_png(plotter, filename, *, transparent, caption=None):
    """Capture the current camera and visible actors without viewport overlays."""
    renderer = plotter.renderer
    background = renderer.background_color
    previous_alpha = plotter.image_transparent_background
    axes = renderer.axes_widget
    axes_enabled = axes is not None and axes.GetEnabled()
    caption_visible = caption is not None and caption.GetVisibility()
    try:
        if axes_enabled:
            axes.SetEnabled(False)
        if caption_visible:
            caption.SetVisibility(False)
        plotter.set_background(PNG_BACKGROUND)
        plotter.render()
        plotter.screenshot(filename, transparent_background=transparent, return_img=False)
    finally:
        if axes_enabled:
            axes.SetEnabled(True)
        if caption_visible:
            caption.SetVisibility(True)
        plotter.image_transparent_background = previous_alpha
        plotter.set_background(background)
        plotter.render()

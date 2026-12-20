# DXF test fixtures

All files are DXF R2010 and declare `$INSUNITS = 4` (millimetres).

- `rectangle.dxf` — closed rectangular polyline.
- `l_shape.dxf` — concave L-shaped contour.
- `u_shape.dxf` — U-shaped contour with an open recess.
- `one_hole.dxf` — external contour and one circular hole.
- `multiple_holes.dxf` — external contour and two circular holes.
- `curves.dxf` — mixed line/arc geometry (intentionally inspect topology before use).
- `open_gap_under_1mm.dxf` — fragmented contour with endpoint gaps within the auto-join tolerance.
- `open_gap_over_1mm.dxf` — fragmented contour with a gap above the allowed auto-join tolerance.
- `multiple_candidates.dxf` — two independent closed contours requiring user selection.

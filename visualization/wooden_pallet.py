"""One display mesh for a four-way block pallet. Never used for support tests."""
from functools import lru_cache

import numpy as np


@lru_cache(maxsize=1)
def _grain():
    """Wood grain and recessed fasteners, drawn only in the surface texture."""
    y, x = np.ogrid[:1000, :1200]
    veins = y + 2.4*np.sin(x/105 + y/47) + 1.1*np.sin(x/60 - y/18)
    grain = 241 + 5*np.sin(veins*1.9) + 5*np.cos(veins*.39) + 4*np.sin(veins*.12)
    pixels = grain.astype(np.uint8)
    yy, xx = np.ogrid[-5:6, -5:6]
    nail = xx**2+yy**2 <= 23
    for center in (72, 600, 1128):
        for row in (72, 236, 400, 564, 728):
            for dx, dy in ((-31, -22), (31, 22)):
                i, j = row+dy, center+dx
                pixels[i-5:i+6, j-5:j+6][nail] = 106
    return np.repeat(pixels[:, :, None], 3, axis=2)


def wooden_pallet(pv, length, width, height):
    """Scale a 1200 x 800 x 144 mm timber pallet to the selected envelope."""
    vertices, faces, colors, uv = [], [], [], []

    def face(indices, color, shade=1.):
        faces.extend([len(indices), *indices])
        colors.append([round(c*shade) for c in color])

    def timber(x0, x1, y0, y1, z0, z1, color, *, cross=False):
        # Clip only the outside corners of the pallet. Ease the top and bottom
        # edges of every timber so adjacent pieces remain distinct in print.
        ring = []
        for x, y, dx, dy in ((x0, y0, 1, 1), (x1, y0, -1, 1),
                             (x1, y1, -1, -1), (x0, y1, 1, -1)):
            if x in (0, 1200) and y in (0, 800):
                a, b = (x+24*dx, y), (x, y+24*dy)
                ring.extend((b, a) if dx == dy else (a, b))
            else:
                ring.append((x, y))
        start = len(vertices)
        n = len(ring)
        for z, inset in ((z0, 1.5), (z0+1.5, 0), (z1-1.5, 0), (z1, 1.5)):
            for x, y in ring:
                u = x + inset*(1 if x == x0 else -1 if x == x1 else 0)
                v = y + inset*(1 if y == y0 else -1 if y == y1 else 0)
                vertices.append((u, v, z))
                if z1 == 144:
                    uv.append((u/1200, 1-v/1000))
                else:
                    along, across = (v, u-x0) if cross else (u, v-y0)
                    uv.append((along/1200, (across + .5*(z-z0))/1000))
        face(list(reversed(range(start, start+n))), color, .78)
        face(list(range(start+3*n, start+4*n)), color)
        for i, (x, y) in enumerate(ring):
            j = (i+1) % n
            end_grain = y == ring[j][1] if cross else x == ring[j][0]
            for k, shade in enumerate((.72, .87 if end_grain else 1., .91)):
                a, b = start+k*n+i, start+k*n+j
                face([a, b, b+n, a+n], color, shade)

    supports = [(0, 145), (527.5, 672.5), (1055, 1200)]
    runners = [(0, 100), (327.5, 472.5), (700, 800)]
    for y0, y1 in runners:
        timber(0, 1200, y0, y1, 0, 22, (212, 169, 117))
        for x0, x1 in supports:
            timber(x0, x1, y0, y1, 22, 100, (180, 134, 87))
    for x0, x1 in supports:
        timber(x0, x1, 0, 800, 100, 122, (205, 158, 104), cross=True)
    for y0, y1 in ((0, 145), (186.25, 286.25), (327.5, 472.5),
                   (513.75, 613.75), (655, 800)):
        color = (226, 187, 139) if y1-y0 == 145 else (219, 175, 121)
        timber(0, 1200, y0, y1, 122, 144, color)

    points = np.asarray(vertices) * (length/1200, width/800, height/144)
    mesh = pv.PolyData(points, faces)
    mesh.active_texture_coordinates = np.asarray(uv)
    mesh.cell_data["wood"] = np.asarray(colors, dtype=np.uint8)
    return mesh


def add_pallet(plotter, pv, size):
    length, width, height = size
    if height <= 0:
        # Keep a visible reference plane when the user omitted the base.
        deck = pv.Plane(center=(length/2, width/2, 0), i_size=length, j_size=width)
        return plotter.add_mesh(deck, color="#d4ae7f", render=False)
    texture = pv.Texture(_grain())
    texture.interpolate = True
    texture.mipmap = True
    return plotter.add_mesh(wooden_pallet(pv, length, width, height),
                            scalars="wood", rgb=True, texture=texture, show_scalar_bar=False,
                            ambient=.33, diffuse=.7, render=False)

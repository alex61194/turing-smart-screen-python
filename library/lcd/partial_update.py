# SPDX-License-Identifier: GPL-3.0-or-later
"""Track painted pixels and plan changed bands for overlapping LCD patches.

Adapted from the band-diff approach in JacquesBronk's display-platform fork.
The caller commits only after the entire serial transaction succeeds.
"""
from PIL import Image, ImageChops


class RegionFrameBuffer:
    def __init__(self, size, band_height=20):
        self.size = size
        self.band_height = max(1, int(band_height))
        self.image = Image.new('RGB', size)
        self.valid = Image.new('L', size)

    def invalidate(self):
        self.valid.paste(0, (0, 0, *self.size))

    def regions(self, image, x, y):
        """Return image-local boxes; unknown pixels require a complete patch."""
        image = image.convert('RGB')
        box = (x, y, x + image.width, y + image.height)
        if self.valid.crop(box).getextrema() != (255, 255):
            return [(0, 0, image.width, image.height)]
        diff = ImageChops.difference(self.image.crop(box), image)
        if diff.getbbox() is None:
            return []
        boxes = []
        for top in range(0, image.height, self.band_height):
            bottom = min(image.height, top + self.band_height)
            changed = diff.crop((0, top, image.width, bottom)).getbbox()
            if changed:
                left, y0, right, y1 = changed
                boxes.append((left, top + y0, right, top + y1))
        # Lots of small commands can cost more than one complete patch.
        partial_bytes = sum(6 + 2 * (r-l) * (b-t) for l, t, r, b in boxes)
        full_bytes = 6 + 2 * image.width * image.height
        return boxes if partial_bytes < full_bytes else [(0, 0, image.width, image.height)]

    def commit(self, image, x, y):
        self.image.paste(image.convert('RGB'), (x, y))
        self.valid.paste(255, (x, y, x + image.width, y + image.height))

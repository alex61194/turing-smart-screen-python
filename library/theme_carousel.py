# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional, live-reloaded theme rotation adapted from display-platform.

Uses the existing theme engine and scheduler; never opens a serial port.
"""
import math
from pathlib import Path
import time

import yaml


class ThemeRotation:
    def __init__(self, path, themes_dir, display_size, orientation, on_error=None):
        self.path = Path(path)
        self.themes_dir = Path(themes_dir).resolve()
        self.display_size = display_size
        self.orientation = orientation
        self.on_error = on_error or (lambda message: None)
        self.pages = []
        self.enabled = False
        self.deadline = None
        self.signature = None

    def reload(self):
        try:
            stat = self.path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            self.enabled = False
            self.deadline = None
            self.signature = None
            return
        if signature == self.signature:
            return
        self.signature = signature
        try:
            data = yaml.safe_load(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or not isinstance(data.get('enabled', False), bool):
                raise ValueError('carousel.yaml must contain a boolean enabled setting')
            if not data.get('enabled', False):
                self.enabled = False
                self.pages = []
                self.deadline = None
                return
            pages = []
            for page in data.get('pages', []):
                if not isinstance(page, dict):
                    raise ValueError('Each carousel page must be a mapping')
                name = page.get('theme', '')
                if not isinstance(name, str) or not name or '/' in name or '\\' in name or name in ('.', '..'):
                    raise ValueError('Each theme must be a folder name inside res/themes')
                folder = (self.themes_dir / name).resolve()
                if folder.parent != self.themes_dir:
                    raise ValueError('Theme resolves outside res/themes')
                theme = yaml.safe_load((folder / 'theme.yaml').read_text(encoding='utf-8'))
                display = theme.get('display', {})
                if display.get('DISPLAY_SIZE', '3.5"') != self.display_size or display.get('DISPLAY_ORIENTATION', 'portrait') != self.orientation:
                    raise ValueError(f'Incompatible screen size/orientation for carousel theme: {name}')
                dwell = float(page.get('dwell', data.get('dwell', 30)))
                if not math.isfinite(dwell) or dwell < 5 or dwell > 86400:
                    raise ValueError('Page dwell must be between 5 and 86400 seconds')
                if name in [entry[0] for entry in pages]:
                    raise ValueError(f'Duplicate carousel theme: {name}')
                pages.append((name, dwell))
            if data.get('enabled', False) and len(pages) < 2:
                raise ValueError('An enabled carousel needs at least two compatible themes')
            self.pages = pages
            self.enabled = data.get('enabled', False)
            self.deadline = None
        except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError) as error:
            # Keep the last valid configuration instead of interrupting the screen.
            self.on_error(str(error))

    def tick(self, current_theme, paused=False, now=None):
        self.reload()
        now = time.monotonic() if now is None else now
        if not self.enabled or len(self.pages) < 2:
            return None
        names = [name for name, _ in self.pages]
        index = names.index(current_theme) if current_theme in names else -1
        dwell = self.pages[max(0, index)][1]
        if paused or self.deadline is None:
            self.deadline = now + dwell
            return None
        if now < self.deadline:
            return None
        next_index = (index + 1) % len(self.pages)
        self.deadline = now + self.pages[next_index][1]
        return self.pages[next_index][0]

# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
from pathlib import Path
import unittest

import yaml

from library.theme_carousel import ThemeRotation


class CarouselTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.themes = self.root/'themes'
        for name in ['Home', 'PC']:
            folder = self.themes/name
            folder.mkdir(parents=True)
            (folder/'theme.yaml').write_text('display:\n  DISPLAY_SIZE: 3.5"\n  DISPLAY_ORIENTATION: landscape\n', encoding='utf-8')
        self.file = self.root/'carousel.yaml'
        self.errors = []
        self.rotation = ThemeRotation(self.file, self.themes, '3.5"', 'landscape', self.errors.append)
        self.write(True)

    def write(self, enabled, **extra):
        data = {'enabled':enabled,'dwell':10,'pages':[{'theme':'Home'},{'theme':'PC'}]}
        data.update(extra)
        self.file.write_text(yaml.safe_dump(data),encoding='utf-8')

    def test_rotates_at_dwell_without_restart(self):
        self.assertIsNone(self.rotation.tick('Home', now=0))
        self.assertIsNone(self.rotation.tick('Home', now=9))
        self.assertEqual(self.rotation.tick('Home', now=10), 'PC')
        self.assertEqual(self.rotation.tick('PC', now=20), 'Home')

    def test_gaming_pause_restarts_dwell(self):
        self.rotation.tick('Home', now=0)
        self.assertIsNone(self.rotation.tick('Home', paused=True, now=50))
        self.assertIsNone(self.rotation.tick('Home', now=59))
        self.assertEqual(self.rotation.tick('Home', now=60), 'PC')

    def test_disabled_configuration_does_not_switch(self):
        self.write(False)
        self.rotation.tick('Home', now=0)
        self.assertIsNone(self.rotation.tick('Home', now=1000))

    def test_live_reload_can_disable_rotation(self):
        self.rotation.tick('Home', now=0)
        self.write(False)
        self.assertIsNone(self.rotation.tick('Home', now=20))

    def test_disable_does_not_require_available_page_files(self):
        self.rotation.tick('Home', now=0)
        self.write(False, pages=[{'theme':'missing'}])
        self.assertIsNone(self.rotation.tick('Home', now=20))
        self.assertFalse(self.rotation.enabled)

    def test_invalid_reload_keeps_previous_good_configuration(self):
        self.rotation.tick('Home', now=0)
        self.file.write_text('invalid: [',encoding='utf-8')
        self.assertEqual(self.rotation.tick('Home', now=10), 'PC')
        self.assertEqual(len(self.errors), 1)
        self.rotation.tick('PC', now=11)
        self.assertEqual(len(self.errors), 1)

    def test_removed_config_stops_rotation(self):
        self.rotation.tick('Home', now=0)
        self.file.unlink()
        self.assertIsNone(self.rotation.tick('Home', now=100))

    def test_incompatible_orientation_is_rejected(self):
        (self.themes/'PC/theme.yaml').write_text('display:\n  DISPLAY_SIZE: 3.5"\n  DISPLAY_ORIENTATION: portrait\n',encoding='utf-8')
        self.rotation.tick('Home', now=0)
        self.assertFalse(self.rotation.enabled)
        self.assertTrue(self.errors)

    def test_path_traversal_is_rejected(self):
        self.write(True, pages=[{'theme':'Home'},{'theme':'../elsewhere'}])
        self.rotation.tick('Home', now=0)
        self.assertFalse(self.rotation.enabled)

    def test_nonfinite_dwell_is_rejected(self):
        self.write(True,dwell=float('nan'))
        self.rotation.tick('Home', now=0)
        self.assertFalse(self.rotation.enabled)

    def test_string_enabled_is_not_treated_as_true(self):
        self.write('false')
        self.rotation.tick('Home', now=0)
        self.assertFalse(self.rotation.enabled)

    def test_duplicate_themes_are_rejected(self):
        self.write(True,pages=[{'theme':'Home'},{'theme':'Home'}])
        self.rotation.tick('Home',now=0)
        self.assertFalse(self.rotation.enabled)

# SPDX-License-Identifier: GPL-3.0-or-later
import sys
import unittest
from unittest.mock import Mock, patch

from library.ui_theme import apply_system_theme, system_is_dark


class UiThemeTests(unittest.TestCase):
    def test_explicit_light_and_dark_appearance(self):
        for dark in [False, True]:
            with self.subTest(dark=dark), patch.object(sys, 'platform', 'linux'):
                window, theme = Mock(), Mock()
                self.assertEqual(apply_system_theme(window, theme, dark), dark)
                (theme.use_dark_theme if dark else theme.use_light_theme).assert_called_once()
                window.after_idle.assert_not_called()

    def test_absent_optional_dependency_has_a_fallback(self):
        with patch.dict(sys.modules, {'darkdetect': None}), patch.object(sys, 'platform', 'linux'):
            self.assertFalse(system_is_dark())

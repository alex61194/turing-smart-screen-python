# SPDX-License-Identifier: GPL-3.0-or-later
import ast
import copy
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

import yaml


class ConfigReloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        folder = root/'res/themes/Valid'
        folder.mkdir(parents=True)
        (folder/'theme.yaml').write_text('display:\n  DISPLAY_SIZE: 3.5"\n',encoding='utf-8')
        self.old_theme = {'old':True}
        self.env = {'MAIN_DIRECTORY':root,'CONFIG_DATA':{'config':{'THEME':'Old'}},'THEME_DATA':self.old_theme,
                    'THEME_DEFAULT':{'display':{'DISPLAY_ORIENTATION':'landscape'}},'theme_lock':threading.RLock(),
                    'logger':Mock(),'Path':Path,'yaml':yaml,'copy':copy,'sys':sys}
        source = Path(__file__).resolve().parents[2]/'library/config.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        functions = [n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ['load_yaml','copy_default','load_theme']]
        exec(compile(ast.Module(body=functions,type_ignores=[]),str(source),'exec'),self.env)
        self.stats = types.ModuleType('library.stats')
        self.stats.Custom = Mock()

    def test_successful_reload_updates_selection_and_caches(self):
        with patch.dict(sys.modules, {'library.stats':self.stats}):
            self.assertTrue(self.env['load_theme']('Valid'))
        self.assertEqual(self.env['CONFIG_DATA']['config']['THEME'],'Valid')
        self.assertEqual(self.env['THEME_DATA']['display']['DISPLAY_ORIENTATION'],'landscape')
        self.stats.Custom.clear_cache.assert_called_once()

    def test_failed_reload_keeps_previous_selection_and_theme(self):
        self.assertFalse(self.env['load_theme']('Missing'))
        self.assertEqual(self.env['CONFIG_DATA']['config']['THEME'],'Old')
        self.assertIs(self.env['THEME_DATA'],self.old_theme)

    def test_traversal_does_not_load_an_external_theme(self):
        self.assertFalse(self.env['load_theme']('../elsewhere'))
        self.assertEqual(self.env['CONFIG_DATA']['config']['THEME'],'Old')

    def test_yaml_syntax_error_is_transactional(self):
        file = self.env['MAIN_DIRECTORY']/'res/themes/Valid/theme.yaml'
        file.write_text('display: [',encoding='utf-8')
        self.assertFalse(self.env['load_theme']('Valid'))
        self.assertIs(self.env['THEME_DATA'],self.old_theme)

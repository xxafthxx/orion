"""hud_layout tool: emits the HUD event the page handles, refuses bad actions and a missing HUD."""
import unittest
from pathlib import Path
from unittest.mock import patch

from orion import config
from orion.hub import hub
from orion.tools import TOOLS, Ctx
from orion.tools.hud_layout import hud_layout

UI = Path(__file__).resolve().parents[1] / 'ui'


class HudLayoutTests(unittest.TestCase):
    def test_emits_event_for_each_action(self):
        with patch.object(hub, 'emit') as emit, patch.object(config, 'TEST', True):
            for action in ('full', 'panels', 'hide_left', 'show_left', 'hide_right', 'show_right', 'toggle'):
                out = hud_layout(Ctx('test'), action=action)
                emit.assert_called_with('hud_layout', action=action)
                self.assertTrue(out)

    def test_default_is_full_core(self):
        with patch.object(hub, 'emit') as emit, patch.object(config, 'TEST', True):
            self.assertIn('fills the window', hud_layout(Ctx('test')))
            emit.assert_called_with('hud_layout', action='full')

    def test_bad_action_and_missing_hud_raise(self):
        with patch.object(hub, 'emit') as emit:
            with patch.object(config, 'TEST', True), self.assertRaises(RuntimeError):
                hud_layout(Ctx('test'), action='explode')
            with patch.object(config, 'TEST', False), patch.object(hub, 'clients', set()),                     self.assertRaises(RuntimeError):
                hud_layout(Ctx('test'), action='full')
            emit.assert_not_called()

    def test_registered_and_ui_wired(self):
        self.assertIn('hud_layout', TOOLS)
        js = (UI / 'js' / 'app.js').read_text(encoding='utf-8')
        html = (UI / 'index.html').read_text(encoding='utf-8')
        self.assertIn('on.hud_layout', js)
        for id_ in ('toggle-left', 'toggle-right', 'full-core', 'id="dock"', 'col-left', 'col-right'):
            self.assertIn(id_, html)
        self.assertIn('<title>ORION</title>', html)


if __name__ == '__main__':
    unittest.main()

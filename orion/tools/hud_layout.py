"""Hide or show the HUD's side panels so the 3D core can fill the window (ui/js/app.js `hud_layout` handler)."""
from . import Ctx, tool
from .. import config
from ..hub import hub

_ACTIONS = {
    'full': 'Hid both side panels; the core now fills the window.',
    'panels': 'Both side panels are showing again.',
    'hide_left': 'Hid the left panels.',
    'show_left': 'The left panels are showing again.',
    'hide_right': 'Hid the right panels.',
    'show_right': 'The right panels are showing again.',
    'toggle': 'Toggled the side panels.',
    'coding_window': 'The Coding link window is open: it shows me and the coding engineer working, live.',
    'marketing_window': 'The Marketing studio window is open: the post calendar, drafts and previews. '
                        'Posts go out only after your own confirm.',
    'production_window': 'The Production window is open: it shows a week of posts being written and rendered.',
    'review_window': 'The Review window is open. Editing and approving posts is your click there.',
    'settings_window': 'The Settings window is open: microphone, voice, conversation timing, models, client '
                       'details and keys. Changes there are yours to make and save.',
    'close_windows': 'Closed the floating windows.',
    'floating_windows': 'The screen now uses floating windows around the core.',
    'classic_panels': 'The screen is back to the classic side panels.',
}


@tool('hud_layout',
      'Hide or show the side panels of my ORION screen so the core fills the window. Use for "full screen core", '
      '"hide the panels", "hide the side panels", "show the panels again", "hide the left panel", '
      '"bring back the right panel". action: full hides both, panels shows both, or hide_left, show_left, '
      'hide_right, show_right. Also opens the floating Coding link window that shows the live exchange between '
      'me and the coding engineer: "open the coding window", "show the coding link", "show me what Claude is '
      'doing" use coding_window. "open the marketing studio", "show the marketing window", "show me the post '
      'calendar" use marketing_window; "show the production window" or "show me the posts being made" uses '
      'production_window; "open the review window" or "let me approve posts" uses review_window. '
      '"open settings", "show the settings", "I want to change the microphone" use settings_window. '
      '"close the windows" uses close_windows. "floating windows" or "immersive '
      'screen" uses floating_windows; "classic panels" or "dock the panels" uses classic_panels. '
      'NOT for the mind map, memory galaxy or constellation: those are opened and closed with the mind_map tool.',
      {'action': {'type': 'string', 'enum': list(_ACTIONS), 'description': 'Default full.'}},
      [], label='screen layout')
def hud_layout(ctx: Ctx, action: str = 'full') -> str:
    action = (action or 'full').strip().lower()
    if action not in _ACTIONS:
        raise RuntimeError('Choose full, panels, hide_left, show_left, hide_right, show_right, coding_window, '
                           'marketing_window, settings_window or close_windows.')
    if not hub.clients and not config.TEST:
        raise RuntimeError('The HUD window is not open, so there are no panels to change.')
    ctx.progress('Arranging the screen')
    hub.emit('hud_layout', action=action)
    if action.endswith(('_window', '_windows', '_panels')):
        return _ACTIONS[action]
    return _ACTIONS[action] + ' The arrows at the screen edges, or the [ and ] keys, also hide and show them.'


# No SELFTEST call: outside test mode the tool needs a connected HUD; scripts/test_hud_layout.py covers it.

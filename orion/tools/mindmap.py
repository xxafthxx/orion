"""Show the second-brain graph inside the HUD's 3D core (ui/js/memorymap.js) and connect a read-only Obsidian vault."""
from pathlib import Path

from . import Ctx, tool
from .. import config, notegraph, store
from ..hub import hub


@tool('mind_map',
      'My mind map: ORION flies into its 3D core and it becomes my notes as a constellation of connected thoughts '
      '(memory galaxy, second brain, Obsidian graph). open / close / status. tidy = take out finished, outdated or '
      'repeated notes, deciding which yourself, never asking (they move to an archive, nothing is deleted); '
      'restore = put the last tidy back. Use for "show me the mind map", "close the mind map", "clear out the mind '
      'map", "remove the notes about the poodle" (tidy with topic), "put the removed notes back".',
      {'action': {'type': 'string', 'enum': ['open', 'close', 'status', 'tidy', 'restore'],
                  'description': 'Default open.'},
       'topic': {'type': 'string', 'description': 'tidy: only notes about this; empty = decide yourself.'},
       'vault_path': {'type': 'string', 'description': 'open: a full Obsidian vault path; omit to reuse it.'}},
      [], label='mind map')
def mind_map(ctx: Ctx, vault_path: str = '', action: str = 'open', topic: str = '') -> str:
    if action in ('tidy', 'restore'):
        return tidy_mind_map(ctx, topic=topic, action=action)
    if action not in ('open', 'close', 'status'):
        raise RuntimeError('Choose open, close or status for the mind map.')
    if action == 'close':
        if not hub.clients and not config.TEST:
            raise RuntimeError('The HUD window is not open, so there is no mind map to close.')
        hub.emit('mind_map', action='close')
        return 'Closed the mind map; the core has reformed.'
    ctx.progress('Reading note connections')
    if vault_path:
        graph = notegraph.read_graph(vault_path)
        store.kv_set('mind_map_vault', str(Path(vault_path).expanduser().resolve()))
    else:
        graph = notegraph.current_graph()
    if action == 'open':
        if not hub.clients and not config.TEST:
            raise RuntimeError('The HUD window is not open, so the mind map cannot be shown. Start the ORION window first.')
        hub.emit('mind_map', action='open')     # the HUD flies into its core; there is no separate window any more
    state = 'Example only; no Obsidian vault is connected.' if graph['demo'] else (
        f"Vault {graph['vault']}: {len(graph['nodes'])} notes and {len(graph['edges'])} connections.")
    navigation = sum(e.get('kind') == 'navigation' for e in graph['edges'])
    prefix = 'Mind map available inside the core' if action == 'status' else 'Showing the mind map inside the core'
    return (f'{prefix}. {state} '
            f"It also shows {len(graph.get('suggested_edges', []))} suggested relationships, separate from written "
            f'note links. {navigation} generated index links are hidden initially; the Index links button reveals them. '
            'Thoughts that connect gather into clusters, whatever folder they are in; each cluster has its own '
            'colour and its best connected thought glows orange. Written links are solid; '
            'suggestions are dashed, with their evidence shown when selected. Related thoughts toggles suggestions. '
            'Notes are glowing stars; drag to orbit, scroll to zoom, right-drag to pan, hover a star to '
            'read it and click it to focus its connections. Esc, the Return to core button or "close the mind map" '
            'goes back. ' + ('Tell me the full vault folder path to connect your own notes. ' if graph['demo'] else '')
            + ' '.join(graph['warnings'])).strip()


@tool('tidy_mind_map',
      'Clear out the mind map: take out notes that are finished, outdated or repeated. You decide which yourself, '
      'so never ask him which ones. Nothing is deleted: the notes move to an archive and action=restore puts the '
      'last tidy back. Use for "clear out the mind map", "remove the unused nodes", "tidy my second brain", '
      '"remove the notes about the poodle" (topic), "put the removed notes back" (restore).',
      {'topic': {'type': 'string', 'description': 'Only notes about this; empty = decide yourself.'},
       'action': {'type': 'string', 'enum': ['tidy', 'restore'], 'description': 'Default tidy.'}},
      [], label='tidy mind map', hidden=True)
def tidy_mind_map(ctx: Ctx, topic: str = '', action: str = 'tidy') -> str:
    from .. import notetidy
    from . import TOOLS
    root = notetidy.vault()
    if action == 'restore':
        back = notetidy.restore(root)
        if not back:
            return 'Nothing to put back: no tidy has removed notes that are still in the archive.'
        hub.emit('mind_map', action='refresh')
        return f"Put {len(back)} notes back into the mind map: {'; '.join(back)[:1500]}."
    ctx.progress('Reading the notes')
    notes = notetidy.own_notes(root)
    if not notes:
        return 'The mind map has no notes of mine to tidy. Notes you wrote yourself are never moved.'
    ctx.progress(f'Deciding which of {len(notes)} notes are finished or repeated')
    picks = notetidy.choose(notes, topic, ', '.join(t.label for t in TOOLS.values()))
    moved = notetidy.archive(root, picks, notes)
    left = len(notetidy.own_notes(root))
    if not moved:
        return (f"Nothing removed: none of the {len(notes)} notes " +
                (f"is about '{topic}'." if topic.strip() else 'looked finished, outdated or repeated.'))
    hub.emit('mind_map', action='refresh')
    listed = '; '.join(f"{m['title'][:70]} ({m['reason']})" for m in moved)
    return (f"Removed {len(moved)} of {len(notes)} notes from the mind map; {left} remain. Nothing was deleted: they "
            f"are in the archive and 'put the removed notes back' restores them. Removed: {listed}"[:5600])


SELFTEST = [('mind_map', {'action': 'status'})]

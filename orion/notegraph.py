"""Read-only, bounded Obsidian Markdown graph; never modify a vault or follow junctions."""
from __future__ import annotations

import os
import posixpath
import re
import stat
import math
from collections import Counter
from pathlib import Path
from urllib.parse import quote, unquote

from . import config, store

MAX_NOTES = 750
MAX_BYTES = 512_000
MAX_TOTAL = 16_000_000
MAX_ENTRIES = 20_000
MAX_LINKS = 10_000


def _note_content(path: str, text: str) -> tuple[str, str, list[str], bool]:
    """Separate ORION's generated navigation from the thought, without changing the vault."""
    folders = {'insight': 'Insights', 'project': 'Projects', 'plan': 'Plans'}
    hubs = {'ORION/Second Brain.md': '# Second Brain\n\n[[ORION/Insights/Index]]\n'
            '[[ORION/Projects/Index]]\n[[ORION/Plans/Index]]'}
    hubs.update({f'ORION/{folder}/Index.md': f'# {folder}\n\n[[ORION/Second Brain]]'
                 for folder in folders.values()})
    normalized = text.replace('\r\n', '\n').strip()
    for hub, expected in hubs.items():
        if path.casefold() == hub.casefold() and normalized == expected:
            return text, expected.splitlines()[0][2:], [], True

    title = Path(path).stem
    front = re.match(r'\A---\s*\n(.*?)\n---(?:\n|$)', normalized, re.S)
    if not front or not re.search(r'^orion_memory_id:\s*\d+\s*$', front[1], re.M):
        return text, title, [], False
    kind = re.search(r'^kind:\s*(insight|project|plan)\s*$', front[1], re.M)
    folder = folders[kind[1]] if kind else ''
    if not folder or posixpath.dirname(path).casefold() != f'ORION/{folder}'.casefold():
        return text, title, [], False

    body = normalized[front.end():].strip()
    footer = re.search(r'\n\n\[\[ORION/Second Brain\]\]\s*\u00b7\s*'
                       + re.escape(f'[[ORION/{folder}/Index]]') + r'\s*$', body)
    navigation = []
    if footer:
        navigation = ['ORION/Second Brain', f'ORION/{folder}/Index']
        body = body[:footer.start()].rstrip()
    heading = re.match(r'^#\s+(.+)', body)
    if heading:
        title = heading[1].strip()
    return body, title, navigation, False


def suggested_connections(notes: dict[str, str], explicit: set) -> list[dict]:
    """Conservative local suggestions, with evidence; never alter authored links or notes."""
    stop = set('this that with from have your about there their which would could should '
               'notes note ideas idea project projects the and for are was were been into'.split())
    tokens, tags = {}, {}
    for path, text in notes.items():
        text = re.sub(r'(?ms)^\s*(`{3,}|~{3,}).*?^\s*\1\s*$', '', text)
        text = re.sub(r'(?s)<!--.*?-->|%%.*?%%|`[^`]*`', '', text)
        tags[path] = set(re.findall(r'(?<![\w/])#([\w/-]+)', text.casefold()))
        front = re.match(r'\A---\s*\n(.*?)\n---', text, re.S)
        if front:
            match = re.search(r'^tags:\s*\[([^\]\n]*)\]', front[1], re.M)
            if match:
                tags[path].update(t.strip(" '\"").casefold() for t in match[1].split(',') if t.strip())
            text = text[front.end():]
        text = re.sub(r'https?://\S+|\[\[.*?\]\]', ' ', text)
        tokens[path] = set(re.findall(r'[^\W\d_]{4,}', text.casefold())) - stop
    frequency = Counter(word for words in tokens.values() for word in words)
    weights = {w: math.log(1 + len(notes) / count) for w, count in frequency.items()}
    candidates = []
    paths = sorted(notes)
    for i, a in enumerate(paths):
        for b in paths[i + 1:]:
            if (a, b) in explicit:
                continue
            common_tags = tags[a] & tags[b]
            common = tokens[a] & tokens[b]
            distinctive = {w for w in common if frequency[w] <= max(2, len(notes) * .35)}
            union = tokens[a] | tokens[b]
            score = sum(weights[w] for w in common) / max(1, sum(weights[w] for w in union))
            if not common_tags and not (len(distinctive) >= 3 and score >= .28):
                continue
            reason = ('Shared tags: ' + ', '.join(sorted(common_tags)[:3]) if common_tags else
                      'Shared terms: ' + ', '.join(sorted(distinctive, key=lambda w: (-weights[w], w))[:4]))
            candidates.append((min(1, score + (.5 if common_tags else 0)), a, b, reason))
    degree, result = Counter(), []
    for score, a, b, reason in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
        if degree[a] >= 3 or degree[b] >= 3:
            continue
        result.append({'source': a, 'target': b, 'kind': 'suggested', 'score': round(score, 3), 'reason': reason})
        degree[a] += 1
        degree[b] += 1
    return result


def vault_path() -> str:
    if config.TEST or Path(store.DB_PATH).resolve() != config.DB_PATH.resolve():
        from . import obsidian
        selected = store.kv_get('mind_map_vault')
        return selected or (str(obsidian.vault_path()) if obsidian.vault_path().is_dir() else '')
    return store.kv_get('mind_map_vault') or config.get('mind_map.vault', '') or config.get('obsidian.vault', '')


def _safe(path: Path, root: Path) -> bool:
    try:
        return (not path.is_symlink()
                and not (getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                and path.resolve().is_relative_to(root))
    except OSError:
        return False


def read_graph(folder: str) -> dict:
    raw = Path(folder).expanduser()
    if not raw.is_absolute() or not raw.is_dir():
        raise RuntimeError('Give the full path to an existing Obsidian vault folder.')
    root = raw.resolve()
    notes, warnings = {}, []
    total = entries = 0
    stopped = False
    for directory, dirs, files in os.walk(root, followlinks=False,
                                         onerror=lambda exc: warnings.append('Could not read part of the vault.')):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and _safe(Path(directory) / d, root))
        entries += len(dirs) + len(files)
        if entries > MAX_ENTRIES:
            warnings.append('Folder scan limit reached; choose a smaller vault.')
            break
        for name in sorted(files):
            path = Path(directory) / name
            if name.startswith('.') or path.suffix.lower() != '.md' or not _safe(path, root):
                continue
            if len(notes) >= MAX_NOTES or total >= MAX_TOTAL:
                stopped = True
                break
            try:
                with path.open('rb') as stream:
                    data = stream.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    warnings.append('Skipped an oversized note.')
                    continue
                total += len(data)
                if total > MAX_TOTAL:
                    stopped = True
                    break
                notes[path.relative_to(root).as_posix()] = data.decode('utf-8-sig')
            except (OSError, UnicodeError):
                warnings.append('Skipped an unreadable or non-UTF-8 note.')
        if stopped:
            warnings.append('Graph size limit reached; only part of the vault is shown.')
            break
    ids = {p.casefold(): p for p in notes}
    stems = {}
    for p in notes:
        stems.setdefault(Path(p).stem.casefold(), []).append(p)
    details = {p: _note_content(p, content) for p, content in notes.items()}
    edges, navigation_edges, authored_edges = set(), set(), set()
    unresolved = 0
    for source, (content, _, navigation, is_hub) in details.items():
        # Code examples and comments are not note connections.
        content = re.sub(r'(?ms)^\s*(`{3,}|~{3,}).*?^\s*\1\s*$', '', content)
        content = re.sub(r'(?s)<!--.*?-->|%%.*?%%|`[^`]*`', '', content)
        targets = [(m, False, is_hub) for m in re.findall(r'\[\[([^\]\n]+)\]\]', content)]
        targets += [(m, True, is_hub) for m in re.findall(r'(?<!!)\[[^\]\n]*\]\(<?([^\s)>]+)>?\)', content)]
        targets += [(m, False, True) for m in navigation]
        for target, markdown, is_navigation in targets:
            target = unquote(target.split('|', 1)[0].split('#', 1)[0]).strip().replace('\\', '/')
            if not target or ':' in target or target.startswith('/'):
                continue
            if Path(target).suffix and Path(target).suffix.lower() != '.md':
                continue
            target = target if target.lower().endswith('.md') else target + '.md'
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(source), target))
            candidates = [relative, target] if markdown or target.startswith('.') else [target, relative]
            found = next((ids[c.casefold()] for c in candidates if c.casefold() in ids), None)
            if not found and '/' not in target:
                matches = stems.get(Path(target).stem.casefold(), [])
                if len(matches) == 1:
                    found = matches[0]
            if not found:
                unresolved += 1
            elif found != source:
                edge = tuple(sorted((source, found)))
                if edge in edges or len(edges) < MAX_LINKS:
                    edges.add(edge)
                    (navigation_edges if is_navigation else authored_edges).add(edge)
                else:
                    warnings.append('Connection limit reached; some links are omitted.')
    navigation_edges.difference_update(authored_edges)
    return {'vault': root.name, 'demo': False,
            'nodes': [{'id': p, 'title': details[p][1], 'folder': posixpath.dirname(p) or 'Notes',
                       'preview': details[p][0][:1600], 'uri': 'obsidian://open?path=' + quote(str(root / p), safe=''),
                       **({'navigation': True} if details[p][3] else {})}
                      for p, text in notes.items()],
            'edges': [{'source': a, 'target': b,
                       **({'kind': 'navigation'} if (a, b) in navigation_edges else {})}
                      for a, b in sorted(edges)],
            'suggested_edges': suggested_connections({p: d[0] for p, d in details.items() if not d[3]}, edges),
            'warnings': list(dict.fromkeys(warnings)), 'unresolved': unresolved}


def demo_graph() -> dict:
    titles = ['Second brain', 'Ideas', 'Projects', 'Learning', 'Daily notes', 'Creative work',
              'Reading', 'Habits', 'Design', 'Research', 'Reflections', 'Goals']
    return {'vault': 'Example constellation', 'demo': True,
            'nodes': [{'id': str(i), 'title': t, 'folder': ['Ideas', 'Projects', 'Learning'][i % 3],
                       'preview': 'Example note. Connect your own vault to explore your real notes.', 'uri': ''}
                      for i, t in enumerate(titles)],
            'edges': [{'source': str(a), 'target': str(b)} for a, b in
                      [(0, 1), (0, 2), (0, 3), (0, 4), (1, 5), (3, 6), (4, 7), (5, 8),
                       (6, 9), (4, 10), (2, 11), (8, 2), (9, 1), (7, 11)]],
            'warnings': [], 'unresolved': 0}


def current_graph() -> dict:
    folder = vault_path()
    return read_graph(folder) if folder else demo_graph()

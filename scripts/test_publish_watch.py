"""publish_watch: ORION mirrors the Marketing Agent's publishing steps from the agent's own log, read-only."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orion import scheduler
from orion.tools import marketing

SCHEMA = """
CREATE TABLE posts (id INTEGER PRIMARY KEY, brand TEXT, channel TEXT, kind TEXT, topic TEXT, text TEXT, hashtags TEXT,
  link TEXT, image_path TEXT, status TEXT, scheduled_at TEXT, posted_at TEXT, post_url TEXT, error TEXT, screenshot TEXT,
  angle TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER, ts TEXT, level TEXT, message TEXT);
"""


class PublishWatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'data' / 'screenshots').mkdir(parents=True)
        self.db = sqlite3.connect(self.root / 'data' / 'agent.db')
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT INTO posts (id, brand, channel, kind, topic, text, status, scheduled_at) VALUES "
                        "(7, 'siteaudit', 'facebook_page', 'tip', 'Tap targets', 'Body', 'scheduled', '2026-11-23T10:00:00+00:00')")
        self.log(7, 'info', 'Approved -> scheduled')
        self.patch = patch.object(marketing, 'mk_path', return_value=self.root)
        self.patch.start()
        self.state = {}
        self.assertEqual(marketing.publish_watch(self.state), [], 'the first call only takes a bearing')

    def tearDown(self):
        self.patch.stop()
        self.db.close()
        self.tmp.cleanup()

    def log(self, post_id, level, message):
        self.db.execute("INSERT INTO events (post_id, ts, level, message) VALUES (?, '2026-11-23T10:00:05+00:00', ?, ?)",
                        (post_id, level, message))
        self.db.commit()

    def status(self, value, **more):
        sets = ', '.join(f'{k}=?' for k in ('status', *more))
        self.db.execute(f'UPDATE posts SET {sets} WHERE id=7', (value, *more.values()))
        self.db.commit()

    def stages(self):
        return [(i['post']['id'], i['stage']) for i in marketing.publish_watch(self.state)]

    def test_full_run_is_reported_once_per_step(self):
        self.assertEqual(self.stages(), [], 'nothing moved')
        self.log(7, 'info', 'Edited')
        self.assertEqual(self.stages(), [], 'an edit is not publishing')
        self.log(7, 'info', 'Post now requested')
        self.assertEqual(self.stages(), [(7, 'queued')])
        self.status('posting')
        self.assertEqual(self.stages(), [(7, 'posting')])
        self.assertEqual(self.stages(), [], 'a step is not repeated while nothing changes')
        shot = self.root / 'data' / 'screenshots' / 'post7.png'
        shot.write_bytes(b'png')
        self.status('posted', posted_at='2026-11-23T10:01:00+00:00', post_url='https://example.com/p', screenshot=str(shot))
        self.log(7, 'info', f'Posted. [screenshot: {shot}]')
        items = marketing.publish_watch(self.state)
        self.assertEqual([(i['post']['id'], i['stage'], i['has_shot'], i['channel']) for i in items],
                         [(7, 'posted', True, 'facebook_page')])
        self.assertEqual(items[0]['events'][-1]['text'], 'Posted.', 'file paths stay out of the event text')
        self.assertEqual(items[0]['post']['post_url'], 'https://example.com/p')
        self.assertEqual(scheduler.publish_lines(items[0]), 'The tip post is live on facebook page.')
        self.assertEqual(self.stages(), [])

    def test_failure_and_screenshot_guard(self):
        self.status('posting')
        self.assertEqual(self.stages(), [(7, 'posting')])
        outside = self.root / 'secret.png'
        outside.write_bytes(b'png')
        self.status('failed', error='Checkpoint: log in again', screenshot=str(outside))
        items = marketing.publish_watch(self.state)
        self.assertEqual([(i['stage'], i['has_shot']) for i in items], [('failed', False)])
        self.assertIsNone(marketing.shot_file(7), 'only files in the agent screenshots folder are served')
        self.assertIn('did not go out: Checkpoint', scheduler.publish_lines(items[0]))
        self.assertEqual(scheduler.publish_lines({**items[0], 'stage': 'posting'}), '')


if __name__ == '__main__':
    unittest.main()

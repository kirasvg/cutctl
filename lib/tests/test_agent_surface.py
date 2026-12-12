"""0.2.0 agent surface: core/pack tool lists, repair payloads, dash-safe arguments, timeouts, locks."""
import json
import tempfile
import unittest
from pathlib import Path

from .. import cli, fsutil, mcp, operation_registry as R


def batch(*ops):
    return {'schema': R.VERSION, 'base_revision': 'sha256:' + '0' * 64, 'ops': list(ops)}


class AgentSurfaceTests(unittest.TestCase):
    def test_core_and_packs(self):
        self.assertEqual(mcp.selection(), list(mcp.CORE))
        self.assertLessEqual(len(mcp.CORE), 15)
        listed = {short for pack in mcp.PACKS.values() for short in pack} | set(mcp.CORE)
        self.assertEqual(listed, {name[len(mcp.LEGACY_PREFIX):] for name in mcp.TOOLS}, 'every tool belongs to core or a pack')
        self.assertIn('multicam_sync', mcp.selection(packs=['multicam']))
        with self.assertRaisesRegex(ValueError, 'unknown tool pack'):
            mcp.selection(packs=['nope'])
        size = len(json.dumps(mcp._listed_tools(confined=False, full=False)))
        self.assertLess(size, 12000, size)
        for old in ('zoetro_check', 'studio_check', mcp.PRIMARY_PREFIX + 'check'):
            self.assertEqual(mcp._registry_name(old), 'studio_check')

    def test_repair_payloads(self):
        found = R._repair(batch({'op': 'text_edit', 'target': 'layer_1', 'changes': {'font': 'Arial'}}))
        self.assertEqual(found['error_path'], 'ops[0].changes.font')
        self.assertIn('inter', found['allowed'])
        self.assertEqual(found['example_fix'], {'op': 'text_edit', 'target': 'layer_1', 'changes': {'font': 'inter'}})
        found = R._repair(batch({'op': 'grade_edt', 'target': 'g', 'changes': {'exposure': 1.1}}))
        self.assertEqual((found['error_path'], found['did_you_mean']), ('ops[0].op', 'grade_edit'))
        self.assertEqual(found['example_fix']['op'], 'grade_edit')
        found = R._repair(batch({'op': 'set', 'target': 'g', 'field': 'exposure', 'value': 9}))
        self.assertEqual((found['error_path'], found['example_fix']['value']), ('ops[0].value', 4))
        self.assertIsNone(R._repair(batch({'op': 'set', 'target': 'g', 'field': 'exposure', 'value': 1.2})))
        with self.assertRaises(R.Invalid) as caught:
            R.stage({'shots': []}, batch({'op': 'sett', 'target': 'x'}), {}, [])
        self.assertEqual(caught.exception.repair['error_path'], 'ops[0].op')

    def test_dash_text_reaches_the_cli_intact(self):
        parser = cli.build_parser()
        say = parser.parse_args(mcp._args('studio_say', {'edit': 'e.json', 'text': '- fixed the peak', 'ask': True}))
        self.assertEqual((say.edit, say.text, say.ask), ('e.json', '- fixed the peak', True))
        notes = parser.parse_args(mcp._args('studio_notes', {'edit': 'e.json', 'resolve': 2, 'reply': '-- lowered gain'}))
        self.assertEqual(notes.reply, '-- lowered gain')
        render = parser.parse_args(mcp._args('studio_render', {'edit': 'e.json', 'out': 'o.mp4', 'note': '-3 dB music'}))
        self.assertEqual(render.note, '-3 dB music')
        sounds = parser.parse_args(mcp._args('studio_sounds', {'query': '-hit'}))
        self.assertEqual(sounds.query, '-hit')

    def test_scopes_arguments(self):
        self.assertEqual(mcp._args('studio_scopes', {'file': 'a.mp4', 'out': 'o'})[-2:], ['--', 'a.mp4'])
        with self.assertRaisesRegex(ValueError, 'scopes requires file and out'):
            mcp._args('studio_scopes', {'file': 'a.mp4'})

    def test_timeout_returns_structured_error(self):
        saved = mcp.TIMEOUT
        try:
            mcp.TIMEOUT = 0.001
            text, is_error = mcp.call('cutctl_catalog', {})
        finally:
            mcp.TIMEOUT = saved
        data = json.loads(text)
        self.assertTrue(is_error)
        self.assertEqual(data['status'], 'timeout')
        self.assertIn('job_start', data['message'])

    def test_portable_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'x.lock'
            with open(path, 'a') as first, open(path, 'a') as second:
                fsutil.lock(first)
                with self.assertRaises(BlockingIOError):
                    fsutil.lock(second, blocking=False)
                fsutil.unlock(first)
                fsutil.lock(second, blocking=False)
                fsutil.unlock(second)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(AgentSurfaceTests).run(result)
    return check('agent surface: core tools, repair payloads, dash-safe args, timeouts, portable locks',
                 result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)

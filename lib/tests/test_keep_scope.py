"""KEEP notes protect their shots, not the whole edit: visual edits elsewhere go through."""
import json
import unittest
from pathlib import Path

from .. import notes, ops, scratch, diagnostics as D, operation_registry as R


def document():
    shot = lambda sid, name, text, grade: {
        'id': sid, 'name': name, 'frames': 25, 'background': {'color': '#123456'},
        'layers': [{'id': text, 'type': 'text', 'text': 'HI', 'font': 'inter', 'fit': .5, 'color': '#ffffff'}],
        'fx': [{'id': grade, 'type': 'grade', 'exposure': 1.1}]}
    return {'canvas': {'width': 160, 'height': 90, 'fps': 25}, 'profile': 'neutral',
            'shots': [shot('shot_a', 'one', 'text_a', 'grade_a'), shot('shot_b', 'two', 'text_b', 'grade_b'),
                      shot('shot_c', 'three', 'text_c', 'grade_c')]}


class KeepScopeTests(scratch.TestCase):
    def setUp(self):
        self.tmp = scratch.TemporaryDirectory(prefix='studio-keep-')
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / 'edit.json'
        self.path.write_text(json.dumps(document(), indent=1) + '\n')
        self.raw = self.path.read_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def revision(self, version=1, shots=True):
        """A completed render on disk with its sidecar, as `render` records it."""
        video = self.root / ('edit_v%04d.mp4' % version)
        video.write_bytes(b'not decoded by these tests')
        if shots:
            side = {'shots': [{'id': 'shot_a', 'name': 'one', 'start': 0, 'frames': 25},
                              {'id': 'shot_b', 'name': 'two', 'start': 25, 'frames': 25},
                              {'id': 'shot_c', 'name': 'three', 'start': 50, 'frames': 25}]}
            Path(str(video) + '.studio.json').write_text(json.dumps(side))
        index = self.path.with_name('.' + self.path.name + '.revisions.json')
        index.write_text(json.dumps([{'version': version, 'file': str(video), 'status': 'complete'}]))

    def feedback(self, *items, asks=()):
        store, _ = notes.paths(self.path)
        store.write_text(json.dumps({'schema': notes.SCHEMA, 'notes': list(items), 'asks': list(asks)}))

    def keep(self, note_id, frames, shot_id='shot_a', revision=1):
        anchor = {'shot_id': shot_id, 'shot': shot_id, 'shot_frames': [0, frames[1] - frames[0]]} if shot_id else None
        return {'id': note_id, 'status': 'open', 'intent': 'keep', 'text': 'love this',
                'frames': list(frames), 'revision': revision, 'anchor': anchor}

    def batch(self, *items):
        return {'schema': R.VERSION, 'base_revision': D.digest(self.path.read_bytes()), 'ops': list(items)}

    def refused(self, batch, code='feedback.keep'):
        with self.assertRaises(ops.Refused) as caught:
            ops.apply(self.path, batch)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.path.read_bytes(), self.raw)
        return str(caught.exception)

    def test_visual_edit_outside_the_kept_shot_goes_through(self):
        self.revision()
        self.feedback(self.keep(7, (2, 20)))
        receipt = ops.apply(self.path, self.batch({'op': 'text_edit', 'target': 'text_b', 'changes': {'text': 'NEW'}},
                                                  {'op': 'grade_edit', 'target': 'grade_c', 'changes': {'exposure': 1.3}}))
        self.assertEqual({c['affected_shot'] for c in receipt['changes']}, {'shot_b', 'shot_c'})
        doc = json.loads(self.path.read_text())
        self.assertEqual(doc['shots'][1]['layers'][0]['text'], 'NEW')
        self.assertEqual(doc['shots'][0], document()['shots'][0], 'the kept shot is untouched')

    def test_edit_inside_the_kept_shot_is_refused_and_names_the_note(self):
        self.revision()
        self.feedback(self.keep(7, (2, 20)))
        message = self.refused(self.batch({'op': 'set', 'target': 'text_a', 'field': 'text', 'value': 'NO'}))
        self.assertIn('#7', message)
        self.assertIn('shot_a', message)

    def test_one_protected_change_refuses_the_whole_batch(self):
        self.revision()
        self.feedback(self.keep(7, (2, 20)))
        self.refused(self.batch({'op': 'text_edit', 'target': 'text_b', 'changes': {'text': 'OK'}},
                                {'op': 'grade_edit', 'target': 'grade_a', 'changes': {'exposure': 1.3}}))

    def test_keep_spanning_two_shots_protects_both(self):
        self.revision()
        self.feedback(self.keep(8, (20, 30)))
        self.refused(self.batch({'op': 'text_edit', 'target': 'text_b', 'changes': {'text': 'NO'}}))
        ops.apply(self.path, self.batch({'op': 'text_edit', 'target': 'text_c', 'changes': {'text': 'OK'}}))

    def test_unplaceable_keep_blocks_everything(self):
        # Legacy note without a shot anchor.
        self.revision()
        self.feedback(self.keep(9, (2, 20), shot_id=None))
        self.refused(self.batch({'op': 'text_edit', 'target': 'text_c', 'changes': {'text': 'NO'}}))
        # Anchored note whose revision sidecar is gone.
        self.revision(version=2, shots=False)
        self.feedback(self.keep(10, (2, 20), revision=2))
        self.refused(self.batch({'op': 'text_edit', 'target': 'text_c', 'changes': {'text': 'NO'}}))

    def test_timing_audio_and_global_changes_stay_blocked(self):
        self.revision()
        self.feedback(self.keep(7, (2, 20)))
        protected = {'shot_a'}
        for change in ({'op': 'trim', 'temporal': True, 'affected_shot': 'shot_c'},
                       {'op': 'audio_clip_edit', 'temporal': True, 'affected_shot': None},
                       {'op': 'set', 'affected_shot': None}):
            with self.subTest(change=change['op']):
                with self.assertRaises(ops.Refused) as caught:
                    ops.check_keep_scope([self.keep(7, (2, 20))], protected, [change])
                self.assertEqual(caught.exception.code, 'feedback.keep')

    def test_questions_and_undo_stay_conservative(self):
        self.revision()
        self.feedback(self.keep(7, (2, 20)), asks=[{'id': 1, 'text': 'which take?', 'answer': None}])
        self.refused(self.batch({'op': 'text_edit', 'target': 'text_c', 'changes': {'text': 'NO'}}), 'feedback.question')
        self.feedback()
        ops.apply(self.path, self.batch({'op': 'text_edit', 'target': 'text_c', 'changes': {'text': 'NEW'}}))
        edited = self.path.read_bytes()
        self.feedback(self.keep(7, (2, 20)))
        with self.assertRaises(ops.Refused) as caught:
            ops.undo(self.path, D.digest(edited))
        self.assertEqual(caught.exception.code, 'feedback.keep')
        self.assertEqual(self.path.read_bytes(), edited)

    def test_resolved_keep_no_longer_protects(self):
        self.revision()
        note = dict(self.keep(7, (2, 20)), status='resolved')
        self.feedback(note)
        ops.apply(self.path, self.batch({'op': 'text_edit', 'target': 'text_a', 'changes': {'text': 'NEW'}}))


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(KeepScopeTests).run(result)
    return check('KEEP scope: visual edits outside kept shots, refusals inside, timing/audio/undo conservative',
                 result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)

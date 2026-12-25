"""Scored shorts: sentence grouping, measured speech edges and pauses, pick validation, ranking,
and a scored shortlist flowing into select."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from .. import media
from .. import fsutil, runtime, scratch, shorts

# Speech-like tone bursts with known silences between them (seconds).
BURSTS = [(1.0, 3.0), (3.8, 6.0), (7.0, 10.0), (10.9, 14.0), (15.0, 18.5), (19.5, 22.0)]
TEXT = ['Hello and welcome.', 'Nobody tells you this.', 'Your first product will fail.',
        'Mine sold four shirts.', 'Then we listened.', 'Thanks for watching.']


def picks_doc():
    good = {'from': 's2', 'to': 's5', 'hook_line': 'Nobody tells you this',
            'scores': {'hook': 5, 'coherence': 4, 'payoff': 4, 'value': 4, 'emotion': 3}, 'why': 'Claim, proof, turn.'}
    weaker = dict(good, **{'from': 's3', 'to': 's5', 'hook_line': 'Your first product will fail',
                           'scores': {'hook': 3, 'coherence': 3, 'payoff': 3, 'value': 3, 'emotion': 2}})
    invented = dict(good, hook_line='This changed my life')
    too_long = dict(good, **{'from': 's1', 'to': 's6', 'hook_line': 'Hello and welcome'})
    bad_scores = dict(good, scores={'hook': 9})
    return [weaker, good, invented, too_long, bad_scores]


class ScoredShortsTests(scratch.TestCase):
    def test_sentence_grouping(self):
        segs = [{'start_s': 0, 'end_s': .4, 'text': 'Nobody'}, {'start_s': .4, 'end_s': .8, 'text': 'tells'},
                {'start_s': .8, 'end_s': 1.2, 'text': 'you.'}, {'start_s': 1.3, 'end_s': 1.8, 'text': 'मैंने'},
                {'start_s': 1.8, 'end_s': 2.2, 'text': 'शुरू किया।'}, {'start_s': 2.3, 'end_s': 2.6, 'text': 'and'},
                {'start_s': 3.6, 'end_s': 4.0, 'text': 'then'}]
        got = shorts._split_sentences(segs)
        self.assertEqual([g['text'] for g in got], ['Nobody tells you.', 'मैंने शुरू किया।', 'and', 'then'])

    def test_word_snap_never_inverts_a_word(self):
        import numpy as np
        from .. import transcribe
        sr = 16000
        x = np.zeros(sr * 3, np.float32)
        for a, b in ((.50, .60), (.95, 1.6)):       # "a" then a longer word after a short pause
            i, j = int(a * sr), int(b * sr)
            x[i:j] = .3 * np.sin(np.arange(j - i) * .2)
        words = [{'start_s': .40, 'end_s': .62, 'text': 'a', 'confidence': 1.},
                 {'start_s': .62, 'end_s': .70, 'text': 'little,', 'confidence': 1.},   # DTW put it in the pause
                 {'start_s': .70, 'end_s': 1.6, 'text': 'bit', 'confidence': 1.}]
        out = transcribe._snap(words, x)
        self.assertTrue(all(w['end_s'] >= w['start_s'] for w in out), out)
        self.assertTrue(all(b['start_s'] > a['start_s'] for a, b in zip(out, out[1:])), out)
        self.assertEqual(out[1]['text'], 'little')

    def test_scored_shortlist_snaps_validates_ranks_and_selects(self):
        with scratch.TemporaryDirectory(prefix='studio-shorts-scored-') as temp:
            root = Path(temp)
            source = root / 'talk.mp4'
            expr = '+'.join('0.4*sin(2*PI*220*t)*between(t,%g,%g)' % b for b in BURSTS)
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x96:rate=25:duration=24',
                            '-f', 'lavfi', '-i', "aevalsrc='%s':s=48000:d=24" % expr, '-c:v', 'libx264',
                            '-pix_fmt', 'yuv420p', *media.aac(), '-b:a', '192k', '-shortest', str(source)],
                           timeout=60, check=True)
            # Transcript times are deliberately sloppy (whisper's contiguous boundaries).
            segs = [{'start_s': max(0, a - .2), 'end_s': b + .25, 'text': t, 'confidence': .9}
                    for (a, b), t in zip(BURSTS, TEXT)]
            transcript = root / 'transcript.json'
            transcript.write_text(json.dumps({'time_base': 'decoded_audio_local', 'segments': segs,
                                              'source': {'sha256': fsutil.sha256_file(source), 'audio_start_s': None}}))
            env = dict(os.environ, STUDIO_CACHE_DIR=str(root / 'cache'))
            studio = runtime.command() + ['--workspace', temp]

            def cli(*args, success=True):
                got = subprocess.run(studio + list(map(str, args)), env=env, text=True, capture_output=True, timeout=120)
                self.assertEqual(got.returncode == 0, success, got.stdout + got.stderr)
                return json.loads(got.stdout)

            sentences = root / 'sentences.json'
            report = cli('shorts', 'sentences', source, '--transcript', transcript, '--out', sentences)
            rows = report['sentences']
            self.assertEqual([r['id'] for r in rows], ['s1', 's2', 's3', 's4', 's5', 's6'])
            for row, (a, b) in zip(rows, BURSTS):
                self.assertAlmostEqual(row['start_s'], a, delta=.05)   # snapped onto the burst, not the sloppy text
                self.assertAlmostEqual(row['end_s'], b, delta=.05)
            self.assertAlmostEqual(rows[1]['pause_before_s'], .8, delta=.05)
            self.assertAlmostEqual(rows[2]['pause_after_s'], .9, delta=.05)
            self.assertEqual(set(report['rubric']), set(shorts.RUBRIC))

            picks = root / 'picks.json'
            picks.write_text(json.dumps(picks_doc()))
            shortlist = root / 'shortlist.json'
            scored = cli('shorts', 'score', source, '--transcript', transcript, '--sentences', sentences,
                         '--picks', picks, '--min', 5, '--max', 18, '--out', shortlist)
            self.assertEqual([c['id'] for c in scored['candidates']], ['pick-2', 'pick-1'])   # ranked by total
            best = scored['candidates'][0]
            self.assertEqual(best['total'], round(100 * (.3 * 1 + .2 * .75 + .2 * .75 + .15 * .75 + .15 * .5)))
            lo, hi = best['source_frames']
            self.assertTrue(3.4 <= lo / 25 < 3.8, lo)    # starts inside the pause before s2, never before s1 ends
            self.assertTrue(18.5 < hi / 25 <= 19.0, hi)  # ends inside the pause after s5
            reasons = ' '.join(r['reason'] for r in scored['refused'])
            self.assertIn('hook_line', reasons)
            self.assertIn('keep it within', reasons)
            self.assertIn('scores needs', reasons)
            self.assertEqual(len(scored['refused']), 3)

            draft = root / 'draft'
            chosen = cli('shorts', 'select', source, '--transcript', transcript, '--proposals', shortlist,
                         '--id', best['id'], '--out', draft)
            edit = json.loads((draft / 'short.edit.json').read_text())
            self.assertEqual(edit['shots'][0]['in_s'], lo / 25)
            self.assertEqual(edit['shots'][0]['frames'], hi - lo)
            self.assertEqual(chosen['candidate'], best)

            changed = picks_doc()
            changed[1]['scores']['hook'] = 1
            picks.write_text(json.dumps(changed))
            refused = cli('shorts', 'select', source, '--transcript', transcript, '--proposals', shortlist,
                          '--id', best['id'], '--out', root / 'stale', success=False)
            self.assertIn('changed', refused['message'])
            self.assertFalse((root / 'stale').exists())


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ScoredShortsTests).run(result)
    return check('scored shorts: sentences snapped to speech, picks validated and ranked, selection pinned',
                 result.wasSuccessful(), '; '.join(t for _, t in result.failures + result.errors)
                 or '%d tests passed' % result.testsRun)


if __name__ == '__main__':
    unittest.main()

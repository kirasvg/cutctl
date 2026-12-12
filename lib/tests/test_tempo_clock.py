"""Independent arithmetic proof for the not-yet-enabled tempo clock."""
from fractions import Fraction as F
import json
import math
import unittest
from .. import tempo


class TempoTests(unittest.TestCase):
    def setUp(self):
        self.steps = [{'beat': 0, 'bpm': 120}, {'beat': 4, 'bpm': 60}, {'beat': 10, 'bpm': 150}]
        self.clock = tempo.TempoMap(self.steps)

    def test_piecewise_oracle_inverse_and_boundary_ownership(self):
        for i in range(1001):
            b = F(i, 20)
            expected = b / 2 if b < 4 else 2 + (b - 4) if b < 10 else 8 + (b - 10) * F(2, 5)
            self.assertEqual(self.clock.seconds_at_beat(b), expected)
            self.assertEqual(self.clock.beat_at_seconds(expected), b)
        for b, seconds, bpm in ((0, 0, 120), (4, 2, 60), (10, 8, 150)):
            self.assertEqual(self.clock.seconds_at_beat(b), seconds)
            self.assertEqual(self.clock.beat_at_seconds(seconds), b)
            self.assertEqual(self.clock.bpm_at_beat(b), bpm)
        epsilon = F(1, 10**12)
        for b, before, after in ((4, 120, 60), (10, 60, 150)):
            self.assertEqual(self.clock.bpm_at_beat(b - epsilon), before)
            self.assertEqual(self.clock.bpm_at_beat(b + epsilon), after)
            for query in (self.clock.seconds_at_beat(b) - epsilon, self.clock.seconds_at_beat(b) + epsilon):
                self.assertEqual(self.clock.seconds_at_beat(self.clock.beat_at_seconds(query)), query)
        self.steps[1]['bpm'] = 1
        self.assertEqual(self.clock.seconds_at_beat(6), 4)  # copied, never aliases caller dictionaries

    def test_decimal_numbers_and_constant_fixtures(self):
        clock = tempo.TempoMap([{'beat': 0, 'bpm': 123.45}, {'beat': 1.1, 'bpm': 100.1}])
        boundary = F(11, 10) * 60 / F(12345, 100)
        self.assertEqual(clock.seconds_at_beat(1.1), boundary)
        self.assertEqual(clock.seconds_at_beat(2.2), boundary + F(11, 10) * 60 / F(1001, 10))
        for bpm, fps in ((120, 24), (150, 25), (180, 30)):
            clock = tempo.TempoMap.constant(bpm)
            for beat in range(100):
                self.assertEqual(clock.frame_at_beat(beat, fps), int(round(beat * fps * 60. / bpm)))
        self.assertEqual(tempo.health()['status'], 'fixture-clock-pass')

    def test_half_even_cumulative_boundaries_long_drift_and_frame_inverse(self):
        clock = tempo.TempoMap.constant(120)
        self.assertEqual([clock.frame_at_beat(i, 25) for i in range(5)], [0, 12, 25, 38, 50])
        self.assertEqual([clock.frames_between(i, i + 1, 25) for i in range(4)], [12, 13, 13, 12])
        # Independent high-resolution summation oracle over 10,000 nonintegral-frame spans.
        fps = F(30000, 1001)
        total = sum(self.clock.frames_between(F(i, 3), F(i + 1, 3), fps) for i in range(10000))
        exact = (F(10000, 3) - 10) * F(2, 5) + 8
        expected = round(exact * fps)
        self.assertEqual(total, expected)
        self.assertLessEqual(abs(F(total) - exact * fps), F(1, 2))
        for frame in range(0, 10000, 37):
            beat = self.clock.beat_at_frame(frame, fps)
            self.assertEqual(self.clock.frame_at_beat(beat, fps), frame)
        self.assertEqual(self.clock.frames_between(2, 2, 25), 0)

    def test_strict_map_and_query_refusals(self):
        bad = [[], {}, [{'beat': 1, 'bpm': 120}], [{'beat': 0, 'bpm': 0}],
               [{'beat': 0, 'bpm': -1}], [{'beat': 0, 'bpm': True}], [{'beat': False, 'bpm': 120}],
               [{'beat': 0, 'bpm': '120'}], [{'beat': 0, 'bpm': math.inf}], [{'beat': 0, 'bpm': math.nan}],
               [{'beat': 0, 'bpm': 120, 'ramp': True}], [{'beat': 0, 'bpm': 120}, {'beat': 0, 'bpm': 60}],
               [{'beat': 0, 'bpm': 120}, {'beat': -1, 'bpm': 60}],
               [{'beat': 0, 'bpm': 120}, {'beat': 2, 'bpm': 60}, {'beat': 1, 'bpm': 90}],
               [{'beat': i, 'bpm': 120} for i in range(257)]]
        for rows in bad:
            with self.assertRaises(ValueError, msg=repr(rows)):
                tempo.TempoMap(rows)
        for bad_number in (-1, math.inf, math.nan, True, '1', None):
            for fn in (self.clock.seconds_at_beat, self.clock.beat_at_seconds, self.clock.bpm_at_beat):
                with self.assertRaises(ValueError):
                    fn(bad_number)
        for bad_fps in (0, -1, True, math.nan, '25'):
            with self.assertRaises(ValueError):
                self.clock.frame_at_beat(1, bad_fps)
        for frame in (-1, 1.5, True):
            with self.assertRaises(ValueError):
                self.clock.beat_at_frame(frame, 25)
        with self.assertRaises(ValueError):
            self.clock.frames_between(2, 1, 25)

    def test_clock_reference_and_separate_document_profile_gate(self):
        from .. import doctor, schema, spec, spec_catalog
        self.assertIn('tempo_map', schema.build(shared=False)['properties'])
        doc = {'canvas': {'width': 64, 'height': 64, 'fps': 25}, 'profile': 'neutral',
               'bpm': 150, 'tempo_map': self.steps,
               'shots': [{'name': 'unchanged', 'beats': 1, 'background': {'color': '#000000'}}]}
        with self.assertRaisesRegex(ValueError, 'unsupported top-level'):
            spec.load('/tmp/tempo-foundation.edit.json', document=doc)
        doc.pop('tempo_map')
        edit = spec.load('/tmp/tempo-foundation.edit.json', document=doc)
        self.assertFalse(spec.check(edit)[0])
        self.assertEqual(edit['shots'][0]['frames'], 10)
        self.assertEqual(doctor.availability()['tempo_clock_foundation']['health']['status'], 'fixture-clock-pass')
        self.assertEqual(spec_catalog.catalog()['tempo clock foundation (not an edit capability)']['status'], 'rational-clock-reference')


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(TempoTests).run(result)
    return check('K5a tempo clock foundation: independent rational inverse, boundary ownership, cumulative half-even/drift and strict refusals',
                 result.wasSuccessful(), '; '.join(t for _, t in result.errors + result.failures) or json.dumps(tempo.health()))

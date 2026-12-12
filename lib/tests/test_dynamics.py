"""The critic's dynamics check on measured audio: squashed, too wide, and a normal mix."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from .. import critic, media, sound


def checks(loud, profile=None):
    rows = []
    critic.dynamics(loud, profile or {}, lambda cid, status, value, message, fix=None: rows.append((cid, status, value, message)))
    return rows


class DynamicsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='cutctl-dynamics-')
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def wav(self, name, signal):
        path = self.root / name
        sound.write_wav(str(path), signal)  # stereo at sound.SR (48 kHz)
        return str(path)

    def test_thresholds_and_skips(self):
        self.assertEqual(checks({'integrated_lufs': -14, 'true_peak_db': -1, 'range_lu': 6})[0][1], 'PASS')
        squashed = checks({'integrated_lufs': -6, 'true_peak_db': -1, 'range_lu': 2})[0]
        self.assertEqual(squashed[1], 'WARN'); self.assertIn('squashed', squashed[3])
        wide = checks({'integrated_lufs': -20, 'true_peak_db': -1, 'range_lu': 18})[0]
        self.assertEqual(wide[1], 'WARN'); self.assertIn('vanish', wide[3])
        self.assertEqual(checks({'integrated_lufs': -14, 'true_peak_db': -1, 'range_lu': 18}, {'lra_max_lu': 20})[0][1], 'PASS')
        self.assertEqual(checks({'integrated_lufs': None, 'true_peak_db': None, 'range_lu': None}), [])
        self.assertEqual(checks({'integrated_lufs': -70, 'true_peak_db': -60, 'range_lu': 0}), [], 'silence is not judged')

    def test_measured_audio(self):
        rate, rng = 48000, np.random.RandomState(4)
        t = np.arange(rate * 12) / rate
        # Noise hard-clipped to a brick wall: almost no headroom between peak and loudness.
        squashed = np.tanh(rng.normal(0, 3.0, t.size)) * 0.95
        # Plucked notes, four a second: real transients above a decaying body, like music.
        pluck = np.sin(2 * np.pi * 220 * t) * np.exp(-6 * (t % 0.25))
        # Loud for six seconds, then about 15 dB quieter: inside R128's 20 LU gate, so it
        # counts toward the loudness range (anything quieter is treated as already gone).
        wide = np.where(t < 6, 0.6, 0.6 * 10 ** (-15 / 20)) * pluck
        normal = 0.6 * pluck + 0.02 * rng.normal(0, 1, t.size)
        verdicts = {}
        for name, signal in (('squashed', squashed), ('wide', wide), ('normal', normal)):
            rows = checks(media.loudness(self.wav(name + '.wav', np.stack([signal, signal], 1))))
            verdicts[name] = rows[0]
        self.assertEqual(verdicts['squashed'][1], 'WARN', verdicts['squashed'])
        self.assertIn('squashed', verdicts['squashed'][3])
        self.assertEqual(verdicts['wide'][1], 'WARN', verdicts['wide'])
        self.assertIn('vanish', verdicts['wide'][3])
        self.assertEqual(verdicts['normal'][1], 'PASS', verdicts['normal'])


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(DynamicsTests).run(result)
    return check('critic dynamics: squashed and over-wide mixes warn on measured audio, a normal mix passes',
                 result.wasSuccessful(),
                 '; '.join(t for _, t in result.failures + result.errors) or '%d tests passed' % result.testsRun)

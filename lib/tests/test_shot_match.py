"""Pinned proposal tests, including cases where matching statistics is misleading."""
import hashlib
import json
import os
import subprocess
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
from .. import doctor, grading, runtime, scratch, shot_match, spec_catalog


class MatchTests(scratch.TestCase):
    measurements = {}

    def setUp(self):
        self.tmp = scratch.TemporaryDirectory(prefix='studio-k2d-')
        self.root = Path(self.tmp.name).resolve()
        x = np.linspace(.05, .95, 256)
        self.source = np.stack([np.tile(x, (32, 1)), np.tile(x[::-1], (32, 1)), np.tile(x, (32, 1))], -1)
        self.reference = .8 * self.source + .1
        self.src, self.sh = self.save('source.png', self.source)
        self.ref, self.rh = self.save('reference.png', self.reference)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, name, image):
        path = self.root / name
        Image.fromarray(np.uint8(image * 255 + .5)).save(path)
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def proposal(self):
        return shot_match.propose(self.src, self.ref, self.sh, self.rh, grading.DOMAIN)

    def test_numeric_known_correction_identity_structure_and_clipping(self):
        effect, diag, reasons = shot_match.fit(self.source, self.reference)
        self.assertEqual(reasons, [])
        self.assertLess(diag['after_quantile_mae'], diag['before_quantile_mae'])
        result = grading.tone(self.source, **{k: effect[k] for k in ('red', 'green', 'blue')})
        # Independent scalar piecewise-linear interpolation oracle.
        def linear(x, knots):
            for (a, b), (c, d) in zip(knots, knots[1:]):
                if a <= x <= c:
                    return b + (d - b) * (x - a) / (c - a)
            raise AssertionError('missing interval')
        truth = np.array([[linear(float(x), effect[c]) for x in self.source[0, :, i]]
                          for i, c in enumerate(('red', 'green', 'blue'))]).T
        self.assertLess(float(np.abs(result[0] - truth).max()), 2e-15)
        for i in range(3):
            self.assertTrue(np.all(np.diff(result[0, :, i]) * np.diff(self.source[0, :, i]) > 0))
        neutral, neutral_diag, refused = shot_match.fit(self.source, self.source)
        self.assertEqual(refused, [])
        self.assertEqual(neutral_diag['after_quantile_mae'], 0)
        self.assertEqual(grading.tone(self.source, **{k: neutral[k] for k in ('red', 'green', 'blue')}).tobytes(), self.source.tobytes())
        self.assertEqual(diag['adjusted_clipping'], diag['source_clipping'])
        self.measurements.update(before_quantile_mae=diag['before_quantile_mae'], after_quantile_mae=diag['after_quantile_mae'], oracle_max_error=float(np.abs(result[0] - truth).max()))

    def test_negative_degenerate_extreme_distribution_and_spatial_ambiguity(self):
        for bad in (np.full_like(self.source, .4), self.source * .01, np.zeros_like(self.source)):
            for src, ref in ((bad, self.reference), (self.source, bad)):
                effect, _, reasons = shot_match.fit(src, ref)
                self.assertIsNone(effect)
                self.assertTrue(reasons)
        extreme = np.clip((self.source - .5) * 4 + .5, 0, 1)
        self.assertIsNone(shot_match.fit(self.source, extreme)[0])
        # Same distribution, different picture: never confuse numeric fit with acceptance.
        permuted, pin = self.save('permuted.png', self.source[:, ::-1])
        report = shot_match.propose(self.src, permuted, self.sh, pin, grading.DOMAIN)
        self.assertEqual(report['status'], 'needs-review')
        self.assertTrue(any('different scenes' in s for s in report['review_required']))

    def test_pins_metadata_limits_domain_and_determinism(self):
        report = self.proposal()
        self.assertEqual(report, self.proposal())
        payload = dict(report)
        report_pin = payload.pop('report_sha256')
        self.assertEqual(shot_match.digest(shot_match.canonical(payload).encode()), report_pin)
        self.assertEqual(report['source']['stride_xy'], [2, 1])
        self.assertEqual(report['source']['sample_shape'], [32, 128, 3])
        for pin in ('0' * 64, 'BAD', True):
            with self.assertRaises(ValueError):
                shot_match.propose(self.src, self.ref, pin, self.rh, grading.DOMAIN)
        with self.assertRaises(ValueError):
            shot_match.propose(self.src, self.ref, self.sh, self.rh, 'linear')
        for name, image in (('alpha.png', Image.new('RGBA', (16, 16))), ('gray.png', Image.new('L', (16, 16))),
                            ('tiny.png', Image.new('RGB', (7, 16))), ('jpeg.jpg', Image.new('RGB', (16, 16)))):
            path = self.root / name
            image.save(path)
            with self.assertRaises(ValueError):
                shot_match.sample(path, shot_match.digest(path.read_bytes()))
        for name, kwargs in (('icc.png', {'icc_profile': b'unmanaged profile'}), ('oriented.png', {'exif': b'Exif\x00\x00MM\x00*\x00\x00\x00\x08\x00\x01\x01\x12\x00\x03\x00\x00\x00\x01\x00\x06\x00\x00\x00\x00\x00\x00'})):
            path = self.root / name
            Image.new('RGB', (16, 16)).save(path, **kwargs)
            with self.assertRaises(ValueError):
                shot_match.sample(path, shot_match.digest(path.read_bytes()))
        animated = self.root / 'animated.png'
        Image.new('RGB', (16, 16), 'red').save(animated, save_all=True,
            append_images=[Image.new('RGB', (16, 16), 'blue')], duration=100)
        with self.assertRaisesRegex(ValueError, 'single still'):
            shot_match.sample(animated, shot_match.digest(animated.read_bytes()))
        bad = self.source.copy()
        bad[0, 0, 0] = np.nan
        with self.assertRaises(ValueError):
            shot_match.fit(bad, self.reference)

    def test_real_cli_readonly_refusal_and_capability(self):
        args = ['match-grade', str(self.src), str(self.ref), '--source-sha256', self.sh,
                '--reference-sha256', self.rh, '--domain', grading.DOMAIN]
        sentinel = self.root / 'edit.json'
        sentinel.write_text('{"untouched":true}\n')
        before = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        env = dict(os.environ, STUDIO_CACHE_DIR=str(self.root / 'cache'))
        child = subprocess.run(runtime.command() + args, capture_output=True, text=True, env=env)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        report = json.loads(child.stdout)
        self.assertEqual(report, self.proposal())
        confined = subprocess.run(runtime.command() + ['--workspace', str(self.root)] + args,
                                  capture_output=True, text=True, env=env)
        self.assertEqual(confined.returncode, 0, confined.stdout + confined.stderr)
        self.assertEqual(json.loads(confined.stdout), report)
        message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
            'name': 'studio_match_grade', 'arguments': {
                'source': str(self.src), 'reference': str(self.ref), 'source_sha256': self.sh,
                'reference_sha256': self.rh, 'domain': grading.DOMAIN}}}
        mcp = subprocess.run(runtime.command() + ['--workspace', str(self.root), 'mcp'],
                             input=json.dumps(message)+'\n', capture_output=True, text=True, env=env)
        self.assertEqual(mcp.returncode, 0, mcp.stdout + mcp.stderr)
        response = json.loads(mcp.stdout)['result']
        self.assertFalse(response['isError'], response)
        self.assertEqual(json.loads(response['content'][0]['text']), report)
        outside = subprocess.run(runtime.command() + ['--workspace', str(self.root)] + [
            'match-grade', str(runtime.ROOT / 'outside-sample.png'), str(self.ref),
            '--source-sha256', self.sh, '--reference-sha256', self.rh, '--domain', grading.DOMAIN],
            capture_output=True, text=True, env=env)
        self.assertNotEqual(outside.returncode, 0)
        self.assertIn('outside workspace', (outside.stdout + outside.stderr).lower())
        args[4] = '0' * 64
        refused = subprocess.run(runtime.command() + args, capture_output=True, text=True, env=env)
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(json.loads(refused.stdout)['status'], 'error')
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()})
        self.assertEqual(doctor.availability()['shot_match_proposals']['health']['status'], 'fixture-proposal-pass')
        self.assertEqual(spec_catalog.catalog()['shot-match proposals'], shot_match.CONTRACT)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(MatchTests).run(result)
    return check('K2d pinned shot-match proposals: deterministic/no-write, scalar oracle, contrast/clipping, adversarial distributions, real CLI and health',
                 result.wasSuccessful(), '; '.join(t for _, t in result.errors + result.failures) or json.dumps(MatchTests.measurements))

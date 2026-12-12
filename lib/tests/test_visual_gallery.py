"""Exercise the persistent cache contract without model or network access."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from .. import scratch, visual_gallery as G


class Tests(scratch.TestCase):
    def test_single_slot_roundtrip_and_invalidation(self):
        with scratch.TemporaryDirectory() as tmp, patch.dict(os.environ, {'STUDIO_CACHE_DIR': tmp}):
            key = {'schema': G.SCHEMA, 'stride': 2, 'source_sha256': 'a'}
            embedding = np.eye(1, 768, dtype=np.float32)[0]
            histogram = np.eye(1, 48)[0]
            rows = [(0, 0.25, embedding, histogram), (2, 0.5, embedding, histogram)]
            self.assertIsNone(G.load(key))
            self.assertTrue(G.store(key, rows))
            self.assertEqual(G.cache_path().stat().st_mode & 0o777, 0o600)
            restored = G.load(key)
            self.assertEqual([row[:2] for row in restored], [(0, 0.25), (2, 0.5)])
            np.testing.assert_array_equal(restored[1][2], embedding)
            np.testing.assert_array_equal(restored[1][3], histogram)
            other = dict(key, source_sha256='b')
            self.assertIsNone(G.load(other))
            self.assertIsNone(G.load(dict(key, stride=1)))
            self.assertTrue(G.store(other, rows))
            self.assertIsNone(G.load(key))
            with self.assertRaises(ValueError):
                G.decode(G.encode(other, [(0, 0., embedding[:5], histogram)]), other)
            G.cache_path().write_bytes(b'x' * (G.MAX_BYTES + 1))
            self.assertIsNone(G.load(other))

    def test_corrupt_payload_and_unsafe_leaf_are_misses(self):
        with scratch.TemporaryDirectory() as tmp, patch.dict(os.environ, {'STUDIO_CACHE_DIR': tmp}):
            key = {'schema': G.SCHEMA, 'stride': 1}
            rows = [(0, 0., np.eye(1, 768, dtype=np.float32)[0], np.eye(1, 48)[0])]
            self.assertTrue(G.store(key, rows))
            path = G.cache_path()
            path.write_bytes(path.read_bytes().replace(b'1.0', b'2.0', 1))
            self.assertIsNone(G.load(key))
            path.unlink()
            target = Path(tmp) / 'unrelated.json'
            target.write_bytes(G.encode(key, rows))
            path.symlink_to(target)
            self.assertIsNone(G.load(key))
            self.assertFalse(G.store(key, rows))
            self.assertEqual(target.read_bytes(), G.encode(key, rows))


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(Tests).run(result)
    return check('A1 persistent proxy gallery cache', result.wasSuccessful(),
                 '\n'.join(error for _, error in result.errors + result.failures))

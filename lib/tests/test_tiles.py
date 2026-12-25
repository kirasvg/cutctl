"""Rendering in bands and on several threads must give exactly the frames one thread gives."""
import os
import unittest
from unittest.mock import patch

import numpy as np

from lib import fx, tiles
from lib.ease import Ctx

CHAIN = {
    "grade": {"exposure": 1.1, "saturation": 1.2, "contrast": 1.1}, "bw": {}, "tint": {"color": "#ff8800", "amount": .4},
    "invert": {}, "flash": {}, "vignette": {}, "grain": {}, "film_grain": {}, "lens": {"k1": .05},
}


def ctx(i=3, w=360, h=640):
    return Ctx(i, 20, i, 25, 10, w, h, 7)


class Tiles(unittest.TestCase):
    def picture(self):
        return np.random.RandomState(4).rand(640, 360, 3).astype(np.float32)

    def run_fx(self, chain, threads, frames=(0, 3)):
        with patch.dict(os.environ, {"STUDIO_THREADS": str(threads)}):
            state = {}
            return [fx.apply([dict(p) for p in chain], self.picture(), ctx(i), state).copy() for i in frames]

    def test_every_band_effect_matches_one_thread(self):
        for name, args in CHAIN.items():
            if name not in fx.FX:
                continue
            try:
                one = self.run_fx([dict(args, type=name)], 1)
            except (KeyError, TypeError) as exc:
                self.fail("%s: %s" % (name, exc))
            for a, b in zip(one, self.run_fx([dict(args, type=name)], 4)):
                np.testing.assert_array_equal(a, b, name)

    def test_chain_matches_effects_one_by_one(self):
        chain = [dict(CHAIN[n], type=n) for n in ("grade", "tint", "vignette", "grain", "invert")]
        whole = self.run_fx(chain, 4)
        with patch.dict(os.environ, {"STUDIO_THREADS": "4"}):
            for i, want in zip((0, 3), whole):
                x = self.picture()
                for p in chain:
                    x = fx.apply([p], x, ctx(i), {})
                np.testing.assert_array_equal(x, want)

    def test_strips_cover_every_row_once_and_raise(self):
        seen = np.zeros(1000, int)

        def work(a, b):
            seen[a:b] += 1
        tiles.strips(1000, work)
        self.assertTrue((seen == 1).all())

        def broken(a, b):
            raise ValueError("band")
        with self.assertRaisesRegex(ValueError, "band"):
            tiles.strips(1000, broken)

    def test_ahead_keeps_order_passes_errors_and_closes(self):
        closed = []

        def numbers(stop):
            try:
                for i in range(stop):
                    yield i
                raise ValueError("source")
            finally:
                closed.append(stop)
        got = []
        with self.assertRaisesRegex(ValueError, "source"):
            for v in tiles.ahead(numbers(5)):
                got.append(v)
        self.assertEqual(got, [0, 1, 2, 3, 4])
        early = tiles.ahead(numbers(100))
        next(early)
        early.close()
        self.assertEqual(closed, [5, 100])


if __name__ == "__main__":
    unittest.main()

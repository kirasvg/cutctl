"""HyperFrames engine for `gfx`: engine choice, offline guard, staging and (when installed) a real render."""
import os
from pathlib import Path
import subprocess
import unittest
from .. import scratch, gfx

PAGE = """<!doctype html><html><head><meta charset="UTF-8">%s
<style>html,body{width:64px;height:64px;margin:0;background:transparent}
#b{position:absolute;left:8px;top:8px;width:20px;height:20px;background:#ff2e88}</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="0.4" data-width="64" data-height="64" data-fps="25">
<div id="b" class="clip" data-start="0" data-duration="0.4" data-track-index="0"></div></div>
<script>const tl=gsap.timeline({paused:true});tl.from("#b",{x:30,duration:0.3});
window.__timelines=window.__timelines||{};window.__timelines["main"]=tl;</script></body></html>"""


class HyperFramesGfxTests(scratch.TestCase):
    def setUp(self):
        self.temp = scratch.TemporaryDirectory(prefix='studio-gfx-hf-')
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def page(self, head):
        d = self.root / 'comp'
        d.mkdir(exist_ok=True)
        (d / 'index.html').write_text(PAGE % head)
        return d

    def test_engine_from_path(self):
        d = self.page('<script src="gsap.min.js"></script>')
        self.assertEqual(gfx.engine_for(str(d)), 'hyperframes')
        self.assertEqual(gfx.engine_for(str(d / 'index.html')), 'hyperframes')
        self.assertEqual(gfx.engine_for('title.tsx'), 'raea')
        with self.assertRaises(SystemExit):
            gfx.engine_for('title.mp4')

    def test_offline_refuses_remote_fetches(self):
        for head in ('<script src="https://cdn.jsdelivr.net/npm/gsap@3/dist/gsap.min.js"></script>',
                     '<link href="//fonts.googleapis.com/css2?family=Anton" rel="stylesheet">',
                     '<style>@import "https://example.com/a.css";</style>',
                     '<style>@font-face{font-family:A;src:url(https://example.com/a.ttf)}</style>'):
            d = self.page(head)
            with self.assertRaises(SystemExit) as cm:
                gfx._stage_hf(str(d), 'index.html', online=False)
            self.assertIn('offline', str(cm.exception))
            gfx._stage_hf(str(d), 'index.html', online=True)

    def test_stages_fonts_and_local_gsap(self):
        d = self.page('<style>@font-face{font-family:A;src:url("fonts/Anton-Regular.ttf")}</style>'
                      '<script src="gsap.min.js"></script>')
        made = gfx._stage_hf(str(d), 'index.html', online=False)
        self.assertTrue((d / 'fonts' / 'Anton-Regular.ttf').exists())
        self.assertTrue((d / 'fonts' / 'OFL-anton.txt').exists())
        if os.path.exists(os.path.join(gfx.HF_HOME, 'node_modules', 'gsap', 'dist', 'gsap.min.js')):
            self.assertTrue((d / 'gsap.min.js').exists())
        self.assertTrue(made)

    def test_missing_index_refused(self):
        (self.root / 'empty').mkdir()
        with self.assertRaises(SystemExit):
            gfx._hf_entry(str(self.root / 'empty'))

    @unittest.skipUnless(gfx.find_hyperframes() and gfx.find_node()
                         and os.path.exists(os.path.join(gfx.HF_HOME, 'node_modules', 'gsap')),
                         'HyperFrames not installed')
    def test_real_render_has_alpha_and_is_deterministic(self):
        d = self.page('<script src="gsap.min.js"></script>')
        hashes = []
        for name in ('a.mov', 'b.mov'):
            res = gfx.run(str(d), str(self.root / name), fps=25, frames=10)
            self.assertEqual(res['engine'], 'hyperframes')
            self.assertEqual(res['size'], [64, 64])
            self.assertEqual(res['frames'], 10)
            self.assertGreater(res['alpha']['transparent_share'], 0.5)
            hashes.append(subprocess.run(['ffmpeg', '-v', 'error', '-i', str(self.root / name), '-map', '0:v',
                                          '-f', 'framemd5', '-pix_fmt', 'rgba', '-'],
                                         capture_output=True, text=True, check=True).stdout.split('\n', 4)[-1])
        self.assertEqual(hashes[0], hashes[1])


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(HyperFramesGfxTests).run(result)
    return check('gfx HyperFrames engine: engine choice, offline guard, staging, alpha and repeatable frames',
                 result.wasSuccessful(), '; '.join(t for _, t in result.failures + result.errors)
                 or '%d tests passed (%d skipped)' % (result.testsRun, len(result.skipped)))


if __name__ == '__main__':
    unittest.main()

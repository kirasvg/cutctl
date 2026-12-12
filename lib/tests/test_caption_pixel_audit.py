"""Independent painted text fixtures and advisory OCR labels."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from PIL import Image, ImageDraw, ImageFont

from ..caption_pixel_audit import compare
from .. import scratch


class CaptionAuditTest(scratch.TestCase):
    def test_advisory_states(self):
        line=lambda text,conf:dict(text=text,conf=conf,x0=.3,y0=.6)
        self.assertEqual(compare('GOOD Caption', [line('good caption!',.9)])['status'],'matched')
        self.assertEqual(compare('Good', [line('Bad',.9)])['status'],'text-mismatch')
        self.assertEqual(compare('Good', [line('Good',.2)])['status'],'unread')
        self.assertEqual(compare(None, [line('Good',.9)])['status'],'unexpected-text')
        self.assertEqual(compare(None, [])['status'],'no-evidence')

    def test_decoded_fixture_cli(self):
        root=Path(__file__).resolve().parents[2]
        font=ImageFont.truetype(str(root/'fonts/Inter-Variable.ttf'),52)
        with scratch.TemporaryDirectory(prefix="studio-caption-audit-") as tmp:
            path=Path(tmp)
            raw=bytearray()
            for text in ['Good Caption','Wrong Caption','','Extra Title']:
                image=Image.new('RGB',(640,360),'#17171a')
                ImageDraw.Draw(image).text((320,230),text,font=font,fill='white',anchor='mm')
                raw.extend(image.tobytes())
            subprocess.run(['ffmpeg','-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','640x360',
                            '-r','1','-i','-','-c:v','ffv1','-pix_fmt','bgr0',str(path/'fixture.mkv')],
                           input=bytes(raw),check=True,timeout=30)
            (path/'sidecar.json').write_text(json.dumps({'captions':[
                {'start_s':0,'end_s':3,'text':'Good Caption'}]}))
            studio = [sys.executable, str(root/'studio')]
            env = dict(os.environ, STUDIO_CACHE_DIR=str(path/'cache'))
            export = str(path/'fixture.mkv')
            sidecar = str(path/'sidecar.json')
            def critic(*args):
                p = subprocess.run(studio+['critic',export,'--profile','neutral','--json',*args],
                                   env=env,capture_output=True,timeout=120)
                self.assertIn(p.returncode,(0,1),p.stderr.decode())
                return json.loads(p.stdout)
            control = critic('--out',str(path/'control'))
            with_audit = critic('--out',str(path/'audit'),'--caption-pixel-audit',sidecar)
            self.assertEqual(with_audit['verdict'], control['verdict'])
            self.assertEqual(with_audit['findings'], control['findings'])
            self.assertNotIn('caption_pixel_audit', control)
            receipt = with_audit['caption_pixel_audit']
            report = json.loads((path/'audit'/'report.json').read_bytes())
            self.assertEqual(report['caption_pixel_audit'], receipt)
            self.assertIn('Caption pixel audit (advisory)',(path/'audit'/'report.md').read_text())

            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_critic','arguments':{'file':export,'profile':'neutral','json':True,
                'out':str(path/'mcp'),'caption_pixel_audit':str(path/'missing.json')}}}
            proc = subprocess.run(studio+['--workspace',tmp,'mcp'], env=env, capture_output=True,
                input=(json.dumps(request)+'\n').encode(), timeout=120, check=True)
            result = json.loads(proc.stdout)['result']
            observed = json.loads(result['content'][0]['text'])
            self.assertEqual(observed['caption_pixel_audit']['status'],'unavailable')
            self.assertEqual(observed['verdict'],control['verdict'])
            self.assertEqual(result['isError'],control['verdict']=='FAIL')
            if not receipt.get('rows') and not os.environ.get('STUDIO_REQUIRE_OCR'):
                self.skipTest('Apple Vision helper was unavailable; critic and MCP advisory envelopes passed')
        expected=['matched','text-mismatch','unread','unexpected-text']
        if all(row['status']=='unknown' and row.get('reason')=='vision-error' for row in receipt['rows']):
            if not os.environ.get('STUDIO_REQUIRE_OCR'):
                self.skipTest('Vision inference failed on all four frames; failure remains unknown in the report')
        self.assertEqual([row['status'] for row in receipt['rows']],expected)
        print('G0 fixture recognition:',[row['status'] for row in receipt['rows']])


def run(tmp, check, skip):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(CaptionAuditTest).run(result)
    for _, reason in result.skipped:
        skip('G0 native OCR calibration', reason)
    details = '\n'.join(detail for _, detail in result.failures + result.errors)
    return check('G0 caption advisory tokens and isolated critic/MCP receipt', result.wasSuccessful(), details)

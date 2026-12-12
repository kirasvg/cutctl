"""Focused enforcement checks for normative boundaries not covered by the first fixture."""
from .. import scratch
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from .. import diagnostics as D, notes, ops


class SpecTests(scratch.TestCase):
    def test_byte_revision_and_batch_shape(self):
        with scratch.TemporaryDirectory() as folder:
            path=Path(folder)/'edit.json'
            document={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','shots':[{'id':'s','name':'one','frames':25,'background':{'color':'#333333'}}],'audio':{'sfx':[{'id':'c','type':'click','shot':'one','frame':0}]}}
            path.write_bytes(json.dumps(document).encode()+b' \n');raw=path.read_bytes()
            self.assertEqual(D.digest(raw),'sha256:'+hashlib.sha256(raw).hexdigest())
            good={'schema':'oep.ops/0.1','base_revision':D.digest(raw),'ops':[{'op':'gain','target':'c','gain_db':-6}]}
            for bad in [dict(good,extra=True),dict(good,ops=[]),dict(good,ops=good['ops']*101),dict(good,schema='oep.ops/future')]:
                with self.assertRaises(ValueError):ops.apply(path,bad,True)
                self.assertEqual(path.read_bytes(),raw)
            with self.assertRaises(ValueError):ops.initialize(path,True)
            ops.apply(path,good)
            store,_=notes.paths(path)
            for feedback in ({'notes':[{'status':'open','intent':'keep'}]}, {'asks':[{'answer':None}]}, {'notes':'malformed'}):
                store.write_text(json.dumps(feedback))
                with self.assertRaises(ValueError):ops.undo(path,D.digest(path.read_bytes()),True)

    def test_public_preview_cli(self):
        import subprocess
        from unittest.mock import patch
        from .. import bench, proxy
        with scratch.TemporaryDirectory(prefix='studio-preview-cli-') as folder:
            root=Path(folder);bench.media_inputs(root/'inputs')
            path=root/'task.edit.json';path.write_text(json.dumps(bench._initial(bench.task('cue-gain'))))
            original=path.read_bytes()
            with patch.object(proxy,'hardware_health',return_value={'encoder':'libx264','videotoolbox':'test software branch'}):
                manifest=proxy.build(root/'inputs/source.mkv',48,root/'proxies')['manifest']
            base=[str(bench.ROOT/'studio'),'render',str(path),'--preview-proxy',manifest,'--workers','1']
            for extra in (['--draft','--out',str(root/'draft.mp4')],['--stills','0,5','--out',str(root/'stills')]):
                r=subprocess.run(base+extra,capture_output=True,text=True)
                self.assertEqual(r.returncode,0,r.stdout+r.stderr)
                self.assertTrue(json.loads(r.stdout).get('preview'))
            r=subprocess.run(base+['--out',str(root/'final.mp4')],capture_output=True,text=True)
            self.assertNotEqual(r.returncode,0);self.assertIn('requires --draft or --stills',r.stderr)
            self.assertFalse((root/'final.mp4').exists());self.assertEqual(path.read_bytes(),original)
            document=json.loads(original);document['_preview_sources']={};path.write_text(json.dumps(document))
            r=subprocess.run([str(bench.ROOT/'studio'),'check',str(path),'--json'],capture_output=True,text=True)
            self.assertEqual(r.returncode,1);self.assertIn('unknown top-level key',r.stdout)

    def test_capability_schema_and_partial_support(self):
        import jsonschema
        result=ops.capabilities()
        root=Path(__file__).resolve().parents[2]
        schema=json.loads((root/'schemas'/'capabilities.schema.json').read_text())
        self.assertEqual(result['engine'],'cutctl')
        jsonschema.validate(result,schema)
        jsonschema.validate(dict(result,engine='studio'),schema)
        features={f['name']:f for f in result['features']}
        self.assertEqual(len(features),len(result['features']))
        self.assertEqual(features['trim']['support'],'partial')
        self.assertTrue(features['trim']['conditions'])
        self.assertEqual(features['resolve-export']['support'],'baked')
        self.assertTrue(all(v=='not-probed' for v in result['runtime_health'].values()))

    def test_traceability_checker_rejects_missing_references(self):
        import importlib.util
        root=Path(__file__).resolve().parents[2]
        spec=importlib.util.spec_from_file_location('check_oep_spec',root/'tools/check_oep_spec.py')
        checker=importlib.util.module_from_spec(spec);spec.loader.exec_module(checker)
        self.assertEqual(checker.check()['errors'],[])
        # Keep a temporary spec in the same directory so all legitimate relative links
        # retain their meaning; no product doc is rewritten.
        with tempfile.NamedTemporaryFile('w',suffix='.md',dir=root/'protocol') as f:
            original=(root/'protocol/OEP.md').read_text()
            f.write(original.replace('OperationTests.test_gain_undo_exact_dry_run_and_schemas','Missing.test_missing'));f.flush()
            self.assertTrue(any('missing test' in e for e in checker.check(f.name)['errors']))


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(SpecTests).run(result)
    return check('OEP normative boundaries and traceability',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tests passed'%result.testsRun)

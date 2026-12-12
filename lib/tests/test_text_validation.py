"""Typed text-outline validation must precede expensive glyph layout."""
import copy,json,subprocess,unittest
from pathlib import Path
from unittest.mock import patch
from .. import runtime, schema, scratch, spec

class TextValidationTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-r19-');self.root=Path(self.temp.name)
        self.document={'canvas':{'width':270,'height':480,'fps':25},'profile':'neutral','sources':{},'shots':[{'name':'title','frames':30,'background':{'color':'#123456'},'layers':[{'type':'text','text':'TEST','font':'anton','size':.08,'stroke':.09,'stroke_color':'#000000'}]}]}
    def errors(self,value,kind='text'):
        doc=copy.deepcopy(self.document);doc['shots'][0]['layers'][0].update(stroke=value,type=kind)
        if kind=='caption':
            layer=doc['shots'][0]['layers'][0];layer.pop('text');layer['chunks']=[{'start':0,'end':30,'words':[{'w':'TEST','s':0,'e':30}]}]
        return spec.check(spec.load(str(self.root/'edit.json'),document=doc))[0]
    def test_invalid_outline_refuses_before_bounds_with_bounded_actionable_message(self):
        for kind in ('text','caption'):
            for value in ('#000000',True,None,[],{},-.1,float('nan'),float('inf')):
                with self.subTest(kind=kind,value=value),patch('lib.layers.bounds',side_effect=AssertionError('layout must not run')):
                    errors=self.errors(value,kind)
                message=' '.join(errors);self.assertIn('stroke is a width',message);self.assertIn('stroke_color',message);self.assertIn('font size',message);self.assertNotIn('could not be laid out',message);self.assertLess(len(message),400)
        for value in (0,.09):self.assertFalse(self.errors(value))
    def test_nested_group_checks_the_same_outline_contract(self):
        layer=self.document['shots'][0]['layers'][0];layer['stroke']='#000000'
        self.document['shots'][0]['layers']=[{'type':'group','layers':[{'type':'group','layers':[layer]}]}]
        edit=self.root/'nested.json';edit.write_text(json.dumps(self.document))
        result=subprocess.run(runtime.command()+['check',str(edit)],capture_output=True,text=True)
        self.assertEqual(result.returncode,1);self.assertIn('stroke_color',result.stdout+result.stderr)
        self.assertNotIn('invalid literal',result.stdout+result.stderr)

    def test_schema_types_and_real_cli_refusal(self):
        for name in ('text','caption'):
            variant=next(v for v in schema.build(shared=False)['$defs']['layer']['oneOf'] if v['properties']['type']['const']==name)
            self.assertEqual(variant['properties']['stroke']['type'],'number')
        self.document['shots'][0]['layers'][0]['stroke']='#000000'
        edit=self.root/'edit.json';edit.write_text(json.dumps(self.document));before=edit.read_bytes()
        result=subprocess.run(runtime.command()+['check',str(edit)],capture_output=True,text=True)
        self.assertEqual(result.returncode,1);message=result.stdout+result.stderr
        self.assertIn('stroke_color',message);self.assertNotIn('invalid literal',message);self.assertNotIn('could not be laid out',message);self.assertLess(len(message),2000);self.assertEqual(edit.read_bytes(),before)

def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(TextValidationTests).run(result)
    return check('R19 text stroke: typed width, bounded message and normal CLI refusal',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or '%d tests passed'%result.testsRun)

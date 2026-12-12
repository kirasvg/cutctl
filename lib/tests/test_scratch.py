"""Lifecycle tests use only directories/children they create, including failure controls."""
from .. import scratch
import contextlib
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class ScratchTests(scratch.TestCase):
    def test_success_removes_and_failure_retains(self):
        with scratch.Scope() as scope:
            good=scratch.TemporaryDirectory(prefix='studio-scratch-good-')
            (Path(good.name)/'data').write_text('owned');scope.mark(True)
        self.assertFalse(Path(good.name).exists())
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            with scratch.Scope() as scope:
                bad=scratch.TemporaryDirectory(prefix='studio-scratch-fail-')
                (Path(bad.name)/'data').write_text('evidence');scope.mark(False)
        self.assertEqual((Path(bad.name)/'data').read_text(),'evidence')
        self.assertIn(bad.name,output.getvalue());bad._remove() # remove this intentional failure control only
    def test_unittest_failure_keeps_teardown_and_class_shared_evidence(self):
        output=io.StringIO();paths=[]
        class Broken(scratch.TestCase):
            @classmethod
            def setUpClass(cls):
                cls.shared=scratch.TemporaryDirectory(owner=cls,prefix='studio-scratch-class-');paths.append(cls.shared)
            @classmethod
            def tearDownClass(cls):cls.shared.cleanup()
            def setUp(self):
                self.tmp=scratch.TemporaryDirectory(prefix='studio-scratch-case-');paths.append(self.tmp)
            def tearDown(self):self.tmp.cleanup()
            def test_failure(self):self.fail('deliberate lifecycle control')
        result=unittest.TestResult()
        with contextlib.redirect_stdout(output):unittest.defaultTestLoader.loadTestsFromTestCase(Broken).run(result)
        self.assertEqual(len(result.failures),1)
        for directory in paths:
            self.assertTrue(Path(directory.name).is_dir());self.assertIn(directory.name,output.getvalue());directory._remove()
    def test_expected_refusal_is_success_and_user_evidence_untouched(self):
        with scratch.Scope() as scope:
            directory=scratch.TemporaryDirectory(prefix='studio-scratch-refusal-')
            with self.assertRaises(ValueError):
                with directory:raise ValueError('expected negative control')
            scope.mark(True)
        self.assertFalse(Path(directory.name).exists())
        # Unregistered user-specified outputs, even matching a temp prefix, stay.
        with tempfile.TemporaryDirectory(prefix='studio-user-evidence-') as root:
            evidence=Path(root)/'studio-selftest-user';evidence.mkdir();(evidence/'report.json').write_text('user evidence')
            with scratch.Scope() as scope:scope.mark(True)
            self.assertEqual((evidence/'report.json').read_text(),'user evidence')
    def test_owned_child_stops_before_cleanup(self):
        patcher=None
        try:
            with scratch.Scope() as scope:
                directory=scratch.TemporaryDirectory(prefix='studio-scratch-child-')
                child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
                remove=directory._remove
                def checked_remove():
                    self.assertIsNotNone(child.returncode);remove()
                patcher=patch.object(directory,'_remove',side_effect=checked_remove);patcher.start()
                scope.mark(True)
        finally:
            if patcher:patcher.stop()
        self.assertFalse(Path(directory.name).exists());self.assertIsNotNone(child.returncode)
    def test_owned_group_stops_a_term_resistant_child(self):
        import time
        with scratch.Scope() as scope:
            directory=scratch.TemporaryDirectory(prefix='studio-scratch-group-')
            heartbeat=Path(directory.name)/'heartbeat'
            # Grandchild stays in its parent's new session and ignores TERM.
            grand="import signal,time,sys;from pathlib import Path;signal.signal(signal.SIGTERM,signal.SIG_IGN);p=Path(sys.argv[1]);\nwhile True:p.write_text(str(time.time_ns()));time.sleep(.03)"
            parent="import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]);time.sleep(60)"
            subprocess.Popen([sys.executable,'-c',parent,grand,str(heartbeat)])
            deadline=time.monotonic()+3
            while not heartbeat.exists() and time.monotonic()<deadline:time.sleep(.01)
            self.assertTrue(heartbeat.exists());scope.mark(False) # inspect evidence after stopping
        before=heartbeat.read_text();time.sleep(.15)
        self.assertEqual(heartbeat.read_text(),before);directory._remove()
    def test_top_level_selftest_failure_preserves_root(self):
        from .. import selftest
        output=io.StringIO();owned=[];children=[]
        original=scratch.TemporaryDirectory
        def directory(*args,**kwargs):
            value=original(*args,**kwargs);owned.append(value);return value
        def failing_run(tmp):
            (Path(tmp)/'failure.log').write_text('real result failure')
            children.append(subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']))
            return 1
        with contextlib.redirect_stdout(output),patch.object(scratch,'TemporaryDirectory',side_effect=directory),patch.object(selftest,'_run',side_effect=failing_run):
            self.assertEqual(selftest.run(),1)
        self.assertEqual((Path(owned[0].name)/'failure.log').read_text(),'real result failure')
        self.assertIn('SCRATCH retained: '+owned[0].name,output.getvalue())
        self.assertIsNotNone(children[0].returncode);owned[0]._remove()
    def test_retention_cap_stale_lease_and_unowned_exclusion(self):
        import json,time
        with tempfile.TemporaryDirectory() as base:
            old=tempfile.tempdir;tempfile.tempdir=base
            try:
                with patch.object(scratch,'MAX_RETAIN_BYTES',1024),scratch.Scope() as scope:
                    kept=scratch.TemporaryDirectory(prefix='studio-failed-')
                    root=Path(kept.name);(root/'large.bin').write_bytes(b'x'*4096);(root/'failure.log').write_text('why')
                    scope.mark(False)
                self.assertLessEqual(sum(n for n,_ in scratch.inventory(root)[0]),1024)
                self.assertEqual((root/'failure.log').read_text(),'why')
                active=scratch.TemporaryDirectory(prefix='studio-active-')
                user=Path(base)/'studio-selftest-user';user.mkdir();(user/'data').write_text('mine')
                stale=time.time()-90000
                for directory in (kept,active):
                    marker=Path(directory.name)/scratch.MARKER;record=json.loads(marker.read_text())
                    record.update(created_at=stale,retained_at=stale);marker.write_text(json.dumps(record))
                    for _,path in scratch.inventory(directory.name)[0]:os.utime(path,(stale,stale))
                report=scratch.prune_stale(base)
                self.assertEqual([v['path'] for v in report['removed']],[kept.name])
                self.assertTrue(Path(active.name).exists());self.assertEqual((user/'data').read_text(),'mine')
                active._remove();kept._remove()
            finally:tempfile.tempdir=old
    def test_failed_group_isolated_and_replaced_identity_untouched(self):
        with tempfile.TemporaryDirectory() as base:
            with scratch.Scope() as scope:
                parent=scratch.TemporaryDirectory(dir=base)
                def failed(path):
                    (Path(path)/'failure.log').write_text('group only');return False
                self.assertFalse(scratch.group(parent.name,'fail-control',failed));scope.mark(True)
            self.assertFalse(Path(parent.name).exists())
            kept=list(Path(base).glob('studio-selftest-fail-control-*'));self.assertEqual(len(kept),1)
            self.assertEqual((kept[0]/'failure.log').read_text(),'group only')
            owned=scratch.TemporaryDirectory(dir=base);original=Path(owned.name);moved=original.with_name(original.name+'-moved')
            original.rename(moved);original.mkdir();(original/'user').write_text('untouched')
            owned.retain();self.assertEqual((original/'user').read_text(),'untouched');self.assertFalse((original/scratch.MARKER).exists())
            (original/'user').unlink();original.rmdir();moved.rename(original);owned._remove()
    def test_cleanup_failure_reports_and_retains(self):
        output=io.StringIO();patcher=None
        try:
            with contextlib.redirect_stdout(output):
                with scratch.Scope() as scope:
                    directory=scratch.TemporaryDirectory(prefix='studio-scratch-denied-')
                    patcher=patch.object(directory,'_remove',side_effect=PermissionError('fixture denial'));patcher.start()
                    scope.mark(True)
        finally:
            if patcher:patcher.stop()
        self.assertTrue(Path(directory.name).exists());self.assertIn('fixture denial',output.getvalue())
        self.assertTrue(scope.errors);directory._remove()


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ScratchTests).run(result)
    return check('N2 owned scratch: success cleanup, failure evidence and child ordering',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d lifecycle tests passed'%result.testsRun)

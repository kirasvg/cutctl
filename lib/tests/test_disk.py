"""Small metadata fixtures: disk inventory never cleans or reads file contents."""
from .. import scratch
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .. import disk, doctor, runtime


class DiskTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-disk-test-');self.root=Path(self.temp.name).resolve()
    def tearDown(self):self.temp.cleanup()
    def scan(self,*paths,**limits):
        return disk.inventory([{'path':p,'kind':'cache'} for p in paths],max_seconds=10,**limits)
    def validate(self,data):
        import jsonschema
        schema=json.loads((runtime.ROOT/'schemas'/'doctor.schema.json').read_text())['properties']['disk']
        jsonschema.validate(data,schema)
    def test_readonly_hardlinks_overlap_and_sparse_bytes(self):
        root=self.root/'cache';root.mkdir();one=root/'one';one.write_bytes(b'known payload')
        os.link(one,root/'alias');sub=root/'sub';sub.mkdir()
        sparse=sub/'sparse'
        with sparse.open('wb') as f:f.truncate(8*1024*1024)
        snapshots={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
        with patch('builtins.open',side_effect=AssertionError('inventory must not read file contents')),patch('io.open',side_effect=AssertionError('inventory must not read file contents')):
            data=self.scan(root,sub,root)
        self.validate(data)
        self.assertEqual(len(data['roots']),2)
        self.assertTrue(data['complete'])
        self.assertEqual(data['totals']['files'],3)
        self.assertEqual(data['totals']['hardlink_aliases'],1)
        self.assertEqual(data['totals']['logical_bytes'],2*one.stat().st_size+sparse.stat().st_size)
        self.assertEqual(data['totals']['unique_file_bytes'],one.stat().st_size+sparse.stat().st_size)
        self.assertEqual(data['totals']['allocated_bytes'],512*(one.stat().st_blocks+sparse.stat().st_blocks))
        self.assertEqual(snapshots,{p:p.read_bytes() for p in root.rglob('*') if p.is_file()})
    def test_missing_symlink_special_and_depth_limits(self):
        root=self.root/'cache';root.mkdir();outside=self.root/'outside';outside.mkdir();(outside/'secret').write_bytes(b'x'*500)
        (root/'link').symlink_to(outside,target_is_directory=True)
        os.mkfifo(root/'fifo')
        sub=root/'nested';sub.mkdir();(sub/'data').write_bytes(b'ab')
        data=self.scan(root,self.root/'missing');self.validate(data)
        self.assertEqual(data['totals']['logical_bytes'],2)
        self.assertEqual(data['totals']['skipped_symlinks'],1);self.assertEqual(data['totals']['skipped_special'],1)
        self.assertEqual(data['roots'][1]['state'],'missing');self.assertFalse((self.root/'missing').exists())
        limited=self.scan(root,max_depth=1)
        self.assertFalse(limited['complete']);self.assertIn('depth_limit',limited['roots'][0]['stop_reasons'])
        linked=self.scan(root/'link');self.assertFalse(linked['complete']);self.assertEqual(linked['roots'][0]['state'],'skipped')
    def test_bounds_permission_errors_and_partial_lower_bounds(self):
        root=self.root/'cache';root.mkdir()
        for i in range(20):(root/str(i)).write_bytes(b'a')
        limited=self.scan(root,max_entries=4);self.validate(limited)
        self.assertLessEqual(limited['entries_examined'],4);self.assertFalse(limited['complete']);self.assertIn('disk.partial-scan',limited['warnings'])
        with patch.object(disk.time,'monotonic',side_effect=[0,20,20]):
            timed=self.scan(root)
        self.assertFalse(timed['complete']);self.assertEqual(timed['entries_examined'],0)
        original=disk.os.scandir
        def denied(path):
            if Path(path)==root:raise PermissionError('fixture denied')
            return original(path)
        with patch.object(disk.os,'scandir',side_effect=denied):failed=self.scan(root)
        self.validate(failed);self.assertFalse(failed['complete']);self.assertEqual(failed['roots'][0]['error_count'],1)
        self.assertEqual(failed['roots'][0]['state'],'partial')
    def test_volume_dedup_threshold_and_missing_volume_api(self):
        one=self.root/'one';two=self.root/'two';one.mkdir();two.mkdir()
        fixture=SimpleNamespace(f_bavail=4999999999,f_frsize=1,f_bsize=1,f_blocks=6000000000)
        with patch.object(disk.os,'statvfs',return_value=fixture) as v:
            data=self.scan(one,two)
        self.validate(data);self.assertEqual(len(data['volumes']),1);self.assertEqual(v.call_count,1)
        self.assertIn('disk.low-free',data['warnings']);self.assertEqual(data['volumes'][0]['status'],'warning')
        # Model two mounted devices without requiring another physical volume.
        original_stat=Path.stat
        def device_stat(path,*args,**kwargs):
            value=original_stat(path,*args,**kwargs)
            # Keep every real field: Python 3.12's is_symlink() reads st_mode through this stat.
            if path==two:return SimpleNamespace(**dict({k:getattr(value,k) for k in dir(value) if k.startswith('st_')},
                                                       st_dev=value.st_dev+1))
            return value
        with patch.object(Path,'stat',device_stat),patch.object(disk.os,'statvfs',return_value=fixture):
            rows,errors=disk.volumes([{'path':one},{'path':two}],disk.LOW_FREE_BYTES)
        self.assertEqual(len(rows),2);self.assertEqual(errors,[])
        fixture.f_bavail=5000000000
        with patch.object(disk.os,'statvfs',return_value=fixture):data=self.scan(one)
        self.assertNotIn('disk.low-free',data['warnings'])
        with patch.object(disk.os,'statvfs',side_effect=PermissionError('fixture unavailable')):data=self.scan(one)
        self.validate(data);self.assertEqual(data['volumes'],[]);self.assertIn('disk.volume-unavailable',data['warnings'])
    def test_temp_filter_discovery_and_unknown_allocation(self):
        temp=self.root/'temp';temp.mkdir()
        (temp/'unrelated').mkdir();(temp/'unrelated/private').write_bytes(b'outside scope')
        (temp/'studio-leftover').mkdir();(temp/'studio-leftover/data').write_bytes(b'owned?')
        data=disk.inventory([{'path':temp,'kind':'temp_candidates','selection':'studio-prefix'}],max_seconds=10)
        self.assertEqual(data['totals']['files'],1);self.assertEqual(data['totals']['logical_bytes'],6)
        counts=disk._counts();info=SimpleNamespace(st_mode=stat.S_IFREG,st_size=100,st_dev=1,st_ino=2)
        disk._account(Path('/test'),info,counts,set(),set());self.assertIsNone(counts['allocated_bytes'])
        projects=self.root/'projects';projects.mkdir()
        (projects/'one').mkdir();(projects/'one/.studio-cache').mkdir()
        (projects/'shortcut').symlink_to(self.root/'temp',target_is_directory=True)
        with patch.dict(os.environ,STUDIO_WORKSPACE=str(self.root)),patch.object(disk.tempfile,'tempdir',str(temp)):
            budget=disk.Budget(dict(disk.DEFAULT_LIMITS,max_seconds=10));roots,complete,notes=disk.known_roots(budget)
        self.assertTrue(complete);self.assertTrue(any(Path(r['path'])==projects/'one/.studio-cache' for r in roots))
        self.assertFalse(any('shortcut' in str(r['path']) for r in roots))
    def test_archives_examples_and_kind_totals(self):
        examples=self.root/'examples';project=self.root/'projects'/'demo'
        examples.mkdir();project.mkdir(parents=True)
        for base in (self.root,examples,project):
            edit=base/'demo.edit.json';edit.write_text('{}')
            archive=runtime.revision_dir(edit);archive.mkdir();(archive/'render.mp4').write_bytes(b'archive')
            cache=base/'.studio-cache';cache.mkdir();(cache/'mask').write_bytes(b'ab')
        (examples/'unrelated.revisions').mkdir();(examples/'unrelated.revisions/private').write_bytes(b'not an archive')
        with patch.dict(os.environ,STUDIO_WORKSPACE=str(self.root)),patch.object(disk.tempfile,'tempdir',str(self.root/'.studio-tmp')):
            data=disk.inventory(max_seconds=10)
        self.validate(data)
        archives=[r for r in data['roots'] if 'revision_archive' in r['kinds']]
        self.assertEqual(len(archives),3)
        self.assertEqual(data['by_kind']['revision_archive']['logical_bytes'],21)
        self.assertEqual(data['by_kind']['project_cache']['logical_bytes'],6)
        self.assertTrue(data['by_kind']['revision_archive']['complete'])
        same=self.scan(examples,examples/'.studio-cache')
        self.assertEqual(same['by_kind']['cache']['logical_bytes'],same['totals']['logical_bytes'])
        multi=disk.inventory([{'path':examples/'.studio-cache','kind':'cache'},{'path':examples/'.studio-cache','kind':'alias'}],max_seconds=10)
        self.assertEqual(multi['by_kind']['cache']['logical_bytes'],2)
        self.assertEqual(multi['by_kind']['alias']['logical_bytes'],2)
        self.assertEqual(multi['totals']['logical_bytes'],2)

    def test_doctor_warning_keeps_core_readiness_and_schema(self):
        cache=self.root/'cache'
        low=SimpleNamespace(f_bavail=1,f_frsize=4096,f_bsize=4096,f_blocks=1000000)
        with patch.dict(os.environ,STUDIO_CACHE_DIR=str(cache)),patch.object(disk.os,'statvfs',return_value=low):
            result=doctor.report()
        import jsonschema
        jsonschema.validate(result,json.loads((runtime.ROOT/'schemas'/'doctor.schema.json').read_text()))
        self.assertEqual(result['status'],'ok');self.assertEqual(result['disk']['status'],'warning')
        row=next(r for r in result['checks'] if r['name']=='disk');self.assertEqual(row['status'],'warning')
        self.assertEqual(result['runtime_health'],{'vision':'not-probed','videotoolbox':'not-probed','sound_analysis':'not-probed','apple_asr':'not-probed'})


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(DiskTests).run(result)
    return check('N1a disk inventory: bounded read-only sizes, links, volumes and warnings',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d fixture tests passed'%result.testsRun)

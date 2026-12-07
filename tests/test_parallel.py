import sys, tempfile, types, unittest, threading, time
from pathlib import Path
from unittest.mock import patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import engine, xmp

class Parallel(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)/'Съёмка 1А'; self.root.mkdir()
        self.cfg=dict(engine.DEFAULTS,mode='Полностью',top=8,bottom=5,side=8,threshold=.25,workers=4)
        self.stop=threading.Event(); self.logs=[]
        self.rgb=np.zeros((100,100,3),np.uint8)
    def tearDown(self): self.tmp.cleanup()
    def make_files(self,n):
        files=[self.root/f'Кадр {i:03}.CR3' for i in range(n)]
        for p in files: p.write_bytes(b'original')
        return files
    def run_engine(self,det,loader=None,**cfg):
        with patch.dict(sys.modules,{'detector':types.SimpleNamespace(Detector=det)}),patch.object(engine,'load_raw',side_effect=loader or (lambda *a,**kw:(self.rgb,1,'mock'))):
            engine.process([self.root],dict(self.cfg,**cfg),self.stop,lambda k,v:self.logs.append((k,v)))
    def test_budget(self):
        self.assertEqual(engine.worker_budget(0,100,28),(4,2));self.assertEqual(engine.worker_budget(0,100,4),(1,2));self.assertEqual(engine.worker_budget(8,2,28),(2,2));self.assertEqual(engine.worker_budget(8,100,2),(2,1));self.assertEqual(engine.worker_budget(1,100,28),(1,4));self.assertRaises(ValueError,engine.worker_budget,3,100,28)
    def test_concurrent_inference_single_writer_progress_and_cleanup(self):
        files=self.make_files(12); barrier=threading.Barrier(4,timeout=5); lock=threading.Lock(); owners=[];closed=[];writes=[]; parent=threading.get_ident(); old_write=xmp.write
        class Det:
            provider='CPU'
            def __init__(self,threads):
                self.owner=threading.get_ident(); self.first=True
                with lock: owners.append(self.owner)
            def people(self,*a):
                assert self.owner==threading.get_ident()
                if self.first: self.first=False;barrier.wait()
                return [(10,20,80,90)]
            def face_count(self,*a): return 1
            def close(self):
                assert self.owner==threading.get_ident()
                with lock: closed.append(self.owner)
        def write(*a):
            self.assertEqual(threading.get_ident(),parent)
            writes.append(a[0]);return old_write(*a)
        with patch.object(engine.os,'cpu_count',return_value=28),patch.object(xmp,'write',side_effect=write): self.run_engine(Det)
        self.assertEqual(len(set(owners)),4);self.assertCountEqual(owners,closed);self.assertCountEqual(writes,[p.with_suffix('.xmp') for p in files]);self.assertEqual([v for k,v in self.logs if k=='progress'],[(i,12) for i in range(13)])
        self.assertTrue(all(p.read_bytes()==b'original' for p in files)); self.assertIn('Записано XMP: 12',self.logs[-1][1])
    def test_cancel_during_inference_never_writes_queued_results(self):
        files=self.make_files(12); stop=self.stop; lock=threading.Lock(); entered=[]; barrier=threading.Barrier(4,timeout=5)
        class Det:
            provider='CPU'
            def __init__(self,threads): pass
            def people(self,*a):
                with lock: entered.append(1)
                barrier.wait();stop.set();return [(10,20,80,90)]
            def face_count(self,*a): return 1
            def close(self): pass
        with patch.object(engine.os,'cpu_count',return_value=28): self.run_engine(Det)
        self.assertEqual(len(entered),4);self.assertFalse(list(self.root.glob('*.xmp')));self.assertIn('Остановлено.',self.logs[-1][1]);self.assertIn('Записано XMP: 0',self.logs[-1][1])
    def test_cancel_during_commit_finishes_only_current_write(self):
        self.make_files(12);stop=self.stop;old=xmp.write
        class Det:
            provider='CPU'
            def __init__(self,threads): pass
            def people(self,*a): return [(10,20,80,90)]
            def face_count(self,*a): return 1
            def close(self): pass
        def write(*a):
            stop.set();return old(*a)
        with patch.object(engine.os,'cpu_count',return_value=28),patch.object(xmp,'write',side_effect=write) as writer: self.run_engine(Det)
        self.assertEqual(writer.call_count,1);self.assertEqual(len(list(self.root.glob('*.xmp'))),1);self.assertIn('Записано XMP: 1',self.logs[-1][1]);self.assertIn('Остановлено.',self.logs[-1][1])
    def test_external_change_during_analysis(self):
        p=self.make_files(1)[0];target=p.with_suffix('.xmp'); tree,ds=xmp.parse(None);ds[0].set(xmp.q(xmp.CRS,'Exposure2012'),'0.8'); changed=xmp.E.tostring(tree)
        class Det:
            provider='CPU'
            def __init__(self,threads): pass
            def people(self,*a): target.write_bytes(changed);return [(10,20,80,90)]
            def face_count(self,*a): return 1
            def close(self): pass
        self.run_engine(Det)
        self.assertEqual(target.read_bytes(),changed);self.assertIn('ошибок: 1',self.logs[-1][1])
    def test_existing_crop_skips_preview(self):
        p=self.make_files(1)[0];target=p.with_suffix('.xmp');tree,ds=xmp.parse(None);xmp.write(target,tree,ds,None,(.1,.2,.9,.8))
        class Det:
            provider='CPU'
            def __init__(self,threads): pass
            def close(self): pass
        def loader(*a,**kw): self.fail('Protected file decoded')
        old=target.read_bytes();self.run_engine(Det,loader);self.assertEqual(target.read_bytes(),old);self.assertIn('Кроп уже существует',self.logs[-1][1])
    def test_failed_detector_start_does_not_write(self):
        self.make_files(8); lock=threading.Lock();started=[];closed=[]
        class Det:
            provider='CPU'
            def __init__(self,threads):
                with lock:
                    started.append(1)
                    if len(started)==2: raise RuntimeError('init failed')
            def close(self):
                with lock: closed.append(1)
        with patch.object(engine.os,'cpu_count',return_value=28):
            with self.assertRaisesRegex(RuntimeError,'init failed'): self.run_engine(Det)
        self.assertEqual(len(started),4);self.assertEqual(len(closed),3);self.assertFalse(list(self.root.glob('*.xmp')))
    def test_parallel_matches_sequential(self):
        files=self.make_files(8)
        class Det:
            provider='CPU'
            def __init__(self,threads): pass
            def people(self,rgb,*a):
                x=int(rgb[0,0,0]);return [(10+x,20,80,90)]
            def face_count(self,*a): return 1
            def close(self): pass
        def load(p,**kw): return np.full((100,100,3),int(p.stem.split()[-1]),np.uint8),1,'mock'
        self.run_engine(Det,load,workers=1)
        first={p:p.with_suffix('.xmp').read_bytes() for p in files}
        self.run_engine(Det,load,workers=4,overwrite=True)
        self.assertEqual(first,{p:p.with_suffix('.xmp').read_bytes() for p in files})

    def test_one_bad_file_does_not_stop_batch(self):
        files=self.make_files(8);bad=files[2];rgb=self.rgb
        class Det:
            provider='CPU'
            def __init__(self,threads): pass
            def people(self,*a): return [(10,20,80,90)]
            def face_count(self,*a): return 1
            def close(self): pass
        def loader(p,**kw):
            if p==bad: raise ValueError('bad RAW')
            return rgb,1,'mock'
        self.run_engine(Det,loader);self.assertEqual(len(list(self.root.glob('*.xmp'))),7);self.assertIn('Записано XMP: 7',self.logs[-1][1]);self.assertIn('ошибок: 1',self.logs[-1][1])

if __name__=='__main__': unittest.main()

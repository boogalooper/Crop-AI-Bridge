import sys, unittest, tempfile
from pathlib import Path
from unittest.mock import patch
import types
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import engine, xmp
from threading import Event
class Processing(unittest.TestCase):
    def test_unicode_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'Съёмка 1А & %'; folder.mkdir(); raw=folder/'Портрет 001.CR3'; raw.write_bytes(b'placeholder')
            target=raw.with_suffix('.xmp'); logs=[]
            class Detector:
                provider='CPU'
                def __init__(self,threads=4): pass
                def people(self,*a): return [(10,20,80,90)]
                def face_count(self,*a): return 1
                def close(self): pass
            cfg=dict(engine.DEFAULTS,mode='Полностью',top=8,bottom=5,side=8,threshold=.25)
            with patch.dict(sys.modules,{'detector':types.SimpleNamespace(Detector=Detector)}),patch.object(engine,'load_raw',return_value=(np.zeros((100,100,3),dtype=np.uint8),1,'mock')):
                engine.process([str(folder)],cfg,Event(),lambda k,v:logs.append((k,v)))
                self.assertTrue(target.is_file());self.assertIn('Записано XMP: 1',logs[-1][1]);self.assertEqual(raw.read_bytes(),b'placeholder')
                tree,ds,old=xmp.load(target);self.assertEqual(xmp.val(ds,xmp.CRS,'HasCrop'),'True')
                engine.process([str(folder)],cfg,Event(),lambda k,v:logs.append((k,v)))
                self.assertIn('Кроп уже существует',logs[-1][1]);self.assertEqual(target.read_bytes(),old)
                engine.process([str(folder)],dict(cfg,overwrite=True),Event(),lambda k,v:logs.append((k,v)))
                self.assertIn('Записано XMP: 1',logs[-1][1]);self.assertFalse(list(folder.glob('*.bak')));self.assertFalse(any(k=='preview' for k,v in logs));self.assertIn(('progress',(0,1)),logs)
    def test_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs=[];engine.process([tmp],engine.DEFAULTS,Event(),lambda k,v:logs.append(v));self.assertIn('Записано XMP: 0',logs[-1])

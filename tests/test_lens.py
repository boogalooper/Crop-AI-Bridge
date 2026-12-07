import sys,tempfile,unittest,threading
from pathlib import Path
from unittest.mock import patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import engine,xmp,embedded

class Lens(unittest.TestCase):
    def test_four_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for i in range(4):
                raw=root/f'{i}.CR3';raw.touch()
                tree,ds=xmp.parse(None)
                ds[0].set(xmp.q(xmp.CRS,'LensProfileEnable'),'1')
                ds[0].set(xmp.q(xmp.CRS,'LensProfileName'),'Test')
                tree.write(str(raw.with_suffix('.xmp')))
            cfg=dict(engine.DEFAULTS,mode='Полностью',top=8,bottom=5,side=8,threshold=.25)
            stop=threading.Event();logs=[]
            def emit(k,v):
                logs.append(v)
                if k=='progress' and v==(4,4):stop.set()
            with patch('detector.Detector') as det,patch.object(engine,'load_raw',return_value=(np.zeros((100,100,3),dtype=np.uint8),1,'mock')):
                det.return_value.people.return_value=[(10,20,80,90)]
                det.return_value.face_count.return_value=1
                self.assertEqual(engine.process([root],cfg,stop,emit),'done')
            self.assertIn('Завершено.',logs[-1]);self.assertIn('Записано XMP: 4',logs[-1])
            for i in range(4):
                _,ds,_=xmp.load(root/f'{i}.xmp')
                for key,val in [('LensProfileEnable','1'),('LensProfileName','Test'),('HasCrop','True')]:
                    self.assertEqual(xmp.val(ds,xmp.CRS,key),val)
                self.assertIsNotNone(embedded.check_packet(ds,1,False))
                ds[0].set(xmp.q(xmp.CRS,'PerspectiveVertical'),'2')
                self.assertIn('PerspectiveVertical',embedded.check_packet(ds,1,True))

import sys,tempfile,unittest,threading
from pathlib import Path
from unittest.mock import patch,Mock
import numpy as np
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import engine,server,geometry

class Preview(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.p=self.root/'Съёмка 1А.NEF'; self.p.touch()
        self.state=server.State('key',self.root)
        self.rgb=np.zeros((600,400,3),dtype=np.uint8)
        self.det=Mock()
        self.det.people.return_value=[(60,20,340,580)]
        self.det.face_count.return_value=1
        self.det.portrait.return_value=((90,20,310,300),True)

    def preview(self,top='8',flags='000',mode='waist',ratio='free'):
        return self.state.dispatch(['key','preview',mode,ratio,top,'5','8','.25','cpu:0',flags,str(self.p)])

    def test_cache_and_raw(self):
        with patch('detector.Detector',return_value=self.det),patch('engine.load_raw',return_value=(self.rgb,1,'RAW')) as load:
            first=Path(self.preview('0')[1])
            with Image.open(first) as im:
                self.assertEqual(im.size,(440,520)); initial=im.tobytes()
            second=Path(self.preview('20')[1])
            with Image.open(second) as im: self.assertNotEqual(initial,im.tobytes())
            self.preview(ratio='4:5')
            load.assert_called_once_with(self.p, strict=False)
            self.det.people.assert_called_once()
            self.preview(flags='001')
            load.assert_called_with(self.p,strict=True)
            self.p.write_bytes(b'changed')
            self.preview(flags='001')
            self.assertEqual(load.call_count,3)
            self.assertEqual(len(list((self.root/'preview').glob('*.jpg'))),1)
            self.assertFalse(self.p.with_suffix('.xmp').exists())

    def test_modes(self):
        with patch('detector.Detector',return_value=self.det),patch('engine.load_raw',return_value=(self.rgb,1,'RAW')):
            for m in ['head_shoulders','chest','waist','hips','knee','full']:
                self.assertEqual(self.preview(mode=m)[0],'OK')
            self.det.people.assert_called_once()
            self.det.face_count.assert_called_once()
            self.assertCountEqual([c.args[-1] for c in self.det.portrait.call_args_list],['head_shoulders','chest','waist','hips','knee'])

    def test_landmarks(self):
        pts=[(0,0,1)]*33
        for a,b,y in [(11,12,90),(23,24,280),(25,26,430)]: pts[a]=pts[b]=(200,y,1)
        cuts=[geometry.portrait_bottom(pts,m,(30,10,360,590)) for m in ['head_shoulders','chest','waist','hips','knee']]
        self.assertTrue(all(a<b for a,b in zip(cuts,cuts[1:])))
        self.assertEqual(cuts[-1],430)

    def test_live_collision(self):
        idx=engine.TargetIndex()
        dest,n=idx.lookup(self.p)
        self.assertEqual(n,1)
        result=engine.Result(self.p,'Готово',dest=dest,original_stamp=engine.stamp(self.p),rect=(0,0,1,1))
        self.p.with_suffix('.cr3').touch()
        with self.assertRaises(RuntimeError): engine.commit(result,None,threading.Event())
        self.assertFalse(dest.exists())

    def test_busy(self):
        self.state.job=dict(status='running',id='jid',stop=threading.Event())
        self.assertEqual(self.preview()[0],'ERR')
        self.state.dispatch(['key','cancel','jid'])
        self.assertTrue(self.state.job['stop'].is_set())

    def test_cancel_scan(self):
        stop=threading.Event();stop.set()
        self.assertEqual(engine.collect([self.root],True,stop),[])

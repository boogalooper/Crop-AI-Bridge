import sys,os,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch,Mock
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import engine,xmp,server,detector

class Review(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.p=self.root/'Школа — А.CR3';self.p.touch()

    def test_job_identity(self):
        entered=threading.Event()
        def work(paths,cfg,stop,emit):
            emit('file',('Записано',self.p.name,'детали'))
            entered.set();stop.wait(3)
            return 'cancelled'
        s=server.State('t',self.root,work)
        key='a'*24
        req=['t','start_id',key,'full','free','8','5','8','.25','cpu:0','000',str(self.p)]
        self.assertEqual(s.dispatch(req),['OK',key])
        self.addCleanup(s.job['stop'].set)
        self.assertTrue(entered.wait(2))
        self.assertEqual(s.dispatch(req),['OK',key])
        req[2]='b'*24
        self.assertEqual(s.dispatch(req)[0],'ERR')
        self.assertEqual(s.dispatch(['t','cancel',req[2]])[0],'ERR')
        self.assertFalse(s.job['stop'].is_set())
        self.assertEqual(s.dispatch(['t','poll',key])[5],self.p.name)
        s.dispatch(['t','cancel',key])

    def test_missing_source(self):
        messages=[]
        with patch('detector.Detector') as model,patch('engine.load_raw',return_value=(np.zeros((100,100,3),np.uint8),1,'mock')):
            model.return_value.people.return_value=[(10,20,80,90)]
            model.return_value.face_count.return_value=1
            engine.process([self.root/'missing.CR3',self.p],dict(engine.DEFAULTS,mode='Полностью',threshold=.25,top=8,side=8,bottom=5),threading.Event(),lambda k,v:messages.append(v))
        self.assertTrue(self.p.with_suffix('.xmp').exists())
        self.assertIn('Недоступных источников: 1',messages[-1])

    def test_new_sidecar_race(self):
        path=self.p.with_suffix('.xmp')
        tree,ds,old=xmp.load(path)
        operation='rename' if os.name=='nt' else 'link'
        real=getattr(os,operation)
        def race(src,dst):
            path.write_bytes(b'other application')
            return real(src,dst)
        with patch.object(os,operation,side_effect=race),self.assertRaises(OSError):
            xmp.write(path,tree,ds,old,(0,0,.8,.9))
        self.assertEqual(path.read_bytes(),b'other application')
        self.assertEqual(len(list(self.root.iterdir())),2)

    def test_bad_geometry(self):
        for field in ('CropAngle','PerspectiveScale'):
            _,ds=xmp.parse(None)
            ds[0].set(xmp.q(xmp.CRS,field),'NaN')
            self.assertIn(field,xmp.check(ds,1,True))

    def test_single_pose_and_equivalent_crop(self):
        d=detector.Detector.__new__(detector.Detector)
        d.preview_pose={}
        d.people=Mock(return_value=[(20,10,360,580)])
        d.face_count=Mock(return_value=1)
        rgb=np.zeros((600,400,3),np.uint8)
        pts=[(200,0,1)]*33
        for a,b,y in [(11,12,90),(23,24,280),(25,26,430)]: pts[a]=pts[b]=(200,y,1)
        mask=np.zeros((600,400),bool);mask[20:450,60:320]=True
        d.pose_data=Mock(return_value=(pts,mask,0,0))
        variants={}
        engine.subject_box(rgb,dict(mode='По пояс',threshold=.25),d,variants=variants)
        d.pose_data.assert_called_once()
        self.assertEqual(len(variants),6)
        for label,code in engine.MODES.items():
            if code=='full':continue
            cut=detector.portrait_bottom(pts,code,(20,10,360,580))
            self.assertEqual(variants[label][1],(58,10,322,cut))

    def test_thread_start_failure(self):
        s=server.State('t',self.root)
        with patch.object(threading.Thread,'start',side_effect=RuntimeError('failed')),self.assertRaises(RuntimeError):
            s.dispatch(['t','start','full','free','8','5','8','.25','cpu','000',str(self.p)])
        self.assertIsNone(s.job)

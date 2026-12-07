import sys, tempfile, types, unittest, json, os
from pathlib import Path
from threading import Event
from unittest.mock import patch
from PIL import Image, ImageOps
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import engine, xmp, embedded
from raw_preview import load_raster, TRANS

class Detector:
    provider='CPU'
    def __init__(self,threads=4): pass
    def people(self,*a): return [(10,20,80,90)]
    def face_count(self,*a): return 1
    def close(self): pass

class Formats(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)/'Тест & %'; self.root.mkdir(); self.log=[]
        self.cfg=dict(engine.DEFAULTS,mode='Полностью',top=8,bottom=5,side=8,threshold=.25)
    def tearDown(self): self.tmp.cleanup()
    def run_engine(self,paths,**cfg):
        engine.process(paths,dict(self.cfg,**cfg),Event(),lambda k,v:self.log.append(v))
    def test_extensions(self):
        for name in ['a.CR3','a.JPEG','b.TIFF','b.dng','b.PNG','c.psd']: (self.root/name).touch()
        self.assertEqual({p.name for p in engine.collect([self.root],False)},{'a.CR3','a.JPEG','b.TIFF','b.dng'})
    def test_orientation(self):
        img=Image.new('RGB',(90,60)); arr=np.zeros((60,90,3),np.uint8); arr[:30,:45]=[240,50,20];arr[30:,45:]=[0,200,30];img=Image.fromarray(arr)
        for ext in ('.jpg','.tif'):
            for ori in range(1,9):
                p=self.root/f'{ori}{ext}'; e=img.getexif();e[274]=ori; img.save(p,exif=e)
                rgb,o,_=load_raster(p)
                expected=img.transpose(TRANS[ori]) if ori!=1 else img
                self.assertEqual(o,ori); self.assertEqual(rgb.shape[:2],(expected.height,expected.width))
                self.assertLess(float(np.mean(np.abs(rgb.astype(float)-np.asarray(expected).astype(float)))),10)
    def test_raw_jpeg_shared_stem(self):
        raw=self.root/'Фото.CR3';raw.touch();jpg=self.root/'Фото.jpg';Image.new('RGB',(100,100)).save(jpg)
        with patch.dict(sys.modules,{'detector':types.SimpleNamespace(Detector=Detector)}),patch.object(engine,'load_raw',return_value=(np.zeros((100,100,3),np.uint8),1,'mock')),patch.object(engine,'ExifTool') as cls:
            cls.return_value.packet.return_value=None
            self.run_engine([self.root]);self.assertTrue(raw.with_suffix('.xmp').exists());cls.return_value.write.assert_called_once();self.assertEqual(cls.return_value.write.call_args.args[0],jpg)
            self.assertIn('Внешние: 1; встроенные: 1',self.log[-1])
    def test_dng_always_embedded(self):
        dng=self.root/'Фото.dng';dng.write_bytes(b'fake')
        with patch.dict(sys.modules,{'detector':types.SimpleNamespace(Detector=Detector)}),patch.object(engine,'load_raw',return_value=(np.zeros((100,100,3),np.uint8),1,'mock')),patch.object(engine,'ExifTool') as cls:
            cls.return_value.packet.return_value=None
            self.run_engine([dng]); cls.return_value.write.assert_called_once(); self.assertFalse(dng.with_suffix('.xmp').exists())
            # Even stale settings from an older client cannot enable sidecar writes.
            self.run_engine([dng],dng_sidecar=True);self.assertEqual(cls.return_value.write.call_count,2);self.assertFalse(dng.with_suffix('.xmp').exists())
    def test_dng_ignores_existing_sidecar(self):
        dng=self.root/'Фото.dng';dng.write_bytes(b'fake')
        side=dng.with_suffix('.xmp');side.write_bytes(b'untouched existing sidecar')
        tree,ds=xmp.parse(None);ds[0].set(xmp.q(xmp.CRS,'Exposure2012'),'0.65');packet=xmp.E.tostring(tree)
        with patch.dict(sys.modules,{'detector':types.SimpleNamespace(Detector=Detector)}),patch.object(engine,'load_raw',return_value=(np.zeros((100,100,3),np.uint8),1,'mock')),patch.object(engine,'ExifTool') as cls:
            cls.return_value.packet.return_value=packet
            self.run_engine([dng]);cls.return_value.write.assert_called_once();self.assertEqual(cls.return_value.write.call_args.args[3],packet)
        self.assertEqual(side.read_bytes(),b'untouched existing sidecar')
    def test_raw_collision(self):
        for n in ('Фото.CR3','Фото.dng'): (self.root/n).touch()
        with patch.dict(sys.modules,{'detector':types.SimpleNamespace(Detector=Detector)}),patch.object(engine,'load_raw',return_value=(np.zeros((100,100,3),np.uint8),1,'mock')),patch.object(engine,'ExifTool') as cls:
            cls.return_value.packet.return_value=None
            self.run_engine([self.root]);self.assertFalse(list(self.root.glob('*.xmp')));cls.return_value.write.assert_called_once();self.assertEqual(cls.return_value.write.call_args.args[0],self.root/'Фото.dng');self.assertIn('Внешние: 0; встроенные: 1',self.log[-1])
    def test_multipage_tiff(self):
        p=self.root/'pages.tif';im=Image.new('RGB',(100,100));im.save(p,save_all=True,append_images=[im]);self.assertRaisesRegex(ValueError,'Многостраничное',load_raster,p)
    def test_already_applied(self):
        tree,ds=xmp.parse(None);ds[0].set(xmp.q(xmp.CRS,'AlreadyApplied'),'True');self.assertIn('AlreadyApplied',embedded.check_packet(ds,1,True))

class EmbeddedWrite(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name)/'Фото.jpg';self.p.write_bytes(b'original image');self.tool=embedded.ExifTool('fake.exe')
        tree,ds=xmp.parse(None);ds[0].set(xmp.q(xmp.CRS,'Exposure2012'),'0.4');self.old=xmp.E.tostring(tree)
        self.rect=(.1,.2,.9,.8)
    def tearDown(self): self.tmp.cleanup()
    def simulate(self,*args):
        # In a mocked tool, append metadata to temp only.
        target=Path(args[-1]);target.write_bytes(b'original image+metadata')
        return b'1 image files updated'
    def new_packet(self,missing=False):
        tree,ds=xmp.parse(self.old)
        if missing: ds[0].attrib.pop(xmp.q(xmp.CRS,'Exposure2012'))
        for k,v in xmp.crop_values(self.rect).items():ds[0].set(xmp.q(xmp.CRS,k),v)
        return xmp.E.tostring(tree)
    def test_success_and_cleanup(self):
        with patch.object(self.tool,'run',side_effect=self.simulate),patch.object(self.tool,'fingerprint',return_value={'ImageDataHash':'a'*64}),patch.object(self.tool,'packet',return_value=self.new_packet()):
            self.tool.write(self.p,embedded.stamp(self.p),self.rect,self.old)
        self.assertEqual(self.p.read_bytes(),b'original image+metadata'); self.assertEqual(list(self.p.parent.iterdir()),[self.p])
    def test_fingerprint_mismatch(self):
        with patch.object(self.tool,'run',side_effect=self.simulate),patch.object(self.tool,'fingerprint',side_effect=[{'hash':'a'},{'hash':'b'}]):
            with self.assertRaisesRegex(RuntimeError,'Проверка пикселей'):self.tool.write(self.p,embedded.stamp(self.p),self.rect,self.old)
        self.assertEqual(self.p.read_bytes(),b'original image');self.assertEqual(list(self.p.parent.iterdir()),[self.p])
    def test_other_metadata_mismatch(self):
        with patch.object(self.tool,'run',side_effect=self.simulate),patch.object(self.tool,'fingerprint',return_value={'hash':'a'}),patch.object(self.tool,'packet',return_value=self.new_packet(True)):
            with self.assertRaisesRegex(RuntimeError,'другие метаданные'):self.tool.write(self.p,embedded.stamp(self.p),self.rect,self.old)
        self.assertEqual(self.p.read_bytes(),b'original image')
    def test_external_change(self):
        old=embedded.stamp(self.p);self.p.write_bytes(b'external modification')
        with self.assertRaisesRegex(RuntimeError,'изменился'):self.tool.write(self.p,old,self.rect,self.old)
        self.assertEqual(self.p.read_bytes(),b'external modification')
    def test_argfile_unicode(self):
        with patch.object(embedded.subprocess,'run',return_value=types.SimpleNamespace(returncode=0,stdout=b'hello',stderr=b'')) as run:
            self.assertEqual(self.tool.packet(self.p),b'hello')
            self.assertIn(str(self.p).encode('utf-8'),run.call_args.kwargs['input']);self.assertIn('filename=UTF8',run.call_args.args[0]);self.assertIn('-@',run.call_args.args[0])
    def test_hash_missing(self):
        with patch.object(self.tool,'run',return_value=b'[{"FileType":"JPEG"}]'):
            with self.assertRaisesRegex(RuntimeError,'контрольную сумму'):self.tool.fingerprint(self.p)

if __name__=='__main__':unittest.main()

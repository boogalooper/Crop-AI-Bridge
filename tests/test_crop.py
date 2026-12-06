import sys,unittest,tempfile,random
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from geometry import crop_rect,visual_to_sensor,portrait_bottom,union
import xmp
from unittest.mock import patch

class Geometry(unittest.TestCase):
    def test_group_union(self):self.assertEqual(union([(10,20,30,40),(50,10,60,90)]),(10,10,60,90))
    def test_margins(self):self.assertEqual(crop_rect((20,30,60,80),100,100,(10,20,25))[0],(10,25,70,90))
    def test_ratio(self):
        r,fb=crop_rect((30,20,50,80),100,100,(5,5,5),.5);self.assertFalse(fb);self.assertAlmostEqual((r[2]-r[0])/(r[3]-r[1]),.5)
    def test_impossible(self):self.assertTrue(crop_rect((0,0,100,100),100,100,(0,0,0),.5)[1])
    def test_orientation(self):
        cases={1:(.1,.2,.4,.7),2:(.6,.2,.9,.7),3:(.6,.3,.9,.8),4:(.1,.3,.4,.8),5:(.2,.1,.7,.4),6:(.2,.6,.7,.9),7:(.3,.6,.8,.9),8:(.3,.1,.8,.4)}
        for o,expected in cases.items():
            with self.subTest(o=o):
                for a,b in zip(visual_to_sensor((10,20,40,70),100,100,o),expected):self.assertAlmostEqual(a,b)
    def test_pose(self):
        points=[(0,0,0)]*33
        points[11]=(30,30,.9);points[12]=(70,30,.9);points[23]=(35,80,.9);points[24]=(65,80,.9)
        self.assertAlmostEqual(portrait_bottom(points,'waist',(10,0,90,120)),69)
        self.assertAlmostEqual(portrait_bottom(points,'chest',(10,0,90,120)),51.5)
        points[23]=(35,80,.1);self.assertIsNone(portrait_bottom(points,'chest',(10,0,90,120)))
    def test_random(self):
        rng=random.Random(42)
        for _ in range(10000):
            w,h=1000,700;x0,x1=sorted(rng.sample(range(w),2));y0,y1=sorted(rng.sample(range(h),2))
            r,fb=crop_rect((x0,y0,x1,y1),w,h,[rng.random()*30 for i in range(3)],rng.choice([.5,.75,1,1.5,2]))
            l,t,rr,b=r; eps=1e-6
            self.assertTrue(-eps<=l<=x0+eps and -eps<=t<=y0+eps and x1-eps<=rr<=w+eps and y1-eps<=b<=h+eps)

class Xmp(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name)/'Фото.xmp'
    def tearDown(self):self.tmp.cleanup()
    def test_new(self):
        tree,ds,old=xmp.load(self.p);xmp.write(self.p,tree,ds,old,(.1,.2,.7,.9));tree,ds,old=xmp.load(self.p)
        self.assertEqual(xmp.val(ds,xmp.CRS,'HasCrop'),'True');self.assertEqual(float(xmp.val(ds,xmp.CRS,'CropTop')),.2);self.assertIsNotNone(xmp.check(ds,1,False));self.assertIsNone(xmp.check(ds,1,True))
    def test_existing(self):
        xml=b'''<?xpacket begin=""?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Label="Select" crs:Exposure2012="+0.75"><crs:CropLeft>0.15</crs:CropLeft></rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>'''
        self.p.write_bytes(xml);tree,ds,old=xmp.load(self.p);xmp.write(self.p,tree,ds,old,(.2,.3,.8,.9));tree,ds,old=xmp.load(self.p)
        self.assertEqual(xmp.val(ds,xmp.CRS,'Exposure2012'),'+0.75');self.assertEqual(xmp.val(ds,'http://ns.adobe.com/xap/1.0/','Label'),'Select');self.assertEqual(xmp.values(ds,xmp.CRS,'CropLeft'),['0.200000000']);self.assertFalse(list(self.p.parent.glob('*.bak')));self.assertIn(b'xpacket',old)
    def test_concurrent(self):
        tree,ds,old=xmp.load(self.p);self.p.write_text('other');self.assertRaises(RuntimeError,xmp.write,self.p,tree,ds,old,(.1,.2,.7,.9));self.assertEqual(self.p.read_text(),'other')
    def test_failed_replace_preserves_original(self):
        tree,ds,old=xmp.load(self.p);xmp.write(self.p,tree,ds,old,(.1,.2,.7,.9))
        tree,ds,old=xmp.load(self.p)
        with patch.object(xmp.os,'replace',side_effect=OSError('locked')):
            with self.assertRaises(OSError):xmp.write(self.p,tree,ds,old,(.2,.3,.8,.9))
        self.assertEqual(self.p.read_bytes(),old);self.assertEqual(list(self.p.parent.iterdir()),[self.p])
    def test_angle(self):
        tree,ds,old=xmp.load(self.p);ds[0].set(xmp.q(xmp.CRS,'CropAngle'),'1.2');self.assertIn('CropAngle',xmp.check(ds,1,True))
    def test_invalid(self):
        self.p.write_text('<bad');self.assertRaises(Exception,xmp.load,self.p);self.assertEqual(self.p.read_text(),'<bad')
if __name__=='__main__':unittest.main()

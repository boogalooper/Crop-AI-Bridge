import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
    os.environ[key]='1'
import sys,struct,rawpy,lxml.etree,cv2,mediapipe as mp,numpy as np
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from detector import Detector
assert sys.version_info[:3]==(3,11,16) and struct.calcsize('P')==8
assert sys.prefix!=sys.base_prefix
cv2.setNumThreads(1)
barrier=Barrier(2,timeout=60)
def check_detector():
    rgb=np.zeros((480,640,3),np.uint8)
    d=Detector(threads=2)
    try:
        assert d.provider=='CPUExecutionProvider'
        barrier.wait()
        d.people(rgb); d.face_count(rgb); d.portrait(rgb,(64,32,576,448),'waist')
        return d.provider
    finally:
        d.close()
with ThreadPoolExecutor(max_workers=2) as pool:
    jobs=[pool.submit(check_detector) for _ in range(2)]
    for job in jobs: print('Detector provider:',job.result())
print('RAW, XMP and parallel detector/face/pose inference OK')
# Real metadata write/readback and pixel/profile validation with installed ExifTool.
from PIL import Image, ImageCms
from tempfile import TemporaryDirectory
from pathlib import Path
from embedded import ExifTool, stamp
from raw_preview import load_raster
from xmp import parse, val, CRS
profile=ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
with TemporaryDirectory(prefix='autocrop-metadata-') as tmp:
    for suffix in ('.jpg','.tif'):
        photo=Path(tmp)/('Проверка 1'+suffix)
        Image.new('RGB',(64,48),(80,120,160)).save(photo,icc_profile=profile)
        tool=ExifTool(); old=tool.packet(photo)
        before=tool.fingerprint(photo)
        tool.write(photo,stamp(photo),(.1,.2,.9,.8),old)
        assert tool.fingerprint(photo)==before
        with Image.open(photo) as result: assert result.info.get('icc_profile')==profile
        assert val(parse(tool.packet(photo))[1],CRS,'HasCrop').lower()=='true'
        assert load_raster(photo)[0].shape==(48,64,3)
print('ExifTool JPEG/TIFF metadata write and image integrity OK')

from scene_tilt import make_session
geo = make_session()
up, confidence = geo.run(None, {'image': np.zeros((1,3,64,96),dtype=np.float32)})
assert up.shape == (1,2,64,96) and confidence.shape == (1,64,96)
assert np.isfinite(up).all() and np.isfinite(confidence).all()
print('GeoCalib CPU ONNX inference OK')

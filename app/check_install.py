import sys,struct,rawpy,lxml.etree,cv2,mediapipe as mp,numpy as np
from detector import Detector,ROOT
assert sys.version_info[:3]==(3,11,16) and struct.calcsize('P')==8
assert sys.prefix!=sys.base_prefix
rgb=np.zeros((480,640,3),np.uint8)
d=Detector(); assert d.provider=='CPUExecutionProvider'; print('Detector provider:',d.provider); d.people(rgb); d.face_count(rgb)
opts=mp.tasks.vision.PoseLandmarkerOptions(base_options=mp.tasks.BaseOptions(model_asset_buffer=(ROOT/'models'/'pose_landmarker_lite.task').read_bytes()),output_segmentation_masks=True)
with mp.tasks.vision.PoseLandmarker.create_from_options(opts) as pose:
    pose.detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=rgb))
d.close()
print('RAW, XMP, detector and pose imports/inference OK')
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

from io import BytesIO
from PIL import Image
import numpy as np
RAW_EXTENSIONS = {
    ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".raf",
    ".orf", ".rw2", ".dng", ".pef", ".srw", ".3fr", ".fff", ".iiq",
    ".mos", ".mrw", ".rwl", ".x3f",
}
# LibRaw flip values correspond to EXIF orientation.
FLIP={0:1,3:3,5:8,6:6}
TRANS={2:Image.Transpose.FLIP_LEFT_RIGHT,3:Image.Transpose.ROTATE_180,4:Image.Transpose.FLIP_TOP_BOTTOM,5:Image.Transpose.TRANSPOSE,6:Image.Transpose.ROTATE_270,7:Image.Transpose.TRANSVERSE,8:Image.Transpose.ROTATE_90}

def load_raw(path,long_edge=1600,strict=False):
    import rawpy
    with path.open('rb') as file_obj, rawpy.imread(file_obj) as raw:
        s=raw.sizes
        ori=FLIP.get(s.flip)
        if ori is None: raise ValueError('Unknown LibRaw orientation: '+str(s.flip))
        w,h=s.width,s.height
        if min(w,h)<=0: raise ValueError('Invalid RAW dimensions')
        # Only trust embedded JPEG with matching sensor aspect and explicit
        # orientation agreement (or standard unrotated dimensions).
        # Demosaic for uncertain cases; never use cropped JPEG previews.
        if not strict:
            try:
                thumb=raw.extract_thumb()
                if thumb.format==rawpy.ThumbFormat.JPEG:
                    im=Image.open(BytesIO(thumb.data)); im.load()
                else: im=Image.fromarray(thumb.data)
                ex=im.getexif().get(274)
                if abs((im.width/im.height)/(w/h)-1)<.008 and (ex is None or ex==ori or ex==1) and max(im.size)>=900 and w!=h:
                    # Ambiguous 180 degree preview: require explicit orientation.
                    if ori!=3 or ex==3:
                        if ori!=1: im=im.transpose(TRANS[ori])
                        im.thumbnail((long_edge,long_edge),Image.Resampling.LANCZOS)
                        return np.asarray(im.convert('RGB')),ori,'RAW preview'
                # Already upright JPEG only if dimension swap and explicit normal tag.
                if ori in (6,8) and ex==1 and abs((im.width/im.height)/(h/w)-1)<.008 and max(im.size)>=900:
                    im.thumbnail((long_edge,long_edge),Image.Resampling.LANCZOS)
                    return np.asarray(im.convert('RGB')),ori,'RAW preview (upright)'
            except Exception: pass
        arr=raw.postprocess(half_size=True,user_flip=0,use_camera_wb=True,output_bps=8)
        im=Image.fromarray(arr)
        if ori!=1: im=im.transpose(TRANS[ori])
        im.thumbnail((long_edge,long_edge),Image.Resampling.LANCZOS)
        return np.asarray(im.convert('RGB')),ori,'RAW half-size'

RASTER_EXTENSIONS={'.jpg','.jpeg','.tif','.tiff'}
IMAGE_EXTENSIONS=RAW_EXTENSIONS|RASTER_EXTENSIONS

def load_raster(path,long_edge=1600):
    from PIL import ImageOps
    with Image.open(path) as im:
        expected='JPEG' if path.suffix.lower() in ('.jpg','.jpeg') else 'TIFF'
        if im.format!=expected:
            raise ValueError('Формат файла не соответствует расширению')
        if getattr(im,'n_frames',1)!=1:
            raise ValueError('Многостраничное изображение не поддерживается')
        if im.format=='TIFF' and 37724 in im.tag_v2:
            raise ValueError('TIFF со слоями Photoshop: пропущен для безопасности')
        ori=int(im.getexif().get(274,1))
        if ori not in range(1,9): raise ValueError('Некорректная ориентация EXIF')
        # Pillow 12 applies TIFF orientation during load, removing the tag.
        # ImageOps then applies remaining orientation (JPEG etc.), only once.
        im.load()
        upright=ImageOps.exif_transpose(im)
        upright.thumbnail((long_edge,long_edge),Image.Resampling.LANCZOS)
        return np.asarray(upright.convert('RGB')),ori,expected+' preview'

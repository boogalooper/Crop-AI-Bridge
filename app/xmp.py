"""Conservative atomic sidecar editing; no RAW writes."""
from pathlib import Path
from lxml import etree as E
import os, tempfile, math
CRS='http://ns.adobe.com/camera-raw-settings/1.0/'
RDF='http://www.w3.org/1999/02/22-rdf-syntax-ns#'
X='adobe:ns:meta/'
TIFF='http://ns.adobe.com/tiff/1.0/'

def q(ns,k): return '{'+ns+'}'+k

def load(path):
    data=path.read_bytes() if path.exists() else None
    tree,ds=parse(data)
    return tree,ds,data

def parse(data):
    if data is not None:
        parser=E.XMLParser(resolve_entities=False,no_network=True,remove_blank_text=False,strip_cdata=False)
        import io
        tree=E.parse(io.BytesIO(data),parser)
        if tree.docinfo.doctype: raise ValueError('XMP with DTD is not supported')
    else:
        root=E.Element(q(X,'xmpmeta'),nsmap={'x':X})
        rdf=E.SubElement(root,q(RDF,'RDF'),nsmap={'rdf':RDF})
        E.SubElement(rdf,q(RDF,'Description'),{q(RDF,'about'):''},nsmap={'crs':CRS})
        tree=E.ElementTree(root)
    rdf=tree.getroot() if tree.getroot().tag==q(RDF,'RDF') else tree.find('.//'+q(RDF,'RDF'))
    if rdf is None: raise ValueError('Not an RDF XMP packet')
    ds=rdf.findall(q(RDF,'Description'))
    ds=[d for d in ds if d.get(q(RDF,'about'),'')=='']
    if not ds: raise ValueError('No primary XMP description')
    return tree,ds

def values(ds,ns,key):
    tag=q(ns,key); out=[]
    for d in ds:
        if tag in d.attrib: out.append(d.attrib[tag])
        out.extend(e.text or '' for e in d.findall(tag))
    return out

def val(ds,ns,key,default=None):
    v=values(ds,ns,key)
    if len(set(v))>1: raise ValueError('Conflicting XMP property '+key)
    return v[0] if v else default

def check(ds,orientation,overwrite,replace_angle=False):
    ori=val(ds,TIFF,'Orientation')
    if ori is not None and int(ori)!=orientation: return 'Изменена ориентация в XMP'
    # Existing straighten/perspective changes require a different coordinate map.
    for k in ('CropAngle','PerspectiveVertical','PerspectiveHorizontal','PerspectiveRotate','PerspectiveX','PerspectiveY','PerspectiveAspect','LensManualDistortionAmount','UprightTransformCount','UprightVersion'):
        if k=='UprightVersion': continue # version alone does not imply activation
        v=val(ds,CRS,k,'0')
        if k=='CropAngle' and overwrite and replace_angle and math.isfinite(float(v)): continue
        if not abs(float(v))<=1e-6: return 'Существующее выравнивание/геометрия: '+k
    for k,default in [('PerspectiveScale',100),('PerspectiveUpright',0)]:
        if not abs(float(val(ds,CRS,k,str(default)))-default)<=1e-6: return 'Существующая геометрия: '+k
    has=str(val(ds,CRS,'HasCrop','')).lower()
    coords=[val(ds,CRS,k) for k in ('CropLeft','CropTop','CropRight','CropBottom')]
    existing=has in ('true','1') or (has not in ('false','0') and any(v is not None for v in coords))
    if existing and not overwrite: return 'Кроп уже существует'
    return None

CROP_CLEAR=('CropWidth','CropHeight','CropUnit','CropUnits')

def crop_values(rect,angle=0.0):
    if not math.isfinite(angle) or abs(angle)>8: raise ValueError('Invalid crop angle')
    if not all(math.isfinite(v) and 0<=v<=1 for v in rect) or not(rect[0]<rect[2] and rect[1]<rect[3]): raise ValueError('Invalid normalized crop')
    l,t,r,b=rect
    data={'CropLeft':f'{l:.9f}','CropTop':f'{t:.9f}','CropRight':f'{r:.9f}','CropBottom':f'{b:.9f}', 'HasCrop':'True','HasSettings':'True','CropAngle':f'{angle:.4f}' if angle else '0'}
    return data

def write(path,tree,ds,old,rect,angle=0.0):
    data=crop_values(rect,angle)
    target=next((d for d in ds if any(k.startswith('{'+CRS+'}') for k in d.attrib) or any(isinstance(c.tag,str) and c.tag.startswith('{'+CRS+'}') for c in d)),ds[0])
    for key,v in data.items():
        tag=q(CRS,key)
        for d in ds:
            d.attrib.pop(tag,None)
            for e in d.findall(tag): d.remove(e)
        target.set(tag,v)
    # Old constrained-crop dimensions, if present, must not contradict new bounds.
    for key in CROP_CLEAR:
        tag=q(CRS,key)
        for d in ds:
            d.attrib.pop(tag,None)
            for e in d.findall(tag): d.remove(e)
    new=E.tostring(tree,encoding='UTF-8',xml_declaration=False)
    E.fromstring(new)
    current=path.read_bytes() if path.exists() else None
    if current!=old: raise RuntimeError('XMP changed during processing; skipped')
    fd,tmp=tempfile.mkstemp(prefix='.'+path.name+'.',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(new); f.flush(); os.fsync(f.fileno())
        if (path.read_bytes() if path.exists() else None)!=old: raise RuntimeError('XMP changed during processing; skipped')
        if old is None:
            # Publish without overwriting an XMP created by another application.
            if os.name=='nt': os.rename(tmp,path)
            else: os.link(tmp,path)
        else: os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

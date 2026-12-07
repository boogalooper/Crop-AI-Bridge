"""Conservative metadata-only updates. Original remains untouched until verification."""
import json, os, re, shutil, subprocess, tempfile
from pathlib import Path
import xmp

ROOT=Path(__file__).resolve().parents[1]
EXIFTOOL=ROOT/'tools'/'exiftool'/'exiftool.exe'
EXIFTOOL_VERSION='13.64'

def stamp(path):
    s=path.stat()
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def ensure_unchanged(path,old):
    if stamp(path)!=old: raise RuntimeError('Файл изменился во время обработки')

def noncrop_properties(packet):
    """Normalize common RDF attribute/element forms; reject lost old properties."""
    if not packet: return {}
    tree,_=xmp.parse(packet)
    rdf=tree.getroot() if tree.getroot().tag==xmp.q(xmp.RDF,'RDF') else tree.find('.//'+xmp.q(xmp.RDF,'RDF'))
    exclude={xmp.q(xmp.CRS,k) for k in (*xmp.CROP_CLEAR,*xmp.crop_values((0,0,1,1)))}
    about_key=xmp.q(xmp.RDF,'about')
    result={}
    def element(e):
        attrs=tuple(sorted(e.attrib.items()))
        children=tuple((c.tag,element(c)) for c in e if isinstance(c.tag,str))
        if not attrs and not children: return ('simple',e.text or '')
        return ('complex',attrs,(e.text or '').strip(),children)
    for d in rdf.findall(xmp.q(xmp.RDF,'Description')):
        about=d.get(about_key,'')
        def add(k,v):
            if k!=about_key and not (about=='' and k in exclude):
                result.setdefault((about,k),[]).append(v)
        for k,v in d.attrib.items(): add(k,('simple',v))
        for e in d:
            if isinstance(e.tag,str): add(e.tag,element(e))
    return {k:sorted(v,key=repr) for k,v in result.items()}


class ExifTool:
    def __init__(self,exe=EXIFTOOL):
        self.exe=Path(exe)
    def run(self,*args):
        # ASCII command-line options, all filenames inside a UTF-8 argument
        # stream. No shell, no interpolation, works with Cyrillic and spaces.
        if any('\n' in str(a) or '\r' in str(a) for a in args):
            raise ValueError('Перенос строки в пути не поддерживается')
        payload=('\n'.join(map(str,args))+'\n').encode('utf-8')
        proc=subprocess.run([str(self.exe),'-charset','filename=UTF8','-@','-'],input=payload,
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=300,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if proc.returncode or proc.stderr.strip():
            raise RuntimeError('ExifTool: '+(proc.stderr or proc.stdout).decode('utf-8','replace').strip()[:1000])
        return proc.stdout
    def packet(self,path):
        return self.run('-b','-XMP',path) or None
    def fingerprint(self,path):
        data=json.loads(self.run('-j','-b','-api','ImageHashType=SHA256','-ImageDataHash','-ICC_Profile','-FileType','-ImageWidth','-ImageHeight','-Orientation#',path))
        if len(data)!=1: raise RuntimeError('ExifTool: неожиданный ответ')
        d=data[0]
        if not re.fullmatch('[a-fA-F0-9]{64}',str(d.get('ImageDataHash',''))):
            raise RuntimeError('ExifTool: не удалось проверить контрольную сумму изображения')
        if 'Error' in d or 'Warning' in d: raise RuntimeError('ExifTool: '+str(d.get('Error',d.get('Warning'))))
        # Exclude SourceFile; profile included as raw binary/base64 JSON.
        return {k:d.get(k) for k in ('ImageDataHash','ICC_Profile','FileType','ImageWidth','ImageHeight','Orientation')}
    def write(self,path,old_stamp,rect,old_packet,angle=0.0):
        expected=xmp.crop_values(rect,angle)
        ensure_unchanged(path,old_stamp)
        before=self.fingerprint(path)
        # Copy, edit and validate away from original. Same volume for final replace.
        with tempfile.TemporaryDirectory(prefix='.autocrop-',dir=path.parent) as tmp:
            out=Path(tmp)/path.name
            shutil.copy2(path,out)
            ensure_unchanged(path,old_stamp)
            args=['-overwrite_original']
            args.extend(f'-XMP-crs:{key}={value}' for key,value in expected.items())
            # CropWidth/Height/Units may be obsolete constraints. ExifTool does
            # not define every historic alias, only remove ones actually present.
            _,ds=xmp.parse(old_packet)
            for key in xmp.CROP_CLEAR:
                if xmp.values(ds,xmp.CRS,key): args.append(f'-XMP-crs:{key}=')
            self.run(*args,out)
            if self.fingerprint(out)!=before:
                raise RuntimeError('Проверка пикселей/ICC/геометрии не пройдена')
            packet=self.packet(out)
            if not packet: raise RuntimeError('Встроенный XMP не записан')
            _,ds=xmp.parse(packet)
            original_props=noncrop_properties(old_packet); new_props=noncrop_properties(packet)
            if any(new_props.get(k)!=v for k,v in original_props.items()):
                raise RuntimeError('Проверка XMP: изменились другие метаданные')
            for key,value in expected.items():
                actual=xmp.val(ds,xmp.CRS,key)
                if key.startswith('Has'):
                    ok=str(actual).lower() in ('true','1')
                else:
                    try: ok=abs(float(actual)-float(value))<1e-8
                    except (TypeError,ValueError): ok=False
                if not ok: raise RuntimeError('Проверка XMP: '+key)
            for key in xmp.CROP_CLEAR:
                if xmp.values(ds,xmp.CRS,key): raise RuntimeError('Остались старые ограничения кропа: '+key)
            ensure_unchanged(path,old_stamp)
            with out.open('r+b') as f: f.flush(); os.fsync(f.fileno())
            ensure_unchanged(path,old_stamp)
            os.replace(out,path)


def check_packet(ds,ori,overwrite,replace_angle=False):
    if str(xmp.val(ds,xmp.CRS,'AlreadyApplied','False')).lower() in ('true','1'):
        return 'Настройки Camera Raw уже применены к пикселям (AlreadyApplied)'
    return xmp.check(ds,ori,overwrite,replace_angle=replace_angle)

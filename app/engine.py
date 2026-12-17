from pathlib import Path
import os, threading, queue, logging, time
from dataclasses import dataclass
# Private server: avoid nested OpenMP/BLAS pools in simultaneous RAW decodes.
# Set before numpy, rawpy, OpenCV or MediaPipe are imported.
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
    os.environ[key]='1'
import cv2
from geometry import crop_rect, tilted_crop, rotated_corners, tilted_to_sensor, union
from raw_preview import RAW_EXTENSIONS,RASTER_EXTENSIONS,IMAGE_EXTENSIONS,load_raw,load_raster
from embedded import ExifTool, stamp, ensure_unchanged, check_packet
from scene_tilt import choose_angle, estimate_scene
import xmp
ROOT=Path(__file__).resolve().parents[1]
logging.basicConfig(filename=ROOT/'autocrop.log',level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',encoding='utf-8')
MODES={'Полностью':'full','По колено':'knee','По бедра':'hips','По пояс':'waist','По грудь':'chest','Голова и плечи':'head_shoulders'}
RATIOS=['Свободные','Исходные','2:3','3:4','4:5','1:1']
DEFAULTS={'mode':'По пояс','ratio':'Свободные','top':8,'bottom':5,'side':8,'threshold':0.25,'recursive':True,'overwrite':False,'strict':False,'device':'cpu','workers':0,'folder':''}
WORKER_CHOICES=(0,1,2,4,6,8)

def worker_budget(requested,count,cpu=None):
    cpu=max(1,cpu if cpu is not None else (os.cpu_count() or 1))
    if requested not in WORKER_CHOICES: raise ValueError('Недопустимое число потоков')
    # Conservative default: account for MediaPipe's own native workers too.
    workers=min(count,cpu,requested or min(4,max(1,cpu//4)))
    return workers,min(4 if workers==1 else 2,max(1,cpu//max(1,workers*2)))

def iter_images(paths,recursive,stop=None,issues=None):
    """Walk each directory once, even for overlapping Bridge selections."""
    seen=set()
    def stopped(): return stop is not None and stop.is_set()
    def onerror(error):
        logging.warning('Недоступный источник: %s',error)
        if issues is not None: issues.append(str(error))
    for item in paths:
        if stopped(): return
        p=Path(item)
        if any(part.startswith('.autocrop-') for part in p.parts): continue
        try:
            if p.is_file():
                if p.suffix.lower() in IMAGE_EXTENSIONS: yield p.resolve(strict=True)
                continue
            if not p.is_dir():
                onerror(p)
                continue
            root=p.resolve(strict=True)
        except (OSError,RuntimeError) as exc:
            onerror(exc)
            continue
        if root in seen: continue
        for current,dirs,names in os.walk(root,onerror=onerror,followlinks=False):
            if stopped(): return
            here=Path(current)
            if here in seen:
                dirs.clear()
                continue
            seen.add(here)
            if recursive:
                dirs[:]=sorted((d for d in dirs if not d.startswith('.autocrop-')
                    and here/d not in seen and not is_junction(here/d)),key=str.casefold)
            else: dirs.clear()
            for name in sorted(names,key=str.casefold):
                if stopped(): return
                if name.startswith('.autocrop-') or os.path.splitext(name)[1].lower() not in IMAGE_EXTENSIONS: continue
                f=here/name
                try:
                    if f.is_symlink(): continue
                    if f.is_file(): yield f
                    else: onerror(f)
                except OSError as exc: onerror(exc)

def is_junction(path):
    if os.name!='nt': return False
    # Python 3.11 has no Path.is_junction(). Avoid cycles through reparse points.
    import stat
    try: return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError: return True

def collect(paths,recursive,stop=None,issues=None):
    return sorted(set(iter_images(paths,recursive,stop,issues)),key=lambda p:str(p).casefold())

def external_target(p):
    # One directory enumeration, and stat only matching RAW names. Keep the
    # previous collision policy (including DNG with the same base name).
    stem=p.stem.casefold(); prefix=stem+'.'; name=prefix+'xmp'
    siblings=0; matches=[]
    with os.scandir(p.parent) as entries:
        for entry in entries:
            folded=entry.name.casefold()
            if not folded.startswith(prefix): continue
            if folded==name: matches.append(Path(entry.path))
            elif folded[len(stem):] in RAW_EXTENSIONS and entry.is_file(): siblings+=1
    if len(matches)>1: raise ValueError('Несколько XMP с одинаковым именем')
    return (matches[0] if matches else p.with_suffix('.xmp')),siblings

class TargetIndex:
    """Job-local discovery only. Commit always checks the live directory."""
    def __init__(self):
        self.lock=threading.Lock()
        self.dirs={}

    def lookup(self,p):
        with self.lock:
            if p.parent not in self.dirs:
                counts={}; sidecars={}
                with os.scandir(p.parent) as entries:
                    for entry in entries:
                        base,ext=os.path.splitext(entry.name)
                        key=base.casefold()
                        if ext.lower()=='.xmp':
                            sidecars.setdefault(key,[]).append(Path(entry.path))
                        elif ext.lower() in RAW_EXTENSIONS:
                            counts[key]=counts.get(key,0)+1
                self.dirs[p.parent]=counts,sidecars
            counts,sidecars=self.dirs[p.parent]
        key=p.stem.casefold()
        matches=sidecars.get(key,[])
        if len(matches)>1: raise ValueError('Несколько XMP с одинаковым именем')
        if counts.get(key,0)!=1: return external_target(p)
        return (matches[0] if matches else p.with_suffix('.xmp')),1

@dataclass
class Result:
    path: Path
    status: str
    detail: str=''
    dest: Path|None=None
    original_stamp: tuple|None=None
    packet: bytes|None=None
    rect: tuple|None=None
    angle: float=0.0
    embedded: bool=False
    read_time: float=0
    preview_time: float=0
    infer_time: float=0
    source: str=''


def analyze(p,cfg,det,exif,stopped):
    """Only read and analyze; no worker can change an image or sidecar."""
    result=Result(p,'Пропущено')
    t=time.perf_counter()
    try:
        if stopped(): result.status='Отменено'; return result
        ext=p.suffix.lower(); raster=ext in RASTER_EXTENSIONS
        result.embedded=raster or ext=='.dng'
        if not result.embedded:
            result.dest,siblings=cfg['_targets'].lookup(p) if '_targets' in cfg else external_target(p)
            if siblings>1: result.detail='Несколько RAW для одного XMP'; return result
        result.original_stamp=stamp(p)
        if result.embedded: result.packet=exif.packet(p)
        else: result.packet=result.dest.read_bytes() if result.dest.exists() else None
        _,ds=xmp.parse(result.packet)
        # Existing crops can be skipped without decoding RAW. Check orientation
        # later for images that might actually be changed.
        if not cfg['overwrite']:
            has=str(xmp.val(ds,xmp.CRS,'HasCrop','')).lower()
            coords=[xmp.val(ds,xmp.CRS,k) for k in ('CropLeft','CropTop','CropRight','CropBottom')]
            if has in ('true','1') or (has not in ('false','0') and any(v is not None for v in coords)):
                result.detail='Кроп уже существует'; return result
        result.read_time=time.perf_counter()-t
        if stopped(): result.status='Отменено'; return result
        t=time.perf_counter()
        rgb,ori,source=load_raster(p) if raster else load_raw(p,strict=cfg['strict']); h,w=rgb.shape[:2]
        result.preview_time=time.perf_counter()-t; result.source=source
        reason=check_packet(ds,ori,cfg['overwrite'],replace_angle=cfg.get('tilt',False))
        if reason: result.detail=reason; return result
        if stopped(): result.status='Отменено'; return result
        t=time.perf_counter()
        pose = {}
        count,box,note=subject_box(rgb,cfg,det,stopped,pose=pose)
        if stopped(): result.status='Отменено'; return result
        if not count: result.detail='Люди не найдены'; result.infer_time=time.perf_counter()-t; return result
        rect,angle,clips_subject = calculate_crop(box,w,h,cfg,pose)
        result.rect,result.angle = tilted_to_sensor(rect,w,h,ori,angle)
        if cfg.get('tilt',False):
            note += f'; поворот {angle:+.1f}° ({pose["source"]})' if angle else '; без поворота'
        result.infer_time=time.perf_counter()-t
        result.status='Готово'
        result.detail=f'{count} чел.; {note}; {source}; XMP {tuple(round(v,4) for v in result.rect)}'+('; объект частично за рамкой заданных пропорций' if clips_subject else '')
    except Exception as e:
        result.status='Ошибка'; result.detail=str(e); logging.exception('Analysis: %s',p)
    return result


def commit(result,exif,stop):
    """Single writer, with the original metadata snapshot and file checks."""
    if stop.is_set(): return False
    p=result.path
    ensure_unchanged(p,result.original_stamp)
    angle_kw = {'angle':result.angle} if result.angle else {}
    if result.embedded:
        if stop.is_set(): return False
        exif.write(p,result.original_stamp,result.rect,result.packet,**angle_kw)
    else:
        dest,siblings=external_target(p)
        if siblings!=1 or dest!=result.dest or dest.is_symlink():
            raise RuntimeError('Назначение XMP изменилось во время обработки')
        tree,ds=xmp.parse(result.packet)
        if stop.is_set(): return False
        ensure_unchanged(p,result.original_stamp)
        xmp.write(dest,tree,ds,result.packet,result.rect,**angle_kw)
    return True




def _ratio_value(label,w,h):
    if label=='Исходные': return w/h
    if label=='Свободные': return None
    a,b=map(int,label.split(':')); return a/b if w<=h else b/a

def isolated_portrait(rgb,boxes,det):
    """Only consider one interior figure separated from narrow edge fragments."""
    h,w=rgb.shape[:2]
    interior=[]; sides=set()
    for x0,y0,x1,y1 in boxes:
        if x0<=w*.02 and x1<=w*.24: sides.add('left')
        elif x1>=w*.98 and x0>=w*.76: sides.add('right')
        else: interior.append((x0,y0,x1,y1))
    if len(interior)!=1 or not sides: return None
    main=interior[0]
    l,t,r,b=main
    if l<.04*w or r>.96*w or b-t<.40*h: return None
    for box in boxes:
        if tuple(box)==main: continue
        x0,y0,x1,y1=box
        if max(l-x1,x0-r)<.12*w or x1-x0>.85*(r-l): return None
    faces=det.face_centers(rgb)
    if len(faces)!=1: return None
    x,y=faces[0]
    if not (l<=x<=r and t<=y<=t+.55*(b-t)): return None
    # Check the edge again at a larger relative scale before excluding it.
    for side in sides:
        strip=rgb[:,:int(w*.32)] if side=='left' else rgb[:,int(w*.68):]
        if det.face_count(strip): return None
    return main

def subject_box(rgb,cfg,det,stopped=lambda:False,variants=None,pose=None):
    boxes=det.people(rgb,cfg['threshold'])
    if not boxes or stopped(): return 0,None,''
    main=isolated_portrait(rgb,boxes,det) if len(boxes)>1 else None
    kept=[main] if main is not None else boxes
    # Preview caches both geometries so toggling needs no new inference.
    center = len(kept)==1 and pose is not None and (variants is not None or cfg.get('center',True))
    if center:
        det.preview_pose={}
        pose.pop('axes',None)
        pose.pop('heads',None)
    try:
        result=frame_subject(rgb,cfg,det,stopped,variants,kept,main is not None,pose)
        if center and result[0]==1 and not stopped() and not pose.get('extra_faces'):
            try:
                read_pose=getattr(det,'cached_pose',None)
                data=read_pose(rgb,kept[0]) if read_pose else None
                if isinstance(data,tuple) and len(data)==4:
                    from detector import portrait_axis, head_anchor
                    boxes={v[1] for v in variants.values()} if variants else {result[1]}
                    pose['axes']={box:portrait_axis(data,box) for box in boxes}
                    pose['heads']={box:head_anchor(data,box) for box in boxes}
            except Exception:
                logging.exception('Portrait centering unavailable')
    finally:
        if center or cfg.get('tilt',False) or variants is not None:
            det.preview_pose=None
    if main is None: return result
    def marked(value):
        count,box,note=value
        return count,box,note+' (помеха у края исключена)'
    if variants is not None:
        for label in variants: variants[label]=marked(variants[label])
    return marked(result)

def frame_subject(rgb,cfg,det,stopped,variants,boxes,face_verified,pose):
    h,w=rgb.shape[:2]
    subject=union(boxes)
    mode=MODES[cfg['mode']]
    note='полностью'
    is_portrait = len(boxes)==1
    if is_portrait and not face_verified and det.face_count(rgb)>=2:
        if pose is not None: pose['extra_faces']=True
        is_portrait = False
        subject=(0,0,w,h)
        note='полный кадр (обнаружены дополнительные лица)'
    if is_portrait:
        if cfg.get('tilt',False) and pose is not None and 'angle' not in pose and not stopped():
            det.preview_pose={}
            body = det.body_tilt(rgb,subject)
            scene = estimate_scene(rgb,subject,stopped)
            pose['angle'],pose['source'] = choose_angle(scene,body)
        if variants is not None and mode!='full':
            if det.preview_pose is None: det.preview_pose={}
            variants['Полностью']=(1,subject,note)
            for label,code in MODES.items():
                if code=='full': continue
                cropped,ok=det.portrait(rgb,subject,code)
                variants[label]=(1,cropped,(label+' (оценка позы)' if ok=='estimated' else label) if ok else 'полностью (поза не определена)')
            return variants[cfg['mode']]
        elif mode!='full' and not stopped():
            subject,ok=det.portrait(rgb,subject,mode)
            note=(cfg['mode']+' (оценка позы)' if ok=='estimated' else cfg['mode']) if ok else 'полностью (поза не определена)'
    if variants is not None:
        labels=[cfg['mode']] if len(boxes)==1 and note=='полностью' else MODES
        for label in labels: variants[label]=(len(boxes),subject,note)
    return len(boxes),subject,note

def calculate_crop(box,w,h,cfg,pose):
    ratio = _ratio_value(cfg['ratio'],w,h)
    margins = (cfg['top'],cfg['bottom'],cfg['side'])
    angle = pose.get('angle',0.0)
    if angle:
        rect,angle,clipped = tilted_crop(box,w,h,margins,ratio,angle)
    else:
        rect,clipped = crop_rect(box,w,h,margins,ratio)
    if not cfg.get('center',True):
        return rect,angle,clipped
    from geometry import center_portrait
    axis=pose.get('axes',{}).get(box)
    head=pose.get('heads',{}).get(box)
    body=rect
    if axis is not None and not clipped:
        body=center_portrait(rect,box,axis,w,h,angle,ratio is None,cfg['side'])
    if head and head[2]>0:
        safe,anchor,weight=head
        # Both endpoints use the same local vertical cut and angle. Interpolating
        # their edges keeps the frame inside the image, including after tilt.
        close=center_portrait(rect,safe,anchor,w,h,angle,False,cfg['side'])
        rect=tuple((1-weight)*u+weight*v for u,v in zip(body,close))
    else:
        rect=body
    return rect,angle,clipped

def preview_one(path,cfg,preview_dir,threads=2,cache=None,document=False,geometry_only=False):
    from detector import Detector
    from PIL import Image, ImageDraw
    import uuid
    preview_dir=Path(preview_dir)
    p=Path(path)
    if p.suffix.lower() not in IMAGE_EXTENSIONS: raise ValueError('Неподдерживаемый формат')
    if cache is None: cache={}
    key=(p,stamp(p),cfg['strict'],cfg['threshold'],cfg.get('tilt',False))
    if key!=cache.get('key') or cfg['mode'] not in cache['variants']:
        rgb,ori,source=load_raster(p) if p.suffix.lower() in RASTER_EXTENSIONS else load_raw(p,strict=cfg['strict'])
        h,w=rgb.shape[:2]
        det=Detector(threads=max(1,int(threads)))
        variants={}
        pose=cache['pose'].copy() if key==cache.get('key') else {}
        try: count,subject,note=subject_box(rgb,cfg,det,variants=variants,pose=pose)
        finally: det.close()
        ensure_unchanged(p,key[1])
        if not count: raise RuntimeError('Люди не найдены')
        im=Image.fromarray(rgb)
        im.thumbnail((440,520),Image.Resampling.LANCZOS)
        cache.update(key=key,data=(im,w,h,source),variants=variants,pose=pose)
    im,w,h,source=cache['data']
    count,subject,note=cache['variants'][cfg['mode']]
    crop,angle,clips_subject=calculate_crop(subject,w,h,cfg,cache['pose'])
    if cfg.get('tilt',False):
        note += f', угол {angle:+.1f}° ({cache["pose"]["source"]})' if angle else ', без поворота'
    detail = f'{count} чел., {note}' + (' (объект частично за рамкой)' if clips_subject else '')
    if document:
        l,t,r,b=crop
        payload=(l/w,t/h,r/w,b/h,angle)
        if geometry_only:
            return payload,detail
    preview_dir.mkdir(parents=True,exist_ok=True)
    canvas=Image.new('RGB',(440,520),(42,42,42))
    dx,dy=(440-im.width)//2,(520-im.height)//2
    canvas.paste(im,(dx,dy))
    draw=ImageDraw.Draw(canvas)
    def frame(rect,color):
        l,t,r,b=rect
        x=round(l*im.width/w); y=round(t*im.height/h)
        draw.rectangle((dx+x,dy+y,dx+max(x,round(r*im.width/w)-1),dy+max(y,round(b*im.height/h)-1)),outline=color,width=2)
    frame(subject,(46,204,64))
    if angle:
        outline = [(dx+min(im.width-1,round(x*im.width/w)),
                    dy+min(im.height-1,round(y*im.height/h))) for x,y in rotated_corners(crop,angle)]
        draw.line(outline+[outline[0]],fill=(240,48,48),width=2)
    else:
        frame(crop,(240,48,48))
    out=preview_dir/(uuid.uuid4().hex+'.png')
    canvas.save(out,format='PNG',compress_level=1)
    old=cache.get('last'); cache['last']=out
    if old:
        try: old.unlink(missing_ok=True)
        except OSError: pass
    if document:
        return out,detail,payload
    return out,f'{p.name} — {detail}, {source}'

def process(paths,cfg,stop,emit):
    began=time.perf_counter()
    issues=[]
    emit('log','Поиск фотографий…')
    files=collect(paths,cfg['recursive'],stop,issues)
    warning=f' Недоступных источников: {len(issues)}. См. журнал.' if issues else ''
    if stop.is_set(): emit('log','Остановлено при поиске фотографий.'); return 'cancelled'
    cfg=dict(cfg,_targets=TargetIndex())
    emit('log',f'Фотографий: {len(files)}')
    if not files:
        emit('log','Поддерживаемые фотографии не найдены. Записано XMP: 0. Проверьте источник.'+warning)
        return 'done'
    counts={}; reasons={}; sources={}; external=0; embedded=0; done=0
    times=dict(read=0.,preview=0.,inference=0.,write=0.)
    from detector import Detector
    n,threads=worker_budget(cfg.get('workers',0),len(files))
    cv2.setNumThreads(1) # once, before concurrent calls to OpenCV
    tasks=queue.Queue(); results=queue.Queue(); abort=threading.Event()
    stopped=lambda: stop.is_set() or abort.is_set()
    exif=ExifTool() # immutable path; each call starts its own subprocess
    emit('progress',(0,len(files)))
    emit('log',f'Загрузка моделей: {n} анализаторов, ONNX — {threads} пот. на каждый…')

    def worker():
        det=None
        try:
            try:
                det=Detector(threads=threads)
                results.put(('ready',det.provider))
            except BaseException as e:
                logging.exception('Detector initialization failed')
                results.put(('init_error',str(e))); return
            while True:
                p=tasks.get()
                if p is None: return
                try:
                    r=analyze(p,cfg,det,exif,stopped)
                except BaseException as e:
                    logging.exception('Unexpected analysis failure: %s',p)
                    r=Result(p,'Ошибка',str(e))
                results.put(('result',r))
        finally:
            if det is not None:
                try: det.close()
                except Exception: logging.exception('Detector close failed')

    pool=[]
    try:
        for i in range(n):
            thread=threading.Thread(target=worker,name=f'AutoCrop-analysis-{i+1}')
            thread.start(); pool.append(thread)
        errors=[]
        for _ in pool:
            kind,value=results.get()
            if kind=='init_error': errors.append(value)
        if errors: raise RuntimeError('Не удалось загрузить модели: '+'; '.join(errors))
        emit('log',f'CPU: {n} параллельных фотографий, {threads} пот. ONNX на анализатор')
        it=iter(files); pending=0
        def submit():
            nonlocal pending
            if stopped(): return
            p=next(it,None)
            if p is not None: tasks.put(p); pending+=1
        for _ in pool: submit()
        while pending:
            _,r=results.get(); pending-=1
            if stopped(): continue
            # Refill the analysis slot before committing, so disk writes can
            # overlap the next inference. At most n pending results/tasks.
            submit()
            times['read']+=r.read_time; times['preview']+=r.preview_time; times['inference']+=r.infer_time
            if r.source: sources[r.source]=sources.get(r.source,0)+1
            if r.status=='Готово':
                t=time.perf_counter()
                try:
                    if not commit(r,exif,stop): continue
                    if r.embedded: embedded+=1
                    else: external+=1
                    r.status='Записано'
                except Exception as e:
                    r.status='Ошибка'; r.detail=str(e); logging.exception('Write: %s',r.path)
                finally: times['write']+=time.perf_counter()-t
            if r.status=='Отменено': continue
            counts[r.status]=counts.get(r.status,0)+1
            if r.status in ('Ошибка','Пропущено'):
                reason=r.detail if r.status=='Пропущено' else 'Ошибка обработки (см. журнал)'
                reasons[reason]=reasons.get(reason,0)+1
            done+=1
            emit('file',(r.status,r.path.name,r.detail))
            emit('log',f'{r.status}: {r.path} — {r.detail}'); emit('progress',(done,len(files)))
    finally:
        abort.set()
        for _ in pool: tasks.put(None)
        for thread in pool: thread.join()
    elapsed=time.perf_counter()-began
    logging.info('Performance: workers=%s ORT_threads=%s wall=%.2fs done=%s sources=%s cumulative_seconds=%s',n,threads,elapsed,done,sources,{k:round(v,2) for k,v in times.items()})
    cancelled=stop.is_set() and done<len(files)
    summary=('Остановлено.' if cancelled else 'Завершено.')
    summary+=f"\nЗаписано XMP: {counts.get('Записано',0)}; пропущено: {counts.get('Пропущено',0)}; ошибок: {counts.get('Ошибка',0)}.\nВнешние: {external}; встроенные: {embedded}."
    summary+=warning
    summary+=f'\nВремя: {elapsed:.1f} с; анализаторов: {n}.'
    for reason,k in sorted(reasons.items(),key=lambda item:(-item[1],item[0]))[:2]: summary+=f'\n{k}: {reason}'
    if reasons: summary+='\nПодробности: autocrop_server.log'
    emit('log',summary)
    return 'cancelled' if cancelled else 'done'

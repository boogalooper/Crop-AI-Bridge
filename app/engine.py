from pathlib import Path
import os, threading, queue, logging, time
from dataclasses import dataclass
# Private server: avoid nested OpenMP/BLAS pools in simultaneous RAW decodes.
# Set before numpy, rawpy, OpenCV or MediaPipe are imported.
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
    os.environ[key]='1'
from geometry import crop_rect, visual_to_sensor, union
from raw_preview import RAW_EXTENSIONS,RASTER_EXTENSIONS,IMAGE_EXTENSIONS,load_raw,load_raster
from embedded import ExifTool, stamp, ensure_unchanged, check_packet
import xmp
ROOT=Path(__file__).resolve().parents[1]
CONFIG=ROOT/'settings.json'
logging.basicConfig(filename=ROOT/'autocrop.log',level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',encoding='utf-8')
MODES={'Полностью':'full','По пояс':'waist','По грудь':'chest'}
RATIOS=['Свободные','Исходные','2:3','3:4','4:5','1:1']
DEFAULTS={'mode':'Полностью','ratio':'Свободные','top':'8','bottom':'5','side':'8','threshold':'0.25','recursive':True,'overwrite':False,'strict':False,'device':'cpu','workers':0,'folder':''}
WORKER_CHOICES=(0,1,2,4,6,8)

def worker_budget(requested,count,cpu=None):
    cpu=max(1,cpu if cpu is not None else (os.cpu_count() or 1))
    if requested not in WORKER_CHOICES: raise ValueError('Недопустимое число потоков')
    # Conservative default: account for MediaPipe's own native workers too.
    workers=min(count,cpu,requested or min(4,max(1,cpu//4)))
    return workers,min(4 if workers==1 else 2,max(1,cpu//max(1,workers*2)))

def collect(paths,recursive):
    files=set()
    for p in paths:
        p=Path(p)
        if p.is_file(): candidates=[p]
        elif p.is_dir(): candidates=p.rglob('*') if recursive else p.iterdir()
        else: continue
        for f in candidates:
            if f.suffix.lower() in IMAGE_EXTENSIONS and f.is_file() and not any(part.startswith('.autocrop-') for part in f.parts): files.add(f.resolve())
    return sorted(files,key=lambda p:str(p).casefold())

def external_target(p):
    # One directory enumeration, and stat only matching RAW names. Keep the
    # previous collision policy (including DNG with the same base name).
    stem=p.stem.casefold(); name=p.with_suffix('.xmp').name.casefold()
    siblings=0; matches=[]
    with os.scandir(p.parent) as entries:
        for entry in entries:
            if entry.name.casefold()==name: matches.append(Path(entry.path))
            base,ext=os.path.splitext(entry.name)
            if base.casefold()==stem and ext.lower() in RAW_EXTENSIONS and entry.is_file(): siblings+=1
    if len(matches)>1: raise ValueError('Несколько XMP с одинаковым именем')
    return (matches[0] if matches else p.with_suffix('.xmp')),siblings

@dataclass
class Result:
    path: Path
    status: str
    detail: str=''
    dest: Path|None=None
    original_stamp: tuple|None=None
    packet: bytes|None=None
    rect: tuple|None=None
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
            result.dest,siblings=external_target(p)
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
        reason=check_packet(ds,ori,cfg['overwrite'])
        if reason: result.detail=reason; return result
        if stopped(): result.status='Отменено'; return result
        t=time.perf_counter()
        boxes=det.people(rgb,cfg['threshold'])
        if not boxes: result.detail='Люди не найдены'; result.infer_time=time.perf_counter()-t; return result
        if stopped(): result.status='Отменено'; return result
        box=union(boxes); mode=MODES[cfg['mode']]; note='полностью'
        if len(boxes)==1:
            if det.face_count(rgb)>=2:
                box=(0,0,w,h); note='полный кадр (обнаружены дополнительные лица)'
            elif mode!='full':
                if stopped(): result.status='Отменено'; return result
                box,ok=det.portrait(rgb,box,mode); note=cfg['mode'] if ok else 'полностью (поза не определена)'
        ratio=None
        if cfg['ratio']=='Исходные': ratio=w/h
        elif cfg['ratio']!='Свободные':
            a,b=map(int,cfg['ratio'].split(':')); ratio=a/b if w<=h else b/a
        rect,fallback=crop_rect(box,w,h,(cfg['top'],cfg['bottom'],cfg['side']),ratio)
        result.rect=visual_to_sensor(rect,w,h,ori)
        result.infer_time=time.perf_counter()-t
        result.status='Готово'
        result.detail=f'{len(boxes)} чел.; {note}; {source}; XMP {tuple(round(v,4) for v in result.rect)}'+('; свободный формат (не помещается)' if fallback else '')
    except Exception as e:
        result.status='Ошибка'; result.detail=str(e); logging.exception('Analysis: %s',p)
    return result


def commit(result,exif,stop):
    """Single writer, with the original metadata snapshot and file checks."""
    if stop.is_set(): return False
    p=result.path
    ensure_unchanged(p,result.original_stamp)
    if result.embedded:
        if stop.is_set(): return False
        exif.write(p,result.original_stamp,result.rect,result.packet)
    else:
        dest,siblings=external_target(p)
        if siblings>1 or dest!=result.dest:
            raise RuntimeError('Назначение XMP изменилось во время обработки')
        tree,ds=xmp.parse(result.packet)
        if stop.is_set(): return False
        xmp.write(dest,tree,ds,result.packet,result.rect)
    return True


def process(paths,cfg,stop,emit):
    from detector import Detector
    import cv2
    files=collect(paths,cfg['recursive']); emit('log',f'Фотографий: {len(files)}')
    if not files:
        emit('log','Поддерживаемые фотографии не найдены. Записано XMP: 0. Проверьте источник.')
        return
    counts={}; reasons={}; sources={}; external=0; embedded=0; done=0
    times=dict(read=0.,preview=0.,inference=0.,write=0.)
    began=time.perf_counter()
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
            emit('log',f'{r.status}: {r.path} — {r.detail}'); emit('progress',(done,len(files)))
    finally:
        abort.set()
        for _ in pool: tasks.put(None)
        for thread in pool: thread.join()
    elapsed=time.perf_counter()-began
    logging.info('Performance: workers=%s ORT_threads=%s wall=%.2fs done=%s sources=%s cumulative_seconds=%s',n,threads,elapsed,done,sources,{k:round(v,2) for k,v in times.items()})
    summary=('Остановлено.' if stop.is_set() else 'Завершено.')
    summary+=f"\nЗаписано XMP: {counts.get('Записано',0)}; пропущено: {counts.get('Пропущено',0)}; ошибок: {counts.get('Ошибка',0)}.\nВнешние: {external}; встроенные: {embedded}."
    summary+=f'\nВремя: {elapsed:.1f} с; анализаторов: {n}.'
    for reason,k in sorted(reasons.items(),key=lambda item:-item[1])[:2]: summary+=f'\n{k}: {reason}'
    if reasons: summary+='\nПодробности: autocrop_server.log'
    emit('log',summary)

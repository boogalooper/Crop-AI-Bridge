from pathlib import Path
import sys, json, os, threading, queue, traceback, logging
from geometry import crop_rect, visual_to_sensor, union
from raw_preview import RAW_EXTENSIONS,RASTER_EXTENSIONS,IMAGE_EXTENSIONS,load_raw,load_raster
from embedded import ExifTool, stamp, ensure_unchanged, check_packet
import xmp
ROOT=Path(__file__).resolve().parents[1]
CONFIG=ROOT/'settings.json'
logging.basicConfig(filename=ROOT/'autocrop.log',level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',encoding='utf-8')
MODES={'Полностью':'full','По пояс':'waist','По грудь':'chest'}
RATIOS=['Свободные','Исходные','2:3','3:4','4:5','1:1']
DEFAULTS={'mode':'Полностью','ratio':'Свободные','top':'8','bottom':'5','side':'8','threshold':'0.25','recursive':True,'overwrite':False,'strict':False,'device':'cpu','folder':''}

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

def sidecar(p):
    matches=[f for f in p.parent.iterdir() if f.name.casefold()==p.with_suffix('.xmp').name.casefold()]
    if len(matches)>1: raise ValueError('Несколько XMP с одинаковым именем')
    return matches[0] if matches else p.with_suffix('.xmp')

def process(paths,cfg,stop,emit):
    from detector import Detector
    files=collect(paths,cfg['recursive']); emit('log',f'Фотографий: {len(files)}')
    if not files:
        emit('log','Поддерживаемые фотографии не найдены. Записано XMP: 0. Проверьте источник.')
        return
    counts={}; reasons={}; external=0; embedded=0
    exif=ExifTool()
    emit('progress',(0,len(files)))
    emit('log','Загрузка моделей…')
    det=Detector(); emit('log','Детектор: '+det.provider)
    try:
        for i,p in enumerate(files):
            if stop.is_set(): break
            emit('log','Обработка: '+p.name)
            status='Ошибка'; detail=''
            try:
                ext=p.suffix.lower(); dng=ext=='.dng'; raster=ext in RASTER_EXTENSIONS
                use_embedded=raster or dng
                is_external=not use_embedded
                dest=sidecar(p) if is_external else None
                siblings=0 if use_embedded else sum(1 for f in p.parent.iterdir() if f.is_file() and f.stem.casefold()==p.stem.casefold() and f.suffix.lower() in RAW_EXTENSIONS)
                if is_external and siblings>1: status='Пропущено'; detail='Несколько RAW для одного XMP'
                else:
                    original_stamp=stamp(p); packet=None
                    if use_embedded:
                        packet=exif.packet(p)
                        tree,ds=xmp.parse(packet); old=None
                    else:
                        tree,ds,old=xmp.load(dest)
                    rgb,ori,source=load_raster(p) if raster else load_raw(p,strict=cfg['strict']); h,w=rgb.shape[:2]
                    reason=check_packet(ds,ori,cfg['overwrite'])
                    if reason: status='Пропущено'; detail=reason
                    else:
                        boxes=det.people(rgb,cfg['threshold'])
                        if not boxes: status='Пропущено'; detail='Люди не найдены'
                        else:
                            box=union(boxes); mode=MODES[cfg['mode']]; note='полностью'
                            if len(boxes)==1:
                                # A second face check guards against an occluded person missed by YOLOX.
                                if det.face_count(rgb)>=2:
                                    box=(0,0,w,h); note='полный кадр (обнаружены дополнительные лица)'
                                elif mode!='full':
                                    box,ok=det.portrait(rgb,box,mode); note=cfg['mode'] if ok else 'полностью (поза не определена)'
                            ratio=None
                            if cfg['ratio']=='Исходные': ratio=w/h
                            elif cfg['ratio']!='Свободные':
                                a,b=map(int,cfg['ratio'].split(':')); ratio=a/b if w<=h else b/a
                            rect,fallback=crop_rect(box,w,h,(cfg['top'],cfg['bottom'],cfg['side']),ratio)
                            normalized=visual_to_sensor(rect,w,h,ori)
                            if stop.is_set(): break
                            ensure_unchanged(p,original_stamp)
                            if use_embedded:
                                exif.write(p,original_stamp,normalized,packet); embedded+=1
                            else:
                                xmp.write(dest,tree,ds,old,normalized); external+=1
                            status='Записано'
                            detail=f'{len(boxes)} чел.; {note}; {source}; XMP {tuple(round(v,4) for v in normalized)}'+('; свободный формат (не помещается)' if fallback else '')
            except Exception as e:
                detail=str(e); logging.exception('File: %s',p)
            counts[status]=counts.get(status,0)+1
            if status in ('Ошибка','Пропущено'):
                reason=detail if status=='Пропущено' else 'Ошибка обработки (см. журнал)'
                reasons[reason]=reasons.get(reason,0)+1
            emit('log',f'{status}: {p} — {detail}'); emit('progress',(i+1,len(files)))
        summary=('Остановлено.' if stop.is_set() else 'Завершено.')
        summary+=f"\nЗаписано XMP: {counts.get('Записано',0)}; пропущено: {counts.get('Пропущено',0)}; ошибок: {counts.get('Ошибка',0)}.\nВнешние: {external}; встроенные: {embedded}."
        for reason,n in sorted(reasons.items(),key=lambda item:-item[1])[:2]:
            summary+=f'\n{n}: {reason}'
        if reasons: summary+='\nПодробности: autocrop_server.log'
        emit('log',summary)
    finally: det.close()

"""Pure geometry; rectangles are x0,y0,x1,y1 in visual pixels."""
from math import isfinite


def union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def crop_rect(box, width, height, margins, ratio=None):
    x0,y0,x1,y1=box
    if not all(map(isfinite,box)) or not (0<=x0<x1<=width and 0<=y0<y1<=height):
        raise ValueError('Invalid subject rectangle')
    top,bottom,side=margins
    if not all(isfinite(v) and 0<=v<=100 for v in margins):
        raise ValueError('Margins must be 0–100%')
    bw,bh=x1-x0,y1-y0
    l=max(0,x0-bw*side/100); r=min(width,x1+bw*side/100)
    t=max(0,y0-bh*top/100); b=min(height,y1+bh*bottom/100)
    if ratio is None:
        return (l,t,r,b),False
    if not isfinite(ratio) or ratio <= 0:
        raise ValueError('Invalid crop ratio')

    max_height = min(height, width / ratio)
    crop_height = min(max(b-t, (r-l)/ratio), max_height)
    crop_width = min(width, crop_height * ratio)
    tolerance = 1e-6
    clips_subject = bw > crop_width + tolerance or bh > crop_height + tolerance

    def position(start, end, padded_start, padded_end, size, limit, prefer_start=False):
        if end - start > size + tolerance:
            # Keep the top of a tall subject, or center a subject too wide to fit.
            origin = start if prefer_start else (start + end - size) / 2
            return min(max(0, origin), limit - size)

        center = (padded_start + padded_end - size) / 2
        if padded_end - padded_start <= size:
            start, end = padded_start, padded_end
        low = max(0, end - size)
        high = min(start, limit - size)
        return min(max(center, low), max(low, high))

    left = position(x0, x1, l, r, crop_width, width)
    top = position(y0, y1, t, b, crop_height, height, prefer_start=True)
    return (left, top, min(width, left+crop_width), min(height, top+crop_height)), clips_subject



def visual_to_sensor(rect,w,h,orientation):
    l,t,r,b=rect
    def inverse(x,y):
        return {1:(x,y),2:(1-x,y),3:(1-x,1-y),4:(x,1-y),5:(y,x),6:(y,1-x),7:(1-y,1-x),8:(1-y,x)}[orientation]
    pts=[inverse(x/w,y/h) for x in (l,r) for y in (t,b)]
    return tuple(max(0,min(1,v)) for v in (min(p[0] for p in pts),min(p[1] for p in pts),max(p[0] for p in pts),max(p[1] for p in pts)))


def portrait_bottom(points, mode, box):
    a,b,c,d=box
    def pair(i,j,minvis=.55):
        p,q=points[i],points[j]
        if min(p[2],q[2])<minvis: return None
        return ((p[0]+q[0])/2,(p[1]+q[1])/2)
    shoulders=pair(11,12)
    hips=pair(23,24)
    knees=pair(25,26,.45)
    if shoulders is None or hips is None:
        return None
    torso=hips[1]-shoulders[1]
    if torso < (d-b)*.12:
        return None
    if mode=='head_shoulders':
        y=shoulders[1] + torso*0.12
    elif mode=='chest':
        y=shoulders[1] + torso*0.43
    elif mode=='waist':
        y=shoulders[1] + torso*0.78
    elif mode=='hips':
        if knees is not None and knees[1]>hips[1]:
            y=hips[1] + (knees[1]-hips[1])*0.30
        else:
            y=hips[1] + torso*0.20
    elif mode=='knee':
        if knees is not None and knees[1]>hips[1]:
            y=knees[1]
        else:
            y=hips[1] + torso*0.95
    else:
        return None
    if not b+(d-b)*.08<y<=d:
        return None
    return y

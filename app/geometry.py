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
    # Expand only; if requested aspect cannot contain padded box, reduce padding,
    # never cut the subject. If even subject cannot fit, use free aspect.
    maxh=min(height,width/ratio)
    needed=max(b-t,(r-l)/ratio)
    subject=max(bh,bw/ratio)
    if subject>maxh+1e-6:
        return (l,t,r,b),True
    h=min(needed,maxh); w=h*ratio
    def position(a,z,size,limit,center):
        low=max(0,z-size); high=min(a,limit-size)
        return min(max(center-size/2,low),max(low,high))
    # Preserve padded bounds when feasible, otherwise preserve subject bounds.
    left=position(l,r,w,width,(l+r)/2) if r-l<=w+1e-6 else position(x0,x1,w,width,(l+r)/2)
    top_=position(t,b,h,height,(t+b)/2) if b-t<=h+1e-6 else position(y0,y1,h,height,(t+b)/2)
    return (left,top_,min(width,left+w),min(height,top_+h)),False


def visual_to_sensor(rect,w,h,orientation):
    """Adobe develop coordinates are relative to unrotated sensor pixels."""
    l,t,r,b=rect
    def inverse(x,y):
        return {1:(x,y),2:(1-x,y),3:(1-x,1-y),4:(x,1-y),
                5:(y,x),6:(y,1-x),7:(1-y,1-x),8:(1-y,x)}[orientation]
    pts=[inverse(x/w,y/h) for x in (l,r) for y in (t,b)]
    return tuple(max(0,min(1,v)) for v in (min(p[0] for p in pts),min(p[1] for p in pts),max(p[0] for p in pts),max(p[1] for p in pts)))


def portrait_bottom(points, mode, box):
    # points: (x, y, reliability) in visual pixel coordinates.
    a,b,c,d=box
    def pair(i,j):
        p,q=points[i],points[j]
        if min(p[2],q[2])<.55: return None
        return ((p[0]+q[0])/2,(p[1]+q[1])/2)
    shoulders=pair(11,12); hips=pair(23,24)
    if shoulders is None or hips is None: return None
    if hips[1]-shoulders[1] < (d-b)*.12: return None
    # Waist is above hip joints, chest crop is below armpits.
    y=shoulders[1]+(hips[1]-shoulders[1])*(.78 if mode=='waist' else .43)
    if not b+(d-b)*.20<y<d: return None
    return y

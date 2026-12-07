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


def rotated_corners(rect, angle):
    """Clockwise rotation in visual pixels about the center of the rectangle."""
    from math import cos, radians, sin
    l, t, r, b = rect
    cx, cy = (l + r) / 2, (t + b) / 2
    c, s = cos(radians(angle)), sin(radians(angle))
    return [(cx + c*(x-cx) - s*(y-cy), cy + s*(x-cx) + c*(y-cy))
            for x, y in ((l, t), (r, t), (r, b), (l, b))]


def tilted_crop(box, width, height, margins, ratio, angle):
    """Fit the crop in the original image, backing off the angle near edges."""
    from math import cos, radians, sin
    flat, clipped = crop_rect(box, width, height, margins, ratio)
    baseline = _coverage(flat, box)
    for fraction in (1, .75, .5, .25):
        turn = round(angle * fraction, 4)
        if abs(turn) < .75:
            break
        points = rotated_corners(box, -turn)
        subject = (min(x for x, y in points), min(y for x, y in points),
                   max(x for x, y in points), max(y for x, y in points))
        l, t, r, b = subject
        top, bottom, side = margins
        padding_x = (r - l) * side / 100
        pad_t, pad_b = (b - t)*top/100, (b - t)*bottom/100
        crop_ratio = ratio or (flat[2]-flat[0])/(flat[3]-flat[1])
        c, s = cos(radians(turn)), sin(radians(turn))
        max_height = min(width/(crop_ratio*c+abs(s)), height/(crop_ratio*abs(s)+c))
        ch = min(max(b-t+pad_t+pad_b, (r-l+2*padding_x)/crop_ratio), max_height)
        cw = ch*crop_ratio
        if cw*c <= ch*abs(s) or ch*c <= cw*abs(s):
            continue
        # The crop is rotated about its own center. These are its extents in the image.
        dx, dy = (cw*c+ch*abs(s))/2, (cw*abs(s)+ch*c)/2
        cx = min(max((l+r)/2, dx), width-dx)
        cy = min(max((t+b+pad_b-pad_t)/2, dy), height-dy)
        # Reproject the displaced crop center into subject-aligned coordinates.
        sx, sy = (box[0]+box[2])/2, (box[1]+box[3])/2
        ux, uy = sx+c*(cx-sx)+s*(cy-sy), sy-s*(cx-sx)+c*(cy-sy)
        coverage = _coverage((ux-cw/2, uy-ch/2, ux+cw/2, uy+ch/2), subject)
        if coverage >= baseline - 1e-7:
            return (cx-cw/2, cy-ch/2, cx+cw/2, cy+ch/2), turn, clipped
    return flat, 0.0, clipped


def _coverage(crop, subject):
    l, t, r, b = subject
    return (max(0, min(crop[2],r)-max(crop[0],l))
            * max(0, min(crop[3],b)-max(crop[1],t))/((r-l)*(b-t)))


def tilted_to_sensor(rect, width, height, orientation, angle):
    """XMP stores the actual diagonal corners, in sensor order, and the angle."""
    if not angle:
        return visual_to_sensor(rect,width,height,orientation), 0.0
    corners = rotated_corners(rect, angle)
    first = (0, 1, 2, 3, 0, 1, 2, 3)[orientation-1]
    diagonal = [corners[i % 4] for i in (first,first+2)]
    # For modest rotations these remain ordered even after EXIF mirroring.
    points = [visual_to_sensor((x,y,x,y),width,height,orientation)[:2] for x,y in diagonal]
    (l,t),(r,b) = points
    if not (l < r and t < b):
        return None, 0.0
    return (l,t,r,b), -angle if orientation in (2,4,5,7) else angle

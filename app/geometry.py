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

        # Keep the requested headroom; any extra height required
        # by a fixed ratio goes below the subject unless the image edge forces a shift.
        origin = padded_start if prefer_start else (padded_start + padded_end - size) / 2
        if padded_end - padded_start <= size:
            start, end = padded_start, padded_end
        low = max(0, end - size)
        high = min(start, limit - size)
        return min(max(origin, low), max(low, high))

    left = position(x0, x1, l, r, crop_width, width)
    top = position(y0, y1, t, b, crop_height, height, prefer_start=True)
    return (left, top, min(width, left+crop_width), min(height, top+crop_height)), clips_subject



def visual_to_sensor(rect,w,h,orientation):
    l,t,r,b=rect
    def inverse(x,y):
        return {1:(x,y),2:(1-x,y),3:(1-x,1-y),4:(x,1-y),5:(y,x),6:(y,1-x),7:(1-y,1-x),8:(1-y,x)}[orientation]
    pts=[inverse(x/w,y/h) for x in (l,r) for y in (t,b)]
    return tuple(max(0,min(1,v)) for v in (min(p[0] for p in pts),min(p[1] for p in pts),max(p[0] for p in pts),max(p[1] for p in pts)))


def portrait_bottom(points, mode, box, details=False):
    """Use visible joints first, plausible hidden joints second, then body proportions.

    Points carry (x, y, min(visibility, presence), presence). The fourth value
    is optional for older callers. Estimates never alter the source landmarks.
    """
    a,b,c,d=box
    bw,bh=c-a,d-b
    def result(y=None,estimated=False):
        if y is not None and not b+bh*.08<y<=d:
            y=None
        return (y,estimated) if details else y

    def point(i):
        p=points[i]
        if len(p)<3: return None
        x,y,v=p[:3]; presence=p[3] if len(p)>3 else v
        if not all(map(isfinite,(x,y,v,presence))): return None
        # Hidden hips/knees may be predicted outside the image. Reject remote
        # hallucinations, not merely points below the visible rectangle.
        if not (a-.45*bw<=x<=c+.45*bw and b-.10*bh<=y<=d+max(1.5*bh,3*bw)):
            return None
        return x,y,v,presence

    def pair(i,j,threshold,upper=False):
        p,q=point(i),point(j)
        candidates=[v for v in (p,q) if v is not None and (not upper or b<=v[1]<=d)]
        strong=[v for v in candidates if v[2]>=threshold and v[1]<=d]
        weak=[v for v in candidates if v[2]>=.18 or v[3]>=.60]
        def center(ps,estimated):
            if estimated and len(strong)==1 and len(ps)==2:
                # Prefer the visible side; a hidden joint only refines it.
                weights=[3 if v is strong[0] else 1 for v in ps]
            else:
                weights=[1]*len(ps)
            total=sum(weights)
            return (sum(v[0]*w for v,w in zip(ps,weights))/total,
                    sum(v[1]*w for v,w in zip(ps,weights))/total,estimated)
        def compatible(ps):
            return len(ps)==2 and abs(ps[0][1]-ps[1][1])<=max(.20*bh,.65*abs(ps[0][0]-ps[1][0]))
        if compatible(strong): return center(strong,False)
        if len(strong)==2:
            # Different knee heights are common on seated people. In this
            # case keep the lower visible knee, not a fictional straight leg.
            if i==25: return center([max(strong,key=lambda v:v[1])],False)
            return None
        if compatible(weak) and (strong or (min(v[2] for v in weak)>=.30 if upper else min(v[3] for v in weak)>=.45)):
            return center(weak,True)
        if len(strong)==1: return center(strong,True)
        if not upper and len(weak)==1 and (weak[0][2]>=.35 or (weak[0][2]>=.08 and weak[0][3]>=.75)):
            return center(weak,True)
        return None

    shoulders=pair(11,12,.55,True)
    hips=pair(23,24,.55)
    knees=pair(25,26,.45)
    # The knee itself is a sufficient landmark. Do not require visible hips
    # (or shoulders) to use it, including on seated portraits.
    if mode=='knee' and knees is not None and not knees[2]:
        if knees[1]>b+.25*bh and (shoulders is None or knees[1]>shoulders[1]+.08*bh):
            return result(knees[1])
    if shoulders is None:
        return result()
    sx,sy,shoulder_est=shoulders
    p,q=point(11),point(12)
    span=abs(p[0]-q[0]) if p is not None and q is not None else 0
    # Width-based extrapolation is suitable for a reasonably frontal torso;
    # a narrow/profile pair is not enough to reconstruct missing anatomy.
    scale_ok=(p is not None and q is not None and min(p[2],q[2])>=.55
              and span>=.20*bw and abs(p[1]-q[1])<=.60*span
              and b<=min(p[1],q[1])<=max(p[1],q[1])<d)
    # A visible nose plus one shoulder can provide a second, more limited
    # scale estimate for side-facing portraits. Do not guess from the box alone.
    nose=point(0)
    head=sy-b
    head_ok=(nose is not None and nose[2]>=.55 and head>0 and b<=nose[1]<sy
             and .15*head<=sy-nose[1]<=.85*head
             and a<=nose[0]<=c and any(v is not None and v[2]>=.55 for v in (p,q)))
    torso=None
    pelvis_valid=False
    estimated=shoulder_est
    if hips is not None:
        hx,hy,hip_est=hips
        length=hy-sy
        plausible=length>=.08*bh and abs(hx-sx)<=.65*bw
        # An extrapolated or partly hidden hip must agree with the visible
        # shoulder scale. Fully visible joints retain their measured length.
        if hip_est and scale_ok:
            plausible=plausible and .55*span<=length<=2.6*span
        elif hip_est:
            plausible=plausible and length<=1.3*bh
        if plausible:
            torso=length
            pelvis_valid=True
            estimated=estimated or hip_est
    if torso is None and (scale_ok or head_ok):
        if mode=='head_shoulders':
            return result(max(p[1],q[1])+span*.16 if scale_ok else sy+head*.18,True)
        # Combine shoulder span with the visible head/shoulder height.
        # Limit the contribution of the latter (hair, hats, head tilt).
        if scale_ok:
            from_width=1.45*span
            from_head=min(1.6*from_width,max(.75*from_width,1.45*head))
            torso=.70*from_width+.30*from_head
        else:
            torso=1.45*head
        estimated=True
    if torso is None:
        return result()
    if mode=='head_shoulders':
        y=sy+torso*.12
        # Do not cut through the lower shoulder on tilted/asymmetric poses.
        if p is not None and q is not None and min(p[2],q[2])>=.55:
            y=max(y,p[1],q[1])
    elif mode=='chest':
        y=sy+torso*.43
    elif mode=='waist':
        y=sy+torso*.78
    elif mode in ('hips','knee'):
        hy=sy+torso
        # A low-confidence knee is useful only at a plausible distance
        # from the hips. Never extrapolate a standing leg from a known bent one.
        leg=knees[1]-hy if knees is not None else None
        plausible=leg is not None and .30*torso<=leg<=1.9*torso and abs(knees[0]-sx)<=.75*bw
        if plausible:
            y=hy+leg*.30 if mode=='hips' else knees[1]
            estimated=estimated or knees[2]
        elif mode=='hips':
            y=hy+torso*.20
            estimated=True
        elif knees is not None and not knees[2]:
            return result()
        elif not pelvis_valid:
            # Without a credible pelvis or knee, do not invent a long leg.
            return result()
        else:
            y=hy+torso*.95
            estimated=True
    else:
        return result()
    return result(y,estimated)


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
        sx, sy = (box[0]+box[2])/2, (box[1]+box[3])/2
        # Anchor the top in the subject-aligned plane, then map its center
        # back into image coordinates before fitting the rotated frame.
        cy = (t+b+pad_b-pad_t)/2
        cx = sx
        if ratio is not None:
            start = t if ch < b-t else min(t,max(t-pad_t,b-ch))
            uy = start+ch/2
            cx,cy = sx-s*(uy-sy), sy+c*(uy-sy)
        cx = min(max(cx, dx), width-dx)
        cy = min(max(cy, dy), height-dy)
        # Reproject the displaced crop center into subject-aligned coordinates.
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


def center_portrait(rect, box, axis, width, height, angle, free, side):
    """Move only along the local horizontal axis. Preserve the vertical cut."""
    from math import cos, sin, radians
    l,t,r,b = rect
    x,y = (l+r)/2,(t+b)/2
    c,s = cos(radians(angle)),sin(radians(angle))
    half,hh = (r-l)/2,(b-t)/2
    target = c*(axis[0]-x)+s*(axis[1]-y)
    # Project the four subject corners and the available image onto crop X.
    lo = c*(box[0]-x)+min(s*(box[1]-y),s*(box[3]-y))
    hi = c*(box[2]-x)+max(s*(box[1]-y),s*(box[3]-y))
    if lo < -half-1e-6 or hi > half+1e-6 or c<=0:
        return rect
    start,end = (abs(s)*hh-x)/c,(width-abs(s)*hh-x)/c
    if abs(s)>1e-10:
        bounds = ((c*hh-y)/s,(height-c*hh-y)/s)
        start,end = max(start,min(bounds)),min(end,max(bounds))
    if free:
        # Keep the requested padding on the tighter side when space permits.
        # Cap added width at 30% of the projected subject width.
        span = hi-lo
        target = min((lo+hi)/2+.15*span,max((lo+hi)/2-.15*span,target))
        # Closest feasible midpoint of any interval containing the subject.
        target = min((lo+end)/2,max((start+hi)/2,target))
        needed = max(target-lo,hi-target)
        available = min(target-start,end-target)
        half = min(needed+span*side/100,available)
        half = min(half,(end-start)/2)
    low,high = max(start+half,hi-half),min(end-half,lo+half)
    if low>high+1e-7:
        return rect
    shift = min(high,max(low,target))
    cx,cy = x+c*shift,y+s*shift
    return (cx-half,cy-hh,cx+half,cy+hh)

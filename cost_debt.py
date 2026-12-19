"""Signed cost from the orange debt HUD. No game- or student-specific names."""
import numpy as np


def badge_shade(image,badge):
    x,y,w,h=badge
    return image.getpixel((x+max(2,w//6),y+max(2,2*h//3)))[:3]


def blue_badge(image,badge):
    r,g,b=badge_shade(image,badge)
    return b-r>=27 and b-g>=16 and g-r>=8


def warm_badge(image,badge):
    r,g,b=badge_shade(image,badge)
    return r-g>=15 and r-b>=13


def verified_signed_change(before,after):
    # Allow for fractional recharge but do not treat a short noisy edge
    # as a second spend when an already negative meter is filling.
    if after is None or after>=-.15:
        return False
    if before is None:
        return False
    return before-after>=(1.05 if before<0 else .78)


def orange_balance(image,bar,badge,cells):
    x,y,w,h=badge
    # The warm background beside the white signed digit must agree with
    # the gauge. An orange projectile or glow alone isn't currency.
    r,g,b=badge_shade(image,badge)
    if not (r>=90 and r-g>=27 and r-b>=36 and -16<=g-b<=42):
        return None
    x,y,w,h=bar
    pitch=w/cells
    if h<6 or pitch<8:
        return None
    region=image.crop((x,y+h//5,x+min(w,int(pitch*5.4)),y+4*h//5))
    rgb=np.asarray(region.convert('RGB'),dtype=np.int16)
    r,g,b=np.moveaxis(rgb,2,0)
    orange=(r>=132)&(r-g>=12)&(g-b>=42)&(r-b>=76)
    active=orange.mean(axis=0)>=.52
    hits=np.flatnonzero(active)
    if not len(hits) or hits[0]>.23*pitch:
        return None
    gap=np.flatnonzero(np.diff(hits)>max(4,round(.28*pitch)))
    right=int(hits[gap[0]]) if len(gap) else int(hits[-1])
    if right-hits[0]<2 or active[hits[0]:right+1].mean()<.77:
        return None
    if np.sum(active[right+round(.28*pitch)+1:])>max(3,.28*pitch):
        return None
    value=(right+.7)/pitch
    if value>5.21:
        return None
    return round(-min(5.,value),2)


def has_minus_sign(image,badge):
    """Recognize the white horizontal glyph beside the taller white numeral."""
    from scipy.ndimage import label,find_objects
    x,y,w,h=badge
    crop=image.crop((x-round(.19*w),y+round(.15*h),
                     x+w+round(.27*w),y+h+round(.11*h)))
    rgb=np.asarray(crop.convert('RGB'),dtype=np.int16)
    glyph=(rgb.min(axis=2)>168)&(np.ptp(rgb,axis=2)<62)
    components,_=label(glyph,structure=np.ones((3,3)))
    shapes=[]
    for ys,xs in find_objects(components):
        if (ys.stop-ys.start)*(xs.stop-xs.start)>=5:
            shapes.append((xs.start,ys.start,xs.stop-xs.start,ys.stop-ys.start))
    return any(.15*w<=mw<=.53*w and .045*h<=mh<=.18*h and mw>=1.9*mh
               and .03*w<=dx-(mx+mw)<=.24*w and .25*h<=dh<=.9*h
               and dy+.22*dh<=my+mh/2<=dy+.72*dh
               for mx,my,mw,mh in shapes for dx,dy,dw,dh in shapes if dw>=.23*w)

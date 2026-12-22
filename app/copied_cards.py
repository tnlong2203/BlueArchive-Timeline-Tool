"""Confirm copied card artwork independently of portrait and badge cost."""
import numpy as np


def border_tracks(image,roi,raised=False):
    """Find the copy card's narrow cyan rails, excluding cost and slot badges."""
    x,y,w,h=roi
    x,y=x+(round(w*.18) if raised else 0),y-(round(h*.43) if raised else 0)
    w,h=w/55.,h/47.
    ix=int(x-30*w); iy=int(y-28*h)
    limitx=int(np.ceil(x+87*w)); limity=int(np.ceil(y+63*h))
    if min(w,h)<.6 or ix<0 or iy<0 or limitx>image.width or limity>image.height:
        return ((0.,0),)*4
    a=np.asarray(image.crop((ix,iy,limitx,limity)).convert('RGB'),dtype=np.int16)
    cx=lambda v: np.rint(x+w*np.asarray(v)).astype(int)-ix
    cy=lambda v: np.rint(y+h*np.asarray(v)).astype(int)-iy
    r,g,b=a.transpose(2,0,1)
    mask=(g>=155)&(b>=180)&(b-r>=15)&(g-r>=10)&(b-g>=-7)&(b-g<=49)
    # The trapezoid leans 12px left as it descends 73px. Ignore the
    # circular cost badge, the bottom-center slot badge, and the portrait.
    yy=np.arange(-5,46)
    left=-3-(yy+20)*.17
    right=75-(yy+20)*.17
    def side(base,offset,outer):
        cols=cx(base[:,None]+np.array(offset))
        hits=(mask[cy(yy)[:,None],cols].sum(axis=1)>=3)&(mask[cy(yy)[:,None],cx(base[:,None]+np.array(outer))].sum(axis=1)<=1)
        return float(hits.mean()),max_run(hits)
    def flat(xx,ry,outer):
        hits=(mask[cy(ry)[:,None],cx(xx)[None,:]].sum(axis=0)>=3)&(mask[cy(outer)[:,None],cx(xx)[None,:]].sum(axis=0)<=1)
        return float(hits.mean()),max_run(hits)
    if mask[np.ix_(cy(np.arange(0,40)),cx(np.arange(7,43)))].mean()>.105:
        return ((0.,0),)*4
    return (side(left,range(0,10),range(-5,-2)),side(right,range(-10,0),range(3,6)),
            flat(np.arange(19,68),np.arange(-20,-12),np.arange(-25,-22)),
            flat(np.r_[np.arange(-3,11),np.arange(43,64)],np.arange(45,53),np.arange(55,59)))

def max_run(a):
    edges=np.flatnonzero(np.diff(np.r_[False,a,False]))
    return int(np.max(edges[1::2]-edges[::2],initial=0))

def copy_border(edges):
    sides=edges[:2]
    a,b=sorted(edges,key=lambda q:q[1],reverse=True)[:2]
    opposite_flats=(edges[2][1]>=22 and edges[3][1]>=8 and
                    edges[2][0]+edges[3][0]>=.70)
    # A localized click glow can intersect both side searches briefly. Require
    # a longer continuous rail or an additional horizontal card edge.
    long_edge=(max(s[1] for s in sides)>=16 or max(e[1] for e in edges[2:])>=10)
    return opposite_flats or (long_edge and max(s[1] for s in sides)>=11
                              and a[1]>=12 and b[1]>=10 and a[0]+b[0]>=.54)


def recent_copy(samples, roi, paid_at, fps, *, paying_frame=None, same_art=None):
    """Two pre-payment sightings; a brief glow or a redraw cannot mark a row."""
    sightings={}
    for (at,image,_),raised in samples:
        if paid_at-at>min(.36,max(.225,4.15/fps)) or at>=paid_at:
            continue
        # The card can still be rising, with the red ribbon below the
        # detector. Check both heights, but only in its already verified slot.
        for height in (raised,not raised):
            if copy_border(border_tracks(image,roi,height)):
                sightings[at]=(image,height)
                break
    if len(sightings)<2:
        return []
    if any(paid_at-t<=1.25/fps for t in sightings):
        return [sightings[t] for t in sorted(sightings,reverse=True)]
    # One overexposed frame can hide the rails immediately before the debit.
    # Bridge that gap only if both side rails reappear on the paying frame
    # and at least two recent portraits still match the outgoing slot.
    if paying_frame is None or same_art is None or all(paid_at-t>2.15/fps for t in sightings):
        return []
    for raised in (False,True):
        edges=border_tracks(paying_frame,roi,raised)
        sides=sorted(edges[:2],key=lambda v:v[1],reverse=True)
        if not (copy_border(edges) and sides[0][1]>=24 and sides[1][1]>=13
                and sides[0][0]+sides[1][0]>=.72):
            continue
        linked=[sightings[t] for t in sorted(sightings,reverse=True)
                if paid_at-t<=3.15/fps and same_art(*sightings[t],paying_frame,raised)]
        if len(linked)>=2:
            return linked
    return []


def same_releasing_portrait(before, after, roi):
    """Match the raised card to its normal-height image at payment."""
    x,y,w,h=roi
    dx,dy=round(w*.18),round(h*.43)
    raised=np.asarray(before.crop((x+dx,y-dy,x+dx+w,y-dy+h)).convert('L'),dtype=np.float32)
    neutral=np.asarray(after.crop((x,y,x+w,y+h)).convert('L'),dtype=np.float32)
    y1,y2=round(5*h/47),h-round(7*h/47)
    x1,x2=round(9*w/55),w-round(6*w/55)
    patch=raised[y1:y2,x1:x2]
    if patch.size<120 or patch.std()<9:
        return False
    patch=patch-patch.mean()
    wins=np.lib.stride_tricks.sliding_window_view(neutral,patch.shape)
    means=wins.mean(axis=(-1,-2),keepdims=True)
    wins=wins-means
    norms=np.sqrt((wins*wins).sum(axis=(-1,-2)))
    scores=(wins*patch).sum(axis=(-1,-2))/np.maximum(norms*np.linalg.norm(patch),1.)
    return bool(scores.max()>=.84)


def copied_on_release(before, after, roi):
    """Pause may hide the rails until the same card drops back into its slot."""
    edges=border_tracks(after,roi)
    return (max(edge[1] for edge in edges[:2])>=30 and edges[3][1]>=12
            and copy_border(edges) and same_releasing_portrait(before,after,roi))


def readable_badge(image):
    """Reject clipped and washed-out badges before trusting tiny OCR glyphs."""
    rgb=np.asarray(image.convert('RGB'),dtype=np.int16)
    if min(rgb.shape[:2])<8:
        return False
    r,g,b=rgb.transpose(2,0,1)
    blue=(b-r>42)&(b-g>27)&(r<136)&(g<180)&(g>45)&(b>100)
    wash=(r>135)&(g>202)&(b>224)
    return bool(blue.mean()>=.25 and wash.mean()<=.48)

"""Reject placeholder slots before showing or learning student portraits."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.signal import fftconvolve

_WORDMARK = Path(__file__).resolve().with_name('assets')/'empty-card-wordmark.png'


@lru_cache(maxsize=1)
def _empty_templates():
    # Normalized shape of the game's slanted EMPTY lettering, not OCR text,
    # the cost badge, or the dark slot background.
    with Image.open(_WORDMARK) as source:
        templates=[]
        for width in (58,64,70,76,82,88):
            for aspect in (.90,1.,1.10):
                height=round(width*source.height/source.width*aspect)
                word=np.asarray(source.resize((width,height),Image.Resampling.LANCZOS),dtype=np.float32)
                centered=word-word.mean()
                templates.append(centered/np.linalg.norm(centered))
    return templates


def empty_wordmark(preview, *, minimum=.74, contrast=8.):
    width,height=preview.size
    if min(width,height)<12:
        return False
    image=preview.convert('L').resize((128,round(128*height/width)),Image.Resampling.LANCZOS)
    # Ignore badges at the bottom and the card outline at the edges.
    gray=np.asarray(image,dtype=np.float32)
    gray=gray[round(.14*len(gray)):round(.83*len(gray)),7:-7]
    sums=lambda data: np.pad(data,((1,0),(1,0))).cumsum(0,dtype=np.float64).cumsum(1)
    first,second=sums(gray),sums(gray*gray)
    for word in _empty_templates():
        h,w=word.shape
        if h>gray.shape[0] or w>gray.shape[1]:
            continue
        total=lambda s: s[h:,w:]-s[: -h,w:]-s[h:,: -w]+s[: -h,: -w]
        variance=np.maximum(total(second)-total(first)**2/(w*h),1.)
        response=fftconvolve(gray,word[::-1,::-1],mode='valid')/np.sqrt(variance)
        if np.any((response>=minimum)&(variance>=contrast**2*w*h)):
            return True
    return False


def has_portrait(preview,views):
    if empty_wordmark(preview):
        return False
    # Blank / invisible crops cannot teach a portrait. Darkness by itself
    # isn't a reason to reject greyed-out art with visible detail.
    for view in views:
        thumb=np.asarray(view.convert('L').resize((36,32),Image.Resampling.LANCZOS),dtype=np.float32)
        core=thumb[4:-4,6:-6]
        lo,hi=np.percentile(core,(7,93))
        if hi-lo>=12:
            return True
    return False

def portrait_quality(view):
    """Order pictures of an already verified slot, never establish identity."""
    gray=np.asarray(view.convert('L').resize((36,32),Image.Resampling.LANCZOS),dtype=np.float32)
    core=gray[6:-6,8:-8]
    lo,hi=np.percentile(core,(8,92))
    clipped=float(np.mean((core>=238)|(core<=12)))
    return float(min(90.,hi-lo)-120.*clipped)


def gray_review_suggestion(features, assets, aligned_score):
    """A conspicuously similar gray face can avoid another modal, not name itself."""
    # The hard gray path already compares two face regions at one alignment.
    # Here a distinct but slightly weaker shape lead only offers a Review tip.
    gray=[view for view in features if view[3]<=.014]
    names={meta['student'] for meta,_ in assets}
    if not gray or len(names)<6:
        return ()
    scores=dict.fromkeys(names,-1.)
    for meta,template in assets:
        name=meta['student']
        score=max(aligned_score(view[2],template[2]) for view in gray)
        scores[name]=max(scores[name],score)
    ranked=sorted(scores.items(),key=lambda pair:pair[1],reverse=True)
    name,best=ranked[0]
    if best>=.90 and best-ranked[1][1]>=.12:
        return (name,)
    return ()


def portrait_occluded(view):
    """Detect full-width, pale flat rows from the pause overlay, not grey art."""
    arr=np.asarray(view.convert('RGB'),dtype=np.int16)[:,5:-5]
    if arr.shape[0]<4 or arr.shape[1]<12:
        return False
    r,g,b=arr.transpose(2,0,1)
    pale=(g>187)&(r>185)&(b>192)&(b>=r-5)&(b>=g-6)&(b-r<35)&(b-g<30)
    flat=np.std(arr.mean(axis=2),axis=1)<15
    full=(pale.mean(axis=1)>=.86)&flat
    if np.convolve(full.astype(int),np.ones(4,dtype=int),'valid').max()>=4:
        return True
    # The rounded corner can spoil standard deviation while a flat blue-white
    # menu still fills almost all of the upper face. Compare central quantiles.
    tint=(r>175)&(g>185)&(b>193)&(b-r>=7)&(b-r<40)&(g-r>=3)&(b-g>=1)&(b-g<=23)
    low,high=np.percentile(arr.mean(axis=2),[12,88],axis=1)
    flat_top=(tint.mean(axis=1)>=.78)&(high-low<=26)
    count=max(6,round(len(flat_top)*.16))
    return bool(np.convolve(flat_top.astype(int),np.ones(count,dtype=int),'valid').max()>=count)

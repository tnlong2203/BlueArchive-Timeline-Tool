"""Recognize the small zero-price and xN badges independently of paid casts."""
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
import numpy as np
from PIL import Image
from numpy.lib.stride_tricks import sliding_window_view

# Quantized luminance stencils of HUD glyphs, not character/card artwork.
STENCILS={
    'x3': ('47777777777777777777', '47777777777777777777', '67777777777765456777', '77777777777743333677', '77776677766767752577', '77774267435777644777', '77776345357754447777', '77777433577754346777', '77777423677777525777', '77775333577777535777', '77753463365564337777', '77635774344333567777'),
    'x2': ('67777777777777777777', '67777777777777777777', '77777777777776445777', '77777777777743333677', '77776677766756752577', '77774367535777743677', '77776345357777535777', '77777433477776357777', '77777433677753477777', '77775343577536777777', '77753563364234557777', '77635775353333347777'),
    'x1': ('57777777777777777777', '67777777777777777777', '77777777777777656777', '77777777777775325777', '77776677766644336777', '77774257535646436777', '77776244357776336777', '77777333577775257777', '77777433677775367777', '77775343577773477777', '77743563377772477777', '77634774367764577777'),
    'zero': ('111136676521', '111377777762', '114777547775', '126774115775', '137772116774', '137761116774', '147761027772', '157741037772', '177730137761', '177731157751', '277721167751', '377621477721', '277766777511', '147777774111', '113555531111', '111111111111'),
}

@lru_cache(maxsize=None)
def stencil(key):
    a=np.array([[int(c) for c in row] for row in STENCILS[key]],dtype=np.float32)
    # Avoid the slanted exterior of the little white charge label.
    if key!='zero':
        a=a[:-1,2:]
    a-=a.mean()
    return a/np.linalg.norm(a)


def scores(tile,keys):
    refs=np.stack([stencil(k) for k in keys])
    h,w=refs.shape[1:]
    if tile.shape[0]<h or tile.shape[1]<w:
        return [0.] * len(keys)
    p=sliding_window_view(tile,(h,w)).astype(np.float32)
    p-=p.mean(axis=(-1,-2),keepdims=True)
    norm=np.sqrt(np.einsum('ijhw,ijhw->ij',p,p)).clip(min=1)
    return (np.einsum('ijhw,khw->kij',p,refs)/norm).max(axis=(1,2))


def badges(image,roi,raised=False):
    x,y,w,h=roi
    sx,sy=w/55,h/47
    if not .60<=sx<=1.8 or not .60<=sy<=1.8:
        return 0
    def patch(dx,dy,width,height):
        x0,y0=x+round(dx*sx),y+round(dy*sy)
        return image.crop((x0,y0,x0+round(width*sx),y0+round(height*sy))).resize(
            (width,height),Image.Resampling.BILINEAR)
    # First require a bright rectangular count patch with blue digits.
    # This cheap gate avoids matching every ordinary card portrait.
    offset_x,offset_y=(3,-20) if raised else (0,0)
    def read_count(tile, blue_min, white_min, threshold, margin):
        rgb=np.asarray(tile,dtype=np.int16)
        r,g,b=rgb.transpose(2,0,1)
        if np.count_nonzero((b-r>np.maximum(11,.10*b))&(g-r>np.maximum(5,.045*g))&(r<184))<blue_min:
            return 0
        if np.count_nonzero((r>95)&(g>95)&(b>95)&(b-r<24)&(r-b<20))<white_min:
            return 0
        sim=scores(np.asarray(tile.convert('L')),('x1','x2','x3'))
        order=np.argsort(sim)
        best,second=order[-1],order[-2]
        return int(best)+1 if sim[best]>=threshold and sim[best]-sim[second]>=margin else 0

    narrow=patch(44+offset_x,40+offset_y,27,19)
    n=read_count(narrow,13,72,.77,.045)
    if n:
        cost=patch(-3+offset_x,-28+offset_y,26,27)
        if scores(np.asarray(cost.convert('L')),('zero',))[0]>=.73:
            return n
    # The counter can sit slightly higher/left on an angled card. Keep
    # zero-price corroboration and the blue-on-white counter checks.
    wide=patch(38+offset_x,33+offset_y,37,28)
    n=read_count(wide,13,72,.75,.040)
    if not n:
        return 0
    cost=patch(-7+offset_x,-34+offset_y,32,37)
    return n if scores(np.asarray(cost.convert('L')),('zero',))[0]>=.76 else 0



@dataclass
class Release:
    slot:int
    uses:int
    chain_start:float
    before:tuple
    cast:tuple
    following:tuple


class Tracker:
    """A release counts only if EMPTY is followed by a valid charge transition.

    It has no feedback into paid-cast state. Stable repeats and initial x3
    never count as casts. A sequence canceled before EMPTY never counts.
    """
    def __init__(self,rois,period,selection,is_empty,dim_empty=None):
        self.rois=rois
        self.period=period
        self.selection=selection
        self.is_empty=is_empty
        self.dim_empty=dim_empty
        self.lanes=[dict() for _ in rois]
        self.results=[]

    def observe(self,sample):
        t,im,_=sample
        counts=[badges(im,roi) for roi in self.rois]
        selected=self.selection(im,self.rois)
        if not any(counts) and not any(self.lanes) and selected is None:
            return
        raised_counts={}
        if selected is None:
            # The selection ribbon can be hidden by the target overlay, while
            # the same zero-price badge is still visible in its raised pose.
            for i,lane in enumerate(self.lanes):
                if (lane.get('votes',0)>=2 and t-lane['last']<=3.0
                        and not counts[i]):
                    n=badges(im,self.rois[i],True)
                    if n==lane['uses']:
                        raised_counts[i]=n
            if len(raised_counts)==1:
                selected=next(iter(raised_counts))
        if selected is None:
            held=[i for i,lane in enumerate(self.lanes) if lane.get('votes',0)>=2
                  and t-lane['last']<=3.0 and self.dim_cancel(im,self.rois[i])]
            if len(held)==1:
                selected=held[0]
        for slot,lane in enumerate(self.lanes):
            high=slot==selected
            n=(raised_counts.get(slot) or badges(im,self.rois[slot],True)) if high else counts[slot]
            if not lane and n!=3:
                continue
            if not lane:
                lane.update(first=t,last=t,uses=n,votes=1)
            if n==3 and 'cast' not in lane and t-lane['last']>3.0:
                lane.clear()
                lane.update(first=t,last=t,uses=3,votes=1)
            if n and n==lane['uses']:
                lane['last']=t
                lane['votes']+=1
            if (high and (n==lane['uses'] or (not n and t-lane['last']<=3.0))
                    and lane['votes']>=2):
                if 'cast' in lane and not lane.get('seen_empty'):
                    lane.pop('cast',None)  # Reselection before EMPTY canceled the old candidate.
                if 'cast' not in lane:
                    lane['held']=sample
            held=lane.get('held')
            if held is not None and not high and t-held[0]<=max(.16,3*self.period) and 'cast' not in lane:
                lane['cast']=sample
                lane['after']=deque(maxlen=4)
                lane['until']=t+14.
                lane['seen_empty']=False
                lane['new_votes']=0
                lane['after_decrement']=0
                lane['dim_empty_votes']=0
                lane['replaced']=0
            if 'cast' in lane:
                delta=t-lane['cast'][0]
                if delta<=3.1*self.period:
                    lane['after'].append(sample)
                empty=delta<=12.0 and self.is_empty(im,self.rois[slot])
                if empty:
                    lane['seen_empty']=True
                elif (lane['uses']==1 and not lane['seen_empty'] and not n
                        and selected is None and .04<=delta<=2.5 and self.dim_empty):
                    lane['dim_empty_votes']=(lane['dim_empty_votes']+1
                        if self.dim_empty(im,self.rois[slot]) else 0)
                    if lane['dim_empty_votes']>=2:
                        lane['seen_empty']=True
                # A redraw can keep the spent card visible until it returns
                # with one fewer use. Confirm this only for the released lane,
                # with a repeated exact decrement. The last shot still needs
                # EMPTY followed by an ordinary replacement card.
                if not lane['seen_empty'] and lane['uses']>1:
                    lane['after_decrement']=(lane['after_decrement']+1
                        if .06<=delta<=4.5 and n==lane['uses']-1 else 0)
                    if lane['after_decrement']>=4:
                        lane['seen_empty']=True
                # Once spent, the previous badge may briefly reappear.
                if lane['seen_empty']:
                    if lane['uses']>1:
                        lane['new_votes']=lane['new_votes']+1 if n==lane['uses']-1 else 0
                        if lane['new_votes']>=2:
                            self.confirm(slot,lane)
                            first=lane['first']
                            lane.clear()
                            lane.update(first=first,last=t,uses=n,votes=2)
                            if high:
                                lane['held']=sample
                            continue
                    else:
                        # A normal card (not just disappearance or a pause)
                        # must occupy the slot before the last charge is counted.
                        present=not n and not empty
                        if present and self.normal_card(im,self.rois[slot],high):
                            lane['replaced']+=1
                            if lane['replaced']>=2:
                                self.confirm(slot,lane)
                                lane.clear()
                                continue
                        else:
                            lane['replaced']=0
                if t>lane['until']:
                    for k in ('held','cast','after','seen_empty'):
                        lane.pop(k,None)
            if 'cast' not in lane and (t-lane['last']>25. or (n==3 and lane['uses']!=3)):
                lane.clear()
                if n==3:
                    lane.update(first=t,last=t,uses=n,votes=1)

    @staticmethod
    def dim_cancel(im,roi):
        """Pause veils can hide the badge but leave the same red ribbon visible."""
        x,y,w,h=roi
        a=np.asarray(im.crop((x,y+round(.59*h),x+w,y+round(.99*h))),dtype=np.int16)
        if not a.size or a.shape[2]!=3:
            return False
        r,g,b=a.transpose(2,0,1)
        red=(r>42)&(r-g>20)&(r-b>18)&(r>1.55*g)&(r>1.45*b)
        wide=red.mean(axis=1)>=.74
        return len(wide)>=3 and np.convolve(wide.astype(int),np.ones(3,dtype=int),'valid').max()==3

    @staticmethod
    def normal_card(im,roi,raised=False):
        x,y,w,h=roi
        # A white card edge and circular price badge remain visible when an
        # ordinary next card is grayed out. A blank or menu fade is not enough.
        ax=x+round(w*.18)
        ay=y-round(h*(.56 if not raised else .99))
        a=np.asarray(im.crop((ax,ay,x+w+round(w*.36),ay+max(3,round(h*.40)))).convert('L'),dtype=np.int16)
        if a.shape[0]<2 or not a.size:
            return False
        return bool((np.mean(np.abs(np.diff(a,axis=0))>24,axis=1)>.58).any())

    def confirm(self,slot,lane):
        self.results.append(Release(slot,lane['uses'],lane['first'],
                                    lane['held'],lane['cast'],tuple(lane['after'])))

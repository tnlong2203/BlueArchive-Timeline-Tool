"""A narrowly scoped recovery for overlapping first-free and ordinary payments."""
from dataclasses import dataclass
import math

import numpy as np
from PIL import Image

from redraw_cards import Tracker as ChargeTracker, badges, scores


def zero_price(image, roi, raised):
    """Read a zero badge without relying on OCR of a possibly dim digit."""
    x,y,w,h=roi
    sx,sy=w/55,h/47
    if not .6<=sx<=1.8 or not .6<=sy<=1.8:
        return False
    ox,oy=(3,-20) if raised else (0,0)
    x+=round((-3+ox)*sx)
    y+=round((-28+oy)*sy)
    tile=image.crop((x,y,x+round(26*sx),y+round(27*sy))).resize(
        (26,27),Image.Resampling.BILINEAR)
    return float(scores(np.asarray(tile.convert('L')),('zero',))[0])>=.86


@dataclass
class Seed:
    at: float
    slot: int


class Seeds:
    """Find only the end of a held plain zero-price card, not xN charge cards."""
    def __init__(self,rois,select,period):
        self.rois=rois
        self.select=select
        self.period=period
        self.last_at=-math.inf
        self.slot=None
        self.votes=0
        self.results=[]

    def observe(self, at, image):
        slot=self.select(image,self.rois)
        if (slot is not None and zero_price(image,self.rois[slot],True)
                and not badges(image,self.rois[slot],True)):
            self.votes=self.votes+1 if slot==self.slot and at-self.last_at<=1.55*self.period else 1
            self.slot,self.last_at=slot,at
            return
        if slot!=self.slot and self.slot is not None and self.votes>=2 and at-self.last_at<=1.55*self.period:
            if not self.results or at-self.results[-1].at>.2 or self.results[-1].slot!=self.slot:
                self.results.append(Seed(at,self.slot))
        self.slot,self.votes=None,0


def _first_pair(items, period):
    return next(((a,b) for a,b in zip(items,items[1:]) if .017<=b[0]-a[0]<=1.45*period),None)


def _badge(engine, image, rois, cfg, slot, lifted, tess):
    x,y,w,h=cfg['badge_rois'][slot]
    dx,dy=(round(rois[slot][2]*.18),-round(rois[slot][3]*.43)) if lifted else (0,0)
    return engine.ocr(engine.crop(image,(x+dx,y+dy,w,h)),True,tess)


def _features(engine,image,roi,raised):
    views=engine.card_views(image,roi,raised)
    if not engine.has_portrait(engine.card_preview(image,roi,raised),views):
        return ()
    return tuple(engine.icon_feature(v) for v in views)


def _match(engine,old,new,gray_only=False):
    metric=engine.aligned_gray_score if gray_only else engine.icon_similarity
    return max((metric(a[2],b[2]) if gray_only else metric(a,b)
                for a in old for b in new),default=-1.)


def _meter_drop(engine,samples,free_i,cfg):
    """Use stable physical fill edges; don't change ordinary trigger thresholds."""
    threshold=max(.95,cfg['cast_drop_min'])
    for i in range(max(2,free_i),len(samples)-3):
        if samples[i][0]-samples[free_i][0]>.18:
            break
        old=[p[2] for p in samples[i-2:i]]
        new=[p[2] for p in samples[i:i+3]]
        if any(v is None for v in [*old,*new]):
            continue
        if (max(old)-min(old)>.26 or max(new)-min(new)>.27
                or not threshold<=min(old)-max(new)<=cfg['cast_drop_max']):
            continue
        return i
    return None


@dataclass
class Evidence:
    free_slot:int
    free_before:tuple
    free_cast:tuple
    paid_slot:int
    paid_before:tuple
    paid_posts:list
    paid_art:list
    price:int


def verify(engine,seed,samples,cfg,tess):
    """Bind two casts only when each has its own coherent lane evidence."""
    period=1./cfg['sample_fps']
    rois=cfg['portrait_rois']
    select=lambda image:engine.moving_cancel_strip_slot(image,rois)
    free=seed.slot
    release=None
    selected=[select(im) for _,im,_ in samples]
    for i in range(2,len(samples)-1):
        at,image,fill=samples[i]
        if abs(at-seed.at)>.115:
            continue
        old=samples[i-2:i]
        if selected[i-2:i]!=[free,free] or selected[i]==free or selected[i+1]==free:
            continue
        if not all(zero_price(im,rois[free],True) and not badges(im,rois[free],True)
                   for _,im,_ in old):
            continue
        if fill is None or any(p[2] is None or abs(p[2]-fill)>.25 for p in old):
            continue
        release=i
        break
    if release is None:
        return None
    free_before,free_cast=samples[release-1:release+1]
    before_features=_features(engine,free_before[1],rois[free],True)
    if not before_features:
        return None

    def empty_pair(slot,after,within):
        return _first_pair([p for p in samples if after<p[0]<=after+within and
            engine.empty_wordmark(engine.card_preview(p[1],rois[slot],False))],period)

    empty=empty_pair(free,free_cast[0],.55)
    if empty is None:
        return None
    # A later redraw does not create a new row. It is after-the-fact proof
    # for the selected zero-price card that left at the earlier cast time.
    restored=[]
    for p in samples:
        if not empty[-1][0]<p[0]<=free_cast[0]+1.65:
            continue
        image=p[1]
        if (zero_price(image,rois[free],False) or
            engine.empty_wordmark(engine.card_preview(image,rois[free],False)) or
            not ChargeTracker.normal_card(image,rois[free])):
            continue
        price=_badge(engine,image,rois,cfg,free,False,tess)
        if price is None or not 1<=price<=10:
            continue
        features=_features(engine,image,rois[free],False)
        if _match(engine,before_features,features,gray_only=True)>=.86:
            restored.append((p[0],price))
    if not any(a[1]==b[1] and .017<=b[0]-a[0]<=1.45*period for a,b in zip(restored,restored[1:])):
        return None
    debit=_meter_drop(engine,samples,release,cfg)
    if debit is None:
        return None
    prior=samples[debit-1]
    at=samples[debit][0]
    cost_delta=prior[2]-samples[debit][2]
    possible=[]
    # The debounce may have skipped the other paid lane. Its own old
    # price/portrait, delayed selection, and EMPTY are independent evidence.
    for lane in range(len(rois)):
        if lane==free:
            continue
        badge_anchors=[]
        for p in samples[max(0,debit-5):debit]:
            if p[0]<at-.16 or p[2] is None or abs(p[2]-prior[2])>.25:
                continue
            price=_badge(engine,p[1],rois,cfg,lane,False,tess)
            if price and abs(price-cost_delta)<=.42:
                badge_anchors.append((p,price))
        if len(badge_anchors)<2 or len({value for _,value in badge_anchors})!=1:
            continue
        price=badge_anchors[-1][1]
        held=[]
        for n,p in enumerate(samples[debit:],debit):
            if p[0]-at>.37:
                break
            if selected[n]!=lane or _badge(engine,p[1],rois,cfg,lane,True,tess)!=price:
                continue
            look=_features(engine,p[1],rois[lane],True)
            if look:
                held.append((p,look))
        for source_art,_ in reversed(badge_anchors):
            old=_features(engine,source_art[1],rois[lane],False)
            if not old:
                continue
            coherent=[p for p,look in held if _match(engine,old,look)>=.79 or
                      _match(engine,old,look,gray_only=True)>=.86]
            strong=_first_pair(coherent,period)
            if strong is None or empty_pair(lane,strong[-1][0],.60) is None:
                continue
            possible.append((lane,price,[source_art,*strong]))
            break
    if len(possible)!=1:
        return None
    lane,price,art=possible[0]
    paid_posts=samples[debit:debit+4]
    if any(p[2] is None for p in paid_posts):
        return None
    return Evidence(free,free_before,free_cast,lane,prior,paid_posts,art,price)


def recover(engine,path,seeds,rows,charges,cfg,out,start,end,tess,students,cursor):
    """A bounded native-rate pass only around a proven low-rate zero selection."""
    if not seeds:
        return
    fps=max(30,min(60,cfg['sample_fps']))
    native={**cfg,'sample_fps':fps}
    root=out/'frames'
    for seed in seeds:
        # xN charges already have their own, different state machine.
        if any(r.slot==seed.slot and abs(r.cast[0]-seed.at)<=.16 for r in charges):
            continue
        lo=max(start,start+math.floor((seed.at-.30-start)*fps)/fps)
        hi=min(seed.at+1.76,end if end is not None else math.inf)
        if hi<=lo:
            continue
        try:
            decoded=list(engine.read_frames(path,native,lo,hi))
        except (OSError,ValueError):
            continue
        samples=[(s,im,engine._resume_fill((s,im,None),native)) for s,im in decoded]
        proof=verify(engine,seed,samples,native,tess)
        if proof is None:
            continue
        debit=proof.paid_posts[0]
        at=debit[0]
        existing=[r for r in rows if abs(r['video_seconds']-at)<=max(.095,2/cfg['sample_fps'])]
        if (len(existing)>1 or (existing and existing[0].get('portrait_certain') and
                 existing[0].get('portrait_slot')!=proof.paid_slot)):
            continue
        if existing:
            paid=existing[0]
        else:
            history=tuple(p for p in samples if proof.paid_before[0]-.18<=p[0]<at)
            paid=engine.build_event(proof.paid_before,debit,proof.paid_posts,native,tess,students,cursor,history)
            if paid is None:
                continue
            paid.pop('_portrait_index',None)

        before=proof.free_before
        free_at,actor,_=proof.free_cast
        clock,prior_clock=engine.ocr_batch(
            [engine.crop(frame,cfg['timer_roi']) for frame in (actor,before[1])],False,tess)
        value=engine.read_cost_before(before[1],native,tess)
        clock=clock or prior_clock
        if clock and (clock[1]>900 or abs(clock[1]-(paid.get('battle_seconds') or clock[1]))>1.2):
            clock=None
        track=cfg.get('track_cursor',True)
        xy=engine.locate_cursor(actor,cfg,cursor) if track else None
        free_row=dict(video_seconds=round(free_at,3),student='',card_cost=0,free_first_use=True,
                      battle_time=clock[0] if clock else '',battle_seconds=clock[1] if clock else None,
                      cost_before=value,cursor_x=xy[0] if xy else None,cursor_y=xy[1] if xy else None,
                      portrait_certain=True,portrait_slot=proof.free_slot,track_cursor=track,
                      time_unclear=not bool(clock),notes='' if clock else 'Time unclear')
        tag=f'overlap_{round(free_at*1000):09d}'
        def save(frame,suffix):
            name=f'{tag}_{suffix}.jpg'
            frame.save(root/name,quality=91)
            return 'frames/'+name

        free_row['frame']=save(actor,'free_cast')
        free_row['before_frame']=name=save(before[1],'free_before')
        free_row['portrait_frame']=name
        free_row['portrait_evidence']=[{'frame':name,'offset':-1,'raised':True}]

        if not existing:
            paid['frame']=save(debit[1],'paid_cast')
            paid['before_frame']=name=save(proof.paid_before[1],'paid_before')
            paid['nearby_frames']=[
                {'offset':offset,'frame':save(p[1],f'paid_near_{offset:+d}'),'video_seconds':round(p[0],3)}
                for offset,p in enumerate(proof.paid_posts)]
        else:
            name=save(proof.paid_before[1],'paid_before')
        if not paid.get('student') or not paid.get('portrait_certain'):
            art_at,art,unused=proof.paid_art[0]
            if abs(art_at-proof.paid_before[0])>1e-6:
                name=save(art,'paid_art0')
            paid.update(student='',portrait_slot=proof.paid_slot,portrait_certain=True,
                        portrait_frame=name,card_cost=proof.price)
            paid['portrait_evidence']=[{'frame':name,'offset':round((art_at-at)*fps),'raised':False}]
            paid['portrait_evidence'].extend(
                {'frame':save(p[1],f'paid_art{i}'),'offset':round((p[0]-at)*fps),'raised':True}
                for i,p in enumerate(proof.paid_art[1:],1))
            if students:
                roi=cfg['portrait_rois'][proof.paid_slot]
                views=tuple(engine.icon_feature(v) for j,p in enumerate(proof.paid_art)
                           for v in engine.card_views(p[1],roi,j>0))
                paid['student']=engine.match_views(views,students,cfg)
        if students:
            free_row['student']=engine.match_card(before[1],cfg['portrait_rois'][proof.free_slot],
                                                 True,students,cfg)
        for row in (free_row,paid):
            row['status']='review' if engine.missing_row_fields(row) else 'candidate'
        if not any(r.get('free_first_use') and r.get('portrait_slot')==proof.free_slot and
                   abs(r['video_seconds']-free_at)<=.13 for r in rows):
            rows.append(free_row)
        if not existing:
            rows.append(paid)

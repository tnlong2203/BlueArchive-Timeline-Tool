"""Classify optional paid charge/shoot choices without creating any cast rows."""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

_ANGLES=np.linspace(0,2*np.pi,32,endpoint=False)
_COS=np.cos(_ANGLES)
_SIN=np.sin(_ANGLES)


def _gray(im):
    return np.asarray(im.convert('L'),dtype=np.float32)


def _ring_search(pixels,x,y,radii,spread):
    axis=np.arange(-spread,spread+1,dtype=int)
    dx,dy,r=np.meshgrid(axis,axis,np.asarray(radii,dtype=int),indexing='ij')
    x0=x+dx.ravel(); y0=y+dy.ravel(); r=r.ravel()
    h,w=pixels.shape
    ok=(x0-r-4>=0)&(y0-r-4>=0)&(x0+r+4<w)&(y0+r+4<h)
    x0,y0,r=x0[ok],y0[ok],r[ok]
    if not len(r):return 0.,x,y,0
    xx=x0[:,None]; yy=y0[:,None]
    def sample(k):
        return pixels[yy+np.rint(k[:,None]*_SIN).astype(int),xx+np.rint(k[:,None]*_COS).astype(int)]
    inside=sample(r-3)
    rims=np.maximum(sample(r),sample(r-1))
    scores=((rims-inside)>=20).mean(axis=1)
    med=np.median(inside,axis=1)
    scores[med>142]=0
    utility=scores-.006*(np.abs(x0-x)+np.abs(y0-y))
    for i in np.argsort(-utility):
        if scores[i]<.5:
            break
        a,b,c=int(x0[i]),int(y0[i]),int(r[i])
        core=pixels[b-int(c*.50):b+int(c*.50)+1,a-int(c*.45):a+int(c*.45)+1]
        if core.size and np.percentile(core,87)>=max(85,med[i]+28):
            return float(scores[i]),a,b,c
    return 0.,x,y,0


def locate_badge(image,badge_roi,portrait_roi,raised=False,expand=False):
    """Locate a numbered primary disk and detect a stacked second disk."""
    x,y,w,h=badge_roi
    if min(w,h)<9:
        return None
    _,_,pw,ph=portrait_roi
    s=(w+h)/32
    l,t=x-round(19*s),y-round(43*s)
    r,b=x+round(66*s),y+round(56*s)
    pixels=_gray(image.crop((l,t,r,b)))
    cx,cy=x-l+w//2,y-t+h//2
    radii=tuple(range(round(10*s),round(12*s)+1))
    offsets=((round(pw*.18),-round(ph*.43)),(0,0),
             (round(pw*.09),-round(ph*.23)),
             (round(pw*.16),-round(ph*.56)))
    indexes=(0,1,2,3) if raised else (1,0,2,3)
    if not expand: indexes=indexes[:2]
    best=(0.,None,False)
    for q in indexes:
        dx,dy=offsets[q]
        score,x0,y0,_=_ring_search(pixels,cx+dx,cy+dy,radii,max(2,round(4*s)))
        if score<.60:
            continue
        second,*_=_ring_search(pixels,x0-round(4.4*s),y0+round(23*s),
                               tuple(range(round(8*s),round(10*s)+1)),max(2,round(2.5*s)))
        if score>best[0]:
            best=(score,(l+x0,t+y0,s),second>=.60)
        if second>=.62 and score>=.63:
            return (l+x0,t+y0,s),True
        if not expand and score>=.77:
            break
    return (best[1],best[2]) if best[1] is not None else None


def dual_badge(image,badge_roi,portrait_roi,raised=False):
    got=locate_badge(image,badge_roi,portrait_roi,raised=raised)
    return bool(got and got[1])


def mode_label(row):
    return {'charge':'Charge','charge_1':'Charge','charge_2':'Charge',
            'shoot':'Shoot','stance_activate':'Activate','stance_shoot':'Rapid Fire',
            'stance_deactivate':'Deactivate','stance_direct':'Shoot'}.get(row.get('skill_mode'),'')


@dataclass
class Art:
    gray: object
    is_dual: bool
    portraits: tuple = ()


def artwork(engine, im, roi, raised, located):
    # Price badges can anchor to the lower ring in one pose and the upper
    # ring in another. Keep an independent, badge-free portrait comparison
    # for matching an already verified Charge family.
    return Art(_anchored_feature(engine,im,located),located[1],
               tuple(engine.icon_feature(v)[2] for v in engine.card_views(im,roi,raised)[:3]))


def verified_family_ranking(engine, families, arts):
    anchored=sorted(((max(_feature_score(engine,x.gray,y.gray) for x in refs for y in arts),j)
                     for j,refs in enumerate(families)),reverse=True)
    if anchored[0][0]>=.89 and (len(anchored)==1 or anchored[0][0]-anchored[1][0]>=.05):
        return anchored[0][1]
    ranks=sorted(((max((_feature_score(engine,a,b) for x in refs for y in arts
                       for a in x.portraits for b in y.portraits),default=0.),j)
                  for j,refs in enumerate(families)),reverse=True)
    if ranks[0][0]>=.96 and (len(ranks)==1 or ranks[0][0]-ranks[1][0]>=.055):
        return ranks[0][1]
    return None


def _anchored_feature(engine,image,located):
    (cx,cy,s),_=located
    # Anchoring to the price circle compensates for the card rising/tilting
    # in different animations. The crop excludes both stacked price glyphs.
    area=image.crop((cx+round(13*s),cy+round(8*s),cx+round(54*s),cy+round(51*s)))
    return engine.icon_feature(area)[2]


def _mid_feature(engine, image, roi, raised):
    # Fallback used by diagnostics when a number badge is not legible.
    views=engine.card_views(image,roi,raised)
    crop=views[0]
    w,h=crop.size
    return engine.icon_feature(crop.crop((round(.22*w),round(.04*h),round(.92*w),round(.84*h))))[2]


def _feature_score(engine, a, b):
    return engine.aligned_gray_score(a,b)


def _source_views(engine,row, folder,cfg):
    slot=row.get('portrait_slot')
    if (not row.get('portrait_certain') or type(slot) is not int
        or not 0<=slot<len(cfg['portrait_rois']) or row.get('redraw_used') or row.get('free_first_use') or row.get('copied_card')):
        return []
    roi=cfg['portrait_rois'][slot]
    badge=cfg['badge_rois'][slot]
    ordered=[]
    for item in row.get('portrait_evidence') or ():
        offset=item.get('offset',0)
        if -.8*cfg['sample_fps']<=offset<=0:
            ordered.append((item.get('frame'),item.get('raised')))
    ordered.extend((item.get('frame'),None) for item in row.get('nearby_frames') or ()
                   if item.get('offset',0)<0)
    ordered.extend((row.get(key),None) for key in ('portrait_frame','before_frame'))
    done=set()
    art=[]
    for name,hint in ordered:
        if not name or name in done:
            continue
        done.add(name)
        try:
            with Image.open(Path(folder)/name) as opened:
                im=opened.convert('RGB')
        except (OSError,ValueError):
            continue
        if im.size!=tuple(cfg['analysis_size']):
            continue
        raised=(engine.cancel_strip_slot(im,cfg['portrait_rois'])==slot
                or engine.raised_card(im,cfg['portrait_rois'])==slot) if hint is None else bool(hint)
        from card_labels import portrait_occluded
        view=engine.card_views(im,roi,raised)[0]
        if portrait_occluded(view):
            continue
        located=locate_badge(im,badge,roi,raised,expand=True)
        if not located:
            continue
        art.append(artwork(engine,im,roi,raised,located))
        if len(art)>=9:
            break
    return art


def decide_transition(scores, empties, dual, times):
    """A real removal then persistent reappearance vs. a replacement."""
    if len(scores)<6:
        return None
    # Under a field overlay the golden decoration can hide the EMPTY text.
    # A short collapse in the already confirmed departing lane is equivalent
    # only when followed by multiple stable frames of the verified face.
    interruption=next((i+1 for i in range(len(scores)-1) if times[i]<=5.8
                       if (empties[i] or (scores[i] is not None and scores[i]<=.65))
                       and (empties[i+1] or (scores[i+1] is not None and scores[i+1]<=.65))),None)
    if interruption is None:
        return None
    entries=[(v,t) for v,t in zip(scores[interruption+1:],times[interruption+1:]) if v is not None]
    matching=[t for v,t in entries if v>=.78]
    late=[v for v,t in entries if t>=.68]
    if (dual and len(matching)>=4 and matching[-1]-matching[0]>=.21
            and late and sum(v>=.78 for v in late)>=max(3,.40*len(late))
            and max(v for v,t in entries)>=.86):
        return 'charge'
    replacements=[v for v,t in entries if t>=.45 and v<=.69]
    if len(replacements)>=6 and len(matching)<=2 and sum(v<=.69 for v in late)>=.72*len(late):
        return 'shoot'
    return None


def classify_departure(engine, art, sampled, roi, dual=None, badge=None):
    """Return charge/shoot/unknown only with post-departure evidence."""
    if not sampled or not art:
        return None
    if dual is None:
        dual=any(a.is_dual for a in art)
    scores=[]; times=[]
    from card_labels import portrait_occluded, portrait_quality
    live=[engine.resume_control_level(im)>=91 for _,im in sampled]
    empty_tokens=[engine.empty_wordmark(engine.card_preview(im,roi,False)) for _,im in sampled]
    known_live=[t for (t,_),light,empty in zip(sampled,live,empty_tokens) if light and empty]
    empties=[]
    for (at,im),light,empty in zip(sampled,live,empty_tokens):
        times.append(at-sampled[0][0])
        # A visible EMPTY can persist through a pause. Accept its dark
        # continuation only from the same slot next to a verified live EMPTY.
        # Dark/obscured artwork is never a replacement or a redraw.
        empties.append(empty and (light or any(abs(t-at)<=.20 for t in known_live)))
        if not light or empty:
            scores.append(None); continue
        view=engine.card_views(im,roi,False)[0]
        if portrait_occluded(view) or portrait_quality(view)<18:
            scores.append(None); continue
        located=locate_badge(im,badge,roi,False) if badge is not None else None
        f=_anchored_feature(engine,im,located) if located else _mid_feature(engine,im,roi,False)
        scores.append(max(_feature_score(engine,a.gray,f) for a in art[:5]))
    return decide_transition(scores,empties,dual,times)


def confirmed_replacement(engine, art, sampled, roi):
    """Resolve a paid Shoot when a pause interrupts the EMPTY animation."""
    from card_labels import has_portrait, portrait_occluded
    refs=[p for a in art for p in a.portraits]
    if not refs:
        return None
    empty_at=None
    consistent=[]
    for at,im in sampled:
        if engine.resume_control_level(im)<105:
            continue
        view=engine.card_views(im,roi,False)[0]
        preview=engine.card_preview(im,roi,False)
        if engine.empty_wordmark(preview):
            empty_at=at
            consistent=[]
            continue
        if empty_at is None or not .025<=at-empty_at<=1.8 or portrait_occluded(view) or not has_portrait(preview,(view,)):
            continue
        face=engine.icon_feature(view)[2]
        level=max(_feature_score(engine,face,ref) for ref in refs)
        if level>=.88:
            # A genuine redraw takes precedence over any later replacement.
            return None
        if level>.81:
            continue
        if consistent and _feature_score(engine,consistent[-1][1],face)<.90:
            consistent=[]
        consistent.append((at,face))
        if len(consistent)>=3 and consistent[-1][0]-consistent[0][0]>=.12:
            return 'shoot'
    return None

def _read_pre_art(engine,path,row,slot,cfg,start):
    at=row['video_seconds']
    lo=max(start,at-.76)
    if at-lo<.20:
        return []
    rate=12
    try:
        imgs=engine.review_frames(path,{**cfg,'sample_fps':rate},lo,math.floor((at-lo-.04)*rate))
    except (OSError,ValueError):
        return []
    from card_labels import portrait_occluded
    rois=cfg['portrait_rois']; roi=rois[slot]; badge=cfg['badge_rois'][slot]
    art=[]
    for im in reversed(imgs):
        held=engine.cancel_strip_slot(im,rois)
        if held not in (None,slot):
            continue
        raised=held==slot
        if portrait_occluded(engine.card_views(im,roi,raised)[0]):
            continue
        got=locate_badge(im,badge,roi,raised,expand=True)
        if got:
            art.append(artwork(engine,im,roi,raised,got))
    return art


def isolated_split_mode(engine,path,row,cfg,out,start,end):
    """A short scan can verify a dual-price card without a prior Charge row."""
    from card_labels import portrait_occluded, portrait_quality
    from charge_refill import outcome, samples

    if not row.get('split_payment') or row.get('skill_mode'):
        return
    slot=row['portrait_slot']
    roi=cfg['portrait_rois'][slot]
    badge=cfg['badge_rois'][slot]
    at=row['video_seconds']
    lo=max(start,at-2.05)
    hi=min(at+6.55,end)
    if at-lo<.2 or hi-at<.6:
        return
    early=[]
    for t,im in samples(engine,path,cfg,lo,at-.055,20):
        if engine.resume_control_level(im)<104:
            continue
        disk=locate_badge(im,badge,roi,False,expand=True)
        view=engine.card_views(im,roi,False)[0]
        if disk and disk[1] and not portrait_occluded(view) and portrait_quality(view)>=18:
            early.append((t,im,artwork(engine,im,roi,False,disk),portrait_quality(view)))
    if len(early)<2:
        return
    # The face must be seen on the outgoing animation before the first
    # EMPTY; an unrelated earlier dual card must not set the action type.
    trace=samples(engine,path,cfg,at+.020,hi,20)
    live=[]
    for t,im in trace:
        if engine.empty_wordmark(engine.card_preview(im,roi,False)):
            break
        view=engine.card_views(im,roi,False)[0]
        if engine.resume_control_level(im)>=104 and not portrait_occluded(view) and portrait_quality(view)>=18:
            live.append(engine.icon_feature(view)[2])
    linked=[item for item in early
            if item[2].portraits and sum(engine.aligned_gray_score(f,item[2].portraits[0])>=.92 for f in live)>=2]
    if len(linked)<2 or linked[-1][0]-linked[0][0]<.045:
        return
    refs=[item[2].portraits[0] for item in linked]
    mode=outcome(engine,trace,slot,cfg,refs,allow_charge=True)
    if not mode:
        return
    t,im,_,_=max(linked,key=lambda item:item[3])
    name=row['portrait_frame'].replace('_card.jpg','_clear_card.jpg')
    im.save(out/name,quality=93)
    row.update(skill_mode=mode,mode_checked=True,portrait_frame=name)
    row['portrait_evidence'].append({'frame':name,'offset':round((t-at)*cfg['sample_fps']),'raised':False})


def annotate_charge_modes(engine,path,rows,cfg,out,start,end):
    """Annotate confirmed paid events, without touching unrelated rows."""
    # First pass finds the stacked badge on recorded pre-cast evidence.
    pool=[]
    for row in rows:
        slot=row.get('portrait_slot')
        if not row.get('portrait_certain') or type(slot) is not int or not 0<=slot<len(cfg['portrait_rois']):
            continue
        if (row.get('redraw_used') or row.get('free_first_use') or row.get('copied_card')
                or row.get('_stance_card_seen') or str(row.get('skill_mode') or '').startswith('stance_')):
            continue
        pool.append((row,_source_views(engine,row,out,cfg)))
    def isolated_splits():
        for i,(row,_) in enumerate(pool):
            if not row.get('split_payment'):
                continue
            following=next((r['video_seconds'] for r,_ in pool[i+1:]
                            if r['portrait_slot']==row['portrait_slot']),math.inf)
            isolated_split_mode(engine,path,row,cfg,out,start,
                                min(end if end is not None else math.inf,following-.035))
    if not any(any(v.is_dual for v in arts) for _,arts in pool):
        isolated_splits()
        return
    # Validate dual-price families with a paid departure and same-slot
    # reappearance. A single ring can only Shoot once its family is known.
    sample_rate=min(15,max(8,cfg['sample_fps']))
    read_cfg={**cfg,'sample_fps':sample_rate}
    sample_outcomes={}
    def classify(i, row, art, dual=None):
        if i in sample_outcomes:
            return sample_outcomes[i]
        ts=row['video_seconds']; slot=row['portrait_slot']
        after=next((r['video_seconds'] for r,_ in pool[i+1:]
                    if r['portrait_slot']==slot and r['video_seconds']>ts),math.inf)
        lo=ts+.10
        hi=min(ts+2.15,after-.07,end if end is not None else math.inf)
        if hi-lo<.48:
            return None
        try:
            images=engine.review_frames(path,read_cfg,lo,min(35,math.floor((hi-lo)*sample_rate)))
        except (OSError,ValueError):
            return None
        sampled=list(zip((lo+j/sample_rate for j in range(len(images))),images))
        found=classify_departure(engine,art,sampled,cfg['portrait_rois'][slot],dual=dual,badge=cfg['badge_rois'][slot])
        # An actual pause can freeze the card mid-disappearance. Only seek
        # farther for a known pressed card, and stop at the next payment in
        # that same slot or at the selected analysis boundary.
        if found is None and sum(engine.resume_control_level(im)<91 for im in images)>=3:
            late_hi=min(ts+6.55,after-.07,end if end is not None else math.inf)
            late_rate=max(15, min(30, cfg["sample_fps"]))
            if late_hi-hi>=.45:
                try:
                    extra=engine.review_frames(path,{**cfg,'sample_fps':late_rate},hi,
                                               math.floor((late_hi-hi)*late_rate))
                except (OSError,ValueError):
                    extra=[]
                sampled.extend(zip((hi+j/late_rate for j in range(len(extra))),extra))
                found=classify_departure(engine,art,sampled,cfg['portrait_rois'][slot],dual=dual,badge=cfg['badge_rois'][slot])
                if found is None:
                    found=confirmed_replacement(engine,art,sampled,cfg['portrait_rois'][slot])
        sample_outcomes[i]=found
        return found
    families=[]
    actions={}
    matched={}
    for i,(row,arts) in enumerate(pool):
        dual=[v for v in arts if v.is_dual]
        if not dual:
            continue
        outcome=classify(i,row,[*dual,*[v for v in arts if not v.is_dual]],dual=True)
        if outcome=='charge':
            found=next((j for j,refs in enumerate(families)
                        if max(_feature_score(engine,x.gray,y.gray) for x in refs for y in dual)>=.89),None)
            if found is None:
                found=len(families)
                families.append(dual[:4])
            actions[i]=(found,'charge')
    if not families:
        isolated_splits()
        return
    for i,(row,arts) in enumerate(pool):
        if i in actions:
            continue
        tried_earlier=len(arts)<2
        if tried_earlier:
            arts=[*arts,*_read_pre_art(engine,path,row,row['portrait_slot'],cfg,start)]
        family=verified_family_ranking(engine,families,arts) if arts else None
        if family is None and not tried_earlier:
            tried_earlier=True
            arts=[*arts,*_read_pre_art(engine,path,row,row['portrait_slot'],cfg,start)]
            family=verified_family_ranking(engine,families,arts) if arts else None
        if family is None:
            continue
        matched[i]=(family,arts)
        dual=[v for v in arts if v.is_dual]
        outcome=classify(i,row,[*dual,*[v for v in arts if not v.is_dual]])
        if outcome is None:
            # Retry the same verified lane with earlier art. The last frame
            # can be dimmed or shifted as the card starts to fade.
            earlier=arts if tried_earlier else _read_pre_art(engine,path,row,row['portrait_slot'],cfg,start)
            matching=[v for v in earlier if verified_family_ranking(engine,[families[family]],[v]) is not None]
            if len(matching)>=2:
                retry=[*matching,*arts]
                dual=[v for v in retry if v.is_dual]
                sample_outcomes.pop(i,None)
                outcome=classify(i,row,[*dual,*[v for v in retry if not v.is_dual]])
        if outcome=='shoot' or outcome=='charge' and dual:
            actions[i]=(family,outcome)
    refine_charge_modes(engine,path,cfg,pool,actions,families,matched,end)


def refine_charge_modes(engine,path,cfg,pool,actions,families,matched,end):
    """Use first-refill evidence to fill or correct the earlier mode pass."""
    from charge_refill import outcome as first_refill, obscured_outgoing, samples
    for i,(row,arts) in enumerate(pool):
        family,arts=matched.get(i,(actions[i][0] if i in actions else None,arts))
        slot=row['portrait_slot']
        ts=row.get('confirmation_video_seconds',row['video_seconds'])
        # Don't decode a long window for every ordinary cast. A recent
        # same-lane redraw or visible stacked disks justifies this retry.
        prev=next((j for j in range(i-1,-1,-1)
                   if pool[j][0]['portrait_slot']==slot),None)
        recent_redraw=(prev in actions and actions[prev][1]=='charge' and
                       ts-pool[prev][0]['video_seconds']<24.)
        if family is None:
            possible_dual=any(v.is_dual for v in arts)
            if not (recent_redraw or possible_dual or len(arts)<2):
                continue
        # This replay pass rereads frames of an already verified payment;
        # it never makes a cast from a card appearing or disappearing.
        following=next((r.get('confirmation_video_seconds',r['video_seconds'])
                        for r,_ in pool[i+1:] if r['portrait_slot']==slot),math.inf)
        hi=min(ts+6.55,following-.035,end if end is not None else math.inf)
        # The known family provides stable badge-free portraits. Prefer
        # grounded poses, rather than trusting the location of a price disk.
        lo=ts+.020
        near=min(hi,ts+2.10)
        trace=samples(engine,path,cfg,lo,near,24)
        if family is None:
            family,linked=obscured_outgoing(engine,trace,slot,cfg,families)
            if family is None:
                continue
            arts=[*linked,*arts]
        refs=[v.portraits[0] for v in families[family] if v.portraits][:3]
        if not refs:
            continue
        allow_charge=any(v.is_dual for v in arts) or (recent_redraw and actions[prev][0]==family)
        mode=first_refill(engine,trace,slot,cfg,refs,allow_charge)
        if mode is None and hi-near>=.22:
            trace.extend(samples(engine,path,cfg,near,hi,12))
            mode=first_refill(engine,trace,slot,cfg,refs,allow_charge)
        if mode:
            actions[i]=(family,mode)
        elif i not in actions:
            row['visual_special_family']='charge'
            row['mode_conflict']=True
    for i,(_,mode) in actions.items():
        pool[i][0].update(skill_mode=mode,mode_checked=True)

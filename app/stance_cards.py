"""Verify dual-price stance actions using visible card choices and signed balance."""
from collections import Counter
from statistics import median
from dataclasses import dataclass

import numpy as np
from scipy.ndimage import label
from charge_modes import _gray,_ring_search
from cost_debt import blue_badge, has_minus_sign


def ribbon(engine,im,rois):
    slot=engine.moving_cancel_strip_slot(im,rois)
    if slot is not None:
        return slot
    hits=[]
    for i,(x,y,w,h) in enumerate(rois):
        buf=np.asarray(im.crop((x-7,y+round(h*.69),x+w+10,y+round(h*1.14))),dtype=np.int16)
        r,g,b=buf.transpose(2,0,1)
        red=(r>80)&(r-g>np.maximum(22,.36*r))&(r-b>np.maximum(21,.39*r))
        widths=red.sum(1)
        if sum(widths>=w*.71)>=5 and max(widths)>=w*.92:
            hits.append(i)
    return hits[0] if len(hits)==1 else None


def zero_shape(p):
    floor=max(np.median(p)+20,np.percentile(p,90)*.68)
    marks=p>floor
    if not .23<=marks.mean()<=.68: return False
    groups,n=label(~np.pad(marks,1))
    outside=groups[0,0]
    center=groups[1:-1,1:-1][3:-3,2:-2]
    if any(5<=np.count_nonzero(groups==i)<=32 for i in set(center.ravel())-{0,outside}):
        return True
    # Compressed clips can leave a one-pixel gap in the lower curve.
    mid=marks[3:-3]
    runs=sum(np.any(row[:4]) and np.any(row[5:]) and not row[4] for row in mid)
    return runs>=5 and any(sum(r)>=4 for r in marks[:4]) and any(sum(r)>=4 for r in marks[-4:])


def badges(im,where):
    x,y,w,h=where
    if (w,h)!=(16,16):
        return []
    # Search only inside two HUD poses, plus the animation between them.
    # The lower glyph must have an independent circular upper badge.
    ar=_gray(im.crop((x-19,y-35,x+38,y+48)))
    out=[]
    for cy in (64,45,50,55):
        q,a,b,rad=_ring_search(ar,20,cy,(8,9,10,11),4)
        if q<.68: continue
        p,c,d,_=_ring_search(ar,a+4,b-22,(9,10,11,12),3)
        if p>=.66 and all(abs(b-v[3])>=4 for v in out):
            lower=ar[b-6:b+7,a-4:a+5]
            out.append((zero_shape(lower),im.crop((x-19+c-8,y-35+d-9,x-19+c+8,y-35+d+9)),
                        im.crop((x-19+a-7,y-35+b-8,x-19+a+7,y-35+b+8)),b))
    return out


@dataclass
class Hold:
    start: float
    end: float
    slot: int
    count: int


class Collector:
    def __init__(self,engine,cfg):
        self.engine=engine
        self.rois=cfg['portrait_rois']
        self.holds=[]
        self.current=None
        self.enabled=False
        self.check_at=0.
        self.zero_history={}
        self.badge_rois=cfg['badge_rois']

    def observe(self,at,im):
        if not self.enabled and at>=self.check_at:
            self.check_at=at+.61
            for idx,roi in enumerate(self.badge_rois):
                if any(v[0] for v in badges(im,roi)):
                    if at-self.zero_history.get(idx,-100.)<=2.:
                        self.enabled=True
                        break
                    self.zero_history[idx]=at
        slot=ribbon(self.engine,im,self.rois)
        old=self.current
        if old is not None and ((slot is not None and slot!=old.slot) or at-old.end>.14):
            if old.count>=2: self.holds.append(old)
            self.current=old=None
        if slot is not None:
            self.current=Hold(at,at,slot,1) if old is None else Hold(old.start,at,slot,old.count+1)


def balance(e,im,cfg):
    if has_minus_sign(im,cfg['cost_digit_roi']):
        raw=e.bar_estimate(im,cfg)
        return min(0,raw) if raw is not None else None
    if blue_badge(im,cfg['cost_digit_roi']):
        return e.meter_front(im,cfg,110)
    return None


def evidence(e,path,cfg,lo,hi,rate=30):
    if hi<=lo:return []
    try:
        frames=e.review_frames(path,{**cfg,'sample_fps':rate},lo,round((hi-lo)*rate)+1)
    except (OSError,ValueError): return []
    return [(lo+i/rate,im) for i,im in enumerate(frames)]


def verified_zero(values):
    return any(type(v) is int and v==0 for v in values)


def automatic_expiry_possible(activate_clock, departure_clock):
    # Combat time pauses with the game. Near the natural expiry boundary
    # an unresolved departure should not become a guessed zero-cost cast.
    return (isinstance(activate_clock,(int,float)) and
            isinstance(departure_clock,(int,float)) and
            activate_clock-departure_clock>=29.6)


def action_hold_candidates(rows, holds, slot_count):
    confirmed=list(holds)
    # AUTO and very quick keyboard casts need not paint a selection ribbon.
    # Only recheck a lane independently confirmed by the paid detector.
    for row in rows:
        slot=row.get('portrait_slot')
        if (not row.get('portrait_certain') or type(slot) is not int
                or not 0<=slot<slot_count or row.get('redraw_used')
                or row.get('free_first_use') or row.get('card_cost')==0):
            continue
        at=row['video_seconds']
        if not any(h.slot==slot and abs(h.end-at)<.44 for h in confirmed):
            confirmed.append(Hold(at-.12,at,slot,0))
    return sorted(confirmed,key=lambda h:h.end)


def agreed_price(e,pics,tess):
    vals=e.ocr_batch(pics,True,tess)
    return next((v for v,n in Counter(vals).most_common() if v and n>=2),None)


def price_match(observed,price):
    return price is not None and 1<=price<=11 and abs(observed-price)<=.64


def change(samples,near):
    # Compare stable groups, not one inflated blue edge or one occluded frame.
    for i,(at,im,b) in enumerate(samples):
        if not near-.36<=at<=near+.37 or b is None: continue
        old=[(t,f,v) for t,f,v in samples[max(0,i-9):i] if v is not None and t<at-.015]
        new=[(t,f,v) for t,f,v in samples[i:i+7] if v is not None]
        if len(old)<3 or len(new)<3: continue
        prior=median(v for _,_,v in old); after=median(v for _,_,v in new)
        if abs(b-after)>.5 or old[-2][2]-b<.62 or prior-after<.72: continue
        if sum(abs(v-after)<.43 for _,_,v in new)>=3:
            return old[-2],(at,im,b),prior,after
    return None


def saves(e,out,cfg,rows,slot,at,prior,after,art,tess,mode,price=None):
    _, im = after
    clock=e.ocr_batch([e.crop(f,cfg['timer_roi']) for f in (im,prior[1],art[1])],False,tess)
    good=[v for v in clock if v and 0<=v[1]<=360]
    clk=good[0] if good else None
    tag=f'frames/stance_{round(at*1000):09d}_{slot+1}'
    result=dict(video_seconds=round(at,3),student='',portrait_slot=slot,portrait_certain=True,
                cost_before=round(prior[2],2) if prior[2] is not None else None,
                battle_time=clk[0] if clk else '',battle_seconds=clk[1] if clk else None,
                skill_mode=mode,mode_checked=bool(mode),card_cost=price,track_cursor=cfg.get('track_cursor',True),
                time_unclear=not bool(clk),status='review',frame=tag+'_cast.jpg',
                before_frame=tag+'_before.jpg',portrait_frame=tag+'_card.jpg')
    if (abs(after[0]-at)>.010 or not clock[0] or not clk or clk!=clock[0]):
        result['_clock_not_from_cast']=True
        result['time_unclear']=True
    if prior[2] is not None and prior[2]<0 and mode!='stance_deactivate': result['signed_cost_before']=True
    for key,f in (('frame',im),('before_frame',prior[1]),('portrait_frame',art[1])):
        f.save(out/result[key],quality=91)
    result['portrait_evidence']=[{'frame':result['portrait_frame'],'offset':round((art[0]-at)*cfg['sample_fps']),
                                   'raised':ribbon(e,art[1],cfg['portrait_rois'])==slot}]
    if result['track_cursor']:
        xy=e.locate_cursor(im,cfg,e.cursor_asset(cfg))
        if xy: result.update(cursor_x=xy[0],cursor_y=xy[1])
    rows.append(result)
    return result


def activation_clock_bounds(rows, at):
    """Bracket a missing clock from nearby genuine paid rows in this phase."""
    near=[(r['video_seconds'],r.get('battle_seconds')) for r in rows
          if .20<abs(r['video_seconds']-at)<=16 and
          isinstance(r.get('battle_seconds'),(int,float)) and 0<=r['battle_seconds']<=360
          and not r.get('time_unclear') and r.get('portrait_certain')
          and r.get('skill_mode')!='stance_deactivate']
    left=max((p for p in near if p[0]<at),default=None)
    right=min((p for p in near if p[0]>at),default=None)
    if left and right and 0<=left[1]-right[1]<=10:
        return right[1],left[1]
    return None


def recover_activation_clock(e, cfg, samples, at, tess):
    """Use a local cluster of real video reads when the paid frame OCR fails."""
    crop=e.crop
    near=[(t,im) for t,im in samples if abs(t-at)<=.47][::2]
    if len(near)<5:
        return None
    reads=e.ocr_batch([crop(im,cfg['timer_roi']) for _,im in near],False,tess)
    good=[(t,v[1]) for (t,_),v in zip(near,reads) if v and 0<=v[1]<=360]
    if len(good)<4:
        return None
    center=median(v for _,v in good)
    group=[(t,v) for t,v in good if abs(v-center)<=.52]
    if (len(group)<4 or not any(t<at for t,_ in group) or not any(t>=at for t,_ in group)
        or any(v2>v1+.16 for (_,v1),(_,v2) in zip(group,group[1:]))):
        return None
    # A clock for stance validation only. Do not fill the visible row with
    # the timestamp of some other frame.
    return min(group,key=lambda p:abs(p[0]-at))[1]


def confirmed_activation_copy(e,images,rois,slot,at):
    """A click ring at the unused pose must not look like two copy rails."""
    from copied_cards import copy_border,border_tracks
    hits=set()
    for ts,im,*_ in images:
        if not at-.48<=ts<=at+.11:
            continue
        lift=ribbon(e,im,rois)
        if lift is None:
            lift=e.raised_card(im,rois)
        if copy_border(border_tracks(im,rois[slot],lift==slot)):
            hits.add(round(ts,3))
    return any(.024<=b-a<=.20 for a in hits for b in hits)


def separate_free_and_paid(e,cfg,rows,h,holds,measurements,debit,card,tess,out,bounds):
    """A zero exit and the next paid card can disappear almost together."""
    from charge_modes import locate_badge
    if h.count<2 or not debit:
        return False
    neighbor=next((n for n in holds if n.slot!=h.slot and n.count>=2
                   and 0<n.start-h.end<=.22 and 0<=debit[1][0]-n.end<=.17),None)
    if neighbor is None:
        return False
    prior,first,before,after=debit
    early=[v for t,_,v in measurements if h.end-.18<=t<=h.end and v is not None]
    bridge=[v for t,_,v in measurements if h.end+.023<=t<first[0]-.023 and v is not None]
    if len(early)<3 or len(bridge)<3 or abs(median(early)-median(bridge))>.27:
        return False
    rois=cfg['portrait_rois']
    tail=[(t,im) for t,im,b in measurements if t>=first[0]+.045 and e.resume_control_level(im)>=103]
    for slot in (h.slot,neighbor.slot):
        departed=[t for t,im in tail if e.empty_wordmark(e.card_preview(im,rois[slot],False))]
        if not any(.019<=b-a<=.09 for a,b in zip(departed,departed[1:])):
            return False
    if any(b[0] for _,im in tail[-4:] for b in badges(im,cfg['badge_rois'][h.slot])):
        return False
    displays=[]
    for t,im,_ in measurements:
        if not neighbor.start<=t<=neighbor.end:
            continue
        found=locate_badge(im,cfg['badge_rois'][neighbor.slot],rois[neighbor.slot],True,True)
        if found is None or found[1]:
            continue
        (x,y,factor),_=found
        displays.append((t,im,im.crop((x-round(8*factor),y-round(9*factor),x+round(8*factor),y+round(9*factor)))))
    price=agreed_price(e,[v[2] for v in displays],tess)
    if not price_match(before-after,price):
        return False
    matches=[r for r in rows if abs(r['video_seconds']-first[0])<=.15
             and r.get('portrait_slot') in (None,neighbor.slot)]
    if len(matches)!=1:
        return False
    # Never treat stance expiry as a manual use, even with an adjacent paid cast.
    first_free=h.end+1/cfg['sample_fps']
    sample=min(measurements,key=lambda p:abs(p[0]-first_free))
    clock=e.ocr_batch([e.crop(sample[1],cfg['timer_roi'])],False,tess)[0]
    if not (bounds and clock and 0<=bounds[1]-clock[1]<29.6):
        return False
    paid=matches[0]
    if not paid.get('portrait_certain'):
        paid.update(portrait_slot=neighbor.slot,portrait_certain=True,card_cost=price)
        tag=paid['frame'].replace('_cast.jpg','_paid_card.jpg')
        at,im,_=displays[-1]
        im.save(out/tag,quality=91)
        paid['portrait_frame']=tag
        paid['portrait_evidence']=[{'frame':tag,'offset':round((at-paid['video_seconds'])*cfg['sample_fps']),
                                    'raised':True}]
    saves(e,out,cfg,rows,h.slot,first_free,(card[0],card[1],median(early)),
          sample[:2],card,tess,'stance_deactivate',0)
    return True


def verify_active_debt_rows(e,path,rows,cfg,tess,start,end):
    """Paid AUTO shots can have no ribbon and debt can flash between frames."""
    for row in rows:
        slot=row.get('portrait_slot')
        price=row.get('card_cost')
        before,after=row.get('cost_before'),row.get('debt_after')
        at=row['video_seconds']
        if (row.get('skill_mode') or not row.get('portrait_certain') or type(slot) is not int
                or not isinstance(before,(int,float)) or not isinstance(after,(int,float))
                or not price_match(before-after,price)):
            continue
        phases=[r for r in rows if r.get('portrait_slot')==slot and
                r.get('skill_mode') in ('stance_activate','stance_deactivate','stance_shoot') and
                r['video_seconds']<at]
        if not phases or max(phases,key=lambda r:r['video_seconds'])['skill_mode']=='stance_deactivate':
            continue
        sample=evidence(e,path,cfg,max(start,at-.55),at-.03,24)
        hits=[(t,im,b) for t,im in sample for b in badges(im,cfg['badge_rois'][slot]) if b[0]]
        if len({t for t,*_ in hits})<3:
            continue
        lower=e.ocr_batch([b[2] for _,_,b in hits],True,tess)
        upper=e.ocr_batch([b[1] for _,_,b in hits],True,tess)
        if verified_zero(lower) and upper.count(price)>=2:
            row.update(skill_mode='stance_shoot',mode_checked=True)

def annotate(e,path,rows,cfg,out,tess,start,end,holds):
    rois=cfg['portrait_rois']
    dual=[]
    active=[]
    holds=action_hold_candidates(rows,holds,len(rois))
    for h in holds:
        if h.end-start<.16: continue
        near=[r for r in rows if abs(r['video_seconds']-h.end)<.57 and
              r.get('portrait_slot') in (None,h.slot) and not r.get('redraw_used')
              and not r.get('free_first_use') and r.get('card_cost')!=0]
        if h.count==0:
            near=[r for r in near if r.get('portrait_certain') and r.get('portrait_slot')==h.slot
                  and abs(r['video_seconds']-h.end)<.10]
            if not near:
                continue
        # Most ordinary confirmed casts never show stacked badges. Use a
        # cheap probe before making a dense seek.
        sample=evidence(e,path,cfg,max(start,h.end-.80),min(end or h.end+.034,h.end+.034),12)
        if h.end-h.start>.32:
            sample+=evidence(e,path,cfg,max(start,h.start-.52),h.start+.18,9)
        hits=[(t,im,*b[:3]) for t,im in sample for b in badges(im,cfg['badge_rois'][h.slot])]
        if not hits:continue
        zeros=[v for v in hits if v[2]]
        if len(zeros)>=2:
            # An overlay or light gap can look ring-shaped. Require the
            # zero glyph itself to be independently read in at least one view.
            reads=e.ocr_batch([v[4] for v in zeros],True,tess)
            if not verified_zero(reads):
                fine=evidence(e,path,cfg,max(start,h.end-.78),min(end or h.end+.04,h.end+.04),24)
                retry=[(t,im,*b[:3]) for t,im in fine for b in badges(im,cfg['badge_rois'][h.slot]) if b[0]]
                if len(retry)<2 or not verified_zero(e.ocr_batch([v[4] for v in retry],True,tess)):
                    continue
                zeros=retry
            # Verified zero belongs to the active stance mechanic, even if
            # this particular action cannot yet be distinguished from a
            # click/cancel or a paid shot. Never teach it as Charge/Shoot.
            if any(abs(t-h.end)<=.32 for t,*_ in zeros):
                for r in near:
                    if (r.get('portrait_certain') and r.get('portrait_slot')==h.slot
                        and abs(r['video_seconds']-h.end)<=.22):
                        r['_stance_card_seen']=True
            active.append((h,zeros,near))
        elif near:
            dual.append((h,hits,min(near,key=lambda r:abs(r['video_seconds']-h.end))))
    if not active:return
    used_slots=set()
    activations=[]
    anchor_clock={}
    for h,hits,near in active:
        # An active card inherits only from an observed paid, dual-priced
        # departure in this same lane, not from another student or the timer.
        choices=[v for v in dual if v[0].slot==h.slot and .25<h.start-v[2]['video_seconds']<110.]
        if not choices:continue
        anchor=max(choices,key=lambda v:v[2]['video_seconds'])
        # Verify cost of the lower choice on the anchor, not the standard
        # shot price. Both are discounted in this replay.
        if anchor not in activations:
            dh,pp,rr=anchor
            votes=e.ocr_batch([v[4] for v in pp],True,tess)
            old=None
            a=evidence(e,path,cfg,max(start,rr['video_seconds']-.52),rr['video_seconds']+.58,30)
            delta=change([(t,im,balance(e,im,cfg)) for t,im in a],rr['video_seconds'])
            if delta is None:
                delta=change([(t,im,e.bar_estimate(im,cfg)) for t,im in a],rr['video_seconds'])
            if delta is not None:
                old=next((v for v,n in Counter(votes).most_common() if n>=1 and price_match(delta[2]-delta[3],v)),None)
            if old is None and delta is not None and activations:
                prior_price=round(delta[2]-delta[3])
                ref=activations[-1]
                def face(view,slot):
                    _,im,*_=view
                    return e.icon_feature(e.card_views(im,rois[slot],ribbon(e,im,rois)==slot)[0])[2]
                if prior_price in (1,2) and any(e.aligned_gray_score(face(p,h.slot),face(q,ref[0].slot))>=.83
                                               for p in pp for q in ref[1]):
                    old=prior_price
            if delta is None or not price_match(delta[2]-delta[3],old):
                continue
            rr.update(skill_mode='stance_activate',mode_checked=True,portrait_slot=h.slot,portrait_certain=True,card_cost=old)
            if rr.get('copied_card') and not confirmed_activation_copy(e,a,rois,h.slot,rr['video_seconds']):
                rr.pop('copied_card',None)
            # Use an actual pre-cast hold, not the later XD icon.
            p=min(pp,key=lambda v:abs(v[0]-rr['video_seconds']+.12))
            tag=rr['frame'].replace('_cast.jpg','_stance_card.jpg')
            p[1].save(out/tag,quality=91)
            rr['portrait_frame']=tag
            rr['portrait_evidence']=[{'frame':tag,'offset':round((p[0]-rr['video_seconds'])*cfg['sample_fps']),
                                      'raised':ribbon(e,p[1],rois)==h.slot},*rr.get('portrait_evidence',[])]
            activations.append(anchor)
            clk=rr.get('battle_seconds')
            bounds=(clk,clk) if isinstance(clk,(int,float)) and 0<=clk<=360 else None
            if bounds is None:
                # Prefer the session's own readable events to relying on
                # the same OCR installation that missed the cast frame.
                bounds=activation_clock_bounds(rows,rr['video_seconds'])
            if bounds is None:
                clk=recover_activation_clock(e,cfg,a,rr['video_seconds'],tess)
                bounds=(clk,clk) if clk is not None else None
            anchor_clock[id(rr)]=bounds
        continued=[r for r in rows if r.get('skill_mode') in ('stance_shoot','stance_deactivate')
                   and r.get('portrait_slot')==h.slot and anchor[2]['video_seconds']<r['video_seconds']<h.end-.07]
        if continued and max(continued,key=lambda r:r['video_seconds'])['skill_mode']=='stance_deactivate':
            continue
        if h.end-anchor[2]['video_seconds']>29:
            observed=e.ocr_batch([e.crop(v[1],cfg['timer_roi']) for v in hits[-5:]],False,tess)
            bounds=anchor_clock.get(id(anchor[2]))
            if bounds is None:
                continue
            lo_clock,hi_clock=bounds
            bounded=[v for v in rows if abs(v['video_seconds']-h.end)<25 and
                     isinstance(v.get('battle_seconds'),(int,float)) and 0<=v['battle_seconds']<=360]
            sided=(any(v['video_seconds']<h.end and 0<=lo_clock-v['battle_seconds']<=30
                       for v in bounded) and any(v['video_seconds']>=h.end and
                       0<=lo_clock-v['battle_seconds'] and hi_clock-v['battle_seconds']<=34 for v in bounded))
            if not (sided or any(v and -.25<=lo_clock-v[1] and hi_clock-v[1]<=34. for v in observed)):
                continue
        used_slots.add(h.slot)
        lo=max(start,h.end-.54)
        # Do not take the next student's payment as this card's cost.
        stop=min((r['video_seconds']-.035 for r in rows if r['video_seconds']>h.end+.19 and
                 r.get('portrait_slot') not in (None,h.slot)),default=h.end+1.05)
        hi=min(stop,h.end+1.05,end if end is not None else h.end+1.05)
        frames=evidence(e,path,cfg,lo,hi)
        measurements=[(t,im,balance(e,im,cfg)) for t,im in frames]
        debit=change(measurements,h.end)
        shot=agreed_price(e,[v[3] for v in hits],tess)
        if shot is None and debit:
            # A partly covered badge may be unreadable on a fast shot.
            # Require an already established stance and a corroborated signed debit.
            measured=debit[2]-debit[3]
            if price_match(measured,round(measured)) and (near or has_minus_sign(debit[1][1],cfg['cost_digit_roi'])):
                shot=round(measured)
        card=max(hits,key=lambda v: v[0])
        if debit and price_match(debit[2]-debit[3],shot):
            _,first,prior,after=debit
            same=[r for r in near if abs(r['video_seconds']-first[0])<=.25]
            if same:
                rr=min(same,key=lambda r:abs(r['video_seconds']-first[0]))
                rr.update(skill_mode='stance_shoot',mode_checked=True,card_cost=shot,portrait_slot=h.slot,portrait_certain=True)
            elif has_minus_sign(first[1],cfg['cost_digit_roi']):
                old=(debit[0][0],debit[0][1],prior)
                rr=saves(e,out,cfg,rows,h.slot,first[0],old,first[:2],card,tess,'stance_shoot',shot)
                rr['debt_after']=round(after,2)
            continue
        if debit and separate_free_and_paid(e,cfg,rows,h,holds,measurements,debit,card,tess,out,
                                              anchor_clock.get(id(anchor[2]))):
            continue
        if debit or near or h.count==0: continue
        prev=[v for t,_,v in measurements if h.end-.18<=t<=h.end and v is not None]
        late=[(t,im,v) for t,im,v in measurements if h.end+.12<=t and v is not None
              and (e.resume_control_level(im)>=105 or ribbon(e,im,rois) not in (None,h.slot))]
        if len(prev)<3 or len(late)<3: continue
        if not -.32<=median(v for _,_,v in late)-median(prev)<=1.15: continue
        clean=[(t,im) for t,im,_ in late if not any(b[0] for b in badges(im,cfg['badge_rois'][h.slot]))]
        if len(clean)<len(late)*.72:continue
        last=clean[-1][1]
        old=e.card_views(card[1],rois[h.slot],ribbon(e,card[1],rois)==h.slot)[0]
        new=e.card_views(last,rois[h.slot],False)[0]
        sim=e.aligned_gray_score(e.icon_feature(old)[2],e.icon_feature(new)[2])
        if sim>=.82:continue
        if any(r.get('skill_mode')=='stance_deactivate' and r.get('portrait_slot')==h.slot
               and abs(r['video_seconds']-h.end)<1.2 for r in rows):continue
        cast_at=h.end+1/cfg['sample_fps']
        sampled_at,im=min(frames,key=lambda p:abs(p[0]-cast_at))
        cc=e.ocr_batch([e.crop(frame,cfg['timer_roi']) for frame in (im,card[1])],False,tess)
        elapsed_clock=next((v[1] for v in cc if v and 0<=v[1]<=360),None)
        bounds=anchor_clock.get(id(anchor[2]))
        if automatic_expiry_possible(bounds[1] if bounds else None,elapsed_clock):
            continue
        rr=saves(e,out,cfg,rows,h.slot,cast_at,
                 (card[0],card[1],median(prev)),(sampled_at,im),card,tess,'stance_deactivate',0)
    verify_active_debt_rows(e,path,rows,cfg,tess,start,end)
    return bool(used_slots)


def recover_adjacent_debt(e,path,rows,cfg,out,tess,start,end,holds):
    from charge_modes import locate_badge
    from cost_debt import warm_badge
    shots=[r for r in rows if r.get('skill_mode')=='stance_shoot']
    if not shots:return
    rois=cfg['portrait_rois']
    for h in holds:
        # Recheck only held neighboring cards between observed stance shots.
        if not any(a['video_seconds']<h.end<b['video_seconds'] and
                   b['video_seconds']-a['video_seconds']<24 and
                   a['portrait_slot']==b['portrait_slot']!=h.slot
                   for a in shots for b in shots):
            continue
        if any(abs(r['video_seconds']-h.end)<.47 for r in rows):continue
        frames=evidence(e,path,cfg,max(start,h.end-.55),min(end or h.end+.7,h.end+.7))
        m=[(t,im,balance(e,im,cfg)) for t,im in frames]
        d=change(m,h.end)
        if not d:continue
        old,first,pre,post=d
        if post>=-.5 or not warm_badge(first[1],cfg['cost_digit_roi']):continue
        anchors=[x for x in m if first[0]-.67<x[0]<first[0]-.03 and
                 ribbon(e,x[1],rois)==h.slot]
        views=[]
        for t,im,_ in anchors:
            got=locate_badge(im,cfg['badge_rois'][h.slot],rois[h.slot],True,expand=True)
            bx,by,w,hh=cfg['badge_rois'][h.slot]
            if got and not got[1]:
                (x,y,scale),_=got
                pic=im.crop((x-round(8*scale),y-round(9*scale),x+round(8*scale),y+round(9*scale)))
                views.append((t,im,pic))
            else:
                raw=_gray(im.crop((bx-16,by-33,bx+35,by+9)))
                q,x,y,_=_ring_search(raw,20,18,(9,10,11,12),5)
                if q>=.65:
                    x+=bx-16;y+=by-33
                    views.append((t,im,im.crop((x-8,y-9,x+8,y+9))))
        price=agreed_price(e,[v[2] for v in views],tess)
        if not price_match(pre-post,price):continue
        tail=[(t,im) for t,im,b in m if first[0]+.16<t<first[0]+.62 and b is not None and b<pre-.6]
        if len(tail)<3:continue
        t,im,_=views[-1]
        a=e.icon_feature(e.card_views(im,rois[h.slot],True)[0])[2]
        mods=[e.aligned_gray_score(a,e.icon_feature(e.card_views(f,rois[h.slot],False)[0])[2]) for _,f in tail]
        if sum(v<.74 for v in mods)<3:continue
        rr=saves(e,out,cfg,rows,h.slot,first[0],(old[0],old[1],pre),first[:2],(t,im),tess,'',price)
        rr['debt_after']=round(post,2)


def refill_contradicts_drop(measured, estimates):
    """A sustained rising physical bar can contradict the HUD reader."""
    if len(measured)<12 or len(estimates)<12 or any(v is None for v in measured):
        return False
    if min(measured)<=0 or not .18<=median(measured[-4:])-median(measured[:4])<=.95:
        return False
    # Permit a small blue sparkle in a single measurement, but not a real debit.
    stable=[median(measured[i:i+3]) for i in range(len(measured)-2)]
    if min(b-a for a,b in zip(stable,stable[1:]))<-.18:
        return False
    full=[v for v in estimates if v is not None]
    if len(full)<12:
        return False
    early=median(full[:4])
    middle=min(full[4:-4])
    late=median(full[-4:])
    return early-middle>=.68 and late-middle>=.68


def same_visible_hand(e, rois, frames):
    def features(im,roi):
        x,y,w,h=roi
        sub=[(.36,.09,.53,.83),(.27,-.11,.69,1.04),
             (.53,.17,.36,.81),(.40,.04,.43,.91)]
        return [e.icon_feature(e.crop(im,(x+round(dx*w),y+round(dy*h),
                                           round(ww*w),round(hh*h))))[2]
                for dx,dy,ww,hh in sub]
    for roi in rois:
        base=features(frames[0],roi)
        for im in frames[1:]:
            same=[e.aligned_gray_score(a,b)>=.89 for a,b in zip(base,features(im,roi))]
            if sum(same)<2:
                return False
    return True


def recent_stance_refill(e,path,cfg,tess,at):
    strip=evidence(e,path,cfg,at-.30,at+.30)
    rois=cfg['portrait_rois']
    if len(strip)<17 or any(e.resume_control_level(im)<105 or ribbon(e,im,rois) is not None
                           for _,im in strip):
        return False
    measured=[balance(e,im,cfg) for _,im in strip]
    estimates=[e.bar_estimate(im,cfg) for _,im in strip]
    if not refill_contradicts_drop(measured,estimates):
        return False
    frames=[strip[j][1] for j in (0,4,-4,-1)]
    if any(e.empty_wordmark(e.card_preview(im,roi,False)) for im in frames for roi in rois):
        return False
    if not same_visible_hand(e,rois,frames):
        return False
    clocks=e.ocr_batch([e.crop(im,cfg['timer_roi']) for im in frames],False,tess)
    trusted=[v[1] for v in clocks if v and 0<=v[1]<=360]
    return len(trusted)>=3 and .05<=trusted[0]-trusted[-1]<=1.4


def restored_pause_balance(e,path,cfg,tess,t,prior_cast=None):
    """An obstructed cost bar does not prove a second payment."""
    rois=cfg['portrait_rois']
    span=evidence(e,path,cfg,t-.46,t+1.02)
    if len(span)<29:
        return False
    onset=[(s,f,balance(e,f,cfg)) for s,f in span if t-.40<=s<t-(.008 if prior_cast is not None else .10) and
           (prior_cast is None or s>prior_cast+.015)]
    after=[(s,f,balance(e,f,cfg)) for s,f in span if t+.34<s<=t+.98 and e.resume_control_level(f)>=105]
    a=[q for q in onset if q[2] is not None and q[2]>.48 and e.resume_control_level(q[1])>=105]
    b=[q for q in after if q[2] is not None and q[2]>.48]
    if len(a)<(2 if prior_cast is not None else 3) or len(b)<4:
        return False
    pre,post=median(q[2] for q in a[-3:]),median(q[2] for q in b[:4])
    if not -.17<=post-pre<=.70:
        return False
    middle=[(s,f) for s,f in span if a[-1][0]<s<b[0][0]]
    if (sum(balance(e,f,cfg) is None for _,f in middle)<2
            or any(ribbon(e,f,rois) is not None for _,f in middle)):
        return False
    # An already confirmed outgoing slot may still be refilling. In that
    # case check the other slots for continuity, not the already used card.
    rois_to_compare=rois
    if prior_cast is not None:
        return (sum(e.resume_control_level(f)<85 for _,f in middle)>=3
                and after[0][0]-a[-1][0]<=.95
                and all(q[2]>=pre-.23 for q in b[:4]))
    if any(any(e.empty_wordmark(e.card_preview(f,roi,False)) for roi in rois)
           for _,f in middle if e.resume_control_level(f)>=105):
        return False
    if not all(any(same_visible_hand(e,[roi],[old[1],b[0][1],b[3][1]])
                   for old in a[:3]) for roi in rois_to_compare):
        return False
    clocks=e.ocr_batch([e.crop(q[1],cfg['timer_roi']) for q in (a[0],a[-1],b[0],b[3])],False,tess)
    valid=[v[1] for v in clocks if v and 0<=v[1]<=360]
    return len(valid)>=3 and all(a>=b-.034 for a,b in zip(valid,valid[1:])) and 0<=valid[0]-valid[-1]<=1.05

def remove_stance_flashes(e,path,rows,cfg,tess,start,end,out):
    anchors=[r for r in rows if r.get('skill_mode')=='stance_activate']
    if not anchors:return
    rois=cfg['portrait_rois']
    for row in rows[:]:
        t=row['video_seconds']
        if row.get('portrait_certain') or row.get('student') or row.get('debt_after') is not None:
            continue
        prior=max((v['video_seconds'] for v in rows if v.get('portrait_certain')
                   and .08<=t-v['video_seconds']<=.20),default=None)
        if t-.46>=start and (end is None or t+1.02<=end):
            if prior is not None or any(.8<t-a['video_seconds']<3.5 for a in anchors):
                if restored_pause_balance(e,path,cfg,tess,t,prior):
                    rows.remove(row)
                    continue
        if not any(.8<t-a['video_seconds']<20 for a in anchors):continue
        if any(abs(v['video_seconds']-t)<.52 for v in rows if v is not row):continue
        if (t-.30>=start and (end is None or t+.30<=end) and
                any(.8<t-a['video_seconds']<3.2 for a in anchors) and
                recent_stance_refill(e,path,cfg,tess,t)):
            rows.remove(row)
            continue
        if t-.62<start or end is not None and t+.90>end:continue
        strip=evidence(e,path,cfg,t-.62,t+.90)
        if len(strip)<20:continue
        if any(ribbon(e,im,rois) is not None or e.resume_control_level(im)<105 for _,im in strip):continue
        measures=[(sec,im,balance(e,im,cfg)) for sec,im in strip]
        left=[k for k in measures if t-.39<k[0]<t-.15 and k[2] is not None and k[2]>0]
        right=[k for k in measures if t+.08<k[0]<=t+.34 and k[2] is not None and k[2]>0]
        if min(len(left),len(right))<5:continue
        a,b=median(k[2] for k in left),median(k[2] for k in right)
        if not -.08<=b-a<=.35:continue
        spike=[e.bar_estimate(im,cfg) for sec,im in strip if t-.18<=sec<t+.03]
        from PIL import Image
        for key in ('before_frame','frame'):
            if row.get(key):
                try:
                    with Image.open(out/row[key]) as im:
                        spike.append(e.bar_estimate(im,cfg))
                except OSError:
                    pass
        if max((v for v in spike if v is not None),default=0)<b+.65:continue
        tail=[im for sec,im in strip if t+.68<=sec<=t+.90]
        if len(tail)<5:continue
        early=[im for sec,im in strip if t-.62<=sec<=t-.49]
        frames=[early[0],tail[0],tail[len(tail)//2],tail[-1]]
        if not same_visible_hand(e,rois,frames):continue
        clocks=e.ocr_batch([e.crop(im,cfg['timer_roi']) for im in frames],False,tess)
        trusted=[v[1] for v in clocks if v and 0<=v[1]<=360]
        if len(trusted)<3 or not .05<=trusted[0]-trusted[-1]<=1.9:continue
        rows.remove(row)

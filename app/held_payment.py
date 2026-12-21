"""Verify a paid card release when the full bar and its digit disagree."""
from collections import Counter
from statistics import median
from charge_modes import locate_badge
from stance_cards import badges, balance, evidence, price_match, ribbon, saves


def prices(e,cfg,frames,slot,tess):
    """Read both price options if a second badge is visible."""
    roi=cfg['portrait_rois'][slot]
    base=cfg['badge_rois'][slot]
    pics=[]
    owners=[]
    for at,im in frames:
        begin=len(pics)
        found=locate_badge(im,base,roi,True,True)
        if found:
            (x,y,s),_=found
            pics.append(im.crop((x-round(8*s),y-round(9*s),x+round(8*s),y+round(9*s))))
        # Use the calibrated raised pose too. A discount's bright inner
        # ring may not pass the contrast check used to localize two badges.
        x,y,w,h=base
        _,_,rw,rh=roi
        pics.append(e.crop(im,(x+round(rw*.18),y-round(rh*.44),w+2,h+2)))
        for _,a,b,_ in badges(im,base):
            pics.extend((a,b))
        owners.extend([at]*(len(pics)-begin))
    if len(frames)<2:
        return set()
    reads=set(zip(owners,e.ocr_batch(pics,True,tess)))
    return {p for p,n in Counter(p for _,p in reads).items() if n>=2 and p is not None and 1<=p<=11}


def recover(e,path,cfg,rows,out,tess,start,end,holds):
    rois=cfg['portrait_rois']
    for h in sorted(holds,key=lambda h:h.end):
        if h.count<3 or h.slot>=len(rois):
            continue
        at=h.end
        if at-.22<start or (end is not None and at+.51>end) or any(
                abs(r['video_seconds']-at)<=.32 and r.get('portrait_slot') in (None,h.slot)
                for r in rows):
            continue
        lo=max(start,at-.45)
        if (following:=min((o.start for o in holds if o.slot!=h.slot and at<o.start<at+.24),
                           default=None)) is not None:
            continue  # This recovery does not arbitrate overlapping queued cards.
        strip=evidence(e,path,cfg,lo,min(end or at+.66,at+.66))
        if len(strip)<20:
            continue
        samples=[(t,im,balance(e,im,cfg)) for t,im in strip]
        old=[(t,im,v) for t,im,v in samples if t<=at+.012 and t>=at-.23 and v is not None]
        if len(old)<4:
            continue
        prior=median(v for _,_,v in old[-4:])
        first=None
        for k,q in enumerate(samples):
            t,_,b=q
            if not at+.006<=t<=at+.22 or b is None or prior-b<.68:
                continue
            tail=[v for _,_,v in samples[k:k+7] if v is not None and abs(v-b)<=.38]
            if len(tail)>=4 and prior-median(tail)>=.65:
                first=q
                break
        if first is None:
            continue
        live=[(t,im) for t,im,_ in samples if first[0]+.06<=t<=at+.51 and e.resume_control_level(im)>=105]
        departed=[i for i,roi in enumerate(rois) if sum(
                  e.empty_wordmark(e.card_preview(im,roi,False)) for _,im in live)>=3]
        if departed!=[h.slot]:
            continue
        held=[(t,im) for t,im,_ in old if ribbon(e,im,rois)==h.slot]
        if len(held)<2:
            continue
        options={v for v in prices(e,cfg,held,h.slot,tess) if price_match(prior-first[2],v)}
        if len(options)!=1:
            continue
        reading=e.ocr_batch([e.crop(im,cfg['timer_roi']) for im in (held[-1][1],first[1],live[-1][1])],False,tess)
        clocks=[v[1] for v in reading if v and 0<=v[1]<=360]
        if len(clocks)<2 or not .025<=clocks[0]-clocks[-1]<=.65:
            continue
        r=saves(e,out,cfg,rows,h.slot,first[0],(old[-1][0],old[-1][1],prior),
                first[:2],held[-1],tess,'',options.pop())
        if first[2]<0:
            r['debt_after']=round(first[2],2)

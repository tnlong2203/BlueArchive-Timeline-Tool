"""Separate two payments that landed inside the normal confirmation window."""
from statistics import median
from collections import Counter

from charge_modes import locate_badge
from stance_cards import balance, evidence, price_match, saves


def pair_windows(edges):
    edges=sorted(set(edges))
    return [(a,b) for a,b in zip(edges,edges[1:]) if .012<=b-a<=.115]


def resting_prices(e,cfg,frames,slot,tess):
    roi=cfg['portrait_rois'][slot]
    badge=cfg['badge_rois'][slot]
    crops=[]
    times=[]
    for t,im,_ in frames:
        x,y,w,h=badge
        dy=max(1,round(h*.125))
        group=[e.crop(im,badge),e.crop(im,(x,y-dy,w,h))]
        found=locate_badge(im,badge,roi,False,True)
        if found:
            (x,y,scale),_=found
            group.append(im.crop((x-round(8*scale),y-round(9*scale),x+round(8*scale),y+round(9*scale))))
        crops.extend(group)
        times.extend([t]*len(group))
    by_frame=set(zip(times,e.ocr_batch(crops,True,tess)))
    return {v for v,n in Counter(v for _,v in by_frame).items() if n>=2 and v is not None and 1<=v<=11}


def read_pair(samples,at):
    """Return adjacent, individually readable drops, not a guessed split."""
    drops=[]
    for p,q in zip(samples,samples[1:]):
        if (at-.105<=q[0]<=at+.15 and p[2] is not None and q[2] is not None
                and .65<=p[2]-q[2]<=8.5):
            drops.append((p,q))
    if len(drops)!=2:
        return None
    (a,b),(c,d)=drops
    if not .012<=d[0]-b[0]<=.12 or abs(c[2]-b[2])>.27:
        return None
    early=[p for p in samples if a[0]-.17<=p[0]<=a[0] and p[2] is not None]
    late=[p for p in samples if d[0]<=p[0]<=d[0]+.14 and p[2] is not None]
    if len(early)<3 or len(late)<4:
        return None
    prior=median(p[2] for p in early[-3:])
    after=median(p[2] for p in late[:4])
    if abs(prior-a[2])>.28 or abs(after-d[2])>.28:
        return None
    return a,b,c,d,early


def recover(e,path,cfg,rows,out,tess,start,end,edges):
    rois=cfg['portrait_rois']
    windows=[a for a,b in pair_windows(edges)]
    # The intermediate meter value may last a single source frame. A paid
    # row without a known owner earns one local native-frame recheck.
    windows.extend(r['video_seconds'] for r in rows if not r.get('portrait_certain')
                   and r.get('cost_before') is not None and r['cost_before']>=3.0
                   and not r.get('redraw_used'))
    n=0
    for at in sorted(set(windows)):
        lo=max(start,at-.27)
        hi=min(at+.86,end if end is not None else at+.86)
        if at-lo<.18 or hi-at<.64:
            continue
        strip=evidence(e,path,cfg,lo,hi,60)
        samples=[(t,f,balance(e,f,cfg)) for t,f in strip]
        pair=read_pair(samples,at)
        if pair is None:
            continue
        a,b,c,d,early=pair
        # Do not overwrite an already resolved back-to-back pair.
        matching=[r for r in rows if b[0]-.115<=r['video_seconds']<=d[0]+.095
                  and not r.get('redraw_used') and r.get('card_cost')!=0]
        if len(matching)!=1 or matching[0].get('split_payment'):
            continue
        old=matching[0]
        visible=[(t,im) for t,im in strip if b[0]+.10<=t<=min(hi,b[0]+.82)
                 and e.resume_control_level(im)>=104]
        empty=[]
        for i,roi in enumerate(rois):
            hits=[t for t,im in visible if e.empty_wordmark(e.card_preview(im,roi,False))]
            run=next((a for a,b,c in zip(hits,hits[1:],hits[2:]) if c-a<=.083),None)
            if run is not None:
                empty.append((run,i))
        if len(empty)!=2:
            continue
        (x,slot_a),(y,slot_b)=sorted(empty)
        if not .075<=y-x<=.42:
            continue
        # The first grey frame is not enough: both old cards must be
        # readable and the printed prices must independently fit the drops.
        prices=[]
        for slot,spend in ((slot_a,a[2]-b[2]),(slot_b,c[2]-d[2])):
            options={v for v in resting_prices(e,cfg,early[-5:],slot,tess) if price_match(spend,v)}
            if len(options)!=1:
                break
            prices.append(options.pop())
        if len(prices)!=2:
            continue
        second_empty=min(visible,key=lambda p:abs(p[0]-y-.045))[1]
        clocks=e.ocr_batch([e.crop(f,cfg['timer_roi']) for f in (a[1],b[1],d[1],second_empty)],False,tess)
        read=[q[1] for q in clocks if q and 0<=q[1]<=360]
        if len(read)<3 or read[0]-read[-1]<.033 or read[0]-read[-1]>.84:
            continue
        for slot,price,pre,post in ((slot_a,prices[0],a,b),(slot_b,prices[1],c,d)):
            row=saves(e,out,cfg,rows,slot,post[0],pre,post[:2],a[:2],tess,'',price)
            # Both examples came from the resting hand before the AUTO
            # transition, not from a red selection ribbon.
            row['portrait_evidence'][0]['raised']=False
            row.update(split_payment=True,auto_cast=True)
        rows.remove(old)
        n+=1
    if n:
        print(f'Split {n} fast payment pair(s) using two prices and two departed slots.',flush=True)
    return n

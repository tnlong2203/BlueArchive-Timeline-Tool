"""Recover a second, independently corroborated payment during a hand switch."""
from statistics import median

from held_payment import prices
from stance_cards import balance, evidence, price_match, ribbon, saves


def candidate_window(rows, at, period):
    """Do not deduplicate by the ordinary 300 ms spacing rule."""
    if any(abs(row['video_seconds']-at)<=max(.067,1.6*period) for row in rows):
        return None
    before=[r for r in rows if .08<=at-r['video_seconds']<=.40 and r.get('portrait_certain')]
    return max(before,key=lambda r:r['video_seconds'],default=None)


def recover(e,path,cfg,rows,out,tess,start,end,seeds):
    rois=cfg['portrait_rois']
    rate=max(30,min(60,cfg['sample_fps']))
    period=1/rate
    n=0
    for at in sorted(set(seeds)):
        previous=candidate_window(rows,at,period)
        if previous is None:
            continue
        lo=max(start,at-.24,previous['video_seconds']+period)
        hi=min(at+.87,end if end is not None else at+.87)
        if at-lo<.066 or hi-at<.55:
            continue
        strip=evidence(e,path,cfg,lo,hi,rate)
        samples=[(t,f,balance(e,f,cfg)) for t,f in strip]
        old=[p for p in samples if lo<=p[0]<at-.008 and p[2] is not None]
        if len(old)<3:
            continue
        old=old[-3:]
        before=median(p[2] for p in old)
        if max(p[2] for p in old)-min(p[2] for p in old)>.32:
            continue
        first=None
        for k,p in enumerate(samples):
            t,_,value=p
            if abs(t-at)>max(.050,1.6*period) or value is None or before-value<.65:
                continue
            low=[q[2] for q in samples[k:k+max(6,round(.21*rate))]
                 if q[2] is not None and abs(value-q[2])<=.37]
            if len(low)>=max(4,round(.12*rate)):
                first=p
                break
        if first is None:
            continue
        # After a quick switch the new ribbon can become recognizable AFTER
        # payment. A ribbon alone is not a cast: require its departure in the
        # very same lane and a fully independent price/balance check.
        strengths=[]
        for slot,roi in enumerate(rois):
            if slot==previous['portrait_slot']:
                continue
            held=[(t,f) for t,f,_ in samples if first[0]-.10<=t<=first[0]+.34 and ribbon(e,f,rois)==slot]
            if len(held)<2 or held[-1][0]-held[0][0]>.37 or held[0][0]-first[0]>.19:
                continue
            empty=[t for t,f,_ in samples if held[-1][0]+.014<t<=min(hi,first[0]+.75) and
                   e.resume_control_level(f)>=101 and e.empty_wordmark(e.card_preview(f,roi,False))]
            if not any(.012<=b-a<=max(.08,2.2*period) for a,b in zip(empty,empty[1:])):
                continue
            options={p for p in prices(e,cfg,held,slot,tess) if price_match(before-first[2],p)}
            if len(options)==1:
                strengths.append((slot,options.pop(),held[-1]))
        if len(strengths)!=1:
            continue
        slot,price,art=strengths[0]
        clocks=e.ocr_batch([e.crop(f,cfg['timer_roi']) for f in (old[-1][1],first[1],art[1])],False,tess)
        visible=[q[1] for q in clocks if q and 0<=q[1]<=360]
        if len(visible)<2 or not -.034<=visible[0]-visible[-1]<=.55:
            continue
        row=saves(e,out,cfg,rows,slot,first[0],(old[-1][0],old[-1][1],before),
                  first[:2],art,tess,'',price)
        row['rapid_payment']=True
        n+=1
    if n:
        print(f'Recovered {n} rapid cast(s) with separate payments.',flush=True)
    return n

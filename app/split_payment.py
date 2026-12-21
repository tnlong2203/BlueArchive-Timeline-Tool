"""Separate two payments that landed inside the normal confirmation window."""
from statistics import median
from collections import Counter

from charge_modes import locate_badge
from cost_debt import has_minus_sign, warm_badge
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


def meter_groups(samples,pair):
    a,b,c,d,early=pair
    return (early[-4:], [q for q in samples if b[0]<=q[0]<=c[0]],
            [q for q in samples if d[0]<=q[0]<=d[0]+.08][:5])


def meter_digits(e,cfg,samples,pair,tess):
    """A blank OCR reading isn't a contrary measurement."""
    a,b,c,d,_=pair
    digits=[]
    for group,level in zip(meter_groups(samples,pair),(a[2],b[2],d[2])):
        crops=[e.crop(im,cfg['cost_digit_roi']) for _,im,v in group
               if v is not None and abs(v-level)<=.25]
        counts=Counter(v for v in e.ocr_batch(crops,True,tess) if type(v) is int and 0<=v<=11)
        strong=[v for v,n in counts.items() if n>=2]
        digits.append(strong[0] if len(strong)==1 else None)
    return tuple(digits)


def resolve_spends(observed,readings,digits,stable_geometry):
    """Resolve two independently observed debits, not two guesses from a net drop."""
    options=[{v for v in r if price_match(d,v)} for d,r in zip(observed,readings)]
    if all(len(o)==1 for o in options):
        return tuple(next(iter(o)) for o in options),'card_badges'
    before,middle,after=digits
    if None not in digits:
        labeled=(before-middle,middle-after)
        if all(price_match(d,n) and (not r or n in r)
               for d,n,r in zip(observed,labeled,readings)):
            return labeled,'meter_badge_and_bar'
    if not stable_geometry or None not in digits:
        return None
    measured=tuple(round(d) for d in observed)
    if not all(1<=n<=11 and abs(d-n)<=.32 and (not r or n in r)
               for d,n,r in zip(observed,measured,readings)):
        return None
    # A verified price, or both outer meter digits agreeing with the total,
    # anchors the bar when the brief middle digit is obscured or unreadable.
    # A one-digit boundary difference is possible as the cost recharges.
    if not any(r for r in readings) and (before is None or after is None
                                             or before-after!=sum(measured)):
        return None
    expected=(measured[0],measured[1],sum(measured))
    pairs=((before,middle),(middle,after),(before,after))
    if any(a is not None and b is not None and (a<=b or abs(a-b-n)>1)
           for (a,b),n in zip(pairs,expected)):
        return None
    return measured,'separate_bar_steps'


def stable_meter_geometry(e,cfg,samples,pair):
    """All three levels persist on live, positive meter frames, not a flash."""
    a,b,c,d,_=pair
    # A real intermediate shelf must survive for more than one sampled image.
    for group,level,needed in zip(meter_groups(samples,pair),(a[2],b[2],d[2]),(2,2,3)):
        seen=[]
        for t,im,value in group:
            if value is None or abs(value-level)>.18 or e.resume_control_level(im)<104:
                continue
            relaxed=e.meter_front(im,cfg,96)
            if relaxed is not None and abs(relaxed-value)<=.22:
                seen.append(t)
        if len(seen)<needed or seen[-1]-seen[0]<.015:
            return False
    return True


def live_bar_pair(e,cfg,strip,at):
    """Look at the blue fill even if the number badge is obscured."""
    samples=[]
    for t,im in strip:
        badge=cfg['cost_digit_roi']
        live=e.resume_control_level(im)>=104 and not warm_badge(im,badge) and not has_minus_sign(im,badge)
        edge=e.meter_front(im,cfg,110) if live else None
        relaxed=e.meter_front(im,cfg,96) if edge is not None else None
        if relaxed is None or abs(edge-relaxed)>.22:
            edge=None
        samples.append((t,im,edge))
    return samples,read_pair(samples,at)


def agree_independent_steps(edge,segments,readings,digits=(None,None,None)):
    """Compare each payment separately; text OCR is not the only meter."""
    prices=tuple(round(n) for n in edge)
    if not all(1<=price<=11 and abs(a-price)<=.34 and abs(b-price)<=.38
               and abs(a-b)<=.37 for price,a,b in zip(prices,edge,segments)):
        return None
    # A card badge can show two prices, and even repeated OCR can be wrong.
    # Use every compatible value first. If one read conflicts (or both are
    # missing), preserve the two proven spends rather than merging them.
    direct=[price in options for price,options in zip(prices,readings)]
    a,b,c=digits
    digits_agree=None not in digits and (a-b,b-c)==prices
    if not any(direct) and any(readings) and not digits_agree:
        return None  # No price or meter-number sequence supports the split.
    return prices


def corroborated_pair(e,cfg,samples,pair,rois,slots,old,readings,digits):
    a,b,c,d,early=pair
    if not stable_meter_geometry(e,cfg,samples,pair):
        return None
    prior=[im for _,im,_ in early if e.resume_control_level(im)>=104][-3:]
    if len(prior)<2 or any(
            sum(not e.empty_wordmark(e.card_preview(im,rois[slot],False)) for im in prior)<2
            for slot in slots):
        return None
    values=[]
    for group,level in zip(meter_groups(samples,pair),(a[2],b[2],d[2])):
        reads=[e.bar_estimate(im,cfg) for _,im,v in group if v is not None and abs(v-level)<=.18
               and e.resume_control_level(im)>=104]
        clean=[v for v in reads if v is not None and v>=0 and abs(v-level)<=.65]
        if len(clean)<2 or max(clean)-min(clean)>.23:
            return None
        values.append(median(clean))
    old_level=old.get('cost_before')
    if old_level is None or abs(old_level-values[0])>.55:
        return None  # A fresh read must agree with the original paid window.
    observed=(a[2]-b[2],c[2]-d[2])
    return agree_independent_steps(observed,(values[0]-values[1],values[1]-values[2]),readings,digits)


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
        bar_only=pair is None
        if bar_only:
            samples,pair=live_bar_pair(e,cfg,strip,at)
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
        observed=(a[2]-b[2],c[2]-d[2])
        readings=[resting_prices(e,cfg,early[-5:],slot,tess) for slot in (slot_a,slot_b)]
        digits=(None,None,None)
        result=None if bar_only else resolve_spends(observed,readings,digits,False)
        if result is None:
            digits=meter_digits(e,cfg,samples,pair,tess)
            if not bar_only and all(v is None or abs(v-level)<=1.15 for v,level in zip(digits,(a[2],b[2],d[2]))):
                result=resolve_spends(observed,readings,digits,False)
                if result is None and stable_meter_geometry(e,cfg,samples,pair):
                    clean=[im for _,im,_ in early if e.resume_control_level(im)>=104][-3:]
                    if len(clean)>=2 and all(
                            sum(not e.empty_wordmark(e.card_preview(im,rois[slot],False)) for im in clean)>=2
                            for slot in (slot_a,slot_b)):
                        result=resolve_spends(observed,readings,digits,True)
        if result is None:
            prices=corroborated_pair(e,cfg,samples,pair,rois,(slot_a,slot_b),old,readings,digits)
            if prices is None:
                old['payment_pair_review']={'drops':[round(x,2) for x in observed],
                                            'badge_prices':[sorted(x) for x in readings],
                                            'meter_digits':digits}
                continue
            result=prices,'slot_prices_and_independent_bar'
        prices,spend_source=result
        # Retain the standard clock check. If a key frame is unreadable,
        # seek a few more frames rather than rejecting the split outright.
        second=min(visible,key=lambda p:abs(p[0]-y-.045))
        source=[a[:2],b[:2],d[:2],second]
        clocks=e.ocr_batch([e.crop(im,cfg['timer_roi']) for _,im in source],False,tess)
        read=[(t,q[1]) for (t,_),q in zip(source,clocks) if q and 0<=q[1]<=360]
        if not (len(read)>=3 and .033<=read[0][1]-read[-1][1]<=.84):
            extra=[(t,im) for t,im in visible if y+.028<=t<=y+.13 and t!=second[0]][:4]
            clocks=e.ocr_batch([e.crop(im,cfg['timer_roi']) for _,im in extra],False,tess)
            read.extend((t,q[1]) for (t,_),q in zip(extra,clocks) if q and 0<=q[1]<=360)
            if not any(t<=d[0] and u>d[0] and .033<=v-w<=.84
                       and abs((v-w)-(u-t))<=.16
                       for t,v in read for u,w in read):
                # An unreadable countdown must not remove two validated
                # payments from an existing timed paid row.
                if old.get('time_unclear') or old.get('battle_seconds') is None or not (
                        spend_source=='slot_prices_and_independent_bar' or
                        corroborated_pair(e,cfg,samples,pair,rois,(slot_a,slot_b),old,readings,digits)==prices):
                    continue
        for slot,price,pre,post in ((slot_a,prices[0],a,b),(slot_b,prices[1],c,d)):
            row=saves(e,out,cfg,rows,slot,post[0],pre,post[:2],a[:2],tess,'',price)
            # Both examples came from the resting hand before the AUTO
            # transition, not from a red selection ribbon.
            row['portrait_evidence'][0]['raised']=False
            row.update(split_payment=True,auto_cast=True)
            row['split_cost_source']=spend_source
            if slot==slot_a and old.get('cost_before') is not None and abs(old['cost_before']-a[2])<=.65:
                row['cost_before']=old['cost_before']
            elif slot==slot_b:
                measured=e.slash_meter_geometry(pre[1],cfg)
                if measured is not None and abs(measured-pre[2])<=.55:
                    row['cost_before']=round(measured,2)
        rows.remove(old)
        n+=1
    if n:
        print(f'Split {n} fast payment pair(s) using two meter drops and two departed slots.',flush=True)
    return n

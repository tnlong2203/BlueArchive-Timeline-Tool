"""Tell an abandoned hold from the card that actually left the hand."""
from PIL import Image
from split_payment import resting_prices
from stance_cards import balance, evidence, price_match, ribbon, same_visible_hand


def repair(e,path,cfg,rows,out,tess,start,end):
    rois=cfg['portrait_rois']
    n=0
    rows.sort(key=lambda r:r['video_seconds'])
    for i,row in enumerate(rows):
        at=row['video_seconds']
        slot=row.get('portrait_slot')
        if (not row.get('portrait_certain') or type(slot) is not int or row.get('redraw_used')
                or row.get('free_first_use') or row.get('rapid_payment') or row.get('split_payment')
                or not any(v.get('raised') for v in row.get('portrait_evidence',()))):
            continue
        try:
            with Image.open(out/row['before_frame']) as f:
                still=f.convert('RGB')
        except (KeyError,OSError):
            continue
        if ribbon(e,still,rois)==slot:
            continue  # The paid frame is still in the normally attributed hold.
        hi=min(at+1.30,rows[i+1]['video_seconds']-.075 if i+1<len(rows) else at+1.30,
               end if end is not None else at+1.30)
        lo=max(start,at-.47,rows[i-1]['video_seconds']+.03 if i else start)
        if at-lo<.28 or hi-at<.44:
            continue
        source=evidence(e,path,cfg,lo,hi,30)
        if not any(t<at-.085 and ribbon(e,f,rois)==slot for t,f in source):
            continue
        # The cancelled card must stay visible, unspent, in its old place.
        live=[(t,f) for t,f in source if t>=at+.09 and e.resume_control_level(f)>=103]
        if len(live)<8 or any(e.empty_wordmark(e.card_preview(f,rois[slot],False)) for _,f in live):
            continue
        other=[]
        for k,box in enumerate(rois):
            if k==slot:
                continue
            hits=[t for t,f in live if e.empty_wordmark(e.card_preview(f,box,False))]
            if any(.013<=b-a<=.078 for a,b in zip(hits,hits[1:])):
                other.append(k)
        if len(other)!=1:
            continue
        new=other[0]
        _,y,_,h=rois[new]
        # The actually departing lane must also rise around the debit, not
        # just become empty for an unrelated later reason such as death.
        lift=[(t,f) for t,f in source if at-.25<=t<=at+.18
              and (edge:=e.upper_card_edge(f,rois[new])) is not None
              and edge<y-.58*h]
        if len(lift)<2:
            continue
        parked=[(t,f) for t,f in source if at-.17<=t<at and ribbon(e,f,rois)!=slot]
        if not parked or not same_visible_hand(e,[rois[slot]],[parked[-1][1],live[0][1],live[-2][1]]):
            continue
        pre=[(t,f,v) for t,f in source if at-.21<=t<at-.012 and (v:=balance(e,f,cfg)) is not None]
        post=[v for t,f in live if t<=at+.31 and (v:=balance(e,f,cfg)) is not None]
        if len(pre)<3 or len(post)<3:
            continue
        from statistics import median
        spend=median(p[2] for p in pre[-3:])-median(post[:3])
        options={v for v in resting_prices(e,cfg,pre,new,tess) if price_match(spend,v)}
        if len(options)!=1:
            continue
        clocks=e.ocr_batch([e.crop(f,cfg['timer_roi']) for f in (pre[-1][1],live[1][1])],False,tess)
        if not all(clocks) or not -.034<=clocks[0][1]-clocks[1][1]<=.54:
            continue
        paths=[]
        for j,(t,f,_) in enumerate(pre[-3:]):
            raised=any(abs(u-t)<.012 for u,_ in lift)
            tag=row['frame'].replace('_cast.jpg',f'_switch_{j}.jpg')
            f.save(out/tag,quality=91)
            paths.append({'frame':tag,'offset':round((t-at)*cfg['sample_fps']),'raised':raised})
        row.update(student='',portrait_slot=new,portrait_certain=True,card_cost=options.pop(),
                   portrait_frame=paths[-1]['frame'],portrait_evidence=paths,switch_repaired=True)
        row.pop('outgoing_portrait_evidence',None)
        row.pop('portrait_recovered',None)
        row.pop('copied_card',None)
        n+=1
    if n:
        print(f'Corrected {n} cast owner(s) after a card switch.',flush=True)
    return n

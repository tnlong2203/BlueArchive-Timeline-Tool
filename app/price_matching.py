"""Use corroborated hand prices to interpret a verified paid cast window."""
from collections import Counter
from itertools import combinations, product
from statistics import median

from PIL import Image

from charge_modes import locate_badge
from cost_debt import blue_badge
from split_payment import resting_prices


def matching_plans(spent, hand, *, tolerance=.38):
    """Each observed card may pay once; None means an unreadable inventory."""
    if spent is None or spent<=0 or any(options is None for options in hand):
        return ()
    slots=[i for i,options in enumerate(hand) if options]
    return tuple(tuple(zip(lanes,prices))
                 for count in range(1,len(slots)+1)
                 for lanes in combinations(slots,count)
                 for prices in product(*(sorted(set(hand[i])) for i in lanes))
                 if all(p>0 for p in prices) and abs(sum(prices)-spent)<=tolerance)


def agreement(spent, hand):
    plans=matching_plans(spent,hand)
    counts={len(plan) for plan in plans}
    if len(counts)!=1:
        return None
    n=next(iter(counts))
    # Equal-price cards give one proven paid cast, not a proven student.
    # For a burst we don't infer order from card slot order.
    return n,plans[0][0] if n==1 and len(plans)==1 else None


def saved_frames(e,out,row,neighbor_gap,fps):
    paths={-1:row.get('before_frame'),0:row.get('frame')}
    paths.update({x['offset']:x['frame'] for key in ('nearby_frames','departure_frames')
                  for x in row.get(key,[]) if type(x.get('offset')) is int and x.get('frame')})
    frames=[]
    # Reuse the engine's local screenshots; only inspect unresolved casts.
    for k,name in sorted(paths.items()):
        if not name or not -.20<=k/fps<=.24 or abs(k/fps)>=neighbor_gap-.005:
            continue
        try:
            with Image.open(out/name) as im:
                frames.append((k,im.convert('RGB')))
        except OSError:
            continue
    return frames


def plateau(e,cfg,samples):
    pairs=[]
    for k,im in samples:
        if not blue_badge(im,cfg['cost_digit_roi']) or e.resume_control_level(im)<104:
            continue
        b=e.slash_meter_geometry(im,cfg)
        if b is None:
            b=e.bar_estimate(im,cfg)
        if b is not None and b>=0:
            pairs.append((k,im,b))
    pre=[p for p in pairs if p[0]<0 and p[2] is not None][-3:]
    post=[p for p in pairs if p[0]>=0 and p[2] is not None][-3:]
    if len(pre)<2 or len(post)<3:
        return None
    low,high=median(p[2] for p in post),median(p[2] for p in pre)
    if high-low<.70 or any(abs(p[2]-v)>.23 for group,v in ((pre,high),(post,low)) for p in group):
        return None
    return pre,post,high-low


def observed_hand(e,cfg,pre,tess):
    # Even if the face is obscured, the same numbered disk can be legible.
    # Single badges use the direct crop. Reuse the existing expanded OCR
    # for shifted or stacked badges; preserve alternatives instead of guessing.
    rois=cfg['portrait_rois']
    poses=[(k,im,e.moving_cancel_strip_slot(im,rois),e.raised_card(im,rois)) for k,im,_ in pre]
    hand=[]
    views={}
    for i,(roi,badge) in enumerate(zip(rois,cfg['badge_rois'])):
        empty=0
        groups=[]
        stacked=False
        for k,im,held,raised in poses:
            lifted=i in (held,raised)
            if not lifted and e.empty_wordmark(e.card_preview(im,roi,False)):
                empty+=1
                continue
            found=locate_badge(im,badge,roi,lifted)
            stacked=stacked or bool(found and found[1])
            if found:
                (x,y,s),_=found
                crop=im.crop((x-round(8*s),y-round(9*s),x+round(8*s),y+round(9*s)))
            else:
                x,y,w,h=badge
                if lifted:
                    x+=round(roi[2]*.18)
                    y-=round(roi[3]*.43)
                crop=e.crop(im,(x,y,w,h))
            if found or e.readable_badge(crop):
                groups.append((k,im,lifted,crop))
        reads=e.ocr_batch([x[3] for x in groups],True,tess)
        valid=[v for v in reads if type(v) is int and 0<=v<=11]
        if empty>=2 and not valid:
            hand.append(())
            continue
        if empty or 0 in valid:
            return None,{}
        if not stacked and len(valid)>=2 and len(set(valid))==1:
            prices={valid[0]}
        else:
            prices=resting_prices(e,cfg,pre,i,tess)
            if not prices:
                return None,{}
        hand.append(tuple(sorted(prices)))
        views[i]=[(k,im,i in (held,raised)) for k,im,held,raised in poses
                  if i in (held,raised) or not e.empty_wordmark(e.card_preview(im,roi,False))]
        if len(views[i])<2:
            return None,{}
    if len(hand)!=len(rois):
        return None,{}
    return hand,views


def digit_change(e,cfg,pre,post,tess):
    result=[]
    for group in pre,post:
        digits=e.ocr_batch([e.crop(im,cfg['cost_digit_roi']) for _,im,_ in group],True,tess)
        winners=[v for v,n in Counter(digits).items() if type(v) is int and 0<=v<=11 and n>=2]
        if len(winners)!=1:
            return None
        result.append(winners[0])
    return result[0]-result[1]


def infer_rows(row,n,spent):
    anchor=row['video_seconds']
    return [dict(frame=row['frame'],before_frame=row.get('before_frame'),status='review',
                 video_seconds=anchor,student='',portrait_slot=None,portrait_certain=False,
                 battle_time='',battle_seconds=None,time_unclear=True,track_cursor=row.get('track_cursor',True),
                 cost_before=row.get('cost_before') if index==1 else None,
                 nearby_frames=row.get('nearby_frames',[]),
                 inferred_cast_group={'video_seconds':anchor,'count':n,'index':index,'spend':spent})
            for index in range(1,n+1)]


def recover(e,cfg,rows,out,tess):
    """Fill a unique paying slot or queue count-only rows for the final output."""
    inferred={}
    assigned=0
    original=list(rows)
    for index,row in enumerate(original):
        if (row.get('portrait_certain') or row.get('student') or row.get('redraw_used')
                or row.get('debt_after') is not None or row.get('free_first_use')
                or row.get('split_payment') or not row.get('frame') or not row.get('before_frame')):
            continue
        at=row['video_seconds']
        gaps=[abs(r['video_seconds']-at) for r in original[max(0,index-1):index+2] if r is not row]
        gap=min(gaps,default=float('inf'))
        if gap<=.16:  # Nearby already-confirmed payments are not a combined gap.
            continue
        frames=saved_frames(e,out,row,gap,cfg['sample_fps'])
        observed=plateau(e,cfg,frames)
        if observed is None:
            continue
        pre,post,spent=observed
        hand,views=observed_hand(e,cfg,pre,tess)
        if hand is None or any(options==(0,) for options in hand):
            continue  # Redraw/stance and zero-cost casts use their own logic.
        decision=agreement(spent,hand)
        if decision is None:
            if len({len(plan) for plan in matching_plans(spent,hand)})>1:
                row['cost_count_unclear']=True
            continue
        n,unique=decision
        if unique:
            slot,price=unique
            evidence=[]
            clear=[]
            for k,im,raised in views[slot]:
                name=row['frame'].replace('_cast.jpg',f'_price_{k}.jpg')
                if name==row['frame']:
                    name=f'frames/price_{round(at*1000):09}_{k}.jpg'
                im.save(out/name,quality=91)
                item={'frame':name,'offset':k,'raised':raised}
                evidence.append(item)
                view=e.card_preview(im,cfg['portrait_rois'][slot],raised)
                if e.has_portrait(view,e.card_views(im,cfg['portrait_rois'][slot],raised)) and not e.portrait_occluded(view):
                    clear.append((item,e.icon_feature(view)[2]))
            if len(clear)>=2 and e.aligned_gray_score(clear[-1][1],clear[-2][1])>=.92:
                row['cost_matching_clear_views']=True
                evidence.sort(key=lambda item: item==clear[-1][0])
            row.update(portrait_slot=slot,portrait_certain=True,card_cost=price,
                       portrait_evidence=evidence,portrait_frame=evidence[-1]['frame'],
                       cost_matched_slot=True)
            assigned+=1
        elif n>1 and gap>.25:
            # A combined spend needs corroboration stronger than a single
            # OCR glyph or a reading taken while the HUD briefly flashes.
            badge=digit_change(e,cfg,pre,post,tess)
            if badge is None or abs(badge-spent)>.38:
                continue
            if not all(e.resume_control_level(p[1])>=104 for group in (pre,post) for p in group):
                continue
            clocks=e.ocr_batch([e.crop(p[1],cfg['timer_roi']) for p in (pre[0],pre[-1],post[0],post[-1])],
                               False,tess)
            times=[c[1] for c in clocks if c]
            if len(times)<3 or not -.033<=times[0]-times[-1]<=.50:
                continue
            inferred[id(row)]=infer_rows(row,n,badge)
    if assigned or inferred:
        added=sum(len(group)-1 for group in inferred.values())
        print(f'Cost matching: {assigned} slot(s) resolved · {added} extra cast(s) inferred; check their order.',
              flush=True)
    return inferred

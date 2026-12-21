"""Reject a narrow false-cost edge only when clean replay frames contradict it."""
from collections import Counter
from statistics import median
import math


def corroborates_refill(before,after,badge_before,badge_after,flash_edge):
    if len(before)<3 or len(after)<3 or badge_before is None or badge_after is None:
        return False
    old,new=median(before),median(after)
    return (max(before)-min(before)<=.40 and max(after)-min(after)<=.40
            and 0<=badge_after-badge_before<=2 and .18<=new-old<=1.45
            and abs(badge_before-math.floor(old))<=1 and abs(badge_after-math.floor(new))<=1
            and flash_edge is not None and flash_edge>=new+.55)


def remove_meter_flashes(e,path,rows,cfg,start,end,tess):
    """Do not discard an unnamed cast unless the hand and meter disprove it."""
    rois=cfg['portrait_rois']
    if cfg['sample_fps']<15 or len(rois)!=3:
        return
    read_cfg={**cfg,'sample_fps':30}
    repeats=lambda frames: [p for p,n in Counter(frames).items() if p is not None and n>=3]
    for row in rows[:]:
        if (row.get('cost_before') is not None or row.get('portrait_certain')
                or row.get('student') or row.get('redraw_used') or row.get('free_first_use')
                or row.get('copied_card') or row.get('debt_after') is not None):
            continue
        ts=row['video_seconds']
        lo=ts-.65
        if lo<start or (end is not None and ts+.55>=end):
            continue
        if any(other is not row and abs(other['video_seconds']-ts)<=.68 for other in rows):
            continue
        try:
            frames=e.review_frames(path,read_cfg,lo,36)
        except (ValueError,OSError):
            continue
        if len(frames)!=36:
            continue
        def edge(im):
            fast=e.meter_front(im,cfg,96)
            tight=e.meter_front(im,cfg,110)
            return (fast+tight)/2 if fast is not None and tight is not None and abs(fast-tight)<=.24 else None
        old=[(im,k) for im in frames[:10] if (k:=edge(im)) is not None and k>=.35]
        new=[(im,k) for im in frames[27:35] if (k:=edge(im)) is not None and k>=.35]
        if len(old)<4 or len(new)<4:
            continue
        ob,nb=[v for _,v in old],[v for _,v in new]
        flash=max([v for im in frames[15:22] if (v:=e.meter_front(im,cfg,110)) is not None],default=None)
        if not corroborates_refill(ob,nb,math.floor(median(ob)),math.floor(median(nb)),flash):
            continue
        if any(e.resume_control_level(im)<105 for im in [old[0][0],old[-1][0],new[0][0],new[-1][0]]):
            continue
        # Match each slot to itself, not just the same portraits somewhere
        # in a shuffled hand. Real paid redraws still have a departure.
        def portrait_centers(im):
            return tuple(e.icon_feature(e.crop(im,(x+round(w*.21),y+round(h*.45),
                                                     round(w*.65),round(h*.38))))[2]
                         for x,y,w,h in rois)
        original=portrait_centers(old[0][0])
        if any(any(e.aligned_gray_score(a,b)<.88 for a,b in zip(original,portrait_centers(im)))
               for im in (old[len(old)//2][0],new[0][0],new[-1][0])):
            continue
        if any(e.moving_cancel_strip_slot(im,rois) is not None
               or any(e.empty_wordmark(e.card_preview(im,r,False)) for r in rois)
               for im in frames[8:29:2]):
            continue
        pair=[old[0][0],old[-1][0],new[0][0],new[-1][0]]
        clocks=e.ocr_batch([e.crop(im,cfg['timer_roi']) for im in pair],False,tess)
        if sum(c is not None for c in clocks)<3 or not clocks[0] or not clocks[-1] or not .13<=clocks[0][1]-clocks[-1][1]<=2.50:
            continue
        badges=[]
        for band in (old,new):
            sample=[band[j][0] for j in (0,1,-2,-1)]
            agreed=repeats(e.ocr_batch([e.crop(im,cfg['cost_digit_roi']) for im in sample],True,tess))
            badges.append(agreed[0] if len(agreed)==1 else None)
        if corroborates_refill(ob,nb,*badges,flash):
            rows.remove(row)


def remove_held_meter_flashes(e, rows, cfg, out, tess):
    """Reject a high-meter shade jump while the same unpaid hold continues."""
    from pathlib import Path
    from PIL import Image
    from stance_cards import ribbon
    rois=cfg['portrait_rois']
    for row in rows[:]:
        before_cost=row.get('cost_before')
        if (row.get('redraw_used') or row.get('debt_after') is not None
                or (before_cost is not None and before_cost<9.45)):
            continue
        keys=[row.get('before_frame'),row.get('frame'),
              *(item.get('frame') for item in (row.get('nearby_frames') or ()) if item.get('offset') in (1,2,3))]
        keys=list(dict.fromkeys(k for k in keys if k))
        if len(keys)<4:
            continue
        imgs=[]
        for key in keys:
            try:
                with Image.open(Path(out)/key) as im:
                    imgs.append(im.convert('RGB'))
            except OSError:
                break
        if len(imgs)!=len(keys):
            continue
        slot=ribbon(e,imgs[0],rois)
        if slot is None or any(ribbon(e,f,rois)!=slot for f in imgs[1:]):
            continue
        base=[[e.meter_front(f,cfg,k) for k in (96,110)] for f in imgs]
        if any(lo is None or hi is None or abs(lo-hi)>.23 for lo,hi in base):
            continue
        ext=[e.extended_meter_front(imgs[0],cfg,k) for k in (96,110)]
        if (None in ext or abs(ext[0]-ext[1])>.22 or min(ext)<9.80
                or any(min(v)<min(base[0])-.14 for v in base[1:])
                or max(ext)-min(min(q) for q in base[1:])>1.25):
            continue
        art=lambda f:e.icon_feature(e.card_views(f,rois[slot],True)[0])[2]
        old=art(imgs[0])
        if min(e.aligned_gray_score(old,art(f)) for f in imgs[1:])<.94:
            continue
        # A clipped base meter alone is not a veto. Use either an unchanged
        # high integer or a verified minimum card price greater than even
        # the largest debit this clipped meter could have concealed.
        digits=e.ocr_batch([e.crop(im,cfg['cost_digit_roi']) for im in imgs],True,tess)
        if digits[0] is None or digits[0]<9 or digits[1:].count(digits[0])<3:
            from held_payment import prices
            options=prices(e,cfg,list(enumerate(imgs)),slot,tess)
            bound=max(ext)-min(min(q) for q in base[1:])
            if not options or min(options)<2 or min(options)-bound<.60:
                continue
        rows.remove(row)


def remove_idle_meter_flashes(e, path, rows, cfg, start, end, tess):
    """Reject a false high-balance edge when the full card hand stays idle."""
    from stance_cards import evidence, ribbon, same_visible_hand
    rois=cfg['portrait_rois']
    for row in rows[:]:
        cost=row.get('cost_before')
        if (row.get('portrait_certain') or row.get('redraw_used') or row.get('debt_after') is not None
                or row.get('copied_card') or cost is None or cost<9.45):
            continue
        at=row['video_seconds']
        if (at-.22<start or (end is not None and at+.44>end)
                or any(r is not row and abs(r['video_seconds']-at)<.48 for r in rows)):
            continue
        strip=evidence(e,path,cfg,at-.22,at+.43,30)
        if len(strip)<18:
            continue
        if any(ribbon(e,f,rois) is not None or e.resume_control_level(f)<105 or
               any(e.empty_wordmark(e.card_preview(f,roi,False)) for roi in rois) for _,f in strip):
            continue
        def edge(f):
            lo,hi=(e.extended_meter_front(f,cfg,j) for j in (96,110))
            return (lo+hi)/2 if lo is not None and hi is not None and abs(lo-hi)<=.25 else None
        pre=[(t,f,v) for t,f in strip if t<at-.025 and (v:=edge(f)) is not None]
        post=[(t,f,v) for t,f in strip if t>=at+.047 and (v:=edge(f)) is not None]
        if (len(pre)<2 or len(post)<2 or min(q[2] for q in post)<min(q[2] for q in pre)-.23
                or median(q[2] for q in post)<median(q[2] for q in pre)-.13):
            continue
        pics=[pre[0][1],pre[-1][1],post[0][1],post[-1][1]]
        if not same_visible_hand(e,rois,pics):
            continue
        clocks=e.ocr_batch([e.crop(f,cfg['timer_roi']) for f in pics],False,tess)
        vals=[v[1] for v in clocks if v and 0<=v[1]<=360]
        span=post[-1][0]-pre[0][0]
        if (len(vals)>=3 and all(a>=b-.035 for a,b in zip(vals,vals[1:]))
                and .05<=vals[0]-vals[-1]<=2.20*span+.08):
            rows.remove(row)

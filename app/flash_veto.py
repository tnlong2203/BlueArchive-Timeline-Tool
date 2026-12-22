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


def remove_redraw_refill_flashes(e,path,rows,free,cfg,start,end):
    """Drop only weak meter candidates contradicted by a stable hand and bar."""
    from stance_cards import evidence
    rois=cfg['portrait_rois']
    for row in rows[:]:
        at=row['video_seconds']
        if (row.get('cost_before') is not None or row.get('card_cost') or row.get('copied_card')
                or row.get('debt_after') is not None or row.get('inferred_cast_group')
                or not any(abs(at-f['video_seconds'])<5.0 for f in free)
                or at-.34<start or (end is not None and at+.38>=end)
                or any(other is not row and abs(other['video_seconds']-at)<.70 for other in rows)):
            continue
        strip=evidence(e,path,cfg,at-.34,at+.38)
        if len(strip)<18 or any(e.moving_cancel_strip_slot(f,rois) is not None
                               or e.debt_balance(f,cfg) is not None for _,f in strip):
            continue
        # In a full-screen effect the portraits may be covered, but all price
        # badges can remain visible. Require them to stay fixed in every slot.
        pre=strip[0][1]; post=strip[-1][1]
        def badge(f,roi):
            x,y,w,h=roi
            return e.icon_feature(e.crop(f,(x-round(.07*w),y-round(.62*h),
                                          round(.40*w),round(.47*h))))[2]
        if any(e.aligned_gray_score(badge(pre,r),badge(post,r))<.96 for r in rois):
            continue
        if any(e.empty_wordmark(e.card_preview(f,r,False)) for _,f in strip[::3] for r in rois):
            continue
        # The higher threshold rejects the cyan flash. Its real fill must be
        # continuous through the hypothesis, not merely recover much later.
        v=[(t,e.meter_front(f,cfg,110)) for t,f in strip]
        before=[x for t,x in v if t<at-.10 and x is not None]
        during=[x for t,x in v if at-.10<=t<=at+.15 and x is not None]
        after=[x for t,x in v if t>at+.15 and x is not None]
        if (min(map(len,(before,during,after)))>=4 and max(before)-min(before)<=.35
                and min(during+after)>=median(before)-.24
                and max(during)-min(during)<=.36 and abs(median(after)-median(before))<=.55):
            rows.remove(row)


def paused_snapshot_agrees(live,paused,digits,clocks,fills):
    """A bright-to-paused transition with the same balance and frozen clock."""
    if len(live)!=3 or len(paused)!=3 or any(len(a)!=6 for a in (digits,clocks,fills)):
        return False
    if min(live)<105 or min(live)-max(paused)<40 or max(paused)-min(paused)>15:
        return False
    if digits[0] is None or len(set(digits))!=1 or any(v is None for v in (*clocks,*fills)):
        return False
    earlier,later=clocks[:3],clocks[3:]
    if not (max(later)-min(later)<=.034 and earlier[0]-earlier[-1]>=.055 and
            -.035<=earlier[-1]-later[0]<=.35):
        return False
    # Measure fractional fill too: equal integer badges can hide a small debit.
    return (max(fills[:3])-min(fills[:3])<=.28 and max(fills[3:])-min(fills[3:])<=.18
            and -.16<=median(fills[3:])-median(fills[:3])<=.30)


def remove_pause_menu_flashes(e,path,rows,cfg,start,end,tess):
    """Reject an unassigned spend only when a pause preserves the exact HUD."""
    from stance_cards import evidence,ribbon
    rois=cfg['portrait_rois']
    for row in rows[:]:
        at=row['video_seconds']
        if (row.get('portrait_certain') or row.get('redraw_used') or row.get('free_first_use')
                or row.get('copied_card') or row.get('card_cost') is not None
                or row.get('debt_after') is not None or row.get('split_cost_source')
                or row.get('inferred_cast_group') or at-.30<start or (end is not None and at+.50>end)
                or any(r is not row and abs(r['video_seconds']-at)<.30 for r in rows)):
            continue
        strip=evidence(e,path,cfg,at-.30,at+.50)
        if len(strip)<24:
            continue
        images=[im for _,im in strip]
        live=[images[i] for i in (1,3,6)]
        paused=[images[i] for i in (16,19,23)]
        live_level=[e.resume_control_level(f) for f in live]
        paused_level=[e.resume_control_level(f) for f in paused]
        if min(live_level)<105 or min(live_level)-max(paused_level)<40 or max(paused_level)-min(paused_level)>15:
            continue
        if any(ribbon(e,f,rois) is not None for f in images):
            continue
        pair=(*live,*paused)
        if any(e.empty_wordmark(e.card_preview(f,r,False)) for f in pair for r in rois):
            continue
        # The dialog can cover the top half of a card while leaving enough
        # lower artwork to compare the same lane in the two stable snapshots.
        for x,y,w,h in rois:
            low=(x+round(.15*w),y+round(.52*h),round(.70*w),round(.36*h))
            art=[e.icon_feature(e.crop(f,low))[2] for f in pair]
            if min(e.aligned_gray_score(art[0],v) for v in art[1:])<.91:
                break
        else:
            fills=[e.slash_meter_geometry(f,cfg) for f in pair]
            if any(v is None for v in fills):
                continue
            digits=e.ocr_batch([e.crop(f,cfg['cost_digit_roi']) for f in pair],True,tess)
            timer=e.ocr_batch([e.crop(f,cfg['timer_roi']) for f in pair],False,tess)
            if paused_snapshot_agrees(live_level,paused_level,digits,[a[1] if a else None for a in timer],fills):
                rows.remove(row)


def pause_echo_phase(real,echo):
    """Only an unconfirmed cost edge in the same proven slot can be an echo."""
    if (not real.get('portrait_certain') or not echo.get('portrait_certain')
            or real.get('portrait_slot')!=echo.get('portrait_slot')):
        return None
    paid,weak=real.get('cost_before'),echo.get('cost_before')
    a,b=real.get('battle_seconds'),echo.get('battle_seconds')
    if paid is None or a is None or b is None:
        return None
    ahead=real['video_seconds']-echo['video_seconds']
    if .30<=ahead<=.72 and weak is not None and abs(paid-weak)<=.12 and abs(a-b)<=.035:
        return 'before'
    # The first paid release and the unconfirmed meter echo have nearly
    # the same battle-clock tick. The caller still checks a zero balance.
    if -.19<=ahead<0 and weak is None and abs(a-.033-b)<=.020:
        return 'after'
    return None


def remove_pause_echoes(e,path,rows,cfg,out,start,end,tess):
    """Remove a meter echo of one corroborated queued release, never a new lane."""
    from PIL import Image
    from stance_cards import evidence,ribbon
    rois=cfg['portrait_rois']
    protected=lambda r: (r.get('redraw_used') or r.get('free_first_use')
                         or r.get('copied_card') or r.get('debt_after') is not None
                         or r.get('split_cost_source') or r.get('inferred_cast_group')
                         or r.get('skill_mode') or r.get('card_cost') is not None)
    queued=[r for r in rows if r.get('timing_source')=='queued_at_resume'
            and r.get('action_frame') and r.get('portrait_certain') and not protected(r)
            and r.get('cost_before') is not None and r.get('battle_seconds') is not None]
    for echo in rows[:]:
        if (echo.get('timing_source')!='cost_drop' or not echo.get('portrait_certain')
                or protected(echo) or echo.get('battle_seconds') is None):
            continue
        at=echo['video_seconds']
        slot=echo.get('portrait_slot')
        if type(slot) is not int or not 0<=slot<len(rois):
            continue
        for real in queued:
            phase=pause_echo_phase(real,echo)
            if phase is None:
                continue
            lo=at+.14
            hi=min(at+.43,real['video_seconds']-.05) if phase=='before' else at+.33
            if lo<start or (end is not None and hi>end):
                continue
            strip=evidence(e,path,cfg,lo,hi)
            if len(strip)<5:
                continue
            pics=[f for _,f in strip]
            levels=[e.resume_control_level(im) for im in pics]
            if max(levels)>96 or max(levels)-min(levels)>14:
                continue
            held=[ribbon(e,im,rois) for im in pics]
            if phase=='before':
                if held.count(slot)<len(held)-1:
                    continue
                vals=[e.slash_meter_geometry(f,cfg) for f in pics]
                if any(v is None or abs(v-real['cost_before'])>.17 for v in vals):
                    continue
            elif (any(v is not None for v in held)
                  or any((v:=e.bar_estimate(f,cfg)) is None or not 0<=v<=.65 for f in pics)
                  or any(e.debt_balance(f,cfg) is not None for f in pics)):
                continue
            def features(row):
                try:
                    with Image.open(out/row['before_frame']) as im:
                        return [e.icon_feature(v)[2] for raised in (False,True)
                                for v in e.card_views(im.convert('RGB'),rois[slot],raised)]
                except (OSError,KeyError):
                    return []
            a,b=features(real),features(echo)
            if max((e.aligned_gray_score(x,y) for x in a for y in b),default=0)<(.94 if phase=='before' else .86):
                continue
            clocks=e.ocr_batch([e.crop(pics[i],cfg['timer_roi']) for i in (0,len(pics)//2,len(pics)-1)],False,tess)
            if all(c and abs(c[1]-echo['battle_seconds'])<=.017 for c in clocks):
                rows.remove(echo)
                break

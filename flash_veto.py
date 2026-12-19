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

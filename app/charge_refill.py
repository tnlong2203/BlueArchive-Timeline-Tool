"""Trace the first stable card after a verified payment."""
import math
from card_labels import portrait_occluded, portrait_quality

def outcome(engine, frames, slot, cfg, refs, allow_charge):
    from charge_modes import locate_badge
    roi=cfg['portrait_rois'][slot]
    badge=cfg['badge_rois'][slot]
    gaps=0
    real_empty=0
    prior_face=False
    lost=0
    run=[]
    same=[]
    for at,im in frames:
        preview=engine.card_preview(im,roi,False)
        if engine.empty_wordmark(preview):
            gaps+=1
            real_empty+=1
            run=[]
            same=[]
            continue
        # A fast follow-up may lift the replacement before its rest pose has
        # stabilized. Its own ribbon supplies the appropriate portrait crop.
        raised=engine.cancel_strip_slot(im,cfg['portrait_rois'])==slot
        view=engine.card_views(im,roi,raised)[0]
        if portrait_occluded(view) or portrait_quality(view)<18:
            continue
        feat=engine.icon_feature(view)[2]
        score=max(engine.aligned_gray_score(ref,feat) for ref in refs)
        disk=locate_badge(im,badge,roi,raised,expand=True)
        if gaps<2:
            # A field graphic can hide the EMPTY lettering entirely.
            # In that case require the outgoing face, then a real gap of
            # several badge-free views before allowing a different refill.
            if score>=.91 and disk:
                prior_face=True
            lost=lost+1 if prior_face and score<=.55 and not disk else 0
            if lost>=3:
                gaps=2
                allow_charge=False
            continue
        if score>=.90:
            if same and at-same[-1][0]>.20:
                same=[]
            same.append((at,score,disk))
            run=[]
            stacked=any(d and d[1] for _,_,d in same)
            if (real_empty>=2 and (allow_charge or stacked)
                    and len(same)>=2 and at-same[0][0]>=.039
                    and ((max(v for _,v,_ in same)>=.94 and any(d for _,_,d in same))
                         or (max(v for _,v,_ in same)>=.95 and sum(v>=.925 for _,v,_ in same)>=2)
                         or (at-same[0][0]>=.12 and sum(v>=.92 for _,v,_ in same)>=3
                             and any(d for _,_,d in same)))):
                return 'charge'
            continue
        if score>.72 or any(v>=.94 for _,v,_ in same):
            continue
        if not disk or (disk[1] and score>.54):
            # A still-stacked frame with a dark diagonal mask is not a
            # clear replacement, even when a small face crop mismatches.
            continue
        if run and (at-run[-1][0]>.24 or engine.aligned_gray_score(run[-1][1],feat)<.90):
            run=[]
        run.append((at,feat,not disk[1]))
        if len(run)>=3 and at-run[0][0]>=.090 and any(single for _,_,single in run):
            return 'shoot'
    return None

def samples(engine,path,cfg,lo,hi,rate):
    if hi<=lo:
        return []
    try:
        imgs=engine.review_frames(path,{**cfg,'sample_fps':rate},lo,math.ceil((hi-lo)*rate))
    except (OSError,ValueError):
        return []
    return [(lo+j/rate,img) for j,img in enumerate(imgs)]


def obscured_outgoing(engine, trace, slot, cfg, families):
    """Recover the outgoing portrait when the click washed out its saved frame.

    Only the verified paying lane is sampled, before its first EMPTY. A
    replacement portrait or a paused synthetic frame cannot seed a family.
    """
    from charge_modes import artwork, locate_badge, verified_family_ranking
    roi=cfg['portrait_rois'][slot]
    badge=cfg['badge_rois'][slot]
    seen={}
    for at,im in trace:
        preview=engine.card_preview(im,roi,False)
        if engine.empty_wordmark(preview):
            break
        raised=engine.cancel_strip_slot(im,cfg['portrait_rois'])==slot
        view=engine.card_views(im,roi,raised)[0]
        if portrait_occluded(view) or portrait_quality(view)<18:
            continue
        located=locate_badge(im,badge,roi,raised,expand=True)
        if not located:
            continue
        art=artwork(engine,im,roi,raised,located)
        family=verified_family_ranking(engine,families,[art])
        if family is None:
            portrait=art.portraits[0]
            ranked=sorted(((max((engine.aligned_gray_score(portrait, v.portraits[0])
                                 for v in known if v.portraits),default=0.),i)
                           for i,known in enumerate(families)),reverse=True)
            if (not ranked or ranked[0][0]<.90
                    or (len(ranked)>1 and ranked[0][0]-ranked[1][0]<.075)):
                continue
            family=ranked[0][1]
        old, matched=seen.setdefault(family,(at,[]))
        matched.append(art)
        if len(matched)>=2 and at-old>=.038:
            return family,matched
    return None,[]

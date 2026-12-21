"""Find stable, readable art from a verified casting slot before the click."""
import numpy as np
from PIL import ImageFilter
import card_labels

def family(row):
    from special_card_labels import family as card_family
    mode=card_family(row)
    return mode if mode in ('stance_normal','stance_active') else ''

def frame_quality(view):
    if card_labels.portrait_occluded(view):
        return None
    a=np.asarray(view.convert('RGB'),dtype=np.int16)
    a=a[4:-4,6:-5]
    if min(a.shape[:2])<12:
        return None
    r,g,b=a.transpose(2,0,1)
    blue=(b>=154)&(g>102)&(b-r>=38)&(g-r>=12)
    white=(r>233)&(g>233)&(b>233)
    # Reject a click disk crossing the center instead of rewarding its bright rim.
    cy,cx=blue.shape
    if blue[cy//4:3*cy//4,cx//5:4*cx//5].mean()>.45 or white.mean()>.66:
        return None
    # White hair can clip highlights while the eyes and outlines are
    # perfectly readable. Measure edge/detail separately from brightness.
    gray=a.mean(2)
    detail=float(np.percentile(gray,87)-np.percentile(gray,13))
    if detail<17:
        return None
    chroma=(a.max(2)-a.min(2)).mean()
    light=np.percentile(a.mean(2),80)
    sharp=np.asarray(view.convert('L').filter(ImageFilter.FIND_EDGES),dtype=float)[5:-5,7:-6].mean()
    return min(83,detail)*.32+min(40,chroma)*1.38+light*.22+min(35,sharp)*.25-blue.mean()*58-white.mean()*9

def corroborate_split(engine,prior,outgoing,aligned_score):
    """Pick readable art only when two separate outgoing frames confirm it."""
    linked=[]
    seen=set()
    for at,view in outgoing:
        if view is None or frame_quality(view) is None or card_labels.empty_wordmark(view):
            continue
        key=(view.size,view.tobytes())
        if key in seen:
            continue
        seen.add(key)
        linked.append((at,engine.icon_feature(view)[2]))
    if len({t for t,_ in linked})<2:
        return None
    choices=[]
    for preview,view in prior:
        q=frame_quality(view)
        if q is None or not card_labels.has_portrait(preview,(view,)):
            continue
        seed=engine.icon_feature(view)[2]
        votes=[(at,f) for at,f in linked if aligned_score(seed,f)>=.92]
        if any(t!=u and aligned_score(a,b)>=.90 for t,a in votes for u,b in votes):
            choices.append((q,preview,(view,)))
    return max(choices,key=lambda x:x[0],default=None)


def find(engine,source,cfg,rows,start):
    """Crop the same verified lane; never cross a previous cast in that lane."""
    rois=cfg['portrait_rois']
    previous={}
    result={}
    from stance_cards import ribbon, badges
    for row,t in rows:
        slot=row.get('portrait_slot')
        if type(slot) is not int or not 0<=slot<len(rois):
            continue
        lo=max(start,t-3.05,previous.get(slot,start-.18)+.18)
        previous[slot]=t
        if not row.get('portrait_certain') or t-lo<.12:
            continue
        mode=family(row)
        # The transition can remain visibly on the old card for a few frames.
        # Allow that only with the matching stacked badge, and never across
        # another action or the selected video range.
        late=.143 if mode=='stance_normal' else 0
        stop=min(t+late,next((q for _,q in rows if q>t),t+late))
        if cfg.get('_enrichment_end') is not None:
            stop=min(stop,cfg['_enrichment_end'])
        rate=24 if mode else 15
        try:
            frames=engine.review_frames(source,{**cfg,'sample_fps':rate},lo,int((stop-lo)*rate)+1)
        except (OSError,ValueError):
            continue
        candidates=[]
        for i,img in enumerate(frames):
            at=lo+i/rate
            if at>=stop:
                break
            lifted=ribbon(engine,img,rois)
            if lifted is None:
                lifted=engine.raised_card(img,rois)
            # An earlier selected card at another slot cannot itself prove
            # ownership of a resting card. Prefer this cast's lifted art.
            raised=lifted==slot
            preview=engine.card_preview(img,rois[slot],raised)
            view=engine.card_views(img,rois[slot],raised)[0]
            q=frame_quality(view)
            if q is None:
                continue
            feat=engine.icon_feature(view)
            stack=badges(img,cfg['badge_rois'][slot]) if mode and (not raised or at>=t) else []
            if mode and not raised:
                # A card may change form while resting in the lane. Don't
                # mistake an old normal portrait or an EMPTY card for XD.
                if not stack or not any(bool(b[0])==(mode=='stance_active') for b in stack):
                    continue
            if mode=='stance_active' and raised and at<t-.55 and not stack:
                # An old hold well before this shot is usable only when its
                # phase can be checked; this rejects the just-redrawn normal
                # artwork still visible before the first XD shot.
                stack=badges(img,cfg['badge_rois'][slot])
                if not any(b[0] for b in stack):
                    continue
            if at>=t and (not stack or any(b[0] for b in stack)):
                continue
            candidates.append((i,at,raised,q,preview,view,feat))
        # A transient overlay or a single bright animation frame is not a
        # teaching example; require another close view of the same art.
        stable=[]
        for i,at,raised,q,preview,view,feat in candidates:
            nearby=[p for p in candidates if 0<abs(i-p[0])<=3 and p[2]==raised]
            if not any(engine.icon_similarity(feat,p[6],False)>=.88 for p in nearby):
                continue
            if not card_labels.has_portrait(preview,(view,)):
                continue
            stable.append((at,raised,q,preview,view,feat))
        lifted=[p for p in stable if p[1]]
        # Tie the template to the final stable held artwork, not a different
        # card previously shown in the same slot. Resting views must match it.
        anchors=lifted[-3:] or stable[-3:]
        if mode=='stance_normal' and any(p[0]>=t for p in stable):
            # In a fast post-pause activation a clearer normal card can be
            # visible briefly once the click sparks start clearing.
            anchors=[p for p in stable if p[0]>=t]
        if not anchors:
            continue
        eligible=[p for p in stable if any(engine.icon_similarity(p[5],a[5],False)>=.84 or
                   engine.aligned_gray_score(p[5][2],a[5][2])>=.89 for a in anchors)]
        eligible.sort(key=lambda p:p[2],reverse=True)
        if eligible:
            first=eligible[0]
            # Keep multiple poses for queries, not additional teaching art.
            views=[first[4]]
            for p in eligible[1:]:
                if len(views)==3:
                    break
                if abs(p[0]-first[0])>.12 and all(
                    engine.icon_similarity(p[5],engine.icon_feature(v),False)<.985 for v in views):
                    views.append(p[4])
            result[row['frame']]=(first[2],first[3],tuple(views))
    return result

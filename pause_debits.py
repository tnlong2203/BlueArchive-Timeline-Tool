"""Conservative second look at a paid cast interrupted by the pause menu."""
from collections import deque
import math


def verified_empty_run(empties, slot, paid_neighbor_slots):
    # With coarse sampling the first lane may show EMPTY alone just once.
    # Only extend that run across a second lane if its distinct payment was
    # already recorded independently. Never infer a cast from two empty slots.
    for a,b in zip(empties,empties[1:]):
        if a==(slot,) and (b==a or (len(b)==2 and slot in b
                  and next(i for i in b if i!=slot) in paid_neighbor_slots)):
            return True
    return False


def matches_printed_spend(high,low,prices):
    spend=round(high-low)
    return spend if 1<=spend<=11 and abs(high-low-spend)<=.27 and prices.count(spend)>=2 else None


def obscured_commitment_ok(*, post_digits, post_fills, dark_fills, dark_digits,
                            dark_prices, dark_hand, releasing_scores, empties,
                            high, low, price, slot):
    """Use independent pre/post evidence only when the post meter digit is hidden."""
    if not 1<=price<=11 or not post_digits or any(v is not None for v in post_digits):
        return False
    if len(post_fills)<3 or any(v is None for v in post_fills[:3]):
        return False
    if any(abs(v-low)>.19 or abs(high-v-price)>.22 for v in post_fills[:3]):
        return False
    if sum(v is not None and abs(v-high)<=.16 for v in dark_fills)<2:
        return False
    if sum(v==math.floor(high) for v in dark_digits)<2 or dark_prices.count(price)<2:
        return False
    if not dark_hand or not all(v>=.84 for v in dark_hand):
        return False
    if len(releasing_scores)<2 or min(releasing_scores[:2])<.86:
        return False
    # Alone and sustained, not an empty lane caused by a second unknown
    # event, a scene cut, or an isolated distorted animation.
    exact=(slot,)
    return any(a==b==c==exact for a,b,c in zip(empties,empties[1:],empties[2:]))


class PauseDebits:
    def __init__(self, engine, cfg, tess):
        self.e=engine
        self.cfg=cfg
        self.rois=cfg['portrait_rois']
        self.history=deque()
        self.waiting=[]
        self.recovered=[]
        self.tess=tess
        self.dark=[]
        self.before=[]

    def observe(self,sample,rows):
        if self.cfg['sample_fps']<15:
            return
        time,image,_=sample
        level=self.e.resume_control_level(image)
        while self.history and time-self.history[0][0][0]>1.28:
            self.history.popleft()
        if level<=90:
            if not self.dark:
                self.before=[p for p,l in self.history if l>=125][-5:]
            self.dark.append(sample)
            self.dark[:]=self.dark[-round(1.3*self.cfg['sample_fps']):]
        elif level>=125 and self.dark:
            last=self.dark[-1]
            if len(self.dark)>=3 and time-self.dark[0][0]>=.095 and time-last[0]<=.10:
                slot=self.e.moving_cancel_strip_slot(last[1],self.rois)
                if slot is not None and self.before and sum(
                        self.e.moving_cancel_strip_slot(p[1],self.rois)==slot
                        for p in self.dark[-3:])>=2:
                    self.waiting.append((slot,self.before,self.dark[-3:],[]))
            self.dark=[]
        self.history.append((sample,level))
        for item in self.waiting[:]:
            post=item[-1]
            post.append(sample)
            if time-post[0][0]>=.96:
                self.recovered.extend(self._confirm((item,),self.tess,rows))
                self.waiting.remove(item)

    def confirm(self,tess,rows):
        for result in (*self.recovered,*self._confirm(self.waiting,tess,rows)):
            if not any(abs(r['video_seconds']-result[0][1][0])<=.11 for r in rows):
                yield result

    def _confirm(self,items,tess,rows):
        e,cfg=self.e,self.cfg
        for slot,pre,dark,post in items:
            if len(post)<4 or any(abs(r['video_seconds']-post[0][0])<=.11 for r in rows):
                continue
            before,first=pre[-1],post[0]
            if first[0]-before[0]>.94 or e.moving_cancel_strip_slot(first[1],self.rois)==slot:
                continue
            high=e._resume_fill(before,cfg)
            early=post[:3]
            fills=[e._resume_fill(p,cfg) for p in early]
            if high is None or any(f is None for f in fills[:2]):
                continue
            low=fills[0]
            if not .78<=high-low<=cfg['cast_drop_max'] or abs(fills[1]-low)>.20:
                continue
            lead=[(p,f) for p,f in zip(early,fills) if f is not None and abs(f-low)<=.27]
            if len(lead)<2:
                continue
            # Check that the visible bar really was on a higher plateau
            # before the menu. Brightness changes alone aren't payments.
            stable=[p for p in pre[-5:] if (v:=e._resume_fill(p,cfg)) is not None and abs(high-v)<=.20]
            if len(stable)<2:
                continue
            # An isolated committed card should eventually show a readable
            # EMPTY marker, even if a subsequent pause delays the animation.
            shot=[p for p in post if p[0]-first[0]<=.96]
            empty=lambda p:tuple(i for i,r in enumerate(self.rois)
                                 if e.empty_wordmark(e.card_preview(p[1],r,False)))
            empties=[empty(p) for p in shot]
            neighbors={r.get('portrait_slot') for r in rows
                       if r.get('portrait_certain')
                       and .11<r['video_seconds']-first[0]<.45}
            if not verified_empty_run(empties,slot,neighbors):
                continue
            # Ordinary recovery compares both idle slots on the first live image.
            # The narrow fallback below has independent continuity checks
            # even when that image is overlaid by the student animation.
            def shape(im,roi):
                return e.icon_feature(e.crop(im,roi))[2]
            others=[r for i,r in enumerate(self.rois) if i!=slot]
            same_hand=all(e.aligned_gray_score(shape(before[1],r),shape(first[1],r))>=.79
                          for r in others)

            bx,by,bw,bh=cfg['badge_rois'][slot]
            _,_,rw,rh=self.rois[slot]
            lifted=(bx+round(rw*.18),by-round(rh*.44),bw+2,bh+2)
            badges=[e.crop(p[1],roi) for p in (*stable,*dark) for roi in ((bx,by,bw,bh),lifted)]
            if abs((high-low)-round(high-low))>.27:
                continue
            spend=matches_printed_spend(high,low,e.ocr_batch(badges,True,tess))
            if spend is None:
                continue
            digits=e.ocr_batch([e.crop(p[1],cfg['cost_digit_roi']) for p,_ in lead],True,tess)
            plain=same_hand and sum(d==math.floor(f) for d,(_,f) in zip(digits,lead))>=2
            if not plain:
                if any(v is not None for v in digits) or len(lead)<3:
                    continue
                dark_hand=[e.aligned_gray_score(shape(before[1],r),shape(dark[-1][1],r))
                           for r in others]
                if any(v<.84 for v in dark_hand):
                    continue
                # See the *same* held card relaxing into its post-spend pose
                # before it empties, including a second separate frame.
                roi=self.rois[slot]
                held=e.icon_feature(e.card_views(dark[-1][1],roi,True)[0])[2]
                releasing=[e.aligned_gray_score(held,e.icon_feature(e.card_views(p[1],roi,False)[0])[2])
                           for p,_ in lead]
                dark_glyphs=e.ocr_batch([e.crop(p[1],cfg['cost_digit_roi']) for p in dark],True,tess)
                dark_prices=e.ocr_batch([e.crop(p[1],lifted) for p in dark],True,tess)
                near_empty=[word for p,word in zip(shot,empties) if p[0]-first[0]<=.52]
                if not obscured_commitment_ok(post_digits=digits,post_fills=fills,
                    dark_fills=[e._resume_fill(p,cfg) for p in dark],dark_digits=dark_glyphs,
                    dark_prices=dark_prices,dark_hand=dark_hand,releasing_scores=releasing,
                    empties=near_empty,high=high,low=low,price=spend,slot=slot):
                    continue
            clock=e.ocr_batch([e.crop(p[1],cfg['timer_roi']) for p in (stable[0],first,lead[-1][0])],
                             False,tess)
            if not all(clock) or not -.02<=clock[0][1]-clock[1][1]<=.55 or not -.02<=clock[1][1]-clock[2][1]<=.28:
                continue
            lead=[(p[0],p[1],v) for p,v in lead]
            before=(before[0],before[1],high)
            # Prefer the held image from before the fade to the obscured pause frame.
            clear=next((p[1] for p in reversed(stable)
                        if e.moving_cancel_strip_slot(p[1],self.rois)==slot),None)
            yield (before,lead[0],lead,tuple(stable)),slot,spend,clear

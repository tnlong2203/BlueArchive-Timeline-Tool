"""Recover a signed debit split across a transient HUD effect or brief pause."""
from collections import deque
import math
from cost_debt import blue_badge,has_minus_sign,verified_signed_change


class DebtRecovery:
    def __init__(self,e,cfg):
        self.e=e
        self.cfg=cfg
        self.history=deque()
        self.active=[]
        self.candidates=[]
        self.rois=cfg['portrait_rois']
        self.digit=cfg['cost_digit_roi']

    def observe(self,p):
        time,im,value=p
        if self.cfg['sample_fps']<15:
            return
        period=1/self.cfg['sample_fps']
        while self.history and time-self.history[0][0]>.45:
            self.history.popleft()
        for item in self.active[:]:
            prior,posts,evidence=item
            first=posts[0]
            evidence.append(p)
            if time-first[0]<=.14 and value is not None and value<-.15 and abs(value-first[2])<=.35:
                if has_minus_sign(im,self.digit):
                    posts.append(p)
            if time-first[0]>=1.23:
                if len(posts)>=2 and (slot:=self.departed(prior,posts[0],evidence)) is not None:
                    self.candidates.append((prior,posts,slot))
                self.active.remove(item)
        if value is None:
            return
        if value<0:
            if not has_minus_sign(im,self.digit):
                return
            if len(self.history)>=2 and not any(time-a[1][0][0]<.22 for a in self.active):
                last,earlier=self.history[-1],self.history[-2]
                if (abs(last[2]-earlier[2])<=.30 and last[0]-earlier[0]<=max(.10,2.05*period)
                        and verified_signed_change(min(last[2],earlier[2]),value)):
                    self.active.append((tuple(self.history),[p],[]))
        elif not blue_badge(im,self.digit):
            return
        self.history.append(p)

    def departed(self,prior,first,evidence):
        e=self.e
        rois=self.rois
        before=prior[-1]
        candidates=[p for p in evidence
                    if .11<=p[0]-first[0]<=1.23 and e.resume_control_level(p[1])>=111]
        if len(candidates)<2:
            return None
        # Compare two visible pre-spend poses against paired, stable views
        # after the animation. Require surviving neighboring artwork to
        # exclude the pause overlay and camera cuts.
        anchor=e.hand_views(before[1],rois)
        results=[]
        for p in candidates[::max(1,len(candidates)//15)]:
            views=e.hand_views(p[1],rois)
            scores=e.hand_presence(anchor,views)
            changes=[i for i,v in enumerate(scores) if v<.64]
            if len(changes)==1 and all(v>=.70 for i,v in enumerate(scores) if i!=changes[0]):
                results.append((p[0],changes[0]))
        if len(results)<2:
            return None
        for a,b in zip(results,results[1:]):
            if a[1]==b[1] and b[0]-a[0]<=.22:
                return a[1]
        return None

    def recover(self,rows,tess):
        for prior,posts,evidence in self.active:
            if len(posts)>=2 and (slot:=self.departed(prior,posts[0],evidence)) is not None:
                self.candidates.append((prior,posts,slot))
        e,cfg=self.e,self.cfg
        for prior,post,slot in self.candidates:
            before,first=prior[-1],post[0]
            if any(abs(r['video_seconds']-first[0])<=.15 and r.get('portrait_certain') for r in rows):
                continue
            # The cross-frame fallback is only allowed when the displayed
            # clock confirms continuity and the cost matches the old card.
            clocks=e.ocr_batch([e.crop(p[1],cfg['timer_roi']) for p in (before,first,post[-1])],False,tess)
            defensible=[x[1] for x in clocks if x and x[1]<=600]
            if len(defensible)<2 or max(defensible)-min(defensible)>.55:
                continue
            x,y,w,h=cfg['badge_rois'][slot]
            _,_,rw,rh=self.rois[slot]
            crops=((x,y,w,h),(x+round(rw*.18),y-round(rh*.44),w+2,h+2))
            digit_reads=e.ocr_batch([e.crop(p[1],roi) for p in prior[-3:] for roi in crops],True,tess)
            spend=before[2]-first[2]
            plausible={n for n in digit_reads if n is not None and 1<=n<=11
                       and abs(n-spend)<=.81 and digit_reads.count(n)>=2}
            if len(plausible)!=1:
                continue
            price=plausible.pop()
            if before[2]<0 and spend-price>.42:
                # A glow can briefly hide the furthest orange segments
                # before payment. Prefer an actually observed, continuous
                # earlier reading, not a value derived from the price.
                before=next((p for p in reversed(prior[:-1]) if p[2]<0
                             and before[0]-p[0]<=.22
                             and abs(p[2]-first[2]-price)<=.36),before)
            yield (before,first,post,tuple(p for p in prior if p[0]<=before[0])),slot,price

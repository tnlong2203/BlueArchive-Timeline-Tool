"""Verify a spend split across blue zero, orange debt and a pause."""
from collections import deque
from statistics import median

from cost_debt import has_minus_sign
from stance_cards import badges, balance, evidence, price_match, saves, verified_zero


class Monitor:
    def __init__(self):
        self.paid_baseline=deque(maxlen=5)
        self.bridge=None
        self.windows=[]

    def observe(self, at, cost):
        # The bar reader already decodes signed debt. Do not mistake debt
        # repayment (negative balance increasing toward zero) for a debit.
        if self.bridge and at-self.bridge[0]>.85:
            self.bridge=None
        if cost is None:
            return
        if cost>=.58:
            self.paid_baseline.append((at,cost))
            self.bridge=None
        elif -.12<=cost<=.12 and self.bridge is None:
            good=[c for t,c in self.paid_baseline if 0<at-t<=.22]
            if len(good)>=3 and max(good)-min(good)<=.45:
                self.bridge=(at,median(good))
        elif cost<=-.62 and self.bridge:
            zero,prior=self.bridge
            if .10<=at-zero<=.85:
                self.windows.append((zero,at,prior))
            self.bridge=None


def recover(e,path,cfg,rows,out,tess,start,end,windows):
    """Require a real debit, outgoing card, and independently read price."""
    if not windows or not any(r.get('skill_mode')=='stance_activate' for r in rows):
        return
    for zero,debt,_ in windows:
        if any(zero-.22<=r['video_seconds']<=debt+.22 for r in rows):
            continue
        pre=evidence(e,path,cfg,max(start,zero-.32),zero-.034)
        post=evidence(e,path,cfg,zero,min(end if end is not None else debt+1.1,debt+1.1))
        if len(pre)<4 or len(post)<9:
            continue
        blue=[(t,im,v) for t,im in pre if (v:=balance(e,im,cfg)) is not None and v>=.52]
        debt_reads=[(t,im,v) for t,im in post if t>=debt-.06 and
                    has_minus_sign(im,cfg['cost_digit_roi']) and
                    (v:=balance(e,im,cfg)) is not None and v<=-.62]
        if len(blue)<3 or len(debt_reads)<4 or debt_reads[-1][0]-debt_reads[0][0]<.18:
            continue
        prior=median(p[2] for p in blue[-4:])
        # Keep first supported debt cluster, not moving later orange pixels.
        first=next((p for p in debt_reads if sum(abs(p[2]-q[2])<=.35 for q in debt_reads)>=3),None)
        if not first:
            continue
        spent=prior-first[2]
        rois=cfg['portrait_rois']
        departures=[]
        for i,roi in enumerate(rois):
            empty=[t for t,im in post if t<=debt+.14 and e.resume_control_level(im)>=104
                   and e.empty_wordmark(e.card_preview(im,roi,False))]
            if any(.015<=b-a<=.10 for a,b in zip(empty,empty[1:])):
                departures.append(i)
        if len(departures)!=1:
            continue
        slot=departures[0]
        # This is deliberately narrow: require an already observed stance
        # in the same slot and prove the active (zero secondary) price pair.
        previous=[r for r in rows if r.get('portrait_slot')==slot and
                  r['video_seconds']<zero and r.get('skill_mode') in
                  ('stance_activate','stance_deactivate','stance_shoot')]
        if (not previous or max(previous,key=lambda r:r['video_seconds']).get('skill_mode')
                =='stance_deactivate'):
            continue
        hits=[(t,im,b) for t,im in pre for b in badges(im,cfg['badge_rois'][slot]) if b[0]]
        if len({t for t,*_ in hits})<3:
            continue
        observed=e.ocr_batch([b[2] for _,_,b in hits],True,tess)
        if not verified_zero(observed):
            continue
        prices=e.ocr_batch([b[1] for _,_,b in hits],True,tess)
        confirmed={n for n in prices if prices.count(n)>=2 and price_match(spent,n)}
        if len(confirmed)!=1:
            continue
        clocks=e.ocr_batch([e.crop(p,cfg['timer_roi']) for p in (blue[-1][1],post[0][1],first[1])],False,tess)
        usable=[c[1] for c in clocks if c and 0<=c[1]<=360]
        if len(usable)<2 or max(usable)-min(usable)>.65:
            continue
        art=max(hits,key=lambda v:v[0])
        r=saves(e,out,cfg,rows,slot,zero,(blue[-1][0],blue[-1][1],prior),
                post[0],art[:2],tess,'stance_shoot',confirmed.pop())
        r.update(debt_after=round(first[2],2),auto_cast=True,mode_checked=True)

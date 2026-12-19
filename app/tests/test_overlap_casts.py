import unittest
from types import SimpleNamespace
from unittest.mock import patch

import overlap_casts as o


class FirstFreeOverlap(unittest.TestCase):
    def scene(self, *, no_paid=False, no_empty=False, wrong_return=False, obscured=False):
        frames=[]
        for i in range(42):
            held=2 if i<3 else 0 if 8<=i<=12 else None
            empty={2} if 7<=i<=9 and not no_empty else {0} if 14<=i<=16 else set()
            priced={0:2,1:5,2:0 if i<25 else 3}
            art=(10,11,13 if wrong_return and i>=25 else 12)
            frames.append(SimpleNamespace(i=i,held=held,empty=empty,price=priced,art=art))
        values=[2.24 if i<5 or no_paid else None if obscured else .28 for i in range(42)]
        return [(i/30,f,v) for i,(f,v) in enumerate(zip(frames,values))]

    def proof(self,samples):
        engine=SimpleNamespace(
            moving_cancel_strip_slot=lambda im,rois:im.held,
            card_preview=lambda im,slot,raised:(im,slot),
            empty_wordmark=lambda pair:pair[1] in pair[0].empty,
        )
        cfg=dict(sample_fps=30,portrait_rois=(0,1,2),cast_drop_min=.65,cast_drop_max=9.99)
        with patch.object(o,'zero_price',side_effect=lambda im,lane,raised:im.price[lane]==0), \
             patch.object(o,'badges',return_value=0), \
             patch.object(o.ChargeTracker,'normal_card',return_value=True), \
             patch.object(o,'_badge',side_effect=lambda engine,im,rois,cfg,lane,lift,tess:im.price[lane]), \
             patch.object(o,'_features',side_effect=lambda engine,im,lane,lift:(im.art[lane],)), \
             patch.object(o,'_match',side_effect=lambda engine,a,b,gray_only=False:1 if a==b else 0):
            return o.verify(engine,o.Seed(.10,2),samples,cfg,'unused')

    def test_free_cast_and_separate_paid_lane_are_distinct(self):
        result=self.proof(self.scene())
        self.assertIsNotNone(result)
        self.assertEqual((result.free_slot,result.free_cast[0]),(2,.10))
        self.assertEqual((result.paid_slot,result.paid_posts[0][0],result.price),(0,5/30,2))
        self.assertTrue(all(p[0]>result.paid_posts[0][0] for p in result.paid_art[1:]))

    def test_retains_no_candidate_on_redraw_without_payment_or_identity(self):
        for option in ('no_paid','no_empty','wrong_return','obscured'):
            with self.subTest(option=option):
                self.assertIsNone(self.proof(self.scene(**{option:True})))

    def test_seeds_exclude_alone_repetitions_and_numbered_charges(self):
        engine=lambda im,rois:im.held
        frames=[p[1] for p in self.scene()[:4]]
        with patch.object(o,'zero_price',return_value=True),patch.object(o,'badges',return_value=0):
            track=o.Seeds((0,1,2),engine,1/30)
            for i,img in enumerate(frames):
                track.observe(i/30,img)
            self.assertEqual(track.results,[o.Seed(.1,2)])
        with patch.object(o,'zero_price',return_value=True),patch.object(o,'badges',return_value=2):
            track=o.Seeds((0,1,2),engine,1/30)
            for i,img in enumerate(frames):
                track.observe(i/30,img)
            self.assertEqual(track.results,[])

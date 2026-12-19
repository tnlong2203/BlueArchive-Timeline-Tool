import unittest
from unittest.mock import patch

from PIL import ImageDraw

import timeline as t
from test_timeline import ROOT, fake


class SelectedCastTests(unittest.TestCase):
    def setUp(self):
        self.cfg=t.profile(ROOT/'config.json')

    def view(self, slot=None, cost=8., shade=(235,26,27)):
        frame=fake([1,2,3],cost,True,self.cfg)
        if slot is not None:
            x,y,w,h=self.cfg['portrait_rois'][slot]
            a=y+round(h*.77)
            ImageDraw.Draw(frame).rectangle((x,a,x+w-1,a+round(.17*h)-1),fill=shade)
        return frame

    def test_paid_cast_can_retain_grey_portrait_with_closed_selection(self):
        a=self.view(2,shade=(78,10,15)); b=self.view(2)
        after=self.view(cost=4.)
        before=(.95,b,8.)
        post=[(1.,after,4.),(1.05,after,4.),(1.1,after,4.1)]
        self.assertEqual(t.cancel_strip_slot(a,self.cfg['portrait_rois']),2)
        self.assertIsNone(t.raised_card(a,self.cfg['portrait_rois']))
        found=t.selected_cast_views(before,post[0],post,[(.90,a,7.95)],self.cfg)
        self.assertEqual(found,(2,[before,(.90,a,7.95)]))
        self.assertIsNone(t.selected_cast_views(before,post[0],post,[(.90,a,7.95)],self.cfg,known_slot=1))

    def test_old_selection_or_strip_that_didnt_close_cannot_name_next_cast(self):
        a=self.view(2); b=self.view()
        before=(.95,a,8.)
        held=[(1.,a,4.),(1.05,a,4.)]
        self.assertIsNone(t.selected_cast_views(before,held[0],held,[(.90,a,7.95)],self.cfg))
        paid=[(1.,b,4.),(1.05,b,4.)]
        self.assertIsNone(t.selected_cast_views(before,paid[0],paid,[(.80,a,7.95)],self.cfg))
        # Multiple red strips cannot choose a card.
        x,y,w,h=self.cfg['portrait_rois'][0]
        a0=y+round(h*.77)
        ImageDraw.Draw(a).rectangle((x,a0,x+w-1,a0+round(.17*h)-1),fill=(240,0,0))
        self.assertIsNone(t.cancel_strip_slot(a,self.cfg['portrait_rois']))


    def test_ribbon_can_close_after_payment_and_return_only_pre_payment_artwork(self):
        a,b=self.view(1),self.view()
        before=(.95,b,8.)
        prior=[(.8,b,7.8),(.85,b,7.85),(.90,b,7.9),before]
        posts=[(1.,b,4.),(1.05,a,4.),(1.10,a,4.05),(1.15,a,4.1),
               (1.20,a,4.15),(1.25,b,4.2),(1.30,b,4.25)]
        self.assertIsNone(t.selected_cast_views(before,posts[0],posts,prior,self.cfg))
        slot,views=t.paid_selection_views(before,posts[0],posts,prior,self.cfg,known_slot=1)
        self.assertEqual(slot,1)
        self.assertEqual([p[0] for p,_ in views],[.95,.90,.85,.8])
        self.assertTrue(all(not raised for _,raised in views))
        self.assertIsNone(t.paid_selection_views(before,posts[0],posts,prior,self.cfg,known_slot=2))
        self.assertIsNone(t.paid_selection_views(before,posts[0],posts[:5],prior,self.cfg))

    def test_later_ribbon_or_second_spend_does_not_label_earlier_cast(self):
        a,b=self.view(0),self.view()
        before=(.95,b,8.)
        prior=[(.9,b,7.9),before]
        posts=[(1.,b,4.),(1.05,b,4.),(1.10,b,4.05),(1.15,b,4.1),
               (1.20,a,2.),(1.25,a,2.),(1.30,b,2.1),(1.35,b,2.1)]
        self.assertIsNone(t.paid_selection_views(before,posts[0],posts,prior,self.cfg))
        early_then_second=[(1.,a,4.),(1.05,a,4.),(1.1,b,2.),(1.15,b,2.)]
        self.assertIsNone(t.paid_selection_views(before,early_then_second[0],early_then_second,prior,self.cfg))

    def test_visible_rim_descends_across_fast_spend_without_a_cancel_ribbon(self):
        cfg=self.cfg
        rois=cfg['portrait_rois']
        def make_rim(row):
            im=self.view()
            im.edge=row
            return im
        old=(.85,make_rim(None),7.9)
        before=(.95,make_rim(457),8.)
        posts=[(1.+i*.05,make_rim(edge),6.+i*.05)
               for i,edge in enumerate([457,None,460,464,467,470])]
        def rim(img,roi):
            return img.edge if roi==rois[1] else None
        with patch.object(t,'upper_card_edge',side_effect=rim):
            slot,samples=t.descending_paid_card(before,posts[0],posts,[old,before],cfg)
            self.assertEqual(slot,1)
            self.assertEqual(samples,[(before,True),(old,False)])
            self.assertIsNone(t.descending_paid_card(before,posts[0],posts,[old,before],cfg,known_slot=0))
            self.assertIsNone(t.descending_paid_card(old,posts[0],posts,[old],cfg))
            shorter=[*posts[:2],(1.10,make_rim(470),3.),*posts[3:]]
            self.assertIsNone(t.descending_paid_card(before,shorter[0],shorter,[old,before],cfg))

    def test_rising_rim_can_link_a_flash_to_post_payment_gray_appearance(self):
        roi=self.cfg['portrait_rois'][1]
        def view(edge=None,selected=False):
            f=self.view(1 if selected else None)
            f.edge=edge
            return f
        before=(.95,view(463),8.)
        prior=[(.80,view(),7.8),(.85,view(474),7.85),
               (.90,view(470),7.9),before]
        posts=[(1.,view(),4.),(1.05,view(selected=True),4.05),
               (1.10,view(selected=True),4.10),(1.15,view(selected=True),4.15),
               (1.20,view(),4.2),(1.25,view(),4.25)]
        def rim(img,box):
            return img.edge if box==roi else None
        target=object()
        def shape(view):
            return (None,None,target if view.info.get('target') else None,None)
        crop=t.card_views
        def mark(img,box,raised):
            sampled=crop(img,box,raised)
            for view in sampled:
                view.info['target']=box==roi
            return sampled
        def compare(a,b):
            return .93 if a is b is target else .60
        with patch.object(t,'upper_card_edge',side_effect=rim), \
             patch.object(t,'card_views',side_effect=mark), \
             patch.object(t,'icon_feature',side_effect=shape), \
             patch.object(t,'aligned_gray_score',side_effect=compare):
            slot,samples=t.paid_selection_views(before,posts[0],posts,prior,self.cfg)
            self.assertEqual(slot,1)
            self.assertEqual([p[0] for p,_ in samples if p[0]>=1.],[1.10,1.15])
            self.assertTrue(all(raised for p,raised in samples if p[0]>=1.))
            # Neither of the neutral frames after the ribbon closes is learned.
            self.assertNotIn(posts[-1], [p for p,_ in samples])
            self.assertNotIn(posts[-2], [p for p,_ in samples])

    def test_targeting_spotlight_requires_both_other_slots_to_brighten(self):
        from PIL import Image
        rois=self.cfg['portrait_rois']
        def frame(values):
            im=Image.new('RGB',tuple(self.cfg['analysis_size']))
            draw=ImageDraw.Draw(im)
            for (x,y,w,h),v in zip(rois,values):
                draw.rectangle((x,y,x+w-1,y+h-1),fill=(v,v,v))
            return im
        held=frame((80,203,60))
        before=(.95,held,7.)
        pre=[(.85,held,7.),(.90,held,7.),before]
        clear=frame((140,200,145))
        one_dim=frame((140,200,68))
        def samples(image):
            return [(1.+i*.05,image,4.) for i in range(4)]
        with patch.object(t,'has_portrait',return_value=True):
            post=samples(clear)
            self.assertEqual(t.outlined_payment_views(before,post[0],post,pre,self.cfg,-10)[0],1)
            post=samples(one_dim)
            self.assertIsNone(t.outlined_payment_views(before,post[0],post,pre,self.cfg,-10))

import unittest
from unittest.mock import patch
from PIL import Image,ImageDraw
import copied_cards as c
import timeline as t

ROI=(714,497,55,47)
def frame(rails=True,badge=True):
    im=Image.new('RGB',(1057,596),(64,55,47))
    d=ImageDraw.Draw(im)
    x,y,_,_=ROI
    color=(91,207,247)
    if badge:
        d.ellipse((x-7,y-28,x+17,y-4),fill=color)
    if rails:
        d.line((x-5,y-5,x-13,y+44),fill=color,width=5)
        d.rectangle((x+19,y-20,x+66,y-14),fill=color)
    return im

class CopiedCardsTests(unittest.TestCase):
    def test_discount_badge_cannot_be_confused_for_copy(self):
        self.assertFalse(c.copy_border(c.border_tracks(frame(rails=False),ROI)))
        self.assertTrue(c.copy_border(c.border_tracks(frame(),ROI)))

    def test_copy_needs_multiple_pre_payment_frames(self):
        im=frame()
        for times,expected in (
            ([1.85,1.95],True),([1.95],False),([1.85,1.9],False),
            ([1.95,2.0],False),([2.0,2.05],False)):
            samples=[((at,im,10.0),False) for at in times]
            self.assertEqual(bool(c.recent_copy(samples,ROI,2.,20)),expected,times)

    def test_flash_bridge_requires_two_previews_and_same_copy_at_payment(self):
        older,nearer,flash,pay=object(),object(),object(),object()
        rails=((.66,29),(.28,15),(0.,0),(0.,0))
        faint=((0.,0),)*4
        samples=[((at,im,6.),False) for at,im in
                 ((1.90,older),(1.933333,nearer),(1.966667,flash))]
        masks={older:rails,nearer:rails,flash:faint,pay:rails}
        with patch.object(c,'border_tracks',side_effect=lambda im,*_:masks[im]):
            self.assertFalse(c.recent_copy(samples,ROI,2.,30))
            for chosen,result in ((set(),False),({nearer},False),({nearer,older},True)):
                def matches(pre,raised,actor,actor_raised):
                    return pre in chosen and actor is pay
                self.assertEqual(bool(c.recent_copy(samples,ROI,2.,30,
                    paying_frame=pay,same_art=matches)),result)
            masks[pay]=((.80,30),(.08,2),(.50,22),(0.,0))
            self.assertFalse(c.recent_copy(samples,ROI,2.,30,paying_frame=pay,same_art=lambda *_:True))

    def test_short_click_glow_is_not_a_trapezoid(self):
        flash=((.32,14),(.31,12),(0.,0),(0.,0))
        self.assertFalse(c.copy_border(flash))
        self.assertTrue(c.copy_border(((.36,16),*flash[1:])))

    def test_incomplete_geometry_is_safe(self):
        self.assertFalse(c.copy_border(c.border_tracks(frame(),(1,1,20,20),True)))

    def test_display_does_not_change_student(self):
        row={'student':'Mari','copied_card':True}
        self.assertEqual(t.display_student(row),'Mari (c)')
        self.assertEqual(t.simple_row(row)[3],'Mari (c)')
        self.assertEqual(row['student'],'Mari')
        self.assertEqual(t.display_student({'student':'Mari'}),'Mari')

    def test_rapid_cast_requires_different_selected_slot(self):
        a,b,d=[object() for _ in range(3)]
        cfg={'sample_fps':20,'portrait_rois':[1,2,3]}
        selection={a:0,b:0,d:None}
        with patch.object(t,'moving_cancel_strip_slot',side_effect=lambda im,_:selection[im]):
            self.assertTrue(t.distinct_rapid_card((.20,b,5),[(.15,a,5)],(.25,d,3),cfg,.08,2))
            self.assertFalse(t.distinct_rapid_card((.20,b,5),[(.15,a,5)],(.25,d,3),cfg,.08,0))

    def test_pause_overlay_not_taught_as_art(self):
        from card_labels import portrait_occluded
        art=Image.new('RGB',(55,47),(95,52,71))
        mask=art.copy()
        ImageDraw.Draw(mask).rectangle((0,0,54,20),fill=(217,234,247))
        self.assertTrue(portrait_occluded(mask))
        self.assertFalse(portrait_occluded(art))

    def test_clear_selected_portrait_survives_short_gap_not_slot_switch(self):
        tracker=t.SelectedPortraitTrack()
        good=Image.new('RGB',(55,47),(100,50,85))
        with patch.object(t,'cancel_strip_slot',side_effect=[0,0,None,0,1]), \
             patch.object(t,'raised_card',return_value=None), \
             patch.object(t,'card_views',return_value=(good,)), \
             patch.object(t,'portrait_quality',return_value=45.), \
             patch.object(t,'icon_feature',return_value=(None,None,None,.025)):
            for at in (0.,.1,.2,.3):
                result=tracker.update((at,good,None),[ROI,ROI])
            self.assertIsNotNone(result)
            self.assertEqual(result[0],0)
            self.assertIsNone(tracker.update((.4,good,None),[ROI,ROI]))

    def test_badge_glare_is_not_a_reliable_printed_price(self):
        self.assertTrue(c.readable_badge(Image.new('RGB',(16,16),(40,90,170))))
        self.assertFalse(c.readable_badge(Image.new('RGB',(16,16),(165,220,248))))

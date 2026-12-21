import unittest
from types import SimpleNamespace
from unittest.mock import patch

from charge_refill import outcome


class FirstRefillTests(unittest.TestCase):
    def setUp(self):
        self.engine=SimpleNamespace(
            card_preview=lambda frame,*_,**kw:frame,
            empty_wordmark=lambda frame:frame=='empty',
            cancel_strip_slot=lambda *_:None,
            card_views=lambda frame,*_,**kw:(frame,),
            icon_feature=lambda frame:(None,None,frame.removeprefix('muted ').removeprefix('stacked ')),
            aligned_gray_score=lambda a,b:.98 if a==b else .40)
        self.cfg={'portrait_rois':[(0,0,40,40)],'badge_rois':[(0,0,14,14)]}

    def classify(self, sequence, dual=True):
        trace=[(i*.05,token) for i,token in enumerate(sequence.split(','))]
        with patch('charge_refill.portrait_occluded',side_effect=lambda a:a=='veil'), \
             patch('charge_refill.portrait_quality',return_value=30.), \
             patch('charge_modes.locate_badge',side_effect=lambda frame,*_,**kw:((0,0,1),frame.startswith('stacked ')) if frame!='blank' else None):
            return outcome(self.engine,trace,0,self.cfg,['original'],dual)

    def test_first_grey_refill_wins_over_a_later_new_card(self):
        self.assertEqual(self.classify(
            'original,empty,empty,veil,muted original,muted original,muted original,'
            'empty,empty,other,other,other'),'charge')

    def test_stacked_badge_can_still_be_a_shoot(self):
        self.assertEqual(self.classify(
            'original,empty,empty,veil,other,other,other,original,original,original'),'shoot')
        self.assertEqual(self.classify('empty,empty,other,other,other',False),'shoot')

    def test_selection_or_click_flash_without_departure_is_not_enough(self):
        self.assertIsNone(self.classify('original,veil,blank,other,other,other'))
        self.assertIsNone(self.classify('original,empty,veil,other,other,other'))

    def test_one_price_cannot_infer_charge_from_same_portrait(self):
        self.assertIsNone(self.classify('empty,empty,original,original,original',False))

    def test_different_overlays_do_not_form_one_replacement(self):
        self.assertIsNone(self.classify('empty,empty,other,another,other,another,other'))

    def test_paid_face_then_three_badge_free_frames_can_resolve_a_shoot(self):
        self.assertEqual(self.classify('original,original,blank,blank,blank,other,other,other'),'shoot')

    def test_a_badge_free_gap_does_not_prove_charge(self):
        self.assertIsNone(self.classify('original,original,blank,blank,blank,original,original,original'))

    def test_clear_redrawn_stack_can_supply_a_hidden_pre_cast_badge(self):
        self.assertEqual(self.classify('empty,empty,stacked original,stacked original',False),'charge')

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from special_card_labels import LIMIT, eligible, family, load, updated
from stance_cards import Hold, action_hold_candidates


class SpecialCardTests(unittest.TestCase):
    def test_same_charge_identity_in_both_price_layouts(self):
        for mode in ('charge','shoot','charge_2'):
            self.assertEqual(family({'skill_mode':mode}),'charge')
        self.assertFalse(eligible({'skill_mode':'charge','copied_card':True},{'special_family':'charge'}))

    def test_normal_and_active_labels_do_not_cross_modes(self):
        aris={'special_family':'charge'}
        mika={'special_family':'stance_active'}
        for mode in ('stance_shoot','stance_deactivate'):
            row={'skill_mode':mode}
            self.assertTrue(eligible(row,mika))
            self.assertFalse(eligible(row,aris))
        for mode in ('stance_activate','shoot',None):
            self.assertFalse(eligible({'skill_mode':mode},mika))

    def test_confirming_one_crop_renames_it_without_touching_the_other_form(self):
        row={'student':'Wrong','special_family':'stance_active','gray_reference_quality':30}
        normal={**row,'special_family':'stance_normal'}
        replacement={**row,'student':'Mika'}
        self.assertEqual(updated([row,normal],replacement,lambda r:r is row),[replacement,normal])

    def test_bound_and_local_roundtrip(self):
        old=[{'student':str(i),'special_family':'charge','image_png':'x'} for i in range(LIMIT)]
        new={'student':'Aris','special_family':'charge','image_png':'y'}
        saved=updated(old,new,lambda _:False)
        self.assertEqual(len(saved),LIMIT)
        with TemporaryDirectory() as folder:
            p=Path(folder)/'special-card-labels.json'
            p.write_text(json.dumps([*saved, {'special_family':{}}]))
            self.assertEqual(load(folder),saved)

    def test_committed_auto_payment_allows_lane_recheck_without_ribbon(self):
        auto={'video_seconds':5.,'portrait_slot':1,'portrait_certain':True}
        free={**auto,'video_seconds':6.,'card_cost':0}
        unknown={**auto,'video_seconds':7.,'portrait_certain':False}
        existing=Hold(7.95,8.,1,2)
        held={**auto,'video_seconds':8.}
        self.assertEqual(action_hold_candidates([auto,free,unknown,held],[existing],3),
                         [Hold(4.88,5.,1,0),existing])

    def test_known_stance_can_reject_wrong_legacy_charge_without_guessing_action(self):
        from special_card_labels import reconcile
        row={'skill_mode':'charge'}
        self.assertTrue(reconcile(row,[('stance_active',.98),('charge',.82)]))
        self.assertEqual(family(row),'stance_active')
        self.assertTrue(row['mode_conflict'])
        self.assertNotIn('skill_mode',row)
        self.assertFalse(reconcile({'skill_mode':'shoot'},[('stance_active',.97),('charge',.94)]))

    def test_copied_action_is_not_hidden(self):
        from timeline import display_student
        self.assertEqual(display_student({'student':'Mika','copied_card':True,
                                          'skill_mode':'stance_shoot'}),'Mika (c) (Rapid Fire)')

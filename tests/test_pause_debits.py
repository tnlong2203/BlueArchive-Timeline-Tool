import unittest
from pause_debits import verified_empty_run,matches_printed_spend

class PauseDebitTests(unittest.TestCase):
    def test_stable_empty_after_pause(self):
        self.assertTrue(verified_empty_run([(),(0,),(0,),(0,2)],0,set()))

    def test_shared_empty_only_after_independent_second_debit(self):
        frames=[(),(0,),(0,2),(0,2),(2,)]
        self.assertTrue(verified_empty_run(frames,0,{2}))
        self.assertFalse(verified_empty_run(frames,0,set()))
        self.assertFalse(verified_empty_run(frames,0,{1}))
        self.assertFalse(verified_empty_run([(0,2),(0,2)],0,{2}))

    def test_no_spend_from_pause_or_unreadable_badge(self):
        self.assertIsNone(matches_printed_spend(9.7,9.7,[1,1]))
        self.assertIsNone(matches_printed_spend(9.7,8.7,[None,1]))
        self.assertIsNone(matches_printed_spend(9.7,6.7,[1,1]))

    def test_meter_decimal_and_card_price_remain_distinct(self):
        self.assertEqual(matches_printed_spend(9.69,8.70,[1,1]),1)
        self.assertEqual(matches_printed_spend(9.69,6.71,[3,None,3]),3)

    def test_hidden_digit_requires_corresponding_card_and_two_meter_plateaus(self):
        from pause_debits import obscured_commitment_ok
        proof=dict(
            post_digits=[None,None,None],post_fills=[.350,.350,.388],
            dark_fills=[2.282,2.282,2.282],dark_digits=[2,2,2],dark_prices=[2,2,2],
            dark_hand=[.98,.97],releasing_scores=[.90,.93,.84],
            empties=[(),(),(),(2,),(2,),(2,)],
            high=2.206,low=.350,price=2,slot=2)
        self.assertTrue(obscured_commitment_ok(**proof))
        for field,bad in (
            ('post_digits',[2,None,None]), # contradicts glyph-obscured case
            ('post_fills',[.350,2.206,.388]), # flash, not a sustained drop
            ('dark_fills',[2.282,None,None]),
            ('dark_digits',[2,None,None]),
            ('dark_prices',[2,1,None]),
            ('dark_hand',[.98,.65]), # possible unrelated card / edit
            ('releasing_scores',[.91,.40,.84]), # selected card does not lead to the paid pose
            ('empties',[(),(2,),(2,0),(2,),()]), # consecutive, unique empty lane required
            ('price',3), # wrong price
        ):
            with self.subTest(field=field):
                self.assertFalse(obscured_commitment_ok(**{**proof,field:bad}))

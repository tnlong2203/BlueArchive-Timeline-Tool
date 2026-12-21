import unittest

from charge_modes import decide_transition, mode_label


class ChargeModeTests(unittest.TestCase):
    def state(self, scores, dual=True, empty=()):
        return decide_transition(scores,[i in empty for i in range(len(scores))],
                                 dual,[i*.08 for i in range(len(scores))])

    def test_stacked_prices_then_same_card_return_is_charge(self):
        self.assertEqual(self.state([.9,.91,.40,.45,.67,.96,.95,.92,.91,.90,.90,.89,.91]),'charge')

    def test_same_return_with_single_price_is_not_charge(self):
        self.assertIsNone(self.state([.9,.91,.40,.45,.67,.96,.95,.92,.91,.90,.90,.89,.91], False))

    def test_shoot_may_have_one_or_two_prices(self):
        scores=[.95,.91,.40,.45,.61,.61,.54,.54,.55,.57,.49,.54,.62]
        self.assertEqual(self.state(scores),'shoot')
        self.assertEqual(self.state(scores,False),'shoot')

    def test_no_departure_or_brief_flash_only(self):
        self.assertIsNone(self.state([.91]*13))
        self.assertIsNone(self.state([.91,.91,.30]+[.91]*10))
        self.assertIsNone(self.state([.91,.91,None,None]+[.91]*9))
        self.assertIsNone(self.state([.91,.91,.31,.38,None,None,.93,.66,.54,None,.52,.89,.54]))

    def test_unrecognized_modes_stay_blank(self):
        self.assertEqual(mode_label({}),'')
        for mode in ('charge','charge_1','charge_2'):
            self.assertEqual(mode_label({'skill_mode':mode}),'Charge')
        self.assertEqual(mode_label({'skill_mode':'shoot'}),'Shoot')


if __name__=='__main__':
    unittest.main()

class ChargeFamilyTests(unittest.TestCase):
    def test_different_badge_position_can_use_portrait_of_verified_family(self):
        from types import SimpleNamespace
        from charge_modes import Art, verified_family_ranking
        engine=SimpleNamespace(aligned_gray_score=lambda a,b:.98 if a==b else .40)
        known=[[Art('upper',True,('same art',))]]
        shoot=[Art('lower',False,('same art',))]
        self.assertEqual(verified_family_ranking(engine,known,shoot),0)
        self.assertIsNone(verified_family_ranking(engine,known,[Art('lower',False,('other art',))]))
        self.assertIsNone(verified_family_ranking(engine,[*known,*known],shoot))

    def test_replacement_needs_empty_and_several_clear_views(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from charge_modes import Art, confirmed_replacement
        engine=SimpleNamespace(
            aligned_gray_score=lambda a,b:1. if a==b else .4,
            resume_control_level=lambda card:60 if card=='pause' else 150,
            card_views=lambda card,*_:(card,),
            card_preview=lambda card,*_:card,
            empty_wordmark=lambda card:card=='empty',
            icon_feature=lambda card:(None,None,card))
        art=[Art('price',True,('aris',))]
        frames=list(zip((0,.12,.26,.43,.55,.69),('aris','empty','pause','other','other','other')))
        with patch('card_labels.portrait_occluded',return_value=False), \
             patch('card_labels.has_portrait',return_value=True):
            self.assertEqual(confirmed_replacement(engine,art,frames,None),'shoot')
            self.assertIsNone(confirmed_replacement(engine,art,[v for v in frames if v[1]!='empty'],None))
            self.assertIsNone(confirmed_replacement(engine,art,[(s,'aris' if a=='other' else a) for s,a in frames],None))

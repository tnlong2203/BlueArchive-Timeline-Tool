import unittest

from rapid_payment import candidate_window
from split_payment import pair_windows, read_pair


class LinkedPaymentTests(unittest.TestCase):
    def test_independent_rapid_payment_is_not_a_duplicate(self):
        first={'video_seconds':10.,'portrait_slot':2,'portrait_certain':True}
        self.assertIs(candidate_window([first],10.20,1/30),first)
        self.assertIsNone(candidate_window([first],10.033,1/30))
        self.assertIsNone(candidate_window([first,{**first,'video_seconds':10.19}],10.20,1/30))
        self.assertIsNone(candidate_window([{**first,'portrait_certain':False}],10.20,1/30))

    def test_two_source_frame_debits_keep_the_intermediate_level(self):
        values=[6.64]*5+[4.82]*3+[2.13]*9
        samples=[(9.92+i/60,None,v) for i,v in enumerate(values)]
        a,b,c,d,_=read_pair(samples,10.)
        self.assertAlmostEqual(a[2]-b[2],1.82)
        self.assertAlmostEqual(c[2]-d[2],2.69)
        self.assertEqual(pair_windows([b[0],b[0],d[0],10.4]),[(b[0],d[0])])

    def test_single_spend_is_not_split_without_the_intermediate_read(self):
        values=[6.64]*5+[2.13]*12
        self.assertIsNone(read_pair([(9.92+i/60,None,v) for i,v in enumerate(values)],10.))

    def test_more_than_two_unresolved_edges_are_not_assumed_to_be_a_pair(self):
        values=[6.64]*5+[5.82]*2+[4.82]*2+[2.13]*9
        self.assertIsNone(read_pair([(9.92+i/60,None,v) for i,v in enumerate(values)],10.))

    def test_missing_card_price_can_use_repeated_meter_digits(self):
        from types import SimpleNamespace

        from split_payment import meter_digits, resolve_spends

        def measured(digits):
            values=[6.64]*5+[4.82]*3+[2.13]*9
            samples=[(9.92+i/60,digits[i],v) for i,v in enumerate(values)]
            engine=SimpleNamespace(crop=lambda image,roi:image,
                                   ocr_batch=lambda images,*args:images)
            digits=meter_digits(engine,{'cost_digit_roi':None},samples,read_pair(samples,10.),'tesseract')
            result=resolve_spends((1.82,2.69),(set(),{3}),digits,False)
            return result[0] if result else None

        self.assertEqual(measured([7]*5+[5]*3+[2]*9),(2,3))
        self.assertEqual(measured([7]*5+[5,None,5]+[2]*9),(2,3))
        # A one-frame misread, a contradictory digit, or a zero second
        # spend is not a second independent payment.
        self.assertIsNone(measured([7]*5+[None,5,None]+[2]*9))
        self.assertIsNone(measured([7]*5+[6]*3+[2]*9))
        self.assertIsNone(measured([7]*5+[5]*3+[5]*9))
        self.assertIsNone(measured([7,7,6,6,7]+[5]*3+[2]*9))

    def test_recover_when_one_price_and_middle_meter_digit_are_unreadable(self):
        from split_payment import resolve_spends

        observed=(1.82,2.73)
        self.assertEqual(resolve_spends(observed,(set(),{3}),(7,None,2),True),
                         ((2,3),'separate_bar_steps'))
        self.assertEqual(resolve_spends(observed,(set(),set()),(7,None,2),True),
                         ((2,3),'separate_bar_steps'))
        self.assertIsNone(resolve_spends(observed,(set(),{3}),(7,None,2),False))
        self.assertIsNone(resolve_spends(observed,(set(),set()),(None,None,2),True))

    def test_geometry_does_not_override_card_price_or_contradictory_digits(self):
        from split_payment import resolve_spends

        self.assertIsNone(resolve_spends((1.82,2.73),({4},{3}),(7,None,2),True))
        self.assertIsNone(resolve_spends((1.82,2.73),(set(),{3}),(7,None,4),True))
        self.assertIsNone(resolve_spends((1.82,2.73),(set(),{3}),(7,6,2),True))
        self.assertIsNone(resolve_spends((1.52,2.73),(set(),{3}),(7,None,2),True))

    def test_two_fill_thresholds_and_live_visibility_must_agree(self):
        from types import SimpleNamespace

        from split_payment import stable_meter_geometry

        levels=[6.64]*5+[4.82]*3+[2.13]*9
        engine=SimpleNamespace(resume_control_level=lambda image:image[0],
                               meter_front=lambda image,*args:image[1])

        def accepted(visibility, alternate):
            frames=[(9.92+i/60,(visibility[i],alternate[i]),v) for i,v in enumerate(levels)]
            return stable_meter_geometry(engine,{},frames,read_pair(frames,10.))

        self.assertTrue(accepted([200]*17,levels))
        self.assertFalse(accepted([200]*5+[20]*3+[200]*9,levels))
        self.assertFalse(accepted([200]*17,[6.64]*5+[4.51]*3+[2.13]*9))

    def test_independent_bar_read_can_outvote_one_wrong_badge(self):
        from split_payment import agree_independent_steps

        # The short middle shelf holds 5 before the second payment, not a
        # transient refilling frame. One matching card price is enough when
        # both separate debits agree in two optical bar measurements.
        edge=(1.82,2.73)
        segments=(2,2.75)
        self.assertEqual(agree_independent_steps(edge,segments,({4},{3}),(7,6,2)),(2,3))
        self.assertEqual(agree_independent_steps(edge,segments,({4},{6}),(7,5,2)),(2,3))
        self.assertEqual(agree_independent_steps(edge,segments,(set(),set())),(2,3))
        self.assertIsNone(agree_independent_steps(edge,segments,({4},{6}),(7,6,2)))
        self.assertIsNone(agree_independent_steps(edge,(3,2),({2},{3})))
        self.assertIsNone(agree_independent_steps((.86,3.91),(1,1),({1},{4})))

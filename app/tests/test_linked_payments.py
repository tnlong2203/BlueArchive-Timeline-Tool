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

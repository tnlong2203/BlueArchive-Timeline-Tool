import unittest
from stance_cost_monitor import Monitor


class StanceCostMonitorTests(unittest.TestCase):
    def test_split_debit_reaches_one_candidate(self):
        detector=Monitor()
        for t,v in [(0,.8),(.04,.8),(.08,.9),(.12,0),(.16,0),(.24,None),(.52,-3.01),
                    (.55,-3.01),(.60,-2.8)]:
            detector.observe(t,v)
        self.assertEqual(detector.windows,[(.12,.52,.8)])

    def test_debt_repayment_and_zero_glitch_are_not_split_debits(self):
        for readings in [
                [(0,-4),(.16,-3),(.33,-2),(.70,0),(.91,1)],
                [(0,1),(.04,1),(.08,1),(.12,0),(.16,-3)],
                [(0,1),(.04,1),(.08,1),(.12,0),(1.03,-3)],
                [(0,1),(.04,1),(.08,1),(.12,0),(.21,1),(.26,-3)]]:
            detector=Monitor()
            for t,v in readings:
                detector.observe(t,v)
            self.assertEqual(detector.windows,[])

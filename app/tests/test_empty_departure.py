import unittest
from timeline import find_empty_departure

CFG={'sample_fps':20,'portrait_rois':[0,1,2],'cast_drop_min':.65}
def samples(events=None, visible=True, meter=None):
    return {n:(tuple((events or {}).get(n,())),visible,(meter or {}).get(n,7 if n<0 else 5))
            for n in range(-4,13)}
def probe(data,**kw):
    return find_empty_departure(data,CFG,is_empty=lambda frame,slot:slot in frame[0],
        read_meter=lambda frame,cfg:(frame[2],frame[2]),card_is_visible=lambda frame,slot:frame[1],**kw)
class EmptyTest(unittest.TestCase):
    def test_unique_late_marker_with_unchanged_cost(self):
        got=probe(samples({9:(0,),10:(0,),11:(0,)}))
        self.assertEqual((got.slot,got.empty_offsets),(0,(9,10,11)))
    def test_single_marker_or_gap_not_enough(self):
        self.assertIsNone(probe(samples({3:(2,),4:(2,)})))
        self.assertIsNone(probe(samples({3:(2,),5:(2,),6:(2,)})))
    def test_preexisting_or_multiple_changed_slots_not_enough(self):
        self.assertIsNone(probe(samples({-2:(1,),3:(2,),4:(2,),5:(2,)})))
        self.assertIsNone(probe(samples({3:(2,),4:(2,),5:(2,),6:(1,)})))
    def test_does_not_cross_clear_or_known_next_spend(self):
        e={7:(0,),8:(0,),9:(0,)}
        self.assertIsNone(probe(samples(e,meter={n:3 for n in range(6,13)})))
        self.assertIsNone(probe(samples(e),next_debit_offset=8))
    def test_sustained_second_queue_change_is_ambiguous(self):
        e={2:(1,),3:(1,),4:(1,),8:(1,),9:(1,),10:(1,)}
        self.assertIsNone(probe(samples(e)))
    def test_matches_no_invisible_or_missing_preceding_portrait(self):
        e={3:(1,),4:(1,),5:(1,)}
        self.assertIsNone(probe(samples(e,visible=False)))
        d=samples(e);del d[1]
        self.assertIsNone(probe(d))
    def test_one_frame_brightness_glitch_not_spend(self):
        got=probe(samples({7:(0,),8:(0,),9:(0,)},meter={5:3}))
        self.assertEqual(got.slot,0)
if __name__=='__main__':unittest.main()

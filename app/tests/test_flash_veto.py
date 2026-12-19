import unittest
from flash_veto import corroborates_refill

class FlashVetoTests(unittest.TestCase):
    def test_only_contradicted_edge_with_two_clean_bands(self):
        a=[2.04,2.12,2.18]; b=[2.75,2.81,2.90]
        self.assertTrue(corroborates_refill(a,b,1,2,3.95))
        self.assertFalse(corroborates_refill(a,b,1,2,3.16))
        self.assertFalse(corroborates_refill(a,b,1,None,3.95))
        self.assertFalse(corroborates_refill(a[:2],b,1,2,3.95))

    def test_real_spend_not_removed_even_with_same_integer(self):
        self.assertFalse(corroborates_refill([2.9,2.87,2.93],[2.2,2.24,2.28],2,2,3.95))
        self.assertFalse(corroborates_refill([4.7,4.8,4.85],[2.3,2.36,2.41],4,2,5.55))


class DefaultFPS(unittest.TestCase):
    def test_legacy_default_moves_once_and_choice_is_preserved(self):
        from blue_archive_timeline import new_profile,read_json,put_json
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as d:
            home=Path(d)
            p=new_profile(home)
            self.assertEqual(read_json(p)['sample_fps'],30)
            legacy=read_json(p)
            legacy.pop('_fps_default_v34')
            legacy['sample_fps']=20
            put_json(p,legacy)
            self.assertEqual(read_json(new_profile(home))['sample_fps'],30)
            chosen=read_json(p)
            chosen['sample_fps']=20
            put_json(p,chosen)
            self.assertEqual(read_json(new_profile(home))['sample_fps'],20)

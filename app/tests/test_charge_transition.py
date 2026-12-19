import unittest
from unittest.mock import patch

import timeline as t
from test_timeline import ROOT, fake


class ChargeTransitionTests(unittest.TestCase):
    def setUp(self):
        self.cfg=t.profile(ROOT/'config.json')
        self.im=fake([1,2,3],1.15,True,self.cfg)
        self.before=(.95,self.im,1.15)
        self.posts=[(1.,self.im,.25),(1.05,self.im,.20),(1.10,self.im,.25)]

    def test_recharge_color_change_is_not_a_spend(self):
        values=[1.18,1.07,1.26,1.18,1.33,1.22,1.34,1.25]
        with patch.object(t,'meter_front',side_effect=values),patch.object(t,'ocr_batch') as ocr:
            event=t.build_event(self.before,self.posts[0],self.posts,self.cfg,'unused',[],None)
        self.assertIsNone(event)
        ocr.assert_not_called()

    def test_true_front_drop_or_inconclusive_front_keeps_confirmation_open(self):
        for values in ([1.18,1.07,.25,.20,.25,.20,.29,.25],
                       [1.18,1.07,None,None,1.33,1.22,1.34,1.25]):
            with self.subTest(values=values),patch.object(t,'meter_front',side_effect=values):
                self.assertFalse(t.front_disagrees_with_drop(self.before,self.posts[0],self.posts,self.cfg))

    def test_shade_change_near_ten_is_not_a_spend(self):
        edges=[9.744,9.631,9.782,9.706,9.82,9.744,9.85,9.76]
        with patch.object(t,'meter_front',side_effect=edges),patch.object(t,'extended_meter_front',return_value=None):
            self.assertTrue(t.front_disagrees_with_drop((.95,self.im,10.),self.posts[0],self.posts,self.cfg))

    def test_clipped_extension_does_not_cancel_a_spend(self):
        with patch.object(t,'meter_front',return_value=10.),patch.object(t,'extended_meter_front',return_value=None):
            self.assertFalse(t.front_disagrees_with_drop((.95,self.im,11.),self.posts[0],self.posts,self.cfg))
        with patch.object(t,'meter_front',return_value=10.),patch.object(t,'extended_meter_front',
                side_effect=[11.,11.,10.02,10.,10.04,10.01,10.1,10.05]):
            self.assertFalse(t.front_disagrees_with_drop((.95,self.im,11.),(1.,self.im,10.),
                                                        [(p[0],p[1],10.) for p in self.posts],self.cfg))

    def test_small_extension_before_refresh_with_steady_ordinary_meter(self):
        edges=[9.82,9.74,9.86,9.74,9.86,9.74,9.86,9.74]
        with patch.object(t,'meter_front',side_effect=edges),patch.object(t,'extended_meter_front',
                                                                         return_value=10.28):
            # Restrict the reliable extension to the pre-frame.
            t.extended_meter_front.side_effect=[10.28,10.20]+[None]*6
            self.assertTrue(t.front_disagrees_with_drop((.95,self.im,10.32),self.posts[0],self.posts,self.cfg))

    def test_missing_extension_after_real_full_meter_spend_is_not_vetoed(self):
        with patch.object(t,'meter_front',return_value=9.97),patch.object(t,'extended_meter_front',
                 side_effect=[11.,11.]+[None]*6):
            self.assertFalse(t.front_disagrees_with_drop((.95,self.im,11.),self.posts[0],
                                               self.posts,self.cfg))

    def test_two_estimates_must_confirm_the_real_edge(self):
        for values,wanted in (([6.9,6.8,5.,4.95],True),
                              ([6.9,6.8,5.,None],False),
                              ([6.9,6.8,6.95,6.86],False),
                              ([6.9,6.2,5.,5.],False)):
            with self.subTest(values=values),patch.object(t,'meter_front',side_effect=values):
                self.assertEqual(t.strict_front_fell(self.before,self.posts[0],self.cfg),wanted)

    def test_two_edge_sensors_rebase_a_bad_provisional_dip_in_the_scan(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        frames=[self.im.copy() for _ in range(10)]
        raw=[7.05,7.05,7.05,6.16,6.16,5.11,5.15,5.16,5.21,5.25]
        edges=[6.82,6.82,6.82,6.87,6.89,4.91,4.98,5.01,5.05,5.1]
        trace=[(n/20,im) for n,im in enumerate(frames)]
        numeric={id(im):n for n,im in enumerate(frames)}
        def event(before,first,posts,*args):
            # The actual scorer would reject the fake dip at the initial
            # edge .15. The real spend only starts on .25.
            if first[0]!=.25:
                return None
            return dict(video_seconds=first[0],student='',cost_before=7.05,
                        time_unclear=False,track_cursor=False)
        cfg={**self.cfg,'track_cursor':False}
        with TemporaryDirectory() as out, \
             patch.object(t,'read_frames',return_value=iter(trace)), \
             patch.object(t,'resolve_video',return_value='stub.mp4'), \
             patch.object(t,'executable',return_value='tesseract'), \
             patch.object(t,'bar_estimate',side_effect=lambda im,_:raw[numeric[id(im)]]), \
             patch.object(t,'meter_front',side_effect=lambda im,*_:edges[numeric[id(im)]]), \
             patch.object(t,'build_event',side_effect=event):
            result=t.analyze('stub.mp4',cfg,Path(out),defer_table=True)
        self.assertEqual([r['video_seconds'] for r in result],[.25])

    def test_single_frame_shade_change_before_payment_recovers_later_edge(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        raw=[8.79,9.16,8.16,3.25,3.25,1.50,0.0,3.0,3.0]
        edges=[8.8,8.83,8.91,3.15,3.15,None,None,2.93,2.93]
        trace=[(n/20,self.im.copy()) for n in range(len(raw))]
        index={id(im):n for n,im in trace}
        def val(data,im):
            return data[round(20*index[id(im)])]
        def event(before,first,posts,*unused):
            return (dict(video_seconds=first[0],student='',cost_before=9.,time_unclear=False,
                         track_cursor=False) if first[0]==.15 else None)
        with TemporaryDirectory() as out, \
             patch.object(t,'read_frames',return_value=iter(trace)), \
             patch.object(t,'resolve_video',return_value='stub.mp4'), \
             patch.object(t,'executable',return_value='tesseract'), \
             patch.object(t,'bar_estimate',side_effect=lambda im,_:val(raw,im)), \
             patch.object(t,'meter_front',side_effect=lambda im,*_:val(edges,im)), \
             patch.object(t,'build_event',side_effect=event):
            rows=t.analyze('stub.mp4',{**self.cfg,'track_cursor':False},Path(out),defer_table=True)
        self.assertEqual([r['video_seconds'] for r in rows],[.15])

    def test_near_cap_or_inconsistent_edge_cannot_prove_no_meter_drop(self):
        for readings in ([9.8,9.78,9.81,9.79],[7.9,7.4,7.87,7.45],[8.9,8.85,7.88,7.79]):
            with self.subTest(readings=readings),patch.object(t,'meter_front',side_effect=readings):
                self.assertFalse(t.same_visible_meter_plateau(self.before,self.posts[0],self.cfg))

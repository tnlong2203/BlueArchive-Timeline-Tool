import unittest
from unittest.mock import patch
from PIL import Image
import field_retry as retry
from field_retry import engine

CFG=dict(sample_fps=20,cast_drop_min=.65,cast_drop_max=9.99,timer_roi=(0,0,10,10))
CLOCK=('01:05.500',65.5)
IM=Image.new('RGB',(20,20))

class FocusedFields(unittest.TestCase):
    def test_only_blank_rows_decode_and_zero_is_not_blank(self):
        good={'video_seconds':2.,'battle_time':'00:30.000','cost_before':0,'track_cursor':False,
              'student':'Mari','copied_card':True,'card_cost':1}
        miss={'video_seconds':3.,'battle_time':'','cost_before':3.14,'track_cursor':False,
              'student':'Rio','manual_note':'Keep note','time_unclear':True}
        manual={'video_seconds':4.,'battle_time':'','cost_before':None,'status':'manual'}
        untouched=dict(good)
        with patch.object(engine,'read_frames',return_value=iter([(2.95,IM),(3.05,IM)])) as read, \
             patch.object(retry,'clock_at_cast',return_value=CLOCK), \
             patch.object(retry,'cost_at_cast') as cost, patch.object(retry,'cursor_at_cast') as cursor:
            self.assertEqual(retry.retry_missing_fields('local.mp4',[good,miss,manual],CFG,1,5,'ocr',None),(1,1))
            read.assert_called_once()
            args=read.call_args.args
            self.assertEqual(args[1]['sample_fps'],30)
            self.assertGreater(args[2],2.)
            self.assertLess(args[3],4.)
            cost.assert_not_called()
            cursor.assert_not_called()
        self.assertEqual(good,untouched)
        self.assertEqual(miss['battle_time'],CLOCK[0])
        self.assertEqual(miss['battle_seconds'],CLOCK[1])
        self.assertFalse(miss['time_unclear'])
        self.assertEqual(miss['manual_note'],'Keep note')
        self.assertEqual(miss['cost_before'],3.14)
        self.assertEqual(miss['video_seconds'],3.0)
        self.assertEqual(manual['battle_time'],'')

    def test_no_decode_for_unconfigured_cursor(self):
        row=dict(video_seconds=10.,cost_before=0,battle_time='00:23.333',track_cursor=True)
        with patch.object(engine,'read_frames') as read:
            self.assertEqual(retry.retry_missing_fields('local.mp4',[row],CFG,0,20,'ocr',None),(0,0))
            read.assert_not_called()

    def test_keeps_present_cursor_coordinate(self):
        row=dict(video_seconds=10.,cost_before=0,battle_time='00:23.333',track_cursor=True,cursor_x=100)
        with patch.object(engine,'read_frames',return_value=iter(())), \
             patch.object(retry,'cursor_at_cast',return_value=(103,0)):
            self.assertEqual(retry.retry_missing_fields('local.mp4',[row],CFG,0,20,'ocr',object()),(1,1))
        self.assertEqual((row['cursor_x'],row['cursor_y']),(100,0))

    def test_window_between_fast_casts_and_within_clip(self):
        rows=[dict(video_seconds=v) for v in (1.0,1.15,1.30)]
        l,r=retry.window(rows,1,CFG,1.1,1.18)
        self.assertGreaterEqual(l,1.1)
        self.assertLessEqual(r,1.18)
        self.assertGreater(l,1.0)
        self.assertLess(r,1.3)

    def test_frozen_clock_vs_running_opposite_sides(self):
        frames=[(1.93,IM),(2.07,IM)]
        with patch.object(engine,'ocr_batch',return_value=[CLOCK,CLOCK]):
            self.assertEqual(retry.clock_at_cast(frames,2,CFG,'ocr'),CLOCK)
        with patch.object(engine,'ocr_batch',return_value=[CLOCK,('01:05.300',65.3)]):
            self.assertIsNone(retry.clock_at_cast(frames,2,CFG,'ocr'))

    def test_inconsistent_clock_is_rejected(self):
        rows=[(1.94,IM),(2.0,IM),(2.04,IM)]
        with patch.object(engine,'ocr_batch',return_value=[CLOCK,('01:55.000',115.),('01:05.333',65.333)]):
            self.assertIsNone(retry.clock_at_cast(rows,2,CFG,'ocr'))

    def test_cost_uses_pre_cast_and_rejects_disagreement(self):
        frames=[(1.93,IM),(1.966,IM),(2.033,IM),(2.067,IM)]
        with patch.object(engine,'bar_estimate',return_value=1.), \
             patch.object(engine,'meter_capacity',return_value=11.), \
             patch.object(engine,'read_cost_before',side_effect=[8.23,8.29,4.28,4.34]):
            self.assertEqual(retry.cost_at_cast(frames,2,CFG,'ocr'),8.29)
        with patch.object(engine,'bar_estimate',return_value=1.), \
             patch.object(engine,'meter_capacity',return_value=11.), \
             patch.object(engine,'read_cost_before',side_effect=[8.23,4.30,4.28,4.34]):
            self.assertIsNone(retry.cost_at_cast(frames,2,CFG,'ocr'))

    def test_missing_failed_media_does_not_change_row(self):
        row=dict(video_seconds=10.,battle_time='',cost_before=None)
        original=dict(row)
        with patch.object(engine,'read_frames',side_effect=ValueError('No frames')):
            self.assertEqual(retry.retry_missing_fields('lost.mp4',[row],CFG,0,20,'ocr',None),(1,0))
        self.assertEqual(row,original)


    def test_one_nominal_pre_frame_can_already_be_paid(self):
        frames=[(1.90,IM),(1.933,IM),(1.966,IM),(2.033,IM),(2.067,IM)]
        with patch.object(engine,'bar_estimate',return_value=1.), \
             patch.object(engine,'meter_capacity',return_value=11.), \
             patch.object(engine,'read_cost_before',side_effect=[10.41,10.43,7.44,7.48,7.50]):
            self.assertEqual(retry.cost_at_cast(frames,2,CFG,'ocr'),10.43)
        with patch.object(engine,'bar_estimate',return_value=1.), \
             patch.object(engine,'meter_capacity',return_value=11.), \
             patch.object(engine,'read_cost_before',side_effect=[10.41,9.6,7.44,7.48,7.50]):
            self.assertIsNone(retry.cost_at_cast(frames,2,CFG,'ocr'))

    def test_cost_bridges_nearby_missing_digits_with_stable_anchored_geometry(self):
        cfg={**CFG,'cost_digit_roi':(0,0,10,10)}
        frames=[(1.875,IM),(1.909,IM),(1.942,IM),(1.975,IM),(2.033,IM),(2.067,IM)]
        with patch.object(engine,'bar_estimate',return_value=9.68), \
             patch.object(engine,'meter_capacity',return_value=11.), \
             patch.object(engine,'read_cost_before',side_effect=[9.08,None,None,None,7.13,7.14]), \
             patch.object(engine,'slash_meter_geometry',side_effect=[9.08,9.10,9.10,9.13]), \
             patch.object(engine,'ocr',return_value=9):
            self.assertEqual(retry.cost_at_cast(frames,2,cfg,'ocr'),9.13)

    def test_geometry_never_replaces_a_contradiction_or_unanchored_missing_cost(self):
        cfg={**CFG,'cost_digit_roi':(0,0,10,10)}
        frames=[(1.875,IM),(1.909,IM),(1.942,IM),(1.975,IM),(2.033,IM),(2.067,IM)]
        for reads,edges,glyph in (
                ([9.08,None,None,None,7.13,7.14],[9.08,9.10,9.10,9.13],None),
                ([9.08,None,None,None,7.13,7.14],[9.08,9.10,8.15,7.14],9),
                ([9.08,None,None,None,7.13,8.50],[9.08,9.10,9.10,9.13],9)):
            with patch.object(engine,'bar_estimate',return_value=9.68), \
                 patch.object(engine,'meter_capacity',return_value=11.), \
                 patch.object(engine,'read_cost_before',side_effect=reads), \
                 patch.object(engine,'slash_meter_geometry',side_effect=edges), \
                 patch.object(engine,'ocr',return_value=glyph):
                self.assertIsNone(retry.cost_at_cast(frames,2,cfg,'ocr'))

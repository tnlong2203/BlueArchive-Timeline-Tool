from unittest import TestCase
from unittest.mock import patch

import battle_clock_retry as retry


class ClockRetryTests(TestCase):
    def test_exact_read_proven_by_nearby_countdown(self):
        rows=[(1.94,('02:28.833',148.833)),(1.97,('02:28.800',148.800)),
              (2,('02:28.766',148.766)),(2.035,('02:28.733',148.733)),
              (2.066,('02:28.700',148.700))]
        self.assertEqual(retry.clock_candidate(rows,2), rows[2][1])
        rows[2]=(2,('02:28.966',148.966))
        self.assertIsNone(retry.clock_candidate(rows,2))

    def test_frozen_read_can_fill_but_must_not_interpolate(self):
        behind=('01:00.933',60.933)
        self.assertEqual(retry.clock_candidate([(1.97,behind),(2.035,behind)],2),behind)
        self.assertIsNone(retry.clock_candidate([(1.97,behind),(2.035,('01:00.866',60.866))],2))

    def test_retry_only_fills_missing_or_flagged_and_keeps_other_fields(self):
        manual={'video_seconds':1,'battle_time':'','status':'reviewed','student':'Mika'}
        normal={'video_seconds':2,'battle_time':'01:00.900','time_unclear':False}
        stale={'video_seconds':3,'battle_time':'00:59.000','time_unclear':True,
               'skill_mode':'stance_shoot','student':'Mika','notes':'my note'}
        before=dict(stale)
        with patch.object(retry,'visible_clock',return_value=('00:58.966',58.966)) as visible:
            self.assertEqual(retry.retry_battle_clocks('clip.mp4',[manual,normal,stale],
                               {'sample_fps':30},0,4,'ocr'),1)
            visible.assert_called_once()
        self.assertEqual(stale,{**before,'battle_time':'00:58.966',
                               'battle_seconds':58.966,'time_unclear':False})
        self.assertEqual(manual['battle_time'],'')
        self.assertEqual(normal['battle_time'],'01:00.900')

    def test_suspicious_clock_triggers_recheck_without_rounding(self):
        for text in ('02:15.600','02:15.633','02:15.666','00:11.000','00:08.266'):
            self.assertFalse(retry.suspicious_clock({'battle_time':text}),text)
        for text in ('02:27.468','02:44.146','90:50.600',''):
            self.assertTrue(retry.suspicious_clock({'battle_time':text}),text)
        self.assertTrue(retry.suspicious_clock({'battle_time':'02:15.666','_clock_not_from_cast':True}))

    def test_unconfirmed_fallback_stays_flagged(self):
        row={'video_seconds':2,'battle_time':'02:15.666','_clock_not_from_cast':True}
        with patch.object(retry,'visible_clock',return_value=None):
            self.assertEqual(retry.retry_battle_clocks('clip.mp4',[row],{'sample_fps':30},0,4,'ocr'),0)
        self.assertTrue(row['time_unclear'])
        self.assertEqual(row['battle_time'],'02:15.666')

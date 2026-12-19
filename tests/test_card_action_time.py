import unittest
from card_action_time import Signal, queued_release, paused_clock_anchor, release_candidates
from blue_archive_timeline import evidence_entries
from gap_review import references


class CardActionTests(unittest.TestCase):
    def queued(self):
        return [Signal(i/60,54 if i<10 else 148,90 if i<10 else 230,0 if i<14 else None)
                for i in range(22)]

    def test_pause_release_needs_same_card_held_through_resume(self):
        samples=self.queued()
        self.assertEqual(queued_release(samples,14/60,0),10)
        for i in (7,8,9):
            old=samples[i]
            samples[i]=Signal(old.at,old.auto,old.pause_button,1)
        self.assertIsNone(queued_release(samples,14/60,0))
        self.assertIsNone(queued_release(self.queued(),.50,0))

    def test_blue_flash_without_pause_bar_is_not_resume(self):
        samples=[Signal(r.at,r.auto,230,r.held) for r in self.queued()]
        self.assertIsNone(queued_release(samples,14/60,0))

    def test_reading_must_be_a_real_frozen_clock_not_a_calculated_shift(self):
        samples=self.queued()
        readings=[('03:49.400',229.4)]*9+[('03:49.367',229.367)]+[None]*12
        self.assertEqual(paused_clock_anchor(samples,readings,10,229.3),(8,('03:49.400',229.4)))
        self.assertIsNone(paused_clock_anchor(samples,readings,10,228.9))
        self.assertIsNone(paused_clock_anchor(samples,[None]*22,10,229.3))

    def test_normal_play_only_tracks_unique_completed_release(self):
        samples=[Signal(i/60,150,232,0 if i<8 else None) for i in range(15)]
        self.assertEqual(list(release_candidates(samples,10/60,0)),[8])
        self.assertEqual(list(release_candidates(samples,10/60,1)),[])

    def test_viewer_shows_action_without_losing_payment_identity(self):
        row={'video_seconds':1.9,'action_video_seconds':1.9,'confirmation_video_seconds':2.,
             'frame':'paid.jpg','action_frame':'action.jpg',
             'nearby_frames':[{'offset':0,'frame':'paid.jpg','video_seconds':2.}],
             'action_nearby_frames':[{'offset':0,'frame':'action.jpg','video_seconds':1.9}]}
        self.assertEqual(evidence_entries(row)[0][1]['frame'],'action.jpg')
        self.assertEqual(references([row],[],None),[{1.9,2.}])

import unittest
from flash_veto import pause_echo_phase, paused_snapshot_agrees


class PauseMenuEvidenceTest(unittest.TestCase):
    def test_requires_unchanged_balance_and_frozen_timer(self):
        live=[151,151,151]
        paused=[67,67,67]
        digits=[6]*6
        clocks=[28.,27.933,27.833,27.833,27.833,27.833]
        fill=[6.23,6.25,6.29,6.26,6.26,6.26]
        self.assertTrue(paused_snapshot_agrees(live,paused,digits,clocks,fill))
        self.assertFalse(paused_snapshot_agrees(live,paused,[6,6,6,5,5,5],clocks,fill))
        self.assertFalse(paused_snapshot_agrees(live,paused,digits,clocks,fill[:3]+[5.9]*3))
        self.assertFalse(paused_snapshot_agrees(live,paused,digits,clocks[:3]+[27.833,27.700,27.650],fill))
        self.assertFalse(paused_snapshot_agrees(live,live,digits,clocks,fill))

    def test_pause_echo_does_not_merge_separate_slots_or_confirmed_spends(self):
        real=dict(video_seconds=40.100,battle_seconds=60.133,portrait_slot=1,
                  portrait_certain=True,cost_before=7.12)
        echo=dict(video_seconds=40.200,battle_seconds=60.100,portrait_slot=1,
                  portrait_certain=True,cost_before=None)
        self.assertEqual(pause_echo_phase(real,echo),'after')
        self.assertIsNone(pause_echo_phase(real,{**echo,'portrait_slot':2}))
        self.assertIsNone(pause_echo_phase(real,{**echo,'cost_before':5.23}))
        self.assertIsNone(pause_echo_phase(real,{**echo,'battle_seconds':59.8}))
        before={**echo,'video_seconds':39.6,'cost_before':7.10,'battle_seconds':60.133}
        self.assertEqual(pause_echo_phase(real,before),'before')
        self.assertIsNone(pause_echo_phase(real,{**before,'cost_before':9.0}))

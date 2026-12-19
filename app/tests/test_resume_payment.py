from contextlib import ExitStack
import unittest
from unittest.mock import patch

import timeline as t


class ResumePaymentTests(unittest.TestCase):
    def setUp(self):
        self.cfg = t.profile(t.ROOT / "config.json")
        self.cfg['sample_fps']=20  # these timing fixtures use .05-second samples
        self.prior = ((0.90, "dim2", 6.79), (0.95, "dim", 6.79))
        self.first = (1., "release", 6.37)
        self.posts = [self.first, *((1.+i/20, f"post{i}", 5.3) for i in range(1, 7))]
        self.brightness = lambda im: 66 if im.startswith("dim") else 148

    def test_open_probe_only_on_unpause_with_selected_lane_and_real_edge(self):
        with patch.object(t, "resume_control_level", side_effect=self.brightness), \
             patch.object(t, "moving_cancel_strip_slot", side_effect=lambda im, rois: 0 if im.startswith("dim") else None), \
             patch.object(t, "strict_front_fell", return_value=True) as physical:
            self.assertEqual(t.resume_payment_candidate(self.prior[-1], self.first, self.prior, self.cfg), 0)
            with patch.object(t, "resume_control_level", return_value=148):
                self.assertIsNone(t.resume_payment_candidate(self.prior[-1], self.first, self.prior, self.cfg))
            physical.return_value = False
            self.assertIsNone(t.resume_payment_candidate(self.prior[-1], self.first, self.prior, self.cfg))
            physical.return_value = True
            self.assertIsNone(t.resume_payment_candidate(self.prior[-1], (1., "release", 3.), self.prior, self.cfg))

    def verify(self, *, empty="selected", bounce=False, cut=False, digits=(6,6,6)):
        rois = self.cfg["portrait_rois"]
        with ExitStack() as st:
            st.enter_context(patch.object(t, "resume_control_level", side_effect=self.brightness))
            st.enter_context(patch.object(t, "_resume_fill", side_effect=lambda p,c:
                9.97 if p[1].startswith("dim") or (bounce and p[1]=="post5") else 6.21))
            st.enter_context(patch.object(t, "card_preview", side_effect=lambda i,r,l:(i,r)))
            st.enter_context(patch.object(t, "empty_wordmark", side_effect=lambda pair:
                pair[0] in ("post4","post5") and (empty=="both" or (empty=="selected" and pair[1]==rois[0]))))
            st.enter_context(patch.object(t, "crop", return_value=None))
            st.enter_context(patch.object(t, "icon_feature", return_value=(None,None,None)))
            st.enter_context(patch.object(t, "aligned_gray_score", return_value=.98))
            st.enter_context(patch.object(t, "ocr_batch", side_effect=[
                (None, ("01:47",107), ("01:46",106.8 if not cut else 104.)),
                digits]))
            return t.confirm_resume_payment(self.prior[-1], self.posts, self.prior, 0, self.cfg, "tess")

    def test_physical_balance_replaces_quick_color_read_without_moving_timestamp(self):
        before,first,posts,_ = self.verify()
        self.assertEqual((before[2], first[2]), (9.97, 6.21))
        self.assertEqual(first[:2], self.first[:2])
        self.assertEqual(len(posts),len(self.posts))

    def test_no_cast_on_canceled_selection_ambiguous_slot_or_meter_flash(self):
        for kwargs in (dict(empty="none"), dict(empty="both"), dict(bounce=True),
                       dict(cut=True), dict(digits=(8,8,8))):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(self.verify(**kwargs))

    def test_clear_badge_checks_approximate_price_not_exact_delta(self):
        with patch.object(t,"resume_control_level",side_effect=self.brightness), \
             patch.object(t,"review_frames",return_value=["sharp"]), \
             patch.object(t,"moving_cancel_strip_slot",return_value=0), \
             patch.object(t,"_resume_fill",return_value=9.97), \
             patch.object(t,"crop",return_value=None), \
             patch.object(t,"ocr_batch",return_value=[4]):
            self.assertEqual(t.resume_card_price("f",(0.95,"dim",9.97),(1.,"release",6.21),0,
                                                self.cfg,"tess",.9,2.),(4,"sharp"))

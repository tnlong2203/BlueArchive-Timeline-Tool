import unittest

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

import card_labels
import timeline as t
from test_timeline import card


def empty_preview(size=(152,117), brightness=.7):
    canvas=Image.new('RGB',(152,117),'#211625')
    draw=ImageDraw.Draw(canvas)
    draw.polygon([(15,0),(0,104),(7,116),(147,116),(150,0)], fill='#19162e')
    with Image.open(card_labels._WORDMARK) as mask:
        canvas.paste((179,177,186),(26,41),mask.convert('L'))
    draw.rectangle((54,89,72,113),outline='#dce3eb',width=2)
    draw.text((59,94),'3',fill='white')
    return ImageEnhance.Brightness(canvas.filter(ImageFilter.GaussianBlur(.6))).enhance(brightness).resize(size)


def hand_with_empty(cfg,im,slot):
    preview=t.card_preview(im,cfg['portrait_rois'][slot],False)
    x,y,w,h=cfg['portrait_rois'][slot]
    im=im.copy()
    im.paste(empty_preview(preview.size),(max(0,x-round(.34*w)),max(0,y-round(.43*h))))
    return im


class CardLabelsTest(unittest.TestCase):
    def test_empty_wordmark_and_flat_crops_rejected(self):
        from_empty=empty_preview()
        for size,brightness in [((152,117),.7),((100,78),.42),((210,160),1.)]:
            with self.subTest(size=size,brightness=brightness):
                self.assertFalse(card_labels.has_portrait(empty_preview(size,brightness),(from_empty,)))
        blank=Image.new('RGB',(50,47),'#1e1e22')
        self.assertFalse(card_labels.has_portrait(blank,(blank,)))

    def test_colored_and_dim_gray_art_both_remain_labelable(self):
        original=card(36)
        gray=ImageEnhance.Brightness(ImageOps.grayscale(original)).enhance(.38)
        for art in [original,gray]:
            preview=Image.new('RGB',(101,77),'#211625')
            preview.paste(art,(19,19))
            self.assertTrue(card_labels.has_portrait(preview,(art,)))


    def test_quality_prefers_visible_face_over_clipped_selection_flash(self):
        original=card(36)
        flash=ImageEnhance.Brightness(original).enhance(2.9)
        # Both may be labelable; prioritize the version that retains detail.
        self.assertGreater(card_labels.portrait_quality(original),
                           card_labels.portrait_quality(flash))

    def test_gray_review_suggestion_requires_a_clear_shape_lead(self):
        # Fake only the expensive 2-region score; the suggestion margin and
        # source gray check are real. Strong-color art does not use this path.
        assets=[({'student':name},(None,None,shape,0.03))
                for name,shape in [('A',.907),('B',.735),('C',.74),('D',.6),('E',.72),('F',.51)]]
        gray=((None,None,'probe',.004),)
        score=lambda _probe, value: value
        self.assertEqual(card_labels.gray_review_suggestion(gray,assets,score),('A',))
        ambiguous=assets+[({'student':'B'},(None,None,.83,.02))]
        self.assertEqual(card_labels.gray_review_suggestion(gray,ambiguous,score),())
        self.assertEqual(card_labels.gray_review_suggestion(gray,assets[:5],score),())
        color=((None,None,'probe',.09),)
        self.assertEqual(card_labels.gray_review_suggestion(color,assets,score),())

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import timeline as t

ROOT=Path(__file__).resolve().parents[1]
FONT = os.environ.get('BA_TEST_FONT') or ('C:/Windows/Fonts/arial.ttf' if os.name=='nt'
         else '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')


def card(i):
    rng=np.random.default_rng(i)
    arr=rng.integers(18,235,(9,10,3),dtype=np.uint8)
    return Image.fromarray(arr).resize((55,47),Image.Resampling.BICUBIC)


def pointer():
    im=Image.new('RGB',(19,22),'#333c45')
    d=ImageDraw.Draw(im)
    d.polygon([(2,2),(2,19),(7,15),(12,19),(15,16),(11,12),(17,12)], fill='white',outline='black')
    return im


def draw_bar(im,value,cfg):
    d=ImageDraw.Draw(im)
    bx,by,bw,bh=cfg['cost_bar_roi']
    for i,cols in enumerate(np.array_split(np.arange(bw),10)):
        x0,x1=int(cols[0])+3,int(cols[-1])-3
        d.rectangle((bx+x0,by,bx+x1,by+bh-1),fill='#292133')
        amount=min(1,max(0,value-i))
        if amount:
            d.rectangle((bx+x0,by,bx+x0+max(0,round((x1-x0)*amount)),by+bh-1),fill='#00a9ed')


def draw_extended_bar(cfg,value,pitch=25.25,total=11.):
    rgb=np.full((cfg['analysis_size'][1],cfg['analysis_size'][0],3),25,dtype=np.uint8)
    x,y,w,h=cfg['cost_bar_roi']
    for i in range(h):
        for k in range(min(round(total*pitch),rgb.shape[1]-x)):
            if .6<=(k+i*.22)%pitch<=pitch-1.9 and k<value*pitch:
                rgb[y+i,x+k]=(0,167,237)
    return Image.fromarray(rgb)


def fake(im_names, cost, before, cfg):
    im=Image.new('RGB',tuple(cfg['analysis_size']),'#333c45')
    d=ImageDraw.Draw(im)
    timer='02:54.600' if before else '02:54.550'
    f=ImageFont.truetype(FONT,17)
    x,y,*_=cfg['timer_roi']
    d.text((x+1,y+1),timer,font=ImageFont.truetype(FONT,15),fill='white')
    x,y,*_=cfg['cost_digit_roi']
    d.text((x+7,y+1),str(int(cost)),font=f,fill='white')
    for rect,i in zip(cfg['portrait_rois'],im_names):
        im.paste(card(i),(rect[0],rect[1]))
    draw_bar(im,cost,cfg)
    im.paste(pointer(),(610,290))
    return im


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.cfg=t.profile(ROOT/'config.json')

    def test_text_export_aligns_time_cost_and_wide_names_without_extra_lines(self):
        rows=[dict(video_seconds=595.767,battle_time='9:08.100',cost_before=9.4,
                   student='Hina',manual_note='Wait\nnow',cursor_x=2,cursor_y=99),
              dict(video_seconds=607.2,battle_time='10:01.200',cost_before=10.5,
                   student='アル',time_unclear=True,manual_note='Go\tagain'),
              dict(video_seconds=660,battle_time='0:12.013')]
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)/'timeline.txt'
            t.export_text(out,rows,('video_seconds','battle_time','cost_before','student','notes'))
            self.assertEqual(out.read_text(encoding='utf-8'),
                '09:55.767  09:08.100   9.40  Hina  Wait now\n'
                '10:07.200  10:01.200  10.50  アル  Time unclear; Go again\n'
                '11:00.000  00:12.013\n')
            t.export_text(out,rows[:2],('student','cursor'))
            self.assertEqual(out.read_text(encoding='utf-8'),'Hina  (2, 99)\nアル\n')

    def test_text_export_keeps_missing_cells_blank_and_rejects_empty_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)/'timeline.txt'
            t.export_text(out,[{},dict(cost_before=0),{}],('cost_before',))
            self.assertEqual(out.read_text(encoding='utf-8'),'\n0.00\n\n')
            for columns in ((),('invalid',)):
                with self.assertRaises(ValueError):
                    t.export_text(out,[],columns)
            self.assertEqual(out.read_text(encoding='utf-8'),'\n0.00\n\n')

    def test_nine_point_eight_is_not_shrunk_by_empty_meter_padding(self):
        cfg=t.profile(ROOT/'config.json')
        img=draw_extended_bar(cfg,9.85,pitch=25.2)
        for w in (254,271,291):
            padded={**cfg,'cost_bar_roi':[682,565,w,12]}
            with self.subTest(width=w):
                self.assertAlmostEqual(t.read_cost_before(img,padded,'unused',digit=9),9.85,delta=.13)

    def test_fraction_uses_real_slash_spacing_with_ten_in_the_hud(self):
        cfg=t.profile(ROOT/'config.json')
        img=draw_extended_bar(cfg,10.45,pitch=25.2)
        self.assertAlmostEqual(t.read_cost_before(img,cfg,'unused',digit=10),10.45,delta=.13)

    def test_digit_lag_does_not_make_whole_part_roll_over_early(self):
        im=Image.new('RGB',tuple(self.cfg['analysis_size']))
        self.assertEqual(t.confirmed_slash_cost(8.06,7,7.9,im,self.cfg,'unused'),7.99)

    def test_slashes_distinguish_ten_half_extension_and_eleven(self):
        for amount in (10.,10.3,10.5,10.8,11.):
            img=draw_extended_bar(self.cfg,amount)
            with self.subTest(amount=amount),patch.object(t,'ocr',return_value=int(amount)):
                self.assertAlmostEqual(t.read_cost_before(img,self.cfg,'unused',digit=int(amount)),amount,delta=.09)
                if 10.<amount<11.:
                    self.assertGreater(t.bar_estimate(img,self.cfg),10.)
        for cap in (10.5,11):
            pitch=26.
            cfg={**self.cfg,'cost_meter_cap':cap,'cost_bar_roi':[678,563,round(pitch*cap),12]}
            with self.subTest(cap=cap):
                img=draw_extended_bar(cfg,cap,pitch=pitch,total=cap)
                self.assertAlmostEqual(t.read_cost_before(img,cfg,'unused',digit=int(cap)),cap,delta=.07)
                low=draw_extended_bar(cfg,6.5,pitch=pitch,total=cap)
                self.assertAlmostEqual(t.read_cost_before(low,cfg,'unused',digit=6),6.5,delta=.15)

    def test_extra_blue_without_a_tenth_slash_is_not_an_extra_unit(self):
        cfg=self.cfg
        im=draw_extended_bar(cfg,10.)
        x,y,_,h=cfg['cost_bar_roi']
        d=ImageDraw.Draw(im)
        d.rectangle((x+270,y,x+287,y+h-1),fill='#00a9ed')
        self.assertIsNone(t.extended_meter_front(im,cfg,96))
        self.assertEqual(t.read_cost_before(im,cfg,'unused',digit=10),10.)

    def test_card_label_preview_is_wider_without_changing_face_crop(self):
        cfg=self.cfg
        im=fake([1,2,3],5.6,True,cfg)
        for raised in (False,True):
            face=t.card_views(im,cfg['portrait_rois'][0],raised)[0]
            display=t.card_preview(im,cfg['portrait_rois'][0],raised)
            self.assertGreater(display.width,face.width)
            self.assertGreater(display.height,face.height)

    def test_cpu_workers_read_two_crops_at_the_same_time_and_preserve_order(self):
        from threading import Barrier, get_ident
        first=Image.new('L',(5,5),17)
        second=Image.new('L',(5,5),24)
        both=Barrier(2,timeout=4)
        threads=set()
        def read(img,number_only,tess,wide,env):
            threads.add(get_ident())
            self.assertEqual(env['OMP_THREAD_LIMIT'],'1')
            both.wait()
            return img.getpixel((0,0))
        with patch.object(t,'_read_ocr',side_effect=read) as mocked, t.OCRScan(2):
            self.assertEqual(t.ocr_batch([first,second,first],True,'unused'),[17,24,17])
            self.assertEqual(t.ocr(first,True,'unused'),17)
            self.assertEqual(mocked.call_count,2)
        self.assertEqual(len(threads),2)
        self.assertIsNone(t._OCR_SCAN.get())

    def test_ocr_cache_distinguishes_the_reading_mode_and_expires_after_scan(self):
        crop=Image.new('L',(3,3),17)
        with patch.object(t,'_read_ocr',side_effect=[None,'clock','new result']) as read:
            with t.OCRScan(1):
                self.assertIsNone(t.ocr(crop,True,'unused'))
                self.assertIsNone(t.ocr(crop.copy(),True,'unused'))
                self.assertEqual(t.ocr(crop,False,'unused'),'clock')
                self.assertEqual(read.call_count,2)
            with t.OCRScan(1):
                self.assertEqual(t.ocr(crop,True,'unused'),'new result')
        self.assertEqual(read.call_count,3)

    def test_time_parsers(self):
        self.assertEqual(t.timestamp('4:20'),260)
        with self.assertRaises(__import__('argparse').ArgumentTypeError):
            t.timestamp('0:67')
        self.assertEqual(t.parse_timer('02:53.433'),('02:53.433',173.433))
        self.assertEqual(t.parse_timer('00:60.012'),None)
        self.assertEqual(t.parse_timer('2:4'),None)

    def test_notes_only_flag_unclear_cast_time(self):
        clear=t.normalize_timing({'skill':'old label','notes':'Balance estimated from closest undimmed pre-cast frame; pause overlay.','battle_time':'01:22.866','status':'reviewed'})
        self.assertNotIn('skill',clear)
        self.assertEqual(clear['notes'],'')
        earlier=t.normalize_timing({'notes':'portrait left the card queue; cast-frame timer unreadable; before-frame timer shown'})
        self.assertEqual(earlier['notes'],'Time unclear')
        self.assertTrue(earlier['time_unclear'])

    def test_manual_note_is_kept_with_or_without_timing_flag(self):
        self.assertEqual(t.simple_row({'manual_note':'Check shield','time_unclear':False})[-1],'Check shield')
        edited=t.normalize_timing({'manual_note':'Check shield','time_unclear':True,'notes':'legacy diagnostics'})
        self.assertEqual(edited['notes'],'Time unclear; Check shield')
        self.assertEqual(edited['manual_note'],'Check shield')
        self.assertEqual(t.normalize_timing({'notes':'legacy diagnostics'})['notes'],'')

    def test_progress_bar(self):
        img=Image.new('RGB',(1057,596))
        draw_bar(img,5.6,self.cfg)
        self.assertAlmostEqual(t.bar_estimate(img,self.cfg),5.6,delta=.14)
        self.assertIsNone(t.calibrated_cost(2.4,5,10))

    def test_cost_front_recovers_strong_meter_when_digit_lags_or_is_absent(self):
        visible=fake([1,2,3],4.35,True,self.cfg)
        with patch.object(t,'white_cost_digit',return_value=4):
            value=t.read_cost_before(visible,self.cfg,'unused',digit=3,raw=4.37)
        self.assertAlmostEqual(value,4.35,delta=.25)
        no_digit=t.read_cost_before(visible,self.cfg,'unused',digit=None,raw=4.37)
        self.assertAlmostEqual(no_digit,4.35,delta=.25)
        black=Image.new('RGB',visible.size)
        self.assertIsNone(t.read_cost_before(black,self.cfg,'unused',digit=None))
        blue=Image.new('RGB',visible.size,'#00a9ed')
        self.assertIsNone(t.read_cost_before(blue,self.cfg,'unused',digit=None))
        self.assertEqual(t.read_cost_before(black,self.cfg,'unused',digit=0),0)

    def test_red_review_does_not_require_notes_or_reject_zero_fields(self):
        ready=dict(video_seconds=0,battle_time='03:00.000',cost_before=0,student='Fixture',
                   cursor_x=0,cursor_y=0,portrait_slot=0,portrait_certain=True)
        self.assertEqual(t.missing_row_fields(ready),[])
        self.assertEqual(t.missing_row_fields({**ready,'portrait_certain':False,'track_cursor':False,'cursor_x':None}),[])
        self.assertEqual(t.missing_row_fields({**ready,'cost_before':None,'cursor_y':None}),['Cost','Cursor'])

    def test_six_frame_window_excludes_cast_and_other_cost_drops(self):
        first=(1.0,'cast',2.0)
        before=(.95,'pre1',5.5)
        pre=[(.8,'pre4',5.4),(.85,'pre3',5.45),(.90,'pre2',5.5),before]
        post=[first,(1.05,'post1',2.05),(1.10,'post2',2.1),(1.15,'post3',2.15),(1.20,'post4',2.2)]
        a,b=t.adjacent_frames(before,first,post,pre,self.cfg)
        self.assertEqual([f[1] for f in a],['pre1','pre2','pre3'])
        self.assertEqual([f[1] for f in b],['post1','post2','post3'])
        self.assertEqual(t.adjacent_frames(before,first,post[:2]+[(1.10,'next cast',.6)],pre,self.cfg)[1],post[1:2])

    def test_retry_cursor_requires_stationary_pointer_on_both_sides(self):
        with patch.object(t,'locate_cursor',side_effect=lambda im,*args:im):
            self.assertEqual(t.retry_cursor([(123,100),None],[(122,101)],self.cfg,object()),(123,100))
            self.assertIsNone(t.retry_cursor([(123,100)],[(210,180)],self.cfg,object()))
            self.assertIsNone(t.retry_cursor([(123,100)],[None],self.cfg,object()))

    def test_recovery_reads_precast_cost_not_deducted_postcast_cost(self):
        img=fake([1,2,3],5.6,True,self.cfg)
        prior=[(.95,img,5.6),(.90,img,5.55),(.85,img,5.55)]
        first=(1,img,2.6)
        post=[(1.05,img,2.65),(1.10,img,2.7),(1.15,img,2.75)]
        with patch.object(t,'ocr',return_value=('02:54.550',174.55)), \
             patch.object(t,'read_cost_before',side_effect=[5.55,5.53]) as read:
            self.assertEqual(t.retry_pre_cost(prior,post,first,self.cfg,'unused',5,None),5.55)
            self.assertEqual(read.call_count,2)
            self.assertEqual([call.kwargs['raw'] for call in read.call_args_list],[5.55,5.55])
        with patch.object(t,'read_cost_before',side_effect=[5.55,4.80]):
            self.assertIsNone(t.retry_pre_cost(prior,post,first,self.cfg,'unused',5,None))

    def test_retry_card_uses_clearer_precast_portrait_without_guessing(self):
        pre=[(.95,'obscured',5.6),(.90,'clear2',5.55),(.85,'clear3',5.5)]
        post=[(1.05,'after1',2.6),(1.10,'after2',2.65),(1.15,'after3',2.7)]
        def recover(im,after,*args):
            if im=='obscured':
                return None,'casting card not distinguishable'
            return 1,'portrait left the card queue'
        with patch.object(t,'locate_card',side_effect=recover):
            self.assertEqual(t.retry_card(pre,post,self.cfg,'unused',None,False),(1,True,pre[1]))
        def conflict(im,after,*args):
            if im=='clear2':
                return 1,'portrait left the card queue'
            if im=='clear3':
                return 2,'portrait left the card queue'
            return None,'casting card not distinguishable'
        with patch.object(t,'locate_card',side_effect=conflict):
            self.assertEqual(t.retry_card(pre,post,self.cfg,'unused',None,False),(None,False,pre[0]))

    def test_scan_retries_saved_precast_cost_before_export(self):
        high=Image.new('RGB',tuple(self.cfg['analysis_size']),(50,90,130))
        low=Image.new('RGB',high.size,(15,20,25))
        clip=[(i*.05,high if i<5 else low) for i in range(12)]
        cfg={**self.cfg,'track_cursor':False}
        row=dict(student='Fixture',video_seconds=.25,battle_time='01:05.000',
                 cost_before=None,track_cursor=False,time_unclear=False)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(t,'read_frames',return_value=iter(clip)), \
             patch.object(t,'resolve_video',return_value='fake.mp4'), \
             patch.object(t,'executable',return_value='tesseract'), \
             patch.object(t,'bar_estimate',side_effect=lambda im,c:5.6 if im is high else 2.6), \
             patch.object(t,'build_event',return_value=dict(row)), \
             patch.object(t,'read_saved_cost',return_value=5.61) as retry:
            rows=t.analyze('fake.mp4',cfg,Path(tmp),defer_table=True)
            self.assertEqual(rows[0]['cost_before'],5.61)
            self.assertEqual(rows[0]['status'],'candidate')
            self.assertEqual(retry.call_args.args[0],Path(tmp)/rows[0]['before_frame'])
            self.assertTrue(retry.call_args.args[0].is_file())

    def test_white_digit_retry_requires_two_independent_masks_to_agree(self):
        img=Image.new('RGB',(20,20),(200,200,200))
        with patch.object(t,'ocr',side_effect=[6,9,9]) as read:
            self.assertEqual(t.white_cost_digit(img,'unused'),9)
            self.assertEqual(read.call_count,3)
        with patch.object(t,'ocr',side_effect=[6,9,8]):
            self.assertIsNone(t.white_cost_digit(img,'unused'))

    def test_cost_uses_corrected_white_digit_only_if_bar_agrees(self):
        img=Image.new('RGB',tuple(self.cfg['analysis_size']))
        with patch.object(t,'meter_front',side_effect=[9.44,9.40]), \
             patch.object(t,'white_cost_digit',return_value=9):
            self.assertEqual(t.read_cost_before(img,self.cfg,'unused',digit=8,raw=10),9.4)
        with patch.object(t,'meter_front',side_effect=[9.44,9.40,None,None]), \
             patch.object(t,'white_cost_digit',return_value=7):
            self.assertIsNone(t.read_cost_before(img,self.cfg,'unused',digit=8,raw=10))

    def test_gray_card_reuses_name_across_brightness_and_vertical_shift(self):
        from PIL import ImageOps,ImageEnhance
        import numpy as np
        source=np.random.default_rng(22).integers(20,235,(56,48,3),dtype=np.uint8)
        art=Image.fromarray(source).filter(__import__('PIL.ImageFilter',fromlist=['GaussianBlur']).GaussianBlur(1.))
        dim=Image.new('L',art.size,55)
        dim.paste(ImageEnhance.Brightness(ImageOps.grayscale(art)).enhance(.55),(4,17))
        rank=t.portrait_ranking([t.icon_feature(dim)],[({'student':'Known gray card'},t.icon_feature(art))])
        self.assertEqual(t.portrait_decision(rank,self.cfg),('Known gray card',()))

    def test_similar_gray_portrait_does_not_inherit_first_label(self):
        import numpy as np
        zero=np.zeros((15,10),dtype=np.float32)
        gray=np.zeros((56,48),dtype=np.float32)
        a=(zero,zero,gray,0.)
        b=(zero,zero,gray,.02)
        with patch.object(t,'aligned_gray_score',return_value=.921):
            ranking=t.portrait_ranking([a],[({'student':'Different student'},b)])
            self.assertEqual(t.portrait_decision(ranking,self.cfg),('',()))

    def test_partly_grey_shifted_card_reuses_label_in_both_directions(self):
        from PIL import ImageEnhance,ImageFilter
        def face(seed):
            plate=Image.fromarray(np.random.default_rng(seed).integers(0,255,(56,48),dtype=np.uint8))
            lum=np.asarray(plate.filter(ImageFilter.GaussianBlur(1.3)),dtype=float)
            rgb=np.stack((lum*1.10+70,lum*.80+9,lum*.95+32),axis=-1)
            return Image.fromarray(np.clip(rgb,0,255).astype(np.uint8))
        heads=[face(114),face(953)]
        lighter=t.icon_feature(heads[0])
        other=t.icon_feature(heads[1])
        faded=ImageEnhance.Brightness(ImageEnhance.Color(heads[0]).enhance(.34)).enhance(.61)
        moved=Image.new('RGB',heads[0].size,(49,48,49))
        moved.paste(faded,(4,16))
        dim=t.icon_feature(moved)
        # These portraits are not strictly gray; the old monochrome-only
        # gate missed this partially desaturated state.
        self.assertGreater(dim[3],.023)
        self.assertTrue(t.gray_bridge(lighter,dim))
        for query,reference in ((dim,lighter),(lighter,dim)):
            labels=[({'student':'Different student'},other),({'student':'Known student'},reference)]
            rank=t.portrait_ranking([query],labels)
            self.assertEqual(t.portrait_decision(rank,self.cfg),('Known student',()))
        # Conflicting registrations of the same art must still be reviewed.
        rank=t.portrait_ranking([dim],[({'student':n},lighter) for n in ('Name 1','Name 2')])
        self.assertEqual(t.portrait_decision(rank,self.cfg),('',('Name 1','Name 2')))

    def test_one_matching_grey_face_patch_is_not_a_confirmed_name(self):
        from PIL import ImageEnhance,ImageFilter,ImageOps
        def face(seed):
            plate=Image.fromarray(np.random.default_rng(seed).integers(0,255,(56,48),dtype=np.uint8))
            lum=np.asarray(plate.filter(ImageFilter.GaussianBlur(1.3)),dtype=float)
            rgb=np.stack((lum*1.10+70,lum*.80+9,lum*.95+32),axis=-1)
            return Image.fromarray(np.clip(rgb,0,255).astype(np.uint8))
        a,b=face(114),face(953)
        mixed=ImageOps.grayscale(a).convert('RGB')
        mixed.paste(ImageOps.grayscale(b.crop((0,27,48,56))),(0,27))
        moved=Image.new('RGB',a.size,(44,44,44))
        moved.paste(ImageEnhance.Brightness(mixed).enhance(.60),(4,16))
        features=[t.icon_feature(moved)]
        templates=[({'student':'First'},t.icon_feature(a)),({'student':'Second'},t.icon_feature(b))]
        self.assertEqual(t.portrait_decision(t.portrait_ranking(features,templates),self.cfg),('',()))
        # If there is a borderline coherent pair, suggest instead of
        # interrupting the timeline with another naming popup.
        with patch.object(t,'aligned_gray_score',return_value=.932):
            rank=t.portrait_ranking(features,templates[:1])
        self.assertEqual(t.portrait_decision(rank,self.cfg),('',('First',)))

    def test_grayscale_single_center_score_cannot_bypass_pair_validation(self):
        from PIL import ImageOps
        known=t.icon_feature(ImageOps.grayscale(fake([1,2,3],3.2,False,self.cfg).crop((714,497,769,544))))
        templates=[({'student':'A'},known)]
        self.assertGreater(t.icon_similarity(known,known,allow_gray=False),.90)
        with patch.object(t,'aligned_gray_score',return_value=.90):
            rank=t.portrait_ranking([known],templates)
        self.assertEqual(t.portrait_decision(rank,self.cfg),('',('A',)))

    def test_fast_card_requires_repeat_badge_agreement_on_same_greyed_portrait(self):
        from PIL import ImageOps
        frame=ImageOps.grayscale(fake([1,2,3],2.6,False,self.cfg)).convert('RGB')
        with patch.object(t,'ocr',side_effect=[3,4,2,3,4,2]):
            self.assertEqual(t.quick_cast_slot(frame,[frame,frame],self.cfg,'unused',2.94),0)
        with patch.object(t,'ocr',side_effect=[3,4,2,2,3,4]):
            self.assertIsNone(t.quick_cast_slot(frame,[frame,frame],self.cfg,'unused',2.94))

    def test_cursor_scale_and_blank(self):
        p=pointer()
        im=Image.new('RGB',(1057,596),'#333c45'); im.paste(p,(610,290))
        self.cfg['output_size']=[2560,1440]
        self.cfg['cursor']['hotspot']=[2,2]
        self.assertEqual(t.locate_cursor(im,self.cfg,t.edges(p)),
                         (t.scale_pixel(612,1057,2560),t.scale_pixel(292,596,1440)))
        self.assertIsNone(t.locate_cursor(Image.new('RGB',(1057,596)),self.cfg,t.edges(p)))

    def test_saved_cursor_template_searches_lower_screen_and_uses_pixel_endpoints(self):
        self.cfg['cursor']['edge_search_roi']=[0,0,1057,465]  # Original shipped profile.
        self.cfg['cursor']['hotspot']=[2,2]
        model=t.make_cursor_template(pointer(),(2,2))
        frame=Image.new('RGB',(1057,596),'#333c45')
        frame.paste(pointer(),(987,533))
        self.assertEqual(t.locate_cursor(frame,self.cfg,model),
                         (t.scale_pixel(989,1057,1920),t.scale_pixel(535,596,1080)))
        self.assertIsNone(t.locate_cursor(Image.new('RGB',frame.size),self.cfg,model))
        self.assertEqual(t.scale_pixel(0,1057,1920),0)
        self.assertEqual(t.scale_pixel(1056,1057,1920),1919)
        self.assertEqual(t.scale_pixel(595,596,1080),1079)

    def test_portrait_suggestions_never_autofill_ambiguous_variants(self):
        self.assertEqual(t.portrait_decision([('Aru (Dress)',.78),('Aru',.74)],self.cfg),
                         ('',('Aru (Dress)','Aru')))
        self.assertEqual(t.portrait_decision([('Aru',.92),('Aru (Dress)',.75)],self.cfg),('Aru',()))
        self.assertEqual(t.portrait_decision([('Aru (Dress)',.67),('Yakumo',.57)],self.cfg),('',()))
        self.assertEqual(t.portrait_decision([('Hoshino',.62),('Aru',.45)],self.cfg),('',('Hoshino',)))

    def test_persisting_raised_card_does_not_override_observed_departure(self):
        cfg=self.cfg
        pre=fake([1,2,3],5.6,True,cfg)
        post=fake([3,1,4],2.6,False,cfg)
        x,y,w,h=cfg['portrait_rois'][2]
        pen=ImageDraw.Draw(pre)
        pen.line((x+round(w*.30),y-round(h*.87),x+round(w*.90),y-round(h*.87)),fill='white',width=2)
        pen.rectangle((x,y+round(h*.77),x+w-1,y+round(h*.95)),fill='#cf172a')
        self.assertEqual(t.raised_card(pre,cfg['portrait_rois']),2)
        self.assertIsNone(t.raised_card(post,cfg['portrait_rois']))
        # The lifted portrait moved to a different slot; card 2 truly left.
        with patch.object(t,'ocr',side_effect=[('02:54.550',174.55),('02:54.600',174.6),5,2]):
            event=t.build_event((.95,pre,5.6),(1.,post,2.6),
                                [(1.,post,2.6),(1.05,post,2.6)],cfg,'unused',[],None)
        self.assertEqual(t.display_card(event),'2')
        self.assertEqual(event['student'],'')
        self.assertEqual(t.display_card({'portrait_slot':2,'portrait_certain':False}),'')
        self.assertEqual(t.display_card(t.normalize_timing({'status':'reviewed','card_slot':2})),'2')

    def test_sustained_cost_drop_creates_row_but_card_animation_alone_does_not(self):
        cfg=self.cfg
        clock=('02:54.550',174.55)
        def event(before,after,bars,digits,costs=None):
            posts=[(1.+i*.05,after,bar) for i,bar in enumerate(bars)]
            def read(_im,_cfg,_tess,digit=None,raw=None):
                return raw
            readings=patch.object(t,'read_cost_before',side_effect=costs or read)
            with patch.object(t,'ocr_batch',side_effect=[[clock,clock],digits,[None]*15]),readings:
                return t.build_event((.95,before,5.6),posts[0],posts,cfg,'unused',[],None)

        before=fake([1,2,3],5.6,True,cfg)
        departed=fake([1,3,4],2.6,False,cfg)
        shuffled=fake([2,3,1],2.6,False,cfg)
        self.assertEqual(t.cast_card_departure(before,[departed,departed],cfg),1)
        self.assertIsNone(t.cast_card_departure(before,[departed],cfg))
        self.assertIsNone(t.cast_card_departure(before,[shuffled,shuffled],cfg))
        self.assertIsNone(t.cast_card_departure(before,[departed,shuffled,shuffled],cfg))
        self.assertIsNone(event(before,departed,[5.6,5.6],[5,5]))  # Card only.
        self.assertIsNone(event(before,departed,[2.6,5.6],[5,2]))  # One-frame HUD dip.
        self.assertIsNone(event(before,departed,[2.6,2.6],[5,5],[5.6,5.6]))  # Visual meter contradicts raw proxy.
        unknown=event(before,shuffled,[2.6,2.6],[5,2])
        self.assertEqual(unknown['student'],'')
        self.assertIsNone(unknown['portrait_slot'])
        self.assertFalse(unknown['portrait_certain'])
        self.assertEqual(t.display_card(unknown),'')
        self.assertEqual(t.display_card(event(before,departed,[2.6,2.6],[5,2])),'2')

    def test_sustained_cost_drop_without_clock_digit_or_identified_card_keeps_incomplete_row(self):
        cfg=self.cfg
        before=fake([1,2,3],5.6,True,cfg)
        after=fake([1,2,3],2.6,False,cfg)
        posts=[(1.,after,2.6),(1.05,after,2.6),(1.10,after,2.65)]
        def unreadable(imgs,*args):
            return [None]*len(imgs)
        with patch.object(t,'ocr_batch',side_effect=unreadable),patch.object(t,'ocr',return_value=None), \
             patch.object(t,'read_cost_before',return_value=None):
            event=t.build_event((.95,before,5.6),posts[0],posts,cfg,'unused',[],None)
        self.assertEqual(event['battle_time'],'')
        self.assertIsNone(event['battle_seconds'])
        self.assertIsNone(event['cost_before'])
        self.assertTrue(event['time_unclear'])
        self.assertEqual(event['student'],'')
        self.assertIsNone(event['portrait_slot'])
        self.assertEqual(event['status'],'review')

    def test_fast_card_hint_requires_it_to_actually_leave(self):
        cfg=self.cfg
        before=fake([1,2,3],5.6,True,cfg)
        # An earlier cast is still changing card 2. Card 1 alone starts out
        # recognizable here and then genuinely leaves over the next samples.
        early=fake([1,4,3],2.6,False,cfg)
        late=fake([5,4,3],2.6,False,cfg)
        self.assertEqual(t.cast_card_departure(before,[early,early,late,late],cfg,slot=0),0)
        self.assertIsNone(t.cast_card_departure(before,[early,early,late,late],cfg,slot=1))
        self.assertIsNone(t.cast_card_departure(before,[early,early,early,early],cfg,slot=0))
        self.assertIsNone(t.cast_card_departure(before,[early,early,late,late],cfg))

    def test_card_departure_uses_clear_early_pair_before_hud_flash(self):
        cfg=self.cfg
        before=fake([1,2,3],5.6,True,cfg)
        clear=fake([1,3,4],2.6,False,cfg)
        obscured=fake([4,5,3],0,False,cfg)
        posts=[(1.,clear,2.6),(1.05,clear,2.6),(1.10,obscured,0),(1.15,obscured,0)]
        self.assertIsNone(t.cast_card_departure(before,[p[1] for p in posts],cfg))
        self.assertEqual(t.recover_cast_card(before,posts,[],cfg),1)
        # The same old portrait clearly returning means the early loss was
        # temporary. A paid cast row can still exist, but should not get this name.
        self.assertIsNone(t.recover_cast_card(before,posts+[(1.20,before,2.6)],[],cfg))
        self.assertIsNone(t.recover_cast_card(before,[posts[0],*posts[2:]],[],cfg))

        clock=('02:54.550',174.55)
        def read(_im,_cfg,_tess,digit=None,raw=None):
            return raw
        with patch.object(t,'ocr_batch',side_effect=[[clock,clock],[5,2],[None]*6]), \
             patch.object(t,'read_cost_before',side_effect=read):
            row=t.build_event((.95,before,5.6),posts[0],posts,cfg,'unused',[],None)
        self.assertEqual(row['video_seconds'],1.)
        self.assertEqual(row['portrait_slot'],1)
        self.assertTrue(row['portrait_certain'])

    def test_ambiguous_hand_can_use_a_repeatably_raised_card_that_then_disappears(self):
        cfg=self.cfg
        old=fake([1,2,3],5.6,True,cfg)
        prior=old.copy()
        obscured=fake([4,5,3],2.6,False,cfg)
        posts=[(1.,obscured,2.6),(1.05,obscured,2.6)]
        pre=[(.95,old,5.6),(.9,prior,5.6)]
        with patch.object(t,'raised_card',side_effect=lambda img,rois:0 if img is old or img is prior else None):
            self.assertIsNone(t.recover_cast_card(old,posts,pre[:1],cfg))
            self.assertEqual(t.recover_cast_card(old,posts,pre,cfg),0)
            self.assertIsNone(t.recover_cast_card(old,posts+[(1.10,old,2.6)],pre,cfg))
            # If no other old card survives, this is more likely a scene/HUD cut.
            lost=fake([4,5,6],2.6,False,cfg)
            self.assertIsNone(t.recover_cast_card(old,[(1.,lost,2.6),(1.05,lost,2.6)],pre,cfg))

    def test_scan_late_portrait_departure_changes_only_the_name_evidence(self):
        cfg={**self.cfg,'sample_fps':20,'track_cursor':False}
        before=fake([1,2,3],5.6,True,cfg)
        held=fake([1,2,3],2.6,False,cfg)
        departed=fake([4,2,3],2.6,False,cfg)
        images=[before]*4+[held]*5+[departed]*6
        clock=('02:54.550',174.55)
        def ocr_batch(imgs,numeric,_):
            if not numeric:
                return [clock]*len(imgs)
            return [5,2] if len(imgs)==2 else [None]*len(imgs)
        def read(_im,_cfg,_tess,digit=None,raw=None):
            return raw
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(t,'resolve_video',return_value='fake.mp4'), \
             patch.object(t,'read_frames',return_value=iter((i*.05,im) for i,im in enumerate(images))), \
             patch.object(t,'bar_estimate',side_effect=lambda im,c:5.6 if im is before else 2.6), \
             patch.object(t,'executable',return_value='unused'), \
             patch.object(t,'ocr_batch',side_effect=ocr_batch), \
             patch.object(t,'read_cost_before',side_effect=read):
            rows=t.analyze('fake.mp4',cfg,Path(temp),defer_table=True)
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertEqual(row['video_seconds'],.2)
        self.assertEqual(row['cost_before'],5.6)
        self.assertEqual(t.display_card(row),'1')
        self.assertEqual([p['offset'] for p in row['departure_frames']],[4,5,6])

    def test_card_departure_before_spend_needs_stability_and_can_not_be_reused(self):
        cfg={**self.cfg,'sample_fps':20}
        old=fake([1,2,3],5.6,True,cfg)
        gone=fake([1,4,3],5.6,True,cfg)
        high=[(.05,old,5.6),(.10,old,5.6),(.15,gone,5.6),(.20,gone,5.6)]
        post=[(.25,gone,3.6),(.30,gone,3.6),(.35,gone,3.6)]
        found=t.card_departed_before_drop(high[-1],post[0],post,high,cfg)
        self.assertEqual(found[:2],(1,high[1]))
        self.assertEqual(found[2],high)
        # The portrait returned: it wasn't a persistent departure.
        self.assertIsNone(t.card_departed_before_drop(high[-1],post[0],
                          post[:2]+[(.35,old,3.6)],high,cfg))
        # Same visual change but the earlier expenditure already owns it.
        self.assertIsNone(t.card_departed_before_drop(high[-1],post[0],post,high,cfg,.0))
        # A stale prior look cannot substitute for the current pre-spend hand.
        self.assertIsNone(t.recover_cast_from_prior_view(high[-1],post,high,cfg))

    def test_early_visual_departure_only_creates_identity_after_cost_spend(self):
        cfg={**self.cfg,'sample_fps':20,'track_cursor':False}
        old=fake([1,2,3],5.6,True,cfg)
        gone=fake([1,4,3],5.6,True,cfg)
        paid=fake([1,4,3],3.6,False,cfg)
        paid_again=fake([1,4,3],1.6,False,cfg)
        clock=('02:54.550',174.55)
        def read(_im,_cfg,_tess,digit=None,raw=None):
            return raw
        def scan(path,levels):
            # Start on the old card, then remove it while cost is still high.
            frames=[old]*3+[gone]*2+levels
            cfg['min_cast_spacing_seconds']=.10
            def bar(im,c):
                return 1.6 if im is paid_again else 3.6 if im is paid else 5.6
            with patch.object(t,'resolve_video',return_value='fake.mp4'), \
                 patch.object(t,'read_frames',return_value=iter((i*.05,im) for i,im in enumerate(frames))), \
                 patch.object(t,'bar_estimate',side_effect=bar), \
                 patch.object(t,'executable',return_value='unused'), \
                 patch.object(t,'ocr_batch',side_effect=lambda imgs,number,_: [None if number else clock]*len(imgs)), \
                 patch.object(t,'read_cost_before',side_effect=read):
                return t.analyze('fake.mp4',cfg,path,defer_table=True)
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            self.assertEqual(scan(folder/'no_spend',[gone]*12),[])
            rows=scan(folder/'two_spends',[paid]*5+[paid_again]*9)
            self.assertEqual([r['video_seconds'] for r in rows],[.25,.50])
            self.assertEqual([r['portrait_slot'] for r in rows],[1,None])
            first,second=rows
            self.assertEqual([r['video_seconds'] for r in first['early_card_frames']],[0,.05,.10,.15,.20])
            self.assertTrue(all((folder/'two_spends'/r['frame']).is_file() for r in first['early_card_frames']))
            self.assertNotIn('early_card_frames',second)

    def test_reject_unverified_bar_artifact_without_card_turnover(self):
        a=fake([1,2,3],5.6,True,self.cfg)
        b=fake([1,2,3],4.6,False,self.cfg)
        clock=('02:54.550',174.55)
        with patch.object(t,'ocr',side_effect=[clock,clock,5,6]):
            event=t.build_event((.9,a,5.6),(1,b,4.6),[(1,b,4.6)],self.cfg,'unused',[],None)
        self.assertIsNone(event)

    @unittest.skipUnless(shutil.which('tesseract') and shutil.which('ffmpeg') and Path(FONT).exists(),
                         'needs ffmpeg, tesseract and a font')
    def test_real_cli_on_generated_local_clip(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            prior=fake([1,2,3],5.6,True,self.cfg)
            post=fake([1,3,4],2.6,False,self.cfg)
            prior.save(root/'before.png')
            for i in range(30):
                (prior if i<14 else post).save(root/f'frame{i:03}.png')
            subprocess.run([shutil.which('ffmpeg'),'-hide_banner','-loglevel','error','-y','-framerate','20',
                            '-i',str(root/'frame%03d.png'),'-vf','pad=1058:596:0:0','-c:v','libx264','-crf','15',
                            '-pix_fmt','yuv420p','-threads','1',str(root/'sample.mp4')],check=True)
            c=json.loads((ROOT/'config.json').read_text())
            c['viewport']=[0,0,1057/1058,1]
            (root/'config.json').write_text(json.dumps(c))
            cmd=[sys.executable,str(ROOT/'timeline.py'),'--config',str(root/'config.json')]
            def run(*args):
                r=subprocess.run([*cmd,*map(str,args)],capture_output=True,text=True)
                self.assertEqual(r.returncode,0,r.stdout+r.stderr)
                return r.stdout
            run('register',root/'before.png','--slot','2','--student','Fixture student')
            run('cursor',root/'before.png','--box',610,290,19,22,'--hotspot',2,2)
            run('analyze',root/'sample.mp4','--out',root/'result')
            result=root/'result'
            rows=json.loads((result/'timeline.json').read_text())
            self.assertEqual(len(rows),1,rows)
            r=rows[0]
            self.assertEqual(r['student'],'Fixture student')
            self.assertEqual(t.display_card(r),'2')
            self.assertNotIn('skill',r)
            self.assertEqual(r['battle_time'],'02:54.550')
            self.assertAlmostEqual(r['video_seconds'],.70,delta=.05)
            self.assertAlmostEqual(r['cost_before'],5.6,delta=.25)
            self.assertAlmostEqual(r['cursor_x'],round(612*1920/1057),delta=4)
            self.assertAlmostEqual(r['cursor_y'],round(292*1080/596),delta=4)
            self.assertTrue((result/r['before_frame']).exists())
            self.assertTrue((result/'review.html').exists())
            with (result/'timeline.csv').open(encoding='utf-8-sig') as file:
                reader=csv.DictReader(file)
                self.assertEqual(reader.fieldnames,['Video time','Battle time','Cost before cast','Student','Cursor','Notes'])
                output=list(reader)
                self.assertEqual(len(output),1)
                self.assertRegex(output[0]['Cursor'],r'^\(\d+, \d+\)$')


if __name__=='__main__':
    unittest.main()

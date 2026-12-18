"""Image artifact, chat persistence, file export and ComfyUI job ownership checks."""
import io
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image
from orion import images, comfyui, config, store, control
from orion.tools.images import save_image

class ImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        p=patch.object(config,'DATA',self.root); p.start(); self.addCleanup(p.stop)
        output=io.BytesIO(); Image.new('RGB',(32,20),'orange').save(output,format='PNG')
        self.raw=output.getvalue()

    def test_upload_normalizes_and_rejects_bad_content(self):
        artifact=images.save(self.raw,'../../picture.png')
        self.assertEqual(artifact['name'],'picture.png')
        self.assertEqual(Image.open(images.path(artifact['id'])).size,(32,20))
        for raw in (b'not image', b'<svg></svg>'):
            with self.assertRaises(ValueError): images.save(raw)
        with self.assertRaises(ValueError): images.path('../private')

    def test_attachment_count_and_context_budget(self):
        ids=[images.save(self.raw)['id'] for _ in range(5)]
        with self.assertRaises(ValueError): images.validate_ids(ids)
        result=images.attach_context([{'role':'user','content':'a','image_ids':ids[:3]},
                                     {'role':'user','content':'b','image_ids':ids[3:]}])
        self.assertEqual(sum(len(r.get('images',[])) for r in result),4)
        self.assertTrue(all('image_ids' not in r for r in result))
        self.assertIsInstance(result[-1]['images'][0],bytes)

    def test_image_message_is_queued_with_instruction(self):
        from orion.brain import Brain
        brain=Brain.__new__(Brain)
        brain._control_lock=threading.RLock(); brain._generation=3; brain.q=queue.Queue()
        ident=images.save(self.raw)['id']
        brain.ask('Use this as a reference','text',[ident])
        kind,payload,source,generation=brain.q.get_nowait()
        self.assertEqual(payload,{'text':'Use this as a reference','images':[ident]})
        self.assertEqual(generation,3)

    def test_chat_images_persist_and_legacy_rows_migrate(self):
        with patch.object(store,'DB_PATH',self.root/'chat.db'):
            store.init()
            store.add_chat('user','plain')
            ident=images.save(self.raw)['id']
            store.add_chat('user','reference',[ident])
            store.init()
            rows=store.recent_chat()
            self.assertEqual(rows[-2]['images'],[])
            self.assertEqual(rows[-1]['images'],[ident])

    def test_save_never_overwrites_and_checks_destination(self):
        from orion.tools import workspace
        ident=images.save(self.raw)['id']
        with patch.object(workspace,'root',return_value=self.root):
            result=save_image(Mock(),ident,'assets/test.png')
            self.assertTrue(Path(result['saved']).is_file())
            with self.assertRaisesRegex(RuntimeError,'already exists'): save_image(Mock(),ident,'assets/test.png')
            with self.assertRaises(RuntimeError): save_image(Mock(),ident,'asset.exe')
            with self.assertRaises(RuntimeError): save_image(Mock(),ident,str(self.root.parent/'outside.png'))

    def test_flux_matches_installed_base_workflow(self):
        graph=comfyui.workflow('test',512,768,42)
        self.assertEqual(graph['1']['inputs']['unet_name'],'flux-2-klein-base-4b.safetensors')
        self.assertEqual(graph['9']['inputs']['steps'],20)
        self.assertEqual(graph['6']['inputs']['cfg'],5.0)
        edited=comfyui.workflow('edit',512,768,42,'reference.png')
        self.assertEqual(edited['11']['inputs']['latent_image'],['16',0])
        self.assertEqual(edited['11']['inputs']['sigmas'],['17',1])

    def artifact(self, im):
        out=io.BytesIO(); im.save(out,format='PNG')
        return images.save(out.getvalue())['id']

    def test_reference_edit_conditions_both_branches(self):
        graph=comfyui.workflow('edit',512,768,42,'reference.png',editing=True)
        self.assertEqual(graph['17']['class_type'],'ReferenceLatent')
        self.assertEqual(graph['18']['class_type'],'ReferenceLatent')
        self.assertEqual(graph['6']['inputs']['positive'],['17',0])
        self.assertEqual(graph['6']['inputs']['negative'],['18',0])
        self.assertEqual(graph['11']['inputs']['latent_image'],['10',0])
        self.assertEqual(graph['15']['inputs']['crop'],'disabled')

    def test_recolor_preserves_original_and_unselected_pixels(self):
        from orion import imageedit
        original=self.artifact(Image.new('RGB',(32,20),'gray'))
        before=images.path(original).read_bytes()
        mask=Image.new('L',(32,20));mask.paste(255,(8,5,24,15))
        generated=self.artifact(Image.new('RGB',(32,20),'blue'))
        with patch.object(comfyui,'generate',return_value={'id':generated}) as generator:
            result=imageedit.edit(Mock(),original,'Make the suit blue','recolor',self.artifact(mask),'blue')
        generator.assert_called_once()
        self.assertTrue(generator.call_args.kwargs['editing'])
        self.assertIn('in blue',generator.call_args.args[1])
        self.assertIn('fabric weave',generator.call_args.args[1])
        with Image.open(images.path(result['id'])) as im:
            self.assertEqual(im.getpixel((0,0)),(128,128,128,255))
            self.assertEqual(im.getpixel((16,10)),(0,0,255,255))
            self.assertEqual(im.size,(32,20))
        self.assertEqual(images.path(original).read_bytes(),before)

    def test_cutout_retains_subject_and_existing_alpha(self):
        from orion import imageedit
        original=self.artifact(Image.new('RGBA',(32,20),(30,60,90,128)))
        mask=Image.new('L',(32,20));mask.paste(255,(8,5,24,15))
        result=imageedit.edit(Mock(),original,'Remove background','cutout',self.artifact(mask))
        with Image.open(images.path(result['id'])) as im:
            self.assertEqual(im.getpixel((16,10)),(30,60,90,128))
            self.assertEqual(im.getpixel((0,0)),(30,60,90,0))

    def test_bad_selections_fail_before_generation(self):
        from orion import imageedit
        original=self.artifact(Image.new('RGB',(32,20),'gray'))
        for mask in (Image.new('L',(16,16),255), Image.new('L',(32,20)), Image.new('RGB',(32,20),'red')):
            with patch.object(comfyui,'generate') as generate:
                with self.assertRaises(ValueError):
                    imageedit.edit(Mock(),original,'edit','generative',self.artifact(mask))
                generate.assert_not_called()
        for mode in ('recolor','cutout'):
            with self.assertRaisesRegex(ValueError,'Select area'): imageedit.edit(Mock(),original,'edit',mode)

    def test_masked_generation_restores_protected_pixels(self):
        from orion import imageedit
        original=self.artifact(Image.new('RGB',(32,20),'red'))
        replacement=self.artifact(Image.new('RGB',(64,64),'blue'))
        mask=Image.new('L',(32,20));mask.paste(255,(8,5,24,15))
        with patch.object(comfyui,'generate',return_value={'id':replacement}) as generate:
            result=imageedit.edit(Mock(),original,'Change selected area','generative',self.artifact(mask))
        self.assertTrue(generate.call_args.kwargs['editing'])
        with Image.open(images.path(result['id'])) as im:
            self.assertEqual(im.getpixel((0,0)),(255,0,0,255))
            self.assertEqual(im.getpixel((16,10)),(0,0,255,255))

    def test_edit_cancelled_before_work(self):
        from orion import imageedit
        ctx=Mock();ctx.check.side_effect=control.Cancelled()
        with patch.object(comfyui,'generate') as generate:
            with self.assertRaises(control.Cancelled): imageedit.edit(ctx,'invalid','edit')
            generate.assert_not_called()

    def test_edit_followup_resolves_selection_and_missing_color(self):
        from orion import imageedit
        photo=self.artifact(Image.new('RGB',(32,20),'gray'))
        mask=self.artifact(Image.new('L',(32,20),255))
        messages=[{'role':'user','content':f'Use this [Image selection: source image_id={photo}; mask_id={mask}.]',
                   'image_ids':[photo,mask]}, {'role':'user','content':'Change the suit to navy blue.'}]
        args=imageedit.prepare({'image_id':photo,'instruction':'Change suit color','mode':'recolor'},messages)
        self.assertEqual(args['mask_id'],mask)
        self.assertEqual(args['color'],'navy')
        imageedit.validate(**args)

    def test_mask_legend_colors_are_not_edit_instructions(self):
        from orion import imageedit
        photo,mask='a'*32,'b'*32
        message={'role':'user','content':f'Change suit to blue [Image selection: source image_id={photo}; mask_id={mask}. White=selected, black=protected.]','image_ids':[photo,mask]}
        args=imageedit.prepare({'image_id':photo,'instruction':'Blue suit','mode':'recolor'},[message])
        self.assertEqual(args['color'],'blue');self.assertEqual(args['mode'],'recolor')

    def test_multiple_colors_keep_full_instruction_and_mask(self):
        from orion import imageedit
        args=imageedit.prepare({'image_id':'a'*32,'mask_id':'b'*32,'instruction':'Black suit with gold lapels',
                                'mode':'recolor','color':''},[{'role':'user','content':'Use black with gold lapels'}])
        self.assertEqual(args['mode'],'generative')
        self.assertIn('gold lapels',args['instruction'])
        self.assertEqual(args['mask_id'],'b'*32)

    def test_old_color_does_not_turn_single_color_change_into_palette(self):
        from orion import imageedit
        args=imageedit.prepare({'image_id':'a'*32,'mask_id':'b'*32,'instruction':'Change black suit to blue',
                                'mode':'recolor'},[{'role':'user','content':'Change the black suit to blue'}])
        self.assertEqual(args['color'],'blue');self.assertEqual(args['mode'],'recolor')

    def test_new_photo_cannot_inherit_old_mask(self):
        from orion import imageedit
        previous={'image_id':'a'*32,'mask_id':'b'*32,'color':'blue'}
        args=imageedit.prepare({'instruction':'Change suit','mode':'recolor','mask_id':'b'*32},
                               [{'role':'user','content':'Change this to red','image_ids':['c'*32]}],previous)
        self.assertEqual(args['image_id'],'c'*32)
        self.assertFalse(args.get('mask_id'))

    def test_short_followup_keeps_pending_brief(self):
        from orion import imageedit
        previous={'image_id':'a'*32,'mask_id':'b'*32,'color':'navy','instruction':'Recolor suit only'}
        args=imageedit.prepare({'instruction':'use this','mode':'recolor'},
                               [{'role':'user','content':'Use this'}],previous)
        self.assertEqual(args['image_id'],'a'*32);self.assertEqual(args['mask_id'],'b'*32)
        self.assertEqual(args['color'],'navy');self.assertEqual(args['instruction'],'Recolor suit only')

    def test_missing_color_blocked_before_background_task(self):
        from scripts.test_reliability import ReliabilityTests
        from orion import brain
        from orion.tools import TOOLS
        from orion.tools.images import edit_image
        from orion.tools import load_all
        load_all()
        photo=self.artifact(Image.new('RGB',(32,20),'gray'))
        mask=self.artifact(Image.new('L',(32,20),255))
        instance=ReliabilityTests().bare_brain('Change the suit color')
        with patch.object(brain,'task_begin') as start:
            result=instance._run_tool('edit_image',{'image_id':photo,'mask_id':mask,'mode':'recolor','instruction':'Change suit color'})
        start.assert_not_called()
        self.assertIn('No action taken',result)
        self.assertIn('color argument',result)

    def test_cancel_targets_only_owned_prompt(self):
        api=Mock()
        api.get.return_value.json.return_value={'queue_running':[[0,'someone-else']], 'queue_pending':[]}
        comfyui.cancel_prompt(api,'owned-id')
        self.assertEqual(api.post.call_args_list[0].kwargs['json'],{'delete':['owned-id']})
        self.assertEqual(api.post.call_args_list[1].kwargs['json'],{'prompt_id':'owned-id'})

    def test_idle_cleanup_never_interrupts_busy_jobs(self):
        with patch.object(comfyui,'client') as factory:
            api=factory.return_value.__enter__.return_value
            api.get.return_value.json.return_value={'queue_running':[[0,'other']], 'queue_pending':[]}
            comfyui.release_idle()
            api.post.assert_not_called()
            api.get.return_value.json.return_value={'queue_running':[], 'queue_pending':[]}
            comfyui.release_idle()
            api.post.assert_called_once_with('/free',json={'unload_models':True,'free_memory':True})

    def test_cancelled_generation_does_not_submit(self):
        token=control.Token(); token.cancel()
        with control.use(token), patch.object(comfyui,'ensure'), patch.object(comfyui,'client') as factory:
            with self.assertRaises(control.Cancelled): comfyui.generate(Mock(),'test',256,256)
        factory.return_value.__enter__.return_value.post.assert_not_called()


def run_checks():
    result=unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ImageTests).run(result)
    if not result.wasSuccessful(): raise AssertionError('\n'.join(d for _,d in result.failures+result.errors))
    return f'{result.testsRun} image workflow checks passed'

if __name__=='__main__': print(run_checks())

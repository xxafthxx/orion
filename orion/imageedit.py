"""Selection-based editing; pixels outside the selection come from the original artifact."""
import io
from PIL import Image, ImageColor, ImageChops
from . import images, comfyui


def selection(mask_id, size):
    with Image.open(images.path(mask_id)) as im:
        if im.size != size: raise ValueError('Selection must match the source image size. Select the area again.')
        r, g, b = im.convert('RGB').split()
        if ImageChops.difference(r, g).getbbox() or ImageChops.difference(r, b).getbbox():
            raise ValueError('Use a grayscale selection mask from Select area, not a second photo.')
        mask = r.copy()
    if not mask.getbbox(): raise ValueError('The selection is empty. Paint the area first.')
    return mask



def prepare(args, messages=(), previous=None):
    """Resolve only an unambiguous source/selection and validate before a background job exists."""
    import re
    args = dict(args)
    previous = previous or {}
    users = [m for m in messages if m.get('role') == 'user'][-20:]
    latest = users[-1].get('content', '') if users else ''
    pair = re.compile(r'source image_id=([a-f0-9]{32}); mask_id=([a-f0-9]{32})')
    latest_pair = pair.search(latest)
    attached = users[-1].get('image_ids', []) if users else []
    if latest_pair and all(i in attached for i in latest_pair.groups()):
        args.update(image_id=latest_pair[1], mask_id=latest_pair[2])
    elif len(attached) == 1:
        args['image_id'] = attached[0]
    elif len(attached) > 1 and not args.get('image_id'):
        raise ValueError('Which attached photo should I edit? No image job started.')
    args['image_id'] = args.get('image_id') or previous.get('image_id', '')
    same = args['image_id'] == previous.get('image_id')
    if not same and args.get('mask_id') == previous.get('mask_id'):
        args.pop('mask_id', None)
    if not args.get('mask_id'):
        for message in reversed(users):
            match = pair.search(message.get('content', ''))
            if match and match[1] == args['image_id'] and all(i in message.get('image_ids', []) for i in match.groups()):
                args['mask_id'] = match[2]; break
        if not args.get('mask_id') and same:
            args['mask_id'] = previous.get('mask_id', '')
    if not args.get('instruction') or args.get('instruction', '').strip().rstrip('.!').lower() in ('use this', 'do it', 'try again'):
        args['instruction'] = previous.get('instruction', '') if same else ''
    # User's latest color instruction overrides an older tool proposal. Only a single unambiguous
    # supported name is extracted; a palette remains a full instruction for reference generation.
    names = sorted(ImageColor.colormap, key=len, reverse=True)
    pattern = r'#[0-9a-fA-F]{6}\b|\b(?:' + '|'.join(names) + r')\b'
    def colors(text):
        text = re.sub(r'\bnavy blue\b', 'navy', text, flags=re.I)
        return list(dict.fromkeys(re.findall(pattern, text.lower())))
    current_text = re.sub(r'\[Image selection:[^\]]*\]', '', latest)
    destination = re.search(r'\b(?:change|recolor|turn)\b.*?\bto\s+(.+)', current_text, re.I)
    current = colors(destination[1] if destination else current_text)
    instruction = args.get('instruction', '')
    requested = current or colors(args.get('color', '') or instruction)
    if not requested and same and not args.get('color'):
        requested = colors(previous.get('color', '') or previous.get('instruction', ''))
    mode = args.get('mode', 'generative')
    if mode == 'recolor':
        if len(requested) > 1 and args.get('mask_id'):
            args['mode'] = 'generative'
            args['instruction'] = instruction + '\nRequested palette/details: ' + (current_text if current else args.get('color') or instruction)
            args['color'] = ''
        elif len(requested) == 1:
            args['color'] = requested[0]
            if current: args['instruction'] = instruction + '\nLatest user color instruction: ' + current_text
        elif same and previous.get('color') and not args.get('color'):
            args['color'] = previous['color']
    return args


def validate(image_id, instruction, mode='generative', mask_id='', color=''):
    if mode not in ('generative', 'recolor', 'cutout'): raise ValueError('Unknown image editing mode.')
    if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 5000:
        raise ValueError('Provide editing instructions of 1–5000 characters.')
    with Image.open(images.path(image_id)) as im:
        size = im.size
    if mask_id: selection(mask_id, size)
    if mode in ('recolor', 'cutout') and not mask_id:
        raise ValueError('No edit started. Click Select area and paint the suit, or the subject to KEEP for cutout. Automatic subject selection is not available; do not claim to have identified it.')
    if mode == 'recolor':
        try: rgb = ImageColor.getrgb(color.strip())
        except (ValueError, TypeError):
            raise ValueError('No edit started: recolor requires color="navy" or another single color/#RRGGBB. Put the chosen value in the color argument, not only in instruction. For black with gold accents use generative mode with the full instruction and mask; do not retry an empty color.')
        if len(rgb) != 3: raise ValueError('Use an opaque single color.')


def edit(ctx, image_id, instruction, mode='generative', mask_id='', color=''):
    ctx.check()
    validate(image_id, instruction, mode, mask_id, color)
    with Image.open(images.path(image_id)) as im:
        source = im.convert('RGBA')
    mask = selection(mask_id, source.size) if mask_id else None
    if mode in ('recolor', 'cutout') and mask is None:
        raise ValueError('Use Select area on the photo first. For background removal select the subject to keep.')
    if mode == 'cutout':
        ctx.stage('removing background', 'Keeping the selected subject with transparency')
        result = source.copy()
        result.putalpha(ImageChops.multiply(source.getchannel('A'), mask))
    else:
        ctx.stage('editing reference', 'FLUX reference editing; protected pixels restored after generation')
        scale = min(1, 768 / max(source.size))
        width, height = [max(256, min(1024, round(d * scale / 64) * 64)) for d in source.size]
        if mode == 'recolor':
            instruction += (' Re-render the selected clothing/object in ' + color.strip() +
                            '. Preserve the original material, fabric weave, seams, folds, highlights and shadows. '
                            'Make it look naturally photographed in that color, not painted over. '
                            'Keep the garment shape, pose and fit unchanged unless explicitly requested.')
        prompt = ('Edit this reference photo. ' + instruction.strip() +
                  ' Preserve all details not requested to change, including face, pose, framing and background.')
        generated = comfyui.generate(ctx, prompt, width, height, image_id, editing=True)
        ctx.check()
        with Image.open(images.path(generated['id'])) as im:
            changed = im.convert('RGBA').resize(source.size, Image.Resampling.LANCZOS)
        changed.putalpha(source.getchannel('A'))
        result = Image.composite(changed, source, mask) if mask else changed
    ctx.check()
    buffer = io.BytesIO(); result.save(buffer, format='PNG')
    artifact = images.save(buffer.getvalue(), 'Edited image', kind='edited')
    return {**artifact, 'source_image_id': image_id, 'mask_id': mask_id, 'edit_mode': mode,
            'preservation': ('Selected subject RGB retained; background alpha removed.' if mode == 'cutout' else
                             'Pixels outside the selection preserved exactly.' if mask else
                             'Generative edit: identity and unrequested details are not guaranteed unchanged.')}

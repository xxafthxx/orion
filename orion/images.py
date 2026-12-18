"""Validated local image artifacts, addressed by opaque IDs rather than client-supplied paths."""
import io
import json
import re
import uuid
import warnings
from pathlib import Path
from PIL import Image, ImageOps
from . import config

MAX_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 24_000_000
ID = re.compile(r'^[a-f0-9]{32}$')


def path(image_id):
    if not isinstance(image_id, str) or not ID.fullmatch(image_id):
        raise ValueError('Invalid image ID.')
    root = (config.DATA / 'images').resolve()
    p = root / (image_id + '.png')
    if not p.resolve().is_relative_to(root) or not p.is_file():
        raise ValueError('Image not found.')
    return p


def info(image_id):
    p = path(image_id)
    meta = json.loads(p.with_suffix('.json').read_text(encoding='utf-8'))
    return {**meta, 'id': image_id, 'url': f'/api/images/{image_id}', 'path': str(p)}


def save(raw, name='image', kind='upload'):
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError('Image must be at most 12 MB.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as source:
                if source.format not in ('PNG', 'JPEG', 'WEBP') or source.width * source.height > MAX_PIXELS:
                    raise ValueError('Use PNG, JPEG or WebP, at most 24 megapixels.')
                source.load()
                im = ImageOps.exif_transpose(source).convert('RGBA' if 'A' in source.getbands() else 'RGB')
                im.thumbnail((2048, 2048))
    except Exception as exc:
        raise ValueError('Cannot decode image. Use PNG, JPEG or WebP, at most 24 megapixels.') from exc
    root = config.DATA / 'images'
    root.mkdir(parents=True, exist_ok=True)
    ident = uuid.uuid4().hex
    p = root / (ident + '.png')
    im.save(p, format='PNG')
    meta = {'name': str(name).replace('\\', '/').split('/')[-1][:100], 'kind': kind,
            'width': im.width, 'height': im.height}
    p.with_suffix('.json').write_text(json.dumps(meta), encoding='utf-8')
    return info(ident)


def validate_ids(ids):
    if not isinstance(ids, list) or len(ids) > 4:
        raise ValueError('Attach up to four images per message.')
    return [info(i) for i in ids]


def attach_context(messages):
    # Keep IDs in conversation state; load at most the newest four images for inference.
    chosen, left = {}, 4
    for index in range(len(messages)-1, -1, -1):
        ids = messages[index].get('image_ids', [])
        if ids and left:
            chosen[index] = ids[:left]
            left -= len(chosen[index])
    result = []
    for index, message in enumerate(messages):
        row = {k:v for k,v in message.items() if k != 'image_ids'}
        if index in chosen:
            row['images'] = [path(i).read_bytes() for i in chosen[index]]
        result.append(row)
    return result

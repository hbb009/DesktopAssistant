"""Display categories and browser-readable file formats."""
from pathlib import Path


def formats(mapping):
    return {ext: mime for mime, extensions in mapping.items() for ext in extensions.split()}


AUDIO = formats({
    'audio/mpeg': 'mp3 mp2', 'audio/mp4': 'm4a m4b', 'audio/aac': 'aac',
    'audio/wav': 'wav wave', 'audio/ogg': 'ogg oga opus', 'audio/flac': 'flac',
    'audio/webm': 'weba', 'audio/aiff': 'aif aiff', 'audio/midi': 'mid midi',
    'audio/x-ms-wma': 'wma', 'audio/amr': 'amr', 'audio/ape': 'ape',
})
VIDEO = formats({
    'video/mp4': 'mp4 m4v', 'video/webm': 'webm', 'video/quicktime': 'mov',
    'video/ogg': 'ogv', 'video/x-matroska': 'mkv', 'video/x-msvideo': 'avi',
    'video/mpeg': 'mpg mpeg vob', 'video/mp2t': 'ts mts m2ts',
    'video/x-ms-wmv': 'wmv', 'video/x-flv': 'flv', 'video/3gpp': '3gp 3g2',
})
IMAGES = set('jpg jpeg jfif png apng gif bmp dib webp svg svgz ico tiff tif heic heif avif raw cr2 cr3 nef arw dng psd jxl'.split())
TEXT = set('txt md markdown log csv tsv json jsonl ndjson xml yaml yml toml ini cfg sql srt vtt html htm css js py sh bat ps1'.split())
DOCUMENTS = set('txt md markdown pdf doc docx docm ppt pptx pptm odt odp rtf pages keynote key epub mobi srt vtt'.split())
CATEGORIES = ('music', 'image', 'video', 'document', 'data')


def extension(name):
    return Path(name).suffix.lower().lstrip('.')


def category(kind, name, mime):
    if kind == 'text':
        return 'document'
    ext = extension(name)
    if mime.startswith('image/') or ext in IMAGES:
        return 'image'
    if ext in AUDIO:
        return 'music'
    if ext in VIDEO:
        return 'video'
    return 'document' if ext in DOCUMENTS else 'data'


def preview_type(kind, name, mime):
    if kind == 'text':
        return 'note'
    ext = extension(name)
    if mime in ('image/png','image/jpeg','image/gif','image/webp'):
        return mime
    if ext in ('bmp', 'avif', 'ico'):
        return {'bmp':'image/bmp', 'avif':'image/avif', 'ico':'image/x-icon'}[ext]
    if ext == 'pdf':
        return 'application/pdf'
    if ext in TEXT:
        return 'plain'
    return AUDIO.get(ext) or VIDEO.get(ext) or ''

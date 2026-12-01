"""One Ollama vision request per image so each prompt belongs to one file."""
import base64
import io
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from utils.ollama_auto import fetch_json

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
DOCUMENT_EXTENSIONS = {'.txt', '.md', '.markdown', '.docx', '.pdf'}
LANGUAGES = ('中英双语', '中文', '英文')


def encode_image(path):
    with Image.open(path) as source:
        # The first frame represents animated GIF and multipage TIFF inputs.
        source.thumbnail((2048, 2048), Image.Resampling.LANCZOS if hasattr(Image, 'Resampling') else Image.LANCZOS)
        image = ImageOps.exif_transpose(source).convert('RGBA')
        canvas = Image.new('RGB', image.size, 'white')
        canvas.paste(image, mask=image.getchannel('A'))
        output = io.BytesIO()
        canvas.save(output, 'JPEG', quality=93, subsampling=0)
    return base64.b64encode(output.getvalue()).decode('ascii')


def generate_prompts(paths, instruction, language, config, client, token, emit):
    token.check()
    capabilities = fetch_json(config.base_url, '/api/show', {'model': config.model}).get('capabilities')
    if isinstance(capabilities, list) and 'vision' not in capabilities:
        raise ValueError(f'当前模型 {config.model} 不支持图片输入。请在 Ollama 配置中选择视觉模型，再点发送。')
    system = (
        '根据收到的图片，写出能复现其画面的图像生成提示词，覆盖可见的主体、动作、环境、'
        '构图、光线、色彩、材质与风格。不确定的细节不要编造。只输出可以直接复制的提示词。'
        '输出语言优先遵从用户在本条消息中的明确要求，否则使用界面选择的语言：'
        + language + '。双语时分别列出中文和 English，描述同一幅画面。'
    )
    for index, path in enumerate(paths, 1):
        token.check()
        name = Path(path).name
        emit(('progress', path, f'正在反推 {index}/{len(paths)} · {name}'))
        try:
            image = encode_image(path)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            emit(('error', path, f'{name}：无法读取图片（{exc}）'))
            continue
        request = {'model':config.model, 'stream':True, 'messages':[
            {'role':'system','content':system},
            {'role':'user','content':instruction or '请根据这张图片生成提示词。','images':[image]}],
            'options':{'num_ctx':config.num_ctx,'num_predict':config.num_predict,'temperature':0.2}}
        if capabilities and 'thinking' in capabilities:
            request['think'] = False
        with tempfile.TemporaryDirectory(prefix='ollama-image-') as attempt:
            result = client.generate(request, Path(attempt), token).strip()
        token.check()
        if not result:
            raise ValueError(f'{name}：模型返回了空提示词，请重新发送。')
        emit(('done', path, name + '\n\n' + result))

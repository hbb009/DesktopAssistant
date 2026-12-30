"""Local Qwen speech-to-text worker. Keep heavy imports out of the Qt process."""
import json
import sys
import traceback
from pathlib import Path


OMNI = "Qwen2.5-Omni-3B"
QWEN_MODELS = (OMNI,)
SAMPLE_RATE = 16000


def weights_ready(directory):
    directory = Path(directory)
    try:
        if not (directory / "config.json").is_file():
            return False
        if (directory / "model.safetensors").is_file():
            return True
        index = json.loads((directory / "model.safetensors.index.json").read_text("utf-8"))
        shards = set(index["weight_map"].values())
        return bool(shards) and all((directory / shard).is_file() for shard in shards)
    except (OSError, KeyError, ValueError):
        return False


def read_audio(meta):
    import numpy as np

    if "file" in meta:
        import av

        pieces = []
        with av.open(meta["file"]) as source:
            resampler = av.AudioResampler(format="fltp", layout="mono", rate=SAMPLE_RATE)
            for frame in source.decode(audio=0):
                frame.pts = None
                pieces.extend(item.to_ndarray().ravel() for item in resampler.resample(frame))
            pieces.extend(item.to_ndarray().ravel() for item in resampler.resample(None))
        samples = np.concatenate(pieces) if pieces else np.empty(0, dtype=np.float32)
    else:
        samples = np.load(meta["npy"], allow_pickle=False).astype(np.float32, copy=False).ravel()
        original_rate = int(meta["samplerate"])
        if original_rate != SAMPLE_RATE:
            import librosa
            samples = librosa.resample(samples, orig_sr=original_rate, target_sr=SAMPLE_RATE)
    if len(samples) < SAMPLE_RATE * 0.3:
        raise ValueError("音频太短，没有识别到有效语音。")
    return samples


def omni_chunks(audio):
    """Bound each generation, preferring a quiet 50-ms frame near the boundary."""
    import numpy as np

    window = SAMPLE_RATE // 20
    limit = 30 * SAMPLE_RATE
    while len(audio) > limit:
        start = limit - 3 * SAMPLE_RATE
        frames = audio[start:limit].reshape(-1, window)
        cut = start + int(np.argmin(np.mean(frames ** 2, axis=1))) * window + window // 2
        yield audio[:cut]
        audio = audio[cut:]
    yield audio


def transcribe_omni(directory, audio, language, device, dtype):
    from transformers import Qwen2_5OmniProcessor, Qwen2_5OmniThinkerForConditionalGeneration

    processor = Qwen2_5OmniProcessor.from_pretrained(directory, local_files_only=True)
    model = Qwen2_5OmniThinkerForConditionalGeneration.from_pretrained(
        directory, dtype=dtype, device_map=device, local_files_only=True,
    ).eval()
    instruction = "逐字转写录音中的语音，只输出原文，保留原语言、人名、数字和否定词。无语音时输出空文本。"
    if language == "zh":
        instruction += "中文使用简体字和中文标点。"
    elif language == "en":
        instruction = "Transcribe the English speech verbatim with punctuation. Output only the transcript."
    messages = [
        {"role": "system", "content": [{"type": "text", "text": "You are a speech recognition model."}]},
        {"role": "user", "content": [{"type": "text", "text": instruction}, {"type": "audio"}]},
    ]
    prompt = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    parts = []
    for chunk in omni_chunks(audio):
        if not chunk.any():
            continue
        inputs = processor(text=prompt, audio=[chunk], return_tensors="pt", padding=True).to(device, dtype)
        output = model.generate(
            **inputs, do_sample=False, max_new_tokens=1024,
            eos_token_id=processor.tokenizer.convert_tokens_to_ids("<|im_end|>"),
            tokenizer=processor.tokenizer, stop_strings=["\nHuman:"],
        )
        generated = output[:, inputs.input_ids.shape[1]:]
        text = processor.batch_decode(generated, skip_special_tokens=True)[0].removesuffix("\nHuman:").strip()
        if text:
            parts.append(text)
    return "\n".join(parts)


def run(meta):
    import torch

    directory = meta["model_dir"]
    if not weights_ready(directory):
        raise FileNotFoundError(f"未找到完整的模型权重：{directory}")
    device, dtype = "cpu", torch.float32
    if torch.cuda.is_available():
        device = "cuda:0"
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    language = meta.get("language")
    with torch.inference_mode():
        if meta["model_size"] == OMNI:
            text = transcribe_omni(directory, read_audio(meta), language, device, dtype)
        else:
            raise ValueError(f"未知语音模型：{meta['model_size']}")
    if language in (None, "", "zh"):
        try:
            from zhconv import convert
        except ImportError:
            pass
        else:
            text = convert(text, "zh-cn")
    return text


def main(meta_path):
    meta = json.loads(Path(meta_path).read_text("utf-8"))
    try:
        Path(meta["out"]).write_text(run(meta), encoding="utf-8")
        return 0
    except Exception:
        Path(meta["err"]).write_text(traceback.format_exc(), encoding="utf-8")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))

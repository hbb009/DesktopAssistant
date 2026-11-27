"""GPU worker for the reader. Each response is a JSON line followed by PCM bytes."""
import json
import os
import sys


STYLE = "请用清晰自然的普通话朗读，咬字清楚。旁白平稳，对白随原文情绪变化，在标点处自然停顿。只朗读原文。"


def reply(pipe, metadata, pcm=b""):
    pipe.write((json.dumps(metadata, ensure_ascii=True) + "\n").encode("ascii"))
    pipe.write(pcm)
    pipe.flush()


def main(directory):
    # Third-party libraries sometimes print to stdout. Reserve the original pipe for audio.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as pipe:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        try:
            import numpy as np
            import torch
            from qwen_tts import Qwen3TTSModel

            gpu = next((i for i in range(torch.cuda.device_count())
                        if "3090" in torch.cuda.get_device_name(i)), None)
            if gpu is None:
                raise RuntimeError("当前 CUDA 环境中找不到 RTX 3090")
            model = Qwen3TTSModel.from_pretrained(
                directory, device_map=f"cuda:{gpu}", dtype=torch.bfloat16,
                attn_implementation="sdpa", local_files_only=True,
            )
            reply(pipe, {"device": torch.cuda.get_device_name(gpu)})
            for line in sys.stdin.buffer:
                request = json.loads(line)
                text = request["text"]
                with torch.inference_mode():
                    wavs, rate = model.generate_custom_voice(
                        text=text, language="Chinese", speaker=request["voice"], instruct=STYLE,
                        max_new_tokens=max(192, len(text) * 12),
                    )
                pcm = (np.clip(wavs[0], -1, 1) * 32767).astype("<i2").tobytes()
                if not pcm:
                    raise RuntimeError("朗读模型返回了空音频")
                reply(pipe, {"bytes": len(pcm), "rate": int(rate)}, pcm)
        except Exception as exc:
            reply(pipe, {"error": str(exc) or type(exc).__name__})
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))

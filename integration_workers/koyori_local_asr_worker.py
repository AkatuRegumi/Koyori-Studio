"""Offline SenseVoice worker for Koyori's managed audio pipe."""

import argparse
import json
import os
from pathlib import Path
import re
import sys

if __package__:
    from .koyori_local_voice_worker import _install_soundfile_audio
else:
    from koyori_local_voice_worker import _install_soundfile_audio


_EMOTION = re.compile(r"<\|(HAPPY|SAD|ANGRY|NEUTRAL|SURPRISED)\|>")
_MARKER = re.compile(r"<\|[^|]*\|>")
_RICH_MARKERS = str.maketrans("", "", "😊😔😡😰🤢😮🎼👏😀😭🤧😷❓")


def _parse_sensevoice_output(raw_text, postprocess):
    emotion = _EMOTION.search(raw_text)
    # Keep the utterance separate from FunASR's event/emotion decoration.
    text = _MARKER.sub("", postprocess(raw_text)).translate(_RICH_MARKERS).strip()
    return text, emotion.group(1).lower() if emotion else ""


def _serve(model_dir, protocol):
    model = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if request["op"] == "shutdown":
                return
            if request["op"] not in {"transcribe", "warmup"}:
                raise ValueError("Unknown audio worker operation")
            if model is None:
                if not model_dir.is_dir():
                    raise ValueError("SenseVoice requires an existing local model directory")
                import soundfile
                import torch
                import torchaudio
                from funasr import AutoModel
                from funasr.utils.postprocess_utils import rich_transcription_postprocess

                _install_soundfile_audio(torchaudio, torch, soundfile)
                model = AutoModel(model=str(model_dir), device="cpu", disable_update=True)
            reply = {"ok": True}
            if request["op"] == "transcribe":
                results = model.generate(input=request["wav_path"], cache={}, language=request["language"],
                                         use_itn=True, batch_size_s=60)
                raw = results[0]["text"] if results else ""
                text, emotion = _parse_sensevoice_output(raw, rich_transcription_postprocess)
                reply.update(text=text, emotion_hint=emotion)
        except Exception as exc:
            reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(reply, ensure_ascii=False), file=protocol, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=("sensevoice",), required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    sys.stdin.reconfigure(encoding="utf-8")
    with open(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as protocol:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr
        _serve(args.model_dir.resolve(), protocol)
        protocol.flush()
    # Skip multi-second PyTorch/FunASR teardown once protocol output is flushed.
    os._exit(0)


if __name__ == "__main__":
    main()

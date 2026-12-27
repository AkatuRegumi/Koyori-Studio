"""One local voice engine, owned by the caller through a JSON-lines pipe."""

import argparse
from contextlib import nullcontext
from importlib.util import find_spec, module_from_spec
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryFile, mkstemp


_LANGUAGE_LABELS = {
    "auto": "多语种混合", "auto_yue": "多语种混合(粤语)",
    "zh_en": "中英混合", "ja_en": "日英混合",
    "zh": "中文", "ja": "日文", "en": "英文", "ko": "韩文", "yue": "粤语",
}
_END_OF_PROMPT = "<|endofprompt|>"
_JAPANESE_CAPABLE_LABELS = frozenset({"多语种混合", "多语种混合(粤语)", "日文", "日英混合"})
_KOYORI_LATIN = re.compile(r"\bkoyori\b", re.IGNORECASE)


def _language(value):
    return _LANGUAGE_LABELS.get(value.strip().lower(), value)


def _pronounce_text(text, text_lang):
    if _language(text_lang) in _JAPANESE_CAPABLE_LABELS:
        return _KOYORI_LATIN.sub("コヨリ", text)
    return text


def _cosyvoice_call(request):
    text = _pronounce_text(request["text"], request["text_lang"])
    prompt = request["prompt_text"]
    reference = request["ref_audio_path"]
    if prompt.strip() and _language(request["text_lang"]) == _language(request["prompt_lang"]):
        if _END_OF_PROMPT not in prompt:
            prompt = "You are a helpful assistant." + _END_OF_PROMPT + prompt
        return "inference_zero_shot", (text, prompt, reference)
    if _END_OF_PROMPT not in text:
        text = _END_OF_PROMPT + text
    return "inference_cross_lingual", (text, reference)


def _install_soundfile_audio(torchaudio, torch, soundfile):
    def load(uri, frame_offset=0, num_frames=-1, normalize=True, channels_first=True, **kwargs):
        samples, rate = soundfile.read(uri, start=frame_offset, frames=num_frames, dtype="float32", always_2d=True)
        return torch.from_numpy(samples.T if channels_first else samples), rate

    def save(uri, src, sample_rate, channels_first=True, **kwargs):
        samples = src.detach().cpu().numpy()
        soundfile.write(uri, samples.T if channels_first else samples, sample_rate, subtype="PCM_16")

    torchaudio.load = load
    torchaudio.save = save


def _prepare_gpt_sovits_reference(path_str, soundfile, cache):
    # GPT-SoVITS v5 CFM conditions on the last ~5 s of reference audio; trailing
    # recording silence collapses synthesis amplitude to near-zero.
    source = Path(path_str)
    stat = source.stat()
    key = (str(source), stat.st_mtime_ns, stat.st_size)
    if key in cache:
        return cache[key]
    samples, rate = soundfile.read(str(source), dtype="float32")
    mono = samples.mean(axis=1) if getattr(samples, "ndim", 1) == 2 else samples
    total = len(mono)
    min_len = int(rate * 3.2)
    if total < min_len:
        return path_str
    peak = float(abs(mono).max())
    if peak <= 0.0:
        return path_str
    hop = max(1, int(rate * 0.1))
    frame_rms = [float((mono[idx : idx + hop] ** 2).mean() ** 0.5) for idx in range(0, total, hop)]
    max_rms = max(frame_rms)
    active = [idx for idx, rms in enumerate(frame_rms) if rms >= max(0.006, max_rms * 0.25)]
    if not active:
        return path_str
    pad = int(rate * 0.15)
    start = max(0, active[0] * hop - pad)
    end = min(total, (active[-1] + 1) * hop + pad)
    if end - start < min_len:
        missing = min_len - (end - start)
        start = max(0, start - missing // 2)
        end = min(total, start + min_len)
        start = max(0, end - min_len)
    max_len = int(rate * 9.5)
    if end - start > max_len:
        end = start + max_len
    trimmed = mono[start:end]
    if peak < 0.65:
        trimmed = trimmed * (0.85 / peak)
    fd, temp_name = mkstemp(prefix="koyori_ref_", suffix=".wav")
    os.close(fd)
    try:
        soundfile.write(temp_name, trimmed, rate, subtype="PCM_16")
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
    cache[key] = temp_name
    return temp_name


def _gpt_sovits(repo, model_dir, soundfile, ref_cache):
    sys.path.insert(0, str(repo / "GPT_SoVITS"))
    weights = model_dir or repo / "GPT_SoVITS" / "pretrained_models"
    gpt, sovits = weights / "s1v3.ckpt", weights / "gsv-v5-pretrained" / "s2Gv5turbo.pth"
    for path in (gpt, sovits):
        if not path.is_file():
            raise FileNotFoundError(path)
    os.environ.update(version="v5turbo", language="zh_CN", gpt_path=str(gpt), sovits_path=str(sovits))

    # The WebUI invokes both change_*_weights functions on import and writes its
    # weight history. Its settings file belongs to the user, so scope that write
    # to a worker-local copy using only this module's open().
    spec = find_spec("GPT_SoVITS.inference_webui")
    api = module_from_spec(spec)
    sys.modules[spec.name] = api
    try:
        with TemporaryFile(mode="w+", encoding="utf-8") as history:
            history.write('{"GPT": {}, "SoVITS": {}}')

            def open_model_file(path, mode="r", **kwargs):
                if path != "./weight.json":
                    return open(path, mode, **kwargs)
                history.seek(0)
                if mode == "w":
                    history.truncate()
                return nullcontext(history)

            api.open = open_model_file
            spec.loader.exec_module(api)
            del api.open
    except Exception:
        del sys.modules[spec.name]
        raise
    if api.model_version != "v5turbo" or not hasattr(api, "vq_model"):
        raise RuntimeError("GPT-SoVITS did not load the v5turbo weights")

    def synthesize(request):
        ref_path = _prepare_gpt_sovits_reference(request["ref_audio_path"], soundfile, ref_cache)
        rate, samples = next(api.get_tts_wav(
            ref_path, request["prompt_text"], _language(request["prompt_lang"]),
            _pronounce_text(request["text"], request["text_lang"]), _language(request["text_lang"]),
            sample_steps=4, speed=request.get("speed", 1.0),
        ))
        soundfile.write(request["output_wav_path"], samples, rate, subtype="PCM_16")

    return synthesize


def _cosyvoice(repo, model_dir, torch, soundfile):
    if model_dir is None or not model_dir.is_dir():
        raise ValueError("CosyVoice requires a local model directory")
    sys.path.insert(0, str(repo / "third_party" / "Matcha-TTS"))
    from cosyvoice.cli.cosyvoice import AutoModel

    cosy = AutoModel(model_dir=str(model_dir))
    if not torch.cuda.is_available():
        cosy.model.llm = cosy.model.llm.float()

    def synthesize(request):
        method, args = _cosyvoice_call(request)
        chunks = getattr(cosy, method)(*args, stream=False, speed=request.get("speed", 1.0))
        samples = torch.cat([chunk["tts_speech"] for chunk in chunks], dim=1).squeeze(0).cpu().numpy()
        soundfile.write(request["output_wav_path"], samples, cosy.sample_rate, subtype="PCM_16")

    return synthesize


def _load_engine(engine, repo, model_dir, device_mode, ref_cache):
    sys.path.insert(0, str(repo))
    os.chdir(repo)
    if device_mode == "cpu":
        os.environ.update(CUDA_VISIBLE_DEVICES="-1", _CUDA_VISIBLE_DEVICES="-1")
    else:
        # GPT-SoVITS's torch_static_cuda_graph backend degrades subsequent
        # HiFi-GAN vocoder execution by ~200x on Windows PyTorch 2.11+cu128.
        os.environ["CUDAGraph"] = "0"
    import soundfile
    import torch
    import torchaudio

    _install_soundfile_audio(torchaudio, torch, soundfile)
    active_device = "cuda" if device_mode != "cpu" and torch.cuda.is_available() else "cpu"
    if engine == "gpt_sovits":
        return _gpt_sovits(repo, model_dir, soundfile, ref_cache), active_device
    return _cosyvoice(repo, model_dir, torch, soundfile), active_device


def _serve(args, protocol):
    synthesize = None
    active_device = "cpu"
    ref_cache = {}
    try:
        for line in sys.stdin:
            try:
                request = json.loads(line)
                if request["op"] == "shutdown":
                    return
                if request["op"] not in {"synthesize", "warmup"}:
                    raise ValueError("Unknown voice worker operation")
                if synthesize is None:
                    synthesize, active_device = _load_engine(
                        args.engine, args.repo_dir, args.model_dir, args.device, ref_cache,
                    )
                reply = {"ok": True, "device": active_device}
                if request["op"] == "warmup":
                    reference = request.get("ref_audio_path")
                    if args.engine == "gpt_sovits" and reference and Path(reference).is_file():
                        import soundfile

                        _prepare_gpt_sovits_reference(reference, soundfile, ref_cache)
                else:
                    synthesize(request)
                    reply["wav_path"] = request["output_wav_path"]
            except Exception as exc:
                reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            print(json.dumps(reply, ensure_ascii=False), file=protocol, flush=True)
    finally:
        for temp_path in ref_cache.values():
            Path(temp_path).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=("gpt_sovits", "cosyvoice"), required=True)
    parser.add_argument("--repo-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--device", choices=("auto", "cpu"), default="auto")
    args = parser.parse_args()
    args.repo_dir = args.repo_dir.resolve()
    if args.model_dir is not None:
        args.model_dir = args.model_dir.resolve()
    sys.stdin.reconfigure(encoding="utf-8")
    with open(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as protocol:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr
        _serve(args, protocol)
        protocol.flush()
    # Skip multi-second PyTorch/CUDA C++ DLL teardown on Windows once temp
    # reference files have been cleaned up and protocol output is flushed.
    os._exit(0)


if __name__ == "__main__":
    main()

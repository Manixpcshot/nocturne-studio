"""Local vector, mesh, and music workflows for the desktop studio."""

import base64
import gc
import importlib.util
import io
import os
import re
import subprocess
import tempfile
import wave
from pathlib import Path
from uuid import uuid4

from huggingface_hub import snapshot_download, try_to_load_from_cache
from PIL import Image, ImageOps


MODELS = {
    "openai/shap-e-img2img": ("mesh-image", "Shap-E Image", "0e0aba80f08d368aaf6af9cb93583707481cc29b",
                             1.69, "MIT", "image_encoder/model.fp16.safetensors"),
    "openai/shap-e": ("mesh-text", "Shap-E Text", "7bd337afdea1c17842e1c3cc45c4e268356dba40",
                      1.34, "MIT", "text_encoder/model.fp16.safetensors"),
    "facebook/musicgen-small": ("music", "MusicGen Small", "4c8334b02c6ec4e8664a91979669a501ec497792",
                                2.36, "CC BY-NC 4.0", "model.safetensors"),
    "facebook/musicgen-stereo-small": ("music", "MusicGen Stereo Small", "3a110c0092820d470372c880c5ea06ce21a78ddd",
                                       1.22, "CC BY-NC 4.0", "model.safetensors"),
    "facebook/musicgen-stereo-medium": ("music", "MusicGen Stereo Medium", "2747e613fbaadc43b14257224326ef58c5c11b81",
                                        4.07, "CC BY-NC 4.0", "model.safetensors"),
    "facebook/musicgen-stereo-large": ("music", "MusicGen Stereo Large · 3.3B", "bda8ec330c9c17e09728589eaf678f58f7d2d932",
                                       6.92, "CC BY-NC 4.0", "model-00001-of-00002.safetensors"),
    "stabilityai/stable-audio-open-1.0": ("music", "Stable Audio Open 1.0", "f21265c1e2710b3bd2386596943f0007f55f802e",
                                         5.30, "Stability AI Community", "transformer/diffusion_pytorch_model.safetensors"),
}
VECTOR = "vtracer"
MAX_INPUT_BYTES = 12 * 1024**2
MAX_PREVIEW_BYTES = 24 * 1024**2
ARTIFACT = re.compile(r"(?:mesh-image|mesh-text|vector|music)-[0-9a-f]{12}\.(?:glb|svg|wav)")


def model_files(model_id):
    kind, _, revision, _, _, weight = MODELS[model_id]
    weights = [weight]
    if model_id == "facebook/musicgen-stereo-large":
        weights.extend(["model-00002-of-00002.safetensors", "model.safetensors.index.json"])
    if kind.startswith("mesh"):
        weights.extend(f"{part}/diffusion_pytorch_model.fp16.safetensors" for part in ("prior", "renderer"))
    if model_id.startswith("stabilityai/"):
        weights.extend(["text_encoder/model.safetensors",
                        "projection_model/diffusion_pytorch_model.safetensors",
                        "vae/diffusion_pytorch_model.safetensors"])
    return revision, weights


def catalog(cache):
    entries = [{"id": VECTOR, "kind": "vector", "name": "VTracer", "size_gb": 0, "license": "MIT",
                "ready": importlib.util.find_spec("vtracer") is not None, "gated": False}]
    for model_id, (kind, name, _, size, license_name, _) in MODELS.items():
        revision, weights = model_files(model_id)
        config = "config.json" if model_id.startswith("facebook/") else "model_index.json"
        ready = all(isinstance(try_to_load_from_cache(model_id, file, revision=revision, cache_dir=cache), str)
                    for file in [config, *weights])
        if kind.startswith("mesh"):
            ready = ready and importlib.util.find_spec("trimesh") is not None
        entries.append({"id": model_id, "kind": kind, "name": name, "size_gb": size, "license": license_name,
                        "ready": ready, "gated": model_id.startswith("stabilityai/")})
    return entries


def prepare(model_id, cache, ensure_package, download_weights):
    if model_id == VECTOR:
        ensure_package("vtracer==1.0.0", "vtracer")
        return
    revision, weights = model_files(model_id)
    if MODELS[model_id][0].startswith("mesh"):
        ensure_package("trimesh>=4.5,<5", "trimesh")
    snapshot = snapshot_download(model_id, revision=revision, cache_dir=cache, max_workers=3,
                                 allow_patterns=["*.json", "*.txt", "*.model"],
                                 ignore_patterns=["*.index.*.json", "*.bin.index.json", "model_config.json"])
    download_weights(model_id, revision, [name for name in weights if name.endswith(".safetensors")], Path(snapshot))


def source_image(encoded, max_side):
    if not isinstance(encoded, str) or len(encoded) > (MAX_INPUT_BYTES * 4 + 2) // 3 + 2:
        raise ValueError("Choose a PNG, JPEG or WebP of up to 12 MiB.")
    data = base64.b64decode(encoded, validate=True)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("Choose a PNG, JPEG or WebP of up to 12 MiB.")
    with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as opened:
        if opened.width * opened.height > 32_000_000:
            raise ValueError("The image must be smaller than 32 megapixels.")
        image = ImageOps.exif_transpose(opened).convert("RGBA")
    image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return image


def vectorize(payload, stage, target):
    import vtracer

    profile = payload.get("profile")
    if profile not in ("color", "silhouette", "illustration"):
        raise ValueError("Unknown vector profile.")
    source = stage / "source.png"
    source_image(payload.get("image"), 1600).save(source)
    options = dict(mode="polygon" if profile == "illustration" else "spline",
                   color_precision=4 if profile == "illustration" else 6,
                   filter_speckle=6 if profile == "illustration" else 4)
    if hasattr(vtracer, "Config"):
        config = vtracer.Config(clustering="bw" if profile == "silhouette" else "color-cluster", **options)
        vtracer.convert_file(str(source), str(target), config)
    else:
        vtracer.convert_image_to_svg_py(str(source), str(target),
                                      colormode="binary" if profile == "silhouette" else "color", **options)


def mesh_output(model_path, kind, value, device, steps, target):
    import math
    import torch
    import trimesh
    from diffusers import ShapEImg2ImgPipeline, ShapEPipeline
    from diffusers.pipelines.shap_e.renderer import ShapERenderer
    from diffusers.utils import export_to_ply

    pipeline = ShapEImg2ImgPipeline if kind == "mesh-image" else ShapEPipeline
    dtype = torch.float16 if device.startswith("cuda") else torch.float32
    # Original checkpoints store the safe fp16 renderer in "renderer"; Diffusers expects "shap_e_renderer".
    renderer = ShapERenderer.from_pretrained(model_path, subfolder="renderer", local_files_only=True,
                                            use_safetensors=True, variant="fp16", torch_dtype=dtype)
    model = pipeline.from_pretrained(model_path, local_files_only=True, use_safetensors=True,
                                     variant="fp16", torch_dtype=dtype, shap_e_renderer=renderer)
    model = model.to(device)
    with torch.inference_mode():
        mesh = model(value, num_inference_steps=steps, guidance_scale=3 if kind == "mesh-image" else 15,
                     output_type="mesh").images[0]
    ply = target.with_suffix(".ply")
    export_to_ply(mesh, str(ply))
    result = trimesh.load(str(ply), force="mesh", process=False)
    if not len(result.faces):
        raise RuntimeError("The model returned an empty mesh. Try a clearer subject or more steps.")
    result.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))
    result.export(str(target))


def music_output(model_id, model_path, prompt, device, seconds, target):
    import numpy as np
    import torch

    dtype = torch.float16 if device.startswith("cuda") else torch.float32
    with torch.inference_mode():
        if model_id.startswith("facebook/"):
            from transformers import AutoProcessor, MusicgenForConditionalGeneration
            processor = AutoProcessor.from_pretrained(model_path, local_files_only=True)
            model = MusicgenForConditionalGeneration.from_pretrained(
                model_path, local_files_only=True, use_safetensors=True, torch_dtype=dtype).to(device)
            inputs = processor(text=[prompt], padding=True, truncation=True, max_length=256, return_tensors="pt").to(device)
            samples = model.generate(**inputs, do_sample=True, guidance_scale=3, max_new_tokens=seconds * 50)[0]
            rate = model.config.audio_encoder.sampling_rate
        else:
            from diffusers import StableAudioPipeline
            model = StableAudioPipeline.from_pretrained(model_path, local_files_only=True, use_safetensors=True,
                                                        torch_dtype=dtype).to(device)
            samples = model(prompt, audio_end_in_s=seconds, num_inference_steps=50).audios[0]
            rate = model.vae.sampling_rate
        audio = samples.detach().float().cpu().numpy()
    pcm = np.round(np.clip(np.nan_to_num(audio), -1, 1).T * 32767).astype("<i2")
    with wave.open(str(target), "wb") as stream:
        stream.setnchannels(audio.shape[0])
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(pcm.tobytes())


def artifact(path):
    info = path.stat()
    return {"name": path.name, "bytes": info.st_size, "time": int(info.st_mtime * 1000)}


def generate(model_id, payload, cache, folder, device, progress):
    kind = "vector" if model_id == VECTOR else MODELS[model_id][0]
    suffix = "svg" if kind == "vector" else "wav" if kind == "music" else "glb"
    name = f"{kind}-{uuid4().hex[:12]}.{suffix}"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".creative-", dir=folder) as temp:
        stage = Path(temp)
        target = stage / name
        if kind == "vector":
            vectorize(payload, stage, target)
        else:
            import torch
            revision, _ = model_files(model_id)
            model_path = snapshot_download(model_id, revision=revision, cache_dir=cache, local_files_only=True)
            prompt = str(payload.get("prompt") or "").strip()[:1000]
            if kind != "mesh-image" and not prompt:
                raise ValueError("Enter a prompt.")
            if kind == "mesh-image":
                image = source_image(payload.get("image"), 1024)
                background = Image.new("RGB", image.size, "white")
                background.paste(image, mask=image.getchannel("A"))
            progress("generating")
            try:
                if kind == "music":
                    seconds = min(25, max(2, int(payload.get("seconds", 8))))
                    music_output(model_id, model_path, prompt, device, seconds, target)
                else:
                    steps = min(64, max(16, int(payload.get("steps", 32))))
                    mesh_output(model_path, kind, background if kind == "mesh-image" else prompt, device, steps, target)
            finally:
                gc.collect()
                if device.startswith("cuda"):
                    torch.cuda.empty_cache()
        target.replace(folder / name)
    return artifact(folder / name)


def dispatch(action, payload, cache, output, device, ensure_package, progress, download_weights):
    folder = output / "creative"
    if action == "creative_catalog":
        return catalog(cache)
    if action == "creative_history":
        files = [artifact(path) for path in folder.glob("*")
                 if ARTIFACT.fullmatch(path.name) and not path.is_symlink() and path.is_file()]
        return sorted(files, key=lambda row: row["time"], reverse=True)[:50]
    if action == "creative_folder":
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(folder.resolve()))
        else:
            subprocess.Popen(["xdg-open", str(folder.resolve())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"path": str(folder.resolve())}
    if action == "creative_preview":
        name = str(payload.get("name", ""))
        path = folder / name
        if not ARTIFACT.fullmatch(name) or path.is_symlink() or not path.is_file():
            raise ValueError("Output file is unavailable.")
        if path.stat().st_size > MAX_PREVIEW_BYTES:
            raise ValueError("This file is too large to preview here. Open the output folder.")
        return {"data": base64.b64encode(path.read_bytes()).decode("ascii")}
    model_id = payload.get("model_id")
    if not isinstance(model_id, str) or (model_id != VECTOR and model_id not in MODELS):
        raise ValueError("Unknown creative model.")
    if action == "creative_prepare":
        progress("downloading")
        prepare(model_id, cache, ensure_package, download_weights)
        return catalog(cache)
    if action == "creative_generate":
        if not any(item["ready"] and item["id"] == model_id for item in catalog(cache)):
            raise ValueError("Install the selected model or engine before creating.")
        return generate(model_id, payload, cache, folder, device, progress)
    raise ValueError("Unknown creative studio action.")

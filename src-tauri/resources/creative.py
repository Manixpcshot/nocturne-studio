"""Local vector, mesh, and music workflows for the desktop studio."""

import base64
import gc
import importlib.util
import io
import os
import re
import subprocess
import sys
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
    "depth-anything/Depth-Anything-V2-Small-hf": ("mesh-image", "Depth Anything V2 Small", "5426e4f0f36572d16453bbda7a8389317b1bef99",
                                                 0.10, "Apache-2.0", "model.safetensors"),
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
    "cvssp/audioldm2": ("music", "AudioLDM 2 · Sound effects", "c8e7e189d324425c05c4c2f81214041ef4107983",
                       4.47, "CC BY-NC-SA 4.0", "unet/diffusion_pytorch_model.safetensors"),
    "cvssp/audioldm2-music": ("music", "AudioLDM 2 Music", "0019cb0bd4d314accff72aee1c3abd6f22929ba5",
                             4.47, "CC BY-NC-SA 4.0", "unet/diffusion_pytorch_model.safetensors"),
    "cvssp/audioldm2-large": ("music", "AudioLDM 2 Large", "4b0b875a9e0c5305dfc917da808584e50e1c7ed4",
                             5.96, "CC BY-NC-SA 4.0", "unet/diffusion_pytorch_model.safetensors"),
    "cvssp/audioldm-s-full-v2": ("music", "AudioLDM Small v2", "feeb3d14203495a4b6ac0893cbdedb2159b4819c",
                                1.68, "CC BY-NC-SA 4.0", "unet/diffusion_pytorch_model.safetensors"),
    "cvssp/audioldm-m-full": ("music", "AudioLDM Medium", "af776f973dbb56a13f3713267131fc6dd972b405",
                             2.61, "CC BY-NC-SA 4.0", "unet/diffusion_pytorch_model.safetensors"),
    "baidu/Unlimited-SVG": ("vector", "Unlimited-SVG · Baidu", "b639846504cd82058351bd2db65da17c4a848b6c",
                            6.69, "MIT", "model-00001-of-000001.safetensors"),
}
VECTOR = "vtracer"
PIXEL = "pixel-svg"
DEPTH = "depth-anything/Depth-Anything-V2-Small-hf"
UNLIMITED = "baidu/Unlimited-SVG"
VECTOR_ENGINES = {
    VECTOR: ("VTracer", "MIT", "vtracer==1.0.0", "vtracer", "https://github.com/visioncortex/vtracer"),
    "potrace": ("Potrace", "GPL-2.0-or-later", "potracer==0.0.4", "potrace", "https://pypi.org/project/potracer/"),
    PIXEL: ("Pixel SVG", "", None, None, None),
}
UNLIMITED_CODE = ("configuration_deepseek_v2.py", "conversation.py", "deepencoder.py",
                  "modeling_deepseekv2.py", "modeling_unlimitedsvg.py")
MAX_INPUT_BYTES = 12 * 1024**2
MAX_PREVIEW_BYTES = 24 * 1024**2
ARTIFACT = re.compile(r"(?:mesh-image|mesh-text|vector|music)-[0-9a-f]{12}\.(?:glb|svg|wav)")
WORKSPACES = {
    "mesh-lab": ("3d", ("mesh-image", "mesh-text")),
    "vector-lab": ("svg", ("vector",)),
    "music-lab": ("music", ("music",)),
}


def workspace_folder(root, workspace):
    if workspace not in WORKSPACES:
        raise ValueError("Unknown creative workspace.")
    name, kinds = WORKSPACES[workspace]
    return root / name, kinds


def output_workspace(kind):
    return next(workspace for workspace, (_, kinds) in WORKSPACES.items() if kind in kinds)


def model_files(model_id):
    kind, _, revision, _, _, weight = MODELS[model_id]
    weights = [weight]
    if model_id == "facebook/musicgen-stereo-large":
        weights.extend(["model-00002-of-00002.safetensors", "model.safetensors.index.json"])
    if kind.startswith("mesh") and model_id != DEPTH:
        weights.extend(f"{part}/diffusion_pytorch_model.fp16.safetensors" for part in ("prior", "renderer"))
    if model_id.startswith("stabilityai/"):
        weights.extend(["text_encoder/model.safetensors",
                        "projection_model/diffusion_pytorch_model.safetensors",
                        "vae/diffusion_pytorch_model.safetensors"])
    if model_id.startswith("cvssp/"):
        weights.extend(["text_encoder/model.safetensors", "vocoder/model.safetensors", "vae/diffusion_pytorch_model.safetensors"])
        if model_id.startswith("cvssp/audioldm2"):
            weights.extend(["language_model/model.safetensors", "text_encoder_2/model.safetensors",
                            "projection_model/diffusion_pytorch_model.safetensors"])
    if model_id == DEPTH:
        weights.append("preprocessor_config.json")
    if model_id == UNLIMITED:
        weights.extend(["model.safetensors.index.json", "tokenizer.json", *UNLIMITED_CODE])
    return revision, weights


def model_file_selected(model_id, name):
    _, files = model_files(model_id)
    if name in files:
        return True
    return (not name.startswith("assets/") and name.endswith((".json", ".txt", ".model"))
            and ".index." not in name and name != "model_config.json")


def model_config(model_id):
    return "config.json" if model_id.startswith("facebook/") or model_id in (UNLIMITED, DEPTH) else "model_index.json"


def local_model_path(model_id, cache):
    revision, _ = model_files(model_id)
    config = try_to_load_from_cache(model_id, model_config(model_id), revision=revision, cache_dir=cache)
    if not isinstance(config, str):
        raise ValueError("Install the selected model before creating.")
    # The catalog verifies the runtime files. Some Hub versions require unrelated repository
    # files in snapshot_download(local_files_only=True), even for a deliberately filtered model.
    return Path(config).parent


def catalog(cache):
    entries = [{"id": key, "kind": "vector", "name": name, "size_gb": 0, "license": license_name,
                "ready": module is None or importlib.util.find_spec(module) is not None, "gated": False,
                "url": url, "feature": "pixel" if key == PIXEL else None}
               for key, (name, license_name, _, module, url) in VECTOR_ENGINES.items()]
    for model_id, (kind, name, _, size, license_name, _) in MODELS.items():
        revision, weights = model_files(model_id)
        ready = all(isinstance(try_to_load_from_cache(model_id, file, revision=revision, cache_dir=cache), str)
                    for file in [model_config(model_id), *weights])
        if kind.startswith("mesh"):
            ready = ready and importlib.util.find_spec("trimesh") is not None
        entries.append({"id": model_id, "kind": kind, "name": name, "size_gb": size, "license": license_name,
                        "ready": ready, "gated": model_id.startswith("stabilityai/"),
                        "external": model_id == UNLIMITED, "feature": "relief" if model_id == DEPTH else None,
                        "url": "https://github.com/baidu/Unlimited-SVG#inference" if model_id == UNLIMITED else f"https://huggingface.co/{model_id}"})
    return entries


def prepare(model_id, cache, ensure_package, download_weights):
    if model_id in VECTOR_ENGINES:
        _, _, package, module, _ = VECTOR_ENGINES[model_id]
        if package and module:
            ensure_package(package, module)
        return
    revision, weights = model_files(model_id)
    if MODELS[model_id][0].startswith("mesh"):
        ensure_package("trimesh>=4.5,<5", "trimesh")
    snapshot = snapshot_download(model_id, revision=revision, cache_dir=cache, max_workers=3,
                                 allow_patterns=["*.json", "*.txt", "*.model", *(UNLIMITED_CODE if model_id == UNLIMITED else ())],
                                 ignore_patterns=["assets/*", "*.index.*.json", "*.bin.index.json", "model_config.json"])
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


def trace_potrace(payload, target):
    import numpy as np
    from potrace import Bitmap

    image = source_image(payload.get("image"), 768)
    white = Image.new("RGB", image.size, "white")
    white.paste(image, mask=image.getchannel("A"))
    paths = []
    for curve in Bitmap(np.asarray(white.convert("L")) < 128).trace():
        point = curve.start_point
        path = [f"M{point.x:.2f} {point.y:.2f}"]
        for segment in curve:
            end = segment.end_point
            if segment.is_corner:
                path.append(f"L{segment.c.x:.2f} {segment.c.y:.2f} {end.x:.2f} {end.y:.2f}")
            else:
                path.append(f"C{segment.c1.x:.2f} {segment.c1.y:.2f} {segment.c2.x:.2f} {segment.c2.y:.2f} {end.x:.2f} {end.y:.2f}")
        paths.append(" ".join([*path, "Z"]))
    data = " ".join(paths)
    target.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {image.width} {image.height}">'
                      f'<path fill="black" fill-rule="evenodd" d="{data}"/></svg>', encoding="utf-8")


def pixel_svg(payload, target):
    from itertools import groupby

    profile = payload.get("profile")
    image = source_image(payload.get("image"), 256)
    colors = {"color": 64, "illustration": 16, "silhouette": 2}.get(profile, 64)
    if profile == "silhouette":
        raster = image.convert("L").point(lambda value: 255 if value >= 128 else 0).convert("RGB")
    else:
        raster = image.convert("RGB").quantize(colors=colors, dither=Image.Dither.NONE).convert("RGB")
    pixels = raster.load()
    opacity = image.getchannel("A").load()
    paths = {}
    for y in range(image.height):
        x = 0
        row = (pixels[i, y] if opacity[i, y] >= 128 else None for i in range(image.width))
        for color, run in groupby(row):
            length = sum(1 for _ in run)
            if color is not None:
                paths.setdefault(color, []).append(f"M{x} {y}h{length}v1h-{length}z")
            x += length
    content = "".join(f'<path fill="#{r:02x}{g:02x}{b:02x}" d="{"".join(parts)}"/>'
                      for (r, g, b), parts in paths.items())
    target.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {image.width} {image.height}" '
                      f'shape-rendering="crispEdges">{content}</svg>', encoding="utf-8")


def export_relief(image, values, height, target):
    import numpy as np
    import trimesh

    color = image.copy()
    color.thumbnail((160, 160))
    if min(color.size) < 2:
        raise ValueError("A depth relief needs an image at least two pixels wide and high.")
    z = np.asarray(Image.fromarray(values).resize(color.size, Image.Resampling.BILINEAR), dtype=np.float32)
    z = np.nan_to_num(z, nan=0.0, posinf=0.0, neginf=0.0)
    low, high = np.percentile(z, [1, 99])
    z = np.clip((z - low) / max(float(high - low), 1e-6), 0, 1)
    width, rows = color.size
    extent = max(color.size)
    x, y = np.meshgrid(np.linspace(-width / extent, width / extent, width),
                       np.linspace(rows / extent, -rows / extent, rows))
    vertices = np.stack((x, y, z * height), axis=-1).reshape(-1, 3)
    grid = np.arange(width * rows).reshape(rows, width)
    a, b = grid[:-1, :-1], grid[:-1, 1:]
    c, d = grid[1:, :-1], grid[1:, 1:]
    faces = np.stack((a, c, b, b, c, d), axis=-1).reshape(-1, 3)
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, vertex_colors=np.asarray(color).reshape(-1, 3), process=False)
    mesh.export(str(target))


def depth_relief(model_path, image, device, height, target):
    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    processor = AutoImageProcessor.from_pretrained(model_path, local_files_only=True)
    model = AutoModelForDepthEstimation.from_pretrained(model_path, local_files_only=True, use_safetensors=True).to(device)
    with torch.inference_mode():
        inputs = processor(images=image, return_tensors="pt").to(device)
        depth = model(**inputs).predicted_depth[0].float().cpu().numpy()
    export_relief(image, depth, height, target)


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
        elif model_id.startswith("cvssp/"):
            from diffusers import AudioLDM2Pipeline, AudioLDMPipeline
            pipeline = AudioLDM2Pipeline if model_id.startswith("cvssp/audioldm2") else AudioLDMPipeline
            model = pipeline.from_pretrained(model_path, local_files_only=True, use_safetensors=True,
                                             torch_dtype=dtype).to(device)
            samples = model(prompt, audio_length_in_s=seconds, num_inference_steps=40, output_type="pt").audios[0]
            rate = model.vocoder.config.sampling_rate
        else:
            from diffusers import StableAudioPipeline
            model = StableAudioPipeline.from_pretrained(model_path, local_files_only=True, use_safetensors=True,
                                                        torch_dtype=dtype).to(device)
            samples = model(prompt, audio_end_in_s=seconds, num_inference_steps=50).audios[0]
            rate = model.vae.sampling_rate
        audio = samples.detach().float().cpu().numpy() if torch.is_tensor(samples) else np.asarray(samples)
    audio = np.atleast_2d(audio)
    pcm = np.round(np.clip(np.nan_to_num(audio), -1, 1).T * 32767).astype("<i2")
    with wave.open(str(target), "wb") as stream:
        stream.setnchannels(audio.shape[0])
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(pcm.tobytes())


def artifact(path):
    info = path.stat()
    return {"name": path.name, "bytes": info.st_size, "time": int(info.st_mtime * 1000)}


def open_folder(folder):
    if os.name == "nt":
        os.startfile(str(folder.resolve()))
    else:
        subprocess.Popen(["xdg-open", str(folder.resolve())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"path": str(folder.resolve())}


def unlimited_runtime(action, *paths):
    """Run the pinned model in a standalone Linux Python environment."""
    worker = Path(__file__).with_name("unlimited_svg.py")
    prefix = []
    if os.name == "nt":
        prefix = ["wsl.exe", "--exec"]
        def linux_path(path):
            output = subprocess.run([*prefix, "wslpath", "-a", "-u", str(Path(path).resolve())],
                                    capture_output=True, timeout=15, check=True)
            return output.stdout.decode("utf-8").strip()
        try:
            worker = linux_path(worker)
            paths = tuple(linux_path(path) for path in paths)
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError("Unlimited-SVG needs a working WSL 2 Linux distribution on Windows.") from error
    elif os.name != "posix" or not sys.platform.startswith("linux"):
        raise RuntimeError("Unlimited-SVG requires a Linux runtime.")
    command = [*prefix, "python3", str(worker), action, *(str(path) for path in paths)]
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "PYTHONPATH", "PYTHONHOME"}}
    try:
        result = subprocess.run(command, env=environment, capture_output=True, timeout=30 if action == "check" else 1800)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("The Unlimited-SVG Linux runtime could not complete its operation.") from error
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(message[-1][:350] if message else "Unlimited-SVG runtime failed.")


def generate(model_id, payload, cache, folder, device, progress):
    kind = "vector" if model_id in VECTOR_ENGINES else MODELS[model_id][0]
    suffix = "svg" if kind == "vector" else "wav" if kind == "music" else "glb"
    name = f"{kind}-{uuid4().hex[:12]}.{suffix}"
    folder, _ = workspace_folder(folder, output_workspace(kind))
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".creative-", dir=folder) as temp:
        stage = Path(temp)
        target = stage / name
        if model_id == UNLIMITED:
            model_path = local_model_path(model_id, cache)
            source = stage / "source.png"
            source_image(payload.get("image"), 2048).save(source)
            progress("generating")
            unlimited_runtime("generate", Path(model_path), source, target)
        elif model_id == "potrace":
            trace_potrace(payload, target)
        elif model_id == PIXEL:
            pixel_svg(payload, target)
        elif kind == "vector":
            vectorize(payload, stage, target)
        else:
            import torch
            model_path = local_model_path(model_id, cache)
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
                elif model_id == DEPTH:
                    strength = {"low": .18, "medium": .38, "high": .7}.get(payload.get("relief"), .38)
                    depth_relief(model_path, background, device, strength, target)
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
        workspace = payload.get("workspace")
        allowed = [workspace_folder(folder, workspace)] if workspace else [workspace_folder(folder, key) for key in WORKSPACES]
        found = {}
        legacy = tuple(folder.glob("*"))
        for directory, kinds in allowed:
            for path in (*legacy, *directory.glob("*")):
                if (ARTIFACT.fullmatch(path.name) and path.name.rsplit("-", 1)[0] in kinds
                        and not path.is_symlink() and path.is_file()):
                    found[path.name] = artifact(path)
        files = found.values()
        return sorted(files, key=lambda row: row["time"], reverse=True)[:50]
    if action == "creative_folder":
        if payload.get("workspace"):
            folder, _ = workspace_folder(folder, payload["workspace"])
        folder.mkdir(parents=True, exist_ok=True)
        return open_folder(folder)
    if action == "creative_preview":
        name = str(payload.get("name", ""))
        if not ARTIFACT.fullmatch(name):
            raise ValueError("Output file is unavailable.")
        directory, _ = workspace_folder(folder, output_workspace(name.rsplit("-", 1)[0]))
        path = directory / name
        if not path.exists():
            path = folder / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Output file is unavailable.")
        if path.stat().st_size > MAX_PREVIEW_BYTES:
            raise ValueError("This file is too large to preview here. Open the output folder.")
        return {"data": base64.b64encode(path.read_bytes()).decode("ascii")}
    model_id = payload.get("model_id")
    if not isinstance(model_id, str) or (model_id not in VECTOR_ENGINES and model_id not in MODELS):
        raise ValueError("Unknown creative model.")
    if action == "creative_prepare":
        progress("downloading")
        prepare(model_id, cache, ensure_package, download_weights)
        return catalog(cache)
    if action in ("creative_runtime_check", "creative_runtime_setup") and model_id == UNLIMITED:
        unlimited_runtime("setup" if action == "creative_runtime_setup" else "check")
        return {"ready": True}
    if action == "creative_weights_folder" and model_id == UNLIMITED:
        return open_folder(local_model_path(model_id, cache))
    if action == "creative_generate":
        if not any(item["ready"] and item["id"] == model_id for item in catalog(cache)):
            raise ValueError("Install the selected model or engine before creating.")
        return generate(model_id, payload, cache, folder, device, progress)
    raise ValueError("Unknown creative studio action.")

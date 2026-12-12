"""Launcher and offline worker for the Baidu Unlimited-SVG checkpoint."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET


ENVIRONMENT = Path.home() / ".local/share/nocturne/unlimited-svg/transformers-4.46.3"
PACKAGES = (
    "torch==2.6.0", "torchvision==0.21.0", "transformers==4.46.3", "tokenizers==0.20.3",
    "safetensors==0.8.0", "pillow==13.0.0", "einops==0.8.2", "addict==2.4.0", "easydict==1.14",
    "accelerate==1.16.0", "requests==2.34.2", "huggingface_hub==0.36.0",
)
SVG_NS = "http://www.w3.org/2000/svg"
ELEMENTS = set(("svg g defs path rect circle ellipse line polyline polygon text tspan title desc "
                "clipPath mask linearGradient radialGradient stop pattern symbol use").split())
ATTRIBUTES = set(("id x y x1 y1 x2 y2 cx cy r rx ry fx fy fr width height viewBox preserveAspectRatio "
                  "d points transform opacity fill fill-rule fill-opacity stroke stroke-width stroke-linecap "
                  "stroke-linejoin stroke-dasharray stroke-dashoffset stroke-opacity stroke-miterlimit "
                  "opacity display visibility text-anchor dominant-baseline font-family font-size font-weight "
                  "font-style letter-spacing dy dx clip-path clip-rule clipPathUnits mask maskUnits "
                  "maskContentUnits gradientUnits gradientTransform spreadMethod offset stop-color stop-opacity "
                  "patternUnits patternContentUnits patternTransform href").split())
LOCAL_URL = re.compile(r"url\(\s*#[A-Za-z0-9_.:-]+\s*\)\Z", re.I)


def sanitize_svg(text):
    svg = re.search(r"<svg\b.*?</svg\s*>", text, re.S)
    if svg is None or len(svg[0]) > 8 * 1024**2:
        raise ValueError("The model did not return a complete SVG.")
    root = ET.fromstring(svg[0])

    def clean(node):
        prefix, _, local = node.tag.rpartition("}")
        if prefix not in ("", "{" + SVG_NS) or local not in ELEMENTS:
            return False
        node.tag = "{" + SVG_NS + "}" + local
        for key, value in list(node.attrib.items()):
            del node.attrib[key]
            local = key if key != "{http://www.w3.org/1999/xlink}href" else "href"
            if local not in ATTRIBUTES:
                continue
            if local == "href":
                if not re.fullmatch(r"#[A-Za-z0-9_.:-]+", value):
                    continue
            elif "url" in value.casefold() and not LOCAL_URL.fullmatch(value):
                continue
            node.set(local, value)
        for child in list(node):
            if not clean(child):
                node.remove(child)
        return True

    if not clean(root) or root.tag != "{" + SVG_NS + "}svg":
        raise ValueError("The model response is not SVG.")
    ET.register_namespace("", SVG_NS)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def check_gpu():
    import torch
    if not torch.cuda.is_available() or torch.cuda.get_device_capability()[0] < 8:
        raise RuntimeError("Unlimited-SVG needs an NVIDIA CUDA GPU with native BF16 support.")


def setup():
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("Install uv in Linux/WSL and reopen Nocturne before setting up this engine.")
    smi = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
    try:
        capabilities = subprocess.check_output([smi, "--query-gpu=compute_cap", "--format=csv,noheader,nounits"],
                                               text=True, timeout=15)
        suitable = any(re.fullmatch(r"\d+(?:\.\d+)?", line.strip()) and float(line) >= 8
                       for line in capabilities.splitlines())
    except (OSError, subprocess.SubprocessError):
        suitable = False
    if not suitable:
        raise RuntimeError("Linux/WSL could not find a compatible NVIDIA BF16 GPU.")
    subprocess.run([uv, "venv", "--allow-existing", "--python", "3.12", str(ENVIRONMENT)], check=True)
    subprocess.run([uv, "pip", "install", "--python", str(ENVIRONMENT / "bin/python"), *PACKAGES], check=True)


def generate(model_path, source, target):
    import torch
    from PIL import Image, ImageOps
    from safetensors import safe_open
    from safetensors.torch import load_file
    from transformers import AutoModel, AutoTokenizer

    check_gpu()
    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True, local_files_only=True)
    options = {"low_cpu_mem_usage": True}
    shards = sorted(Path(model_path).glob("model*.safetensors"))
    if len(shards) == 1:
        with safe_open(shards[0], framework="pt", device="cpu") as shard:
            has_metadata = bool(shard.metadata())
        if not has_metadata:
            options = {"low_cpu_mem_usage": False, "state_dict": load_file(shards[0])}
    model = AutoModel.from_pretrained(model_path, trust_remote_code=True, local_files_only=True, use_safetensors=True,
                                      torch_dtype=torch.bfloat16, attn_implementation="eager", **options).eval().cuda()
    original_generate = model.generate

    def greedy(*args, **kwargs):
        kwargs.pop("temperature", None)
        kwargs.update(max_new_tokens=30000, no_repeat_ngram_size=0, do_sample=False, repetition_penalty=1)
        return original_generate(*args, **kwargs)

    model.generate = greedy
    with tempfile.TemporaryDirectory() as work:
        prepared = Path(work) / "input.png"
        with Image.open(source) as image:
            rgba = image.convert("RGBA")
            white = Image.new("RGB", rgba.size, "white")
            white.paste(rgba, mask=rgba.getchannel("A"))
            ImageOps.pad(white, (2048, 2048), method=Image.Resampling.BICUBIC, color=(127, 127, 127)).save(prepared)
        with torch.inference_mode():
            response = model.infer(tokenizer, prompt="<image> SVG:", image_file=str(prepared), output_path=work,
                                   base_size=2048, image_size=2048, crop_mode=False, eval_mode=True)
    Path(target).write_bytes(sanitize_svg(response))


def main(args):
    action, *rest = args
    if action == "_check":
        import transformers
        if transformers.__version__ != "4.46.3":
            raise RuntimeError("Unexpected Unlimited-SVG Transformers version. Run setup again.")
        check_gpu()
        return
    if action == "_generate":
        generate(*rest)
        return
    if action not in ("check", "setup", "generate"):
        raise ValueError("Unknown Unlimited-SVG runtime operation.")
    if action == "setup":
        setup()
    interpreter = ENVIRONMENT / "bin/python"
    if not interpreter.is_file():
        raise RuntimeError("Set up the Unlimited-SVG runtime first.")
    environment = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONNOUSERSITE": "1"}
    process = subprocess.run([str(interpreter), str(Path(__file__).resolve()),
                              "_generate" if action == "generate" else "_check", *rest], env=environment)
    sys.exit(process.returncode)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)

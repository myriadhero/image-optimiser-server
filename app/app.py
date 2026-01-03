import io
import os
import subprocess
import tempfile
from pathlib import Path
from random import choice
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image

MAX_INITIAL_SIZE_PX = 2048 * 4
MAX_FILE_SIZE = 1024 * 1024

app = FastAPI()
templates = Jinja2Templates(directory="app/templates")
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def home(request: Request) -> Response:
    return templates.TemplateResponse(
        "home.html",
        {"request": request, "animal": choice([f for f in os.listdir("static")])},
    )


def resize_png_if_too_large(input_bytes: bytes) -> bytes:
    img = Image.open(io.BytesIO(input_bytes))
    if max(img.size) <= MAX_INITIAL_SIZE_PX:
        return input_bytes

    ratio = MAX_INITIAL_SIZE_PX / max(img.size)
    new_size = (round(img.width * ratio), round(img.height * ratio))
    img = img.resize(new_size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def compress_png_with_oxipng(input_bytes: bytes) -> bytes:
    """Optimize PNG using oxipng CLI tool."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp.write(input_bytes)
        tmp_path = tmp.name

    try:
        # oxipng optimizes in-place by default; -o max for maximum compression
        subprocess.run(
            ["oxipng", "-o", "max", "--strip", "safe", tmp_path],
            check=True,
            capture_output=True,
        )
        with open(tmp_path, "rb") as f:
            result = f.read()

        return result
    finally:
        os.unlink(tmp_path)


def compress_png_with_pngquant(input_bytes: bytes) -> bytes:
    """Lossy PNG compression by reducing colors."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp.write(input_bytes)
        tmp_path = tmp.name

    opt_path = Path(tmp_path).parent / (Path(tmp_path).stem + "_opt.png")

    try:
        subprocess.run(
            [
                "pngquant",
                "--speed",
                "1",
                "--quality=50-80",
                tmp_path,
                "--ext",
                "_opt.png",
            ],
            check=True,
            capture_output=True,
        )

        with open(opt_path, "rb") as f:
            return f.read()
    finally:
        os.unlink(tmp_path)
        if opt_path.exists():
            os.unlink(opt_path)


def shrink_png_to_fit(input_bytes: bytes, max_size: int = MAX_FILE_SIZE) -> bytes:
    """Iteratively resize PNG until it fits under max_size."""
    img = Image.open(io.BytesIO(input_bytes))
    result = input_bytes
    ratio = 0.9

    while len(result) > max_size and min(img.size) > 100:
        new_size = (round(img.width * ratio), round(img.height * ratio))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        result = compress_png_with_oxipng(buf.getvalue())
        ratio *= 0.9

    return result


def optimize_png(
    input_bytes: bytes,
    allow_lossy: bool = False,
    allow_resize: bool = False,
) -> bytes:
    """
    Optimize PNG with configurable pipeline:
    - No options: oxipng only (lossless)
    - allow_lossy: pngquant → oxipng
    - allow_resize: oxipng → shrink if needed
    - Both: pngquant → oxipng → shrink if needed
    """
    data = resize_png_if_too_large(input_bytes)

    if allow_lossy:
        data = compress_png_with_pngquant(data)

    data = compress_png_with_oxipng(data)

    if len(data) > MAX_FILE_SIZE and allow_resize:
        data = shrink_png_to_fit(data)

    return data


def optimize_image(
    input_bytes: bytes,
    allow_resize: bool = False,
    allow_lossy: bool = True,
    use_legacy_png: bool = False,
) -> bytes:
    if not input_bytes:
        raise ValueError("Input bytes cannot be empty")

    img = Image.open(io.BytesIO(input_bytes))
    original_format = img.format or "JPEG"  # Fallback if format not detected

    img = img.convert("RGB" if original_format.upper() == "JPEG" else img.mode)

    if max(img.size) > MAX_INITIAL_SIZE_PX:
        ratio = MAX_INITIAL_SIZE_PX / max(img.size)
        new_size = (round(img.width * ratio), round(img.height * ratio))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    output = io.BytesIO()
    if original_format.upper() == "JPEG":
        # Lossy: iterative quality reduction
        quality = 95
        while quality >= 10:
            output.seek(0)
            output.truncate(0)
            img.save(output, format="JPEG", quality=quality, optimize=True)
            if output.tell() <= MAX_FILE_SIZE:
                break
            quality -= 5
        if quality < 10 and allow_resize:
            # Fallback: aggressive resize
            ratio = 0.8
            while output.tell() > MAX_FILE_SIZE and min(img.size) > 100:
                new_size = (round(img.width * ratio), round(img.height * ratio))
                img = img.resize(new_size, Image.Resampling.LANCZOS)
                output.seek(0)
                output.truncate(0)
                img.save(output, format="JPEG", quality=10, optimize=True)
                ratio *= 0.8
        result = output.getvalue()
    else:
        # PNG optimization
        if use_legacy_png:
            # Legacy PIL-based optimization
            input_bytes = resize_png_if_too_large(input_bytes)
            img = Image.open(io.BytesIO(input_bytes))
            img.save(output, format=original_format, optimize=True, compress_level=9)
            ratio = 0.9
            num_colors = 256
            loop_counter = 0
            while output.tell() > MAX_FILE_SIZE:
                if allow_resize and min(img.size) > 100:
                    new_size = (round(img.width * ratio), round(img.height * ratio))
                    img = img.resize(new_size, Image.Resampling.LANCZOS)
                    output.seek(0)
                    output.truncate(0)
                    img.save(
                        output, format=original_format, optimize=True, compress_level=9
                    )
                    ratio *= 0.9
                if allow_lossy and num_colors >= 32 and loop_counter % 2:
                    quantized_img = img.quantize(colors=num_colors, method=2, kmeans=16)
                    output.seek(0)
                    output.truncate(0)
                    quantized_img.save(
                        output, format=original_format, optimize=True, compress_level=9
                    )
                    num_colors //= 2
                loop_counter += 1
                if loop_counter >= 100:
                    break
            result = output.getvalue()
        else:
            result = optimize_png(input_bytes, allow_lossy, allow_resize)

    if (allow_lossy or allow_resize) and len(result) > MAX_FILE_SIZE:
        raise ValueError(
            f"Could not reduce below {MAX_FILE_SIZE} bytes; final size: {len(result)}"
        )
    return result


@app.post("/optimise")
async def optimize_endpoint(
    file: UploadFile = File(...),
    allow_resize: bool = Form(False),
    allow_lossy: bool = Form(False),
    use_legacy_png: bool = Form(False),
):
    input_bytes = await file.read()
    optimized_bytes = optimize_image(
        input_bytes, allow_resize, allow_lossy, use_legacy_png
    )

    img = Image.open(io.BytesIO(input_bytes))
    original_format = img.format or "JPEG"
    media_type = f"image/{original_format.lower()}"

    base_name, ext = os.path.splitext(file.filename)
    output_filename = f"{base_name}_optimized{ext}"
    # Use RFC 5987 encoding for unicode filenames
    ascii_filename = output_filename.encode("ascii", "replace").decode("ascii")
    utf8_filename = quote(output_filename)
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_filename}\"; filename*=UTF-8''{utf8_filename}"
    }

    return Response(content=optimized_bytes, media_type=media_type, headers=headers)

import io
import os

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image
from random import choice

MAX_INITIAL_SIZE_PX = 2048 * 4
MAX_FILE_SIZE = 1024 * 1024

app = FastAPI()
templates = Jinja2Templates(directory="app/templates")
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def home(request: Request) -> Response:
    return templates.TemplateResponse("home.html", {"request": request, "animal":choice([f for f in os.listdir("static")])})


def optimize_image(
    input_bytes: bytes,
    allow_resize: bool = False,
    allow_lossy: bool = True,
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
    else:
        # PNG or other: lossless optimize first, then lossy resize if needed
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

    result = output.getvalue()
    if len(result) > MAX_FILE_SIZE:
        raise ValueError(
            f"Could not reduce below {MAX_FILE_SIZE} bytes; final size: {len(result)}"
        )
    return result


@app.post("/optimise")
async def optimize_endpoint(
    file: UploadFile = File(...),
    allow_resize: bool = Form(False),
    allow_lossy: bool = Form(False),
):
    input_bytes = await file.read()
    optimized_bytes = optimize_image(input_bytes, allow_resize, allow_lossy)

    img = Image.open(io.BytesIO(input_bytes))
    original_format = img.format or "JPEG"
    media_type = f"image/{original_format.lower()}"

    base_name, ext = os.path.splitext(file.filename)
    output_filename = f"{base_name}_optimized{ext}"
    headers = {"Content-Disposition": f'attachment; filename="{output_filename}"'}

    return Response(content=optimized_bytes, media_type=media_type, headers=headers)

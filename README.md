Super simple resize/optimise pics while preserving aspect ratio.

FastApi + pillow-simd

## Prerequisites

Install the following CLI tools for PNG optimization:

- **oxipng** - Lossless PNG compression
  - macOS: `brew install oxipng`
  - Linux: `cargo install oxipng` or check your package manager

- **pngquant** - Lossy PNG compression (reduces colors)
  - macOS: `brew install pngquant`
  - Linux: `apt install pngquant` or `brew install pngquant`

## Run

`uv run fastapi run`
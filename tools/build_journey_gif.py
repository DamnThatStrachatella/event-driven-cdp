"""Encode actual UI replay screenshots as a README GIF (optional Pillow dependency).

Usage: python tools/build_journey_gif.py FRAME_DIRECTORY NEW_OUTPUT.gif
Playback duration is illustrative, not an execution-latency measurement.
"""

import argparse
from pathlib import Path

from PIL import Image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists")
    files = sorted(args.frames.glob("frame-*.png"))
    if not files:
        parser.error("no frames found")
    frames = []
    for file in files:
        with Image.open(file) as image:
            width = min(1100, image.width)
            resized = image.convert("RGB").resize(
                (width, round(image.height * width / image.width))
            )
            frames.append(resized.quantize(colors=96))
    frames[0].save(
        args.output,
        save_all=True,
        append_images=frames[1:],
        duration=230,
        loop=0,
        optimize=True,
        disposal=2,
    )
    print("GIF frames:", len(frames), "bytes:", args.output.stat().st_size)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
AERIVA AI — Real Image-to-Video Exercise Clip Generator
Generates step-by-step looping workout MP4s from each exercise's
athlete-*.jpg character image using Google Veo, Runway Gen-4, or Fal Kling.

Usage:
    export GEMINI_API_KEY="your-gemini-key"        # Google Veo (recommended)
    # OR export RUNWAY_API_KEY="your-runway-key"   # Runway Gen-4 Turbo
    # OR export FAL_KEY="your-fal-key"             # Kling Image-to-Video
    python scripts/generate_videos.py
"""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from services.video_generator import (
    EXERCISE_VIDEO_SPECS,
    generate_exercise_video,
    get_configured_video_provider,
)


def main():
    cfg = get_configured_video_provider()
    if not cfg:
        print("No AI Video key detected. Set one of GEMINI_API_KEY (Veo), RUNWAY_API_KEY, or FAL_KEY in .env.")
        sys.exit(1)

    provider, _ = cfg
    print(f"Generating {len(EXERCISE_VIDEO_SPECS)} AI exercise videos using {provider.upper()}...")
    ok_count = 0
    for key in EXERCISE_VIDEO_SPECS:
        print(f" -> Generating {key} from {EXERCISE_VIDEO_SPECS[key]['image']}...")
        res = generate_exercise_video(key)
        if res and res.exists():
            print(f"    Saved: {res}")
            ok_count += 1
        else:
            print(f"    Failed: {key}")

    print(f"Finished: {ok_count}/{len(EXERCISE_VIDEO_SPECS)} AI exercise videos generated.")


if __name__ == "__main__":
    main()

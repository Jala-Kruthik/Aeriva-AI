"""
AERIVA AI — Kinematic Exercise Video Generator
Synthesizes real looping H.264 MP4 workout demonstration videos directly
from the AERIVA athlete posture character images using Pillow + FFmpeg.
"""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
VIDEOS_DIR = FRONTEND_DIR / "videos"

# Normalized exercise profiles: (mp4_filename, source_image_filename, display_title, target_muscles, motion_mode, phases, joints)
EXERCISE_VIDEO_SPECS: Dict[str, dict] = {
    "pushup": {
        "file": "pushup.mp4",
        "image": "athlete-pushup.jpg",
        "title": "INCLINE / KNEE PUSH-UPS",
        "muscles": "CHEST • TRICEPS • CORE",
        "mode": "pushup",
        "cues": ("PLANK READY · BRACE CORE", "LOWER CHEST TO 90°", "HOLD 90° · ELBOWS 45°", "PRESS UP & EXHALE"),
        "joints": [(0.27, 0.44), (0.43, 0.56), (0.58, 0.68), (0.76, 0.62)],
    },
    "squat": {
        "file": "squat.mp4",
        "image": "athlete-squat.jpg",
        "title": "BODYWEIGHT SQUATS TO REACH",
        "muscles": "QUADS • GLUTES • SHOULDERS",
        "mode": "squat",
        "cues": ("STAND TALL · CHEST UP", "HINGE HIPS & DESCEND", "90° PARALLEL HOLD", "DRIVE HEELS · REACH UP"),
        "joints": [(0.48, 0.24), (0.46, 0.50), (0.52, 0.68), (0.49, 0.85)],
    },
    "plank": {
        "file": "plank.mp4",
        "image": "athlete-plank.jpg",
        "title": "FOREARM PLANK HOLD",
        "muscles": "DEEP CORE • SHOULDERS",
        "mode": "plank",
        "cues": ("ALIGN HEAD TO HEELS", "BRACE ABS · SQUEEZE GLUTES", "STEADY NASAL BREATHING", "HOLD NEUTRAL SPINE"),
        "joints": [(0.26, 0.50), (0.45, 0.47), (0.64, 0.50), (0.81, 0.58)],
    },
    "jumping_jacks": {
        "file": "jumping-jacks.mp4",
        "image": "athlete-jumping-jacks.jpg",
        "title": "JUMPING JACKS CARDIO",
        "muscles": "FULL BODY • CARDIO",
        "mode": "jump",
        "cues": ("LIGHT ON BALLS OF FEET", "EXPLODE UP · ARMS WIDE", "FULL OVERHEAD CLAP", "SOFT KNEE LANDING"),
        "joints": [(0.50, 0.21), (0.37, 0.34), (0.63, 0.34), (0.44, 0.69), (0.56, 0.69)],
    },
    "cat_cow": {
        "file": "cat-cow.mp4",
        "image": "athlete-cat-cow.jpg",
        "title": "CAT-COW SPINAL FLOW",
        "muscles": "SPINE • LOWER BACK • CORE",
        "mode": "wave",
        "cues": ("TABLETOP NEUTRAL", "INHALE · ARCH COW POSE", "OPEN CHEST & TAILBONE", "EXHALE · ROUND CAT SPINE"),
        "joints": [(0.30, 0.44), (0.48, 0.49), (0.66, 0.48), (0.34, 0.72)],
    },
    "glute_bridge": {
        "file": "glute-bridge.mp4",
        "image": "athlete-glute-bridge.jpg",
        "title": "GLUTE BRIDGE & CORE",
        "muscles": "GLUTES • HAMSTRINGS",
        "mode": "bridge",
        "cues": ("FEET FLAT · KNEES BENT", "DRIVE HIPS UPWARD", "SQUEEZE GLUTES · 2S HOLD", "LOWER WITH CONTROL"),
        "joints": [(0.28, 0.69), (0.49, 0.52), (0.66, 0.49), (0.76, 0.73)],
    },
    "childs_pose": {
        "file": "childs-pose.mp4",
        "image": "athlete-childs-pose.jpg",
        "title": "CHILD'S POSE HIP OPENER",
        "muscles": "HIPS • LUMBAR • LATS",
        "mode": "breathe",
        "cues": ("SINK HIPS TO HEELS", "EXTEND ARMS FORWARD", "DEEP BELLY INHALE", "RELEASE LOWER BACK"),
        "joints": [(0.28, 0.72), (0.47, 0.60), (0.66, 0.64)],
    },
    "surya_namaskar": {
        "file": "surya-namaskar.mp4",
        "image": "athlete-surya-namaskar.jpg",
        "title": "SURYA NAMASKAR FLOW",
        "muscles": "FULL BODY MOBILITY",
        "mode": "flow",
        "cues": ("INHALE · REACH HIGH", "EXHALE · FORWARD FOLD", "COBRA & DOWNWARD DOG", "RETURN TO HEART CENTER"),
        "joints": [(0.50, 0.25), (0.49, 0.46), (0.50, 0.68), (0.48, 0.85)],
    },
    "warmup": {
        "file": "warmup.mp4",
        "image": "athlete-squat.jpg",
        "title": "DYNAMIC WARMUP & TWISTS",
        "muscles": "SHOULDERS • SPINE • HIPS",
        "mode": "sway",
        "cues": ("BRISK ARM SWINGS", "ROTATE TORSO GENTLY", "OPEN CHEST & RIB CAGE", "WARM JOINTS STEADILY"),
        "joints": [(0.49, 0.24), (0.37, 0.37), (0.61, 0.37), (0.49, 0.66)],
    },
    "walk_jog": {
        "file": "walk-jog.mp4",
        "image": "athlete-jumping-jacks.jpg",
        "title": "BRISK WALK-JOG INTERVALS",
        "muscles": "CARDIO • CALVES • STAMINA",
        "mode": "jump",
        "cues": ("UPRIGHT POSTURE", "DRIVE KNEES IN CADENCE", "LAND SOFTLY MIDFOOT", "STEADY RHYTHMIC BREATH"),
        "joints": [(0.50, 0.23), (0.41, 0.43), (0.59, 0.43), (0.45, 0.74), (0.55, 0.74)],
    },
    "stretching": {
        "file": "stretching.mp4",
        "image": "athlete-childs-pose.jpg",
        "title": "FULL BODY RECOVERY STRETCH",
        "muscles": "POSTERIOR CHAIN • LATS",
        "mode": "breathe",
        "cues": ("RELAX SHOULDERS DOWN", "DEEP DIAPHRAGM INHALE", "LENGTHEN SPINE GENTLY", "EXHALE TENSION AWAY"),
        "joints": [(0.31, 0.69), (0.50, 0.58), (0.68, 0.62)],
    },
}

KEY_ALIASES = {
    "squats": "squat",
    "pushups": "pushup",
    "push-up": "pushup",
    "push_up": "pushup",
    "child_pose": "childs_pose",
    "childs-pose": "childs_pose",
    "glute_bridges": "glute_bridge",
    "glute-bridge": "glute_bridge",
    "jumping-jacks": "jumping_jacks",
    "cat-cow": "cat_cow",
    "surya-namaskar": "surya_namaskar",
    "walk-jog": "walk_jog",
}


def normalize_exercise_key(raw_key: str, title: str = "") -> str:
    k = (raw_key or "").strip().lower().replace(" ", "_")
    if k in EXERCISE_VIDEO_SPECS:
        return k
    if k in KEY_ALIASES:
        return KEY_ALIASES[k]
    text = f"{k} {title}".lower()
    if "push" in text or "incline" in text or "chest" in text:
        return "pushup"
    if "squat" in text or "lunge" in text:
        return "squat"
    if "plank" in text or "core" in text:
        return "plank"
    if "jump" in text or "jack" in text or "high knee" in text:
        return "jumping_jacks"
    if "walk" in text or "jog" in text or "cardio" in text:
        return "walk_jog"
    if "cat" in text or "cow" in text or "spine" in text:
        return "cat_cow"
    if "glute" in text or "bridge" in text or "bird" in text:
        return "glute_bridge"
    if "child" in text or "hip" in text:
        return "childs_pose"
    if "surya" in text or "sun" in text:
        return "surya_namaskar"
    if "warm" in text or "twist" in text:
        return "warmup"
    if "stretch" in text or "cool" in text or "mobility" in text:
        return "stretching"
    return "squat"


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _cover_fit(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    src_w, src_h = img.size
    scale = max(target_w / src_w, target_h / src_h)
    nw, nh = int(round(src_w * scale)), int(round(src_h * scale))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    left = max(0, (nw - target_w) // 2)
    top = max(0, (nh - target_h) // 2)
    return resized.crop((left, top, left + target_w, top + target_h))


def _kinematic_transform(
    mode: str, p: float, stage_w: int, stage_h: int
) -> Tuple[float, float, float, float, float, int]:
    """
    Returns (dx, dy, scale_x, scale_y, angle_deg, cue_index) for normalized loop phase p in [0, 1).
    2 reps per 4.8s video loop (cycle_t in [0, 1) per rep).
    """
    rep_p = (p * 2.0) % 1.0
    # Smooth eccentric -> brief isometric hold -> concentric curve
    if rep_p < 0.40:
        depth = 0.5 * (1 - math.cos(math.pi * (rep_p / 0.40)))
        cue_idx = 1 if depth > 0.25 else 0
    elif rep_p < 0.58:
        depth = 1.0
        cue_idx = 2
    else:
        depth = 0.5 * (1 + math.cos(math.pi * ((rep_p - 0.58) / 0.42)))
        cue_idx = 3 if depth > 0.15 else 0

    if mode == "squat":
        return 0.0, depth * 28.0, 1.0 + depth * 0.055, 1.0 - depth * 0.11, depth * -1.4, cue_idx
    if mode == "pushup":
        return depth * 5.0, depth * 22.0, 1.0 + depth * 0.03, 1.0 - depth * 0.06, depth * 2.2, cue_idx
    if mode == "jump":
        bounce = abs(math.sin(rep_p * math.pi * 2.0))
        sway = math.sin(rep_p * math.pi * 2.0) * 7.0
        return sway, -bounce * 22.0, 1.0 + bounce * 0.06, 1.0 + bounce * 0.05, sway * 0.35, cue_idx
    if mode == "plank":
        breath = math.sin(rep_p * math.pi * 2.0)
        return 0.0, breath * 3.5, 1.0 + breath * 0.015, 1.0 - breath * 0.015, 0.0, int(rep_p * 4) % 4
    if mode == "wave":
        w = math.sin(rep_p * math.pi * 2.0)
        return w * 4.0, w * 9.0, 1.0, 1.0 - w * 0.045, w * 2.4, int(rep_p * 4) % 4
    if mode == "bridge":
        return 0.0, -depth * 20.0, 1.0, 1.0 + depth * 0.045, depth * -2.2, cue_idx
    if mode == "flow":
        return math.sin(rep_p * math.pi * 2.0) * 6.0, -depth * 14.0, 1.0 + depth * 0.03, 1.0 - depth * 0.03, math.sin(rep_p * math.pi * 2.0) * 2.0, cue_idx
    if mode == "sway":
        s = math.sin(rep_p * math.pi * 2.0)
        return s * 14.0, -abs(s) * 9.0, 1.0 + abs(s) * 0.03, 1.0, s * 3.2, int(rep_p * 4) % 4
    # breathe / childs_pose / stretching
    b = 0.5 * (1 - math.cos(rep_p * math.pi * 2.0))
    return 0.0, b * 6.0, 1.0 + b * 0.035, 1.0 - b * 0.025, 0.0, int(rep_p * 4) % 4


def generate_exercise_video(raw_key: str, force: bool = False) -> Path | None:
    """
    Generates a real looping H.264 MP4 video from the exercise's character image.
    Returns Path to the generated .mp4 file.
    """
    key = normalize_exercise_key(raw_key)
    spec = EXERCISE_VIDEO_SPECS[key]
    out_path = VIDEOS_DIR / spec["file"]
    if out_path.exists() and out_path.stat().st_size > 10_000 and not force:
        return out_path

    img_path = FRONTEND_DIR / spec["image"]
    if not img_path.exists():
        img_path = FRONTEND_DIR / "athlete-squat.jpg"
    if not img_path.exists():
        return None

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None

    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

    width, height = 640, 384
    fps = 24
    duration_sec = 4.8
    total_frames = int(fps * duration_sec)

    base_img = Image.open(img_path).convert("RGB")
    # Oversample slightly so motion translations never show empty borders
    canvas_base = _cover_fit(base_img, int(width * 1.12), int(height * 1.12))
    canvas_base = ImageEnhance.Contrast(canvas_base).enhance(1.06)

    font_sm = _load_font(12)
    font_xs = _load_font(10)

    tmp_dir = VIDEOS_DIR / f".tmp_{key}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        for idx in range(total_frames):
            p = idx / total_frames
            dx, dy, sx, sy, angle, cue_idx = _kinematic_transform(spec["mode"], p, width, height)

            # Scale and rotate athlete image cleanly
            tw = max(width, int(round(canvas_base.width * sx)))
            th = max(height, int(round(canvas_base.height * sy)))
            warped = canvas_base.resize((tw, th), Image.Resampling.BILINEAR)
            if abs(angle) > 0.05:
                warped = warped.rotate(angle, resample=Image.Resampling.BILINEAR)

            cx = (warped.width - width) // 2 - int(round(dx))
            cy = (warped.height - height) // 2 - int(round(dy))
            cx = max(0, min(warped.width - width, cx))
            cy = max(0, min(warped.height - height, cy))
            frame = warped.crop((cx, cy, cx + width, cy + height)).convert("RGBA")

            overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)

            # Subtle top & bottom arena HUD bars for crystal-clear readability
            draw.rectangle([0, 0, width, 44], fill=(11, 11, 15, 175))
            draw.rectangle([0, height - 42, width, height], fill=(11, 11, 15, 200))

            # Animated biomechanical tracking skeleton & pulsing joint rings synced with motion
            shifted_joints = []
            for jx, jy in spec["joints"]:
                px = int(jx * width + dx * 0.9)
                py = int(jy * height + dy * 0.9)
                shifted_joints.append((px, py))

            for j_i in range(len(shifted_joints) - 1):
                x1, y1 = shifted_joints[j_i]
                x2, y2 = shifted_joints[j_i + 1]
                draw.line([x1, y1, x2, y2], fill=(198, 255, 0, 175), width=3)

            pulse_r = 8 + int(3 * abs(math.sin(p * math.pi * 4)))
            for px, py in shifted_joints:
                draw.ellipse([px - pulse_r, py - pulse_r, px + pulse_r, py + pulse_r], outline=(0, 209, 160, 200), width=2)
                draw.ellipse([px - 4, py - 4, px + 4, py + 4], fill=(198, 255, 0, 240))

            # Top Left: Active Phase Cue Pill
            cue_text = spec["cues"][cue_idx % len(spec["cues"])]
            pill_color = (255, 77, 46, 235) if cue_idx == 2 else (198, 255, 0, 235)
            pill_txt_color = (255, 255, 255, 255) if cue_idx == 2 else (11, 11, 15, 255)
            draw.rounded_rectangle([12, 9, 250, 35], radius=13, fill=pill_color, outline=(11, 11, 15, 255), width=2)
            draw.text((22, 15), cue_text[:28], fill=pill_txt_color, font=font_sm)

            # Top Right: Rep counter & AI Video Demo badge
            rep_num = 1 if p < 0.5 else 2
            right_label = f"AI DEMO · REP {rep_num}/2"
            draw.rounded_rectangle([width - 166, 9, width - 12, 35], radius=13, fill=(0, 209, 160, 235), outline=(11, 11, 15, 255), width=2)
            draw.text((width - 154, 15), right_label, fill=(11, 11, 15, 255), font=font_sm)

            # Bottom Bar: Exercise Title, Muscle Target & Live Cadence Progress
            draw.text((14, height - 35), f"{spec['title']}  •  {spec['muscles']}", fill=(244, 241, 234, 255), font=font_xs)
            bar_x1, bar_y1, bar_x2, bar_y2 = 14, height - 16, width - 14, height - 8
            draw.rounded_rectangle([bar_x1, bar_y1, bar_x2, bar_y2], radius=4, fill=(51, 65, 85, 220))
            fill_w = max(8, int((bar_x2 - bar_x1) * p))
            draw.rounded_rectangle([bar_x1, bar_y1, bar_x1 + fill_w, bar_y2], radius=4, fill=(198, 255, 0, 255))

            composed = Image.alpha_composite(frame, overlay).convert("RGB")
            composed.save(tmp_dir / f"frame_{idx:04d}.png", format="PNG")

        cmd = [
            ffmpeg_bin,
            "-y",
            "-framerate", str(fps),
            "-i", str(tmp_dir / "frame_%04d.png"),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-profile:v", "baseline",
            "-level", "3.0",
            "-crf", "24",
            "-preset", "fast",
            "-movflags", "+faststart",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def generate_all_exercise_videos(force: bool = False) -> Dict[str, str]:
    results = {}
    for key in EXERCISE_VIDEO_SPECS:
        p = generate_exercise_video(key, force=force)
        if p and p.exists():
            results[key] = f"/static/videos/{p.name}"
    return results


if __name__ == "__main__":
    generated = generate_all_exercise_videos(force=True)
    print(f"Generated {len(generated)} AI exercise videos:")
    for k, url in generated.items():
        print(f"  - {k}: {url}")

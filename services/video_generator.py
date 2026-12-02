"""
AERIVA AI — Real Image-to-Video Exercise Generator
Uses each exercise's athlete character image (athlete-*.jpg) with real
Image-to-Video generative AI models:
  - Google Veo (GEMINI_API_KEY or AERIVA_VIDEO_API_KEY)
  - Runway Gen-3 / Gen-4 (RUNWAY_API_KEY or AERIVA_VIDEO_API_KEY)
  - Fal.ai / Kling (FAL_KEY or AERIVA_VIDEO_API_KEY)
Never synthesizes fake shaking-photo clips.
"""

from __future__ import annotations

import base64
import os
import time
from pathlib import Path
from typing import Dict

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
VIDEOS_DIR = FRONTEND_DIR / "videos"

EXERCISE_VIDEO_SPECS: Dict[str, dict] = {
    "pushup": {
        "file": "pushup.mp4",
        "image": "athlete-pushup.jpg",
        "title": "INCLINE / KNEE PUSH-UPS",
        "muscles": "CHEST • TRICEPS • CORE",
        "cues": ("PLANK READY · BRACE CORE", "LOWER CHEST TO 90°", "HOLD 90° · ELBOWS 45°", "PRESS UP & EXHALE"),
        "ai_prompt": "Animate this exact athletic trainer character performing smooth step-by-step push-ups in the same gym studio: lower chest steadily until elbows reach 90 degrees, pause briefly, press back up to full arm extension, stable camera, natural full-body joint articulation, seamless loop.",
    },
    "squat": {
        "file": "squat.mp4",
        "image": "athlete-squat.jpg",
        "title": "BODYWEIGHT SQUATS TO REACH",
        "muscles": "QUADS • GLUTES • SHOULDERS",
        "cues": ("STAND TALL · CHEST UP", "HINGE HIPS & DESCEND", "90° PARALLEL HOLD", "DRIVE HEELS · REACH UP"),
        "ai_prompt": "Animate this exact athletic trainer character performing smooth step-by-step bodyweight squats in the same gym: hinge hips back, bend knees down to 90 degrees parallel thighs with knees tracking toes, then stand tall reaching arms overhead, steady camera, seamless loop.",
    },
    "plank": {
        "file": "plank.mp4",
        "image": "athlete-plank.jpg",
        "title": "FOREARM PLANK HOLD",
        "muscles": "DEEP CORE • SHOULDERS",
        "cues": ("ALIGN HEAD TO HEELS", "BRACE ABS · SQUEEZE GLUTES", "STEADY NASAL BREATHING", "HOLD NEUTRAL SPINE"),
        "ai_prompt": "Animate this exact athletic trainer holding a strict forearm plank with subtle realistic diaphragmatic breathing, core engagement, and slight shoulder stabilization micro-motion, steady camera, seamless loop.",
    },
    "jumping_jacks": {
        "file": "jumping-jacks.mp4",
        "image": "athlete-jumping-jacks.jpg",
        "title": "JUMPING JACKS CARDIO",
        "muscles": "FULL BODY • CARDIO",
        "cues": ("FEET TOGETHER · ARMS DOWN", "JUMP WIDE · SWEEP ARMS UP", "CLAP OVERHEAD PEAK", "LAND SOFTLY · RETURN"),
        "ai_prompt": "Animate this exact athletic trainer character performing full rhythmic jumping jacks step by step: start feet together arms down, jump legs wide while sweeping both arms overhead cleanly, then jump back smoothly with knees soft, steady wide framing showing head to toes, seamless loop.",
    },
    "cat_cow": {
        "file": "cat-cow.mp4",
        "image": "athlete-cat-cow.jpg",
        "title": "CAT-COW SPINAL FLOW",
        "muscles": "SPINE • LOWER BACK • CORE",
        "cues": ("TABLETOP NEUTRAL", "INHALE · ARCH COW POSE", "OPEN CHEST & TAILBONE", "EXHALE · ROUND CAT SPINE"),
        "ai_prompt": "Animate this exact trainer on a yoga mat performing slow controlled cat-cow spinal flexion and extension step by step: inhale dipping belly and lifting chest/head into cow pose, exhale rounding spine high and tucking chin into cat pose, steady side camera, seamless loop.",
    },
    "glute_bridge": {
        "file": "glute-bridge.mp4",
        "image": "athlete-glute-bridge.jpg",
        "title": "GLUTE BRIDGE & CORE",
        "muscles": "GLUTES • HAMSTRINGS",
        "cues": ("FEET FLAT · KNEES BENT", "DRIVE HIPS UPWARD", "SQUEEZE GLUTES · 2S HOLD", "LOWER WITH CONTROL"),
        "ai_prompt": "Animate this exact trainer lying supine on a yoga mat performing glute bridges step by step: drive through heels lifting hips smoothly into a straight knee-to-shoulder bridge, hold 2 seconds at the top, lower hips slowly to mat, steady side camera, seamless loop.",
    },
    "childs_pose": {
        "file": "childs-pose.mp4",
        "image": "athlete-childs-pose.jpg",
        "title": "CHILD'S POSE HIP OPENER",
        "muscles": "HIPS • LUMBAR • LATS",
        "cues": ("SINK HIPS TO HEELS", "EXTEND ARMS FORWARD", "DEEP BELLY INHALE", "RELEASE LOWER BACK"),
        "ai_prompt": "Animate this exact trainer in child's pose gently sinking hips back onto heels, walking fingertips slightly forward, and breathing deeply into ribcage expansion, serene steady camera, seamless loop.",
    },
    "surya_namaskar": {
        "file": "surya-namaskar.mp4",
        "image": "athlete-surya-namaskar.jpg",
        "title": "SURYA NAMASKAR FLOW",
        "muscles": "FULL BODY MOBILITY",
        "cues": ("INHALE · REACH HIGH", "EXHALE · FORWARD FOLD", "COBRA & DOWNWARD DOG", "RETURN TO HEART CENTER"),
        "ai_prompt": "Animate this exact trainer flowing smoothly through Sun Salutation yoga postures step by step: prayer pose, overhead reach, forward fold, plank, cobra upward stretch, downward facing dog, and return, steady camera, seamless loop.",
    },
    "warmup": {
        "file": "warmup.mp4",
        "image": "athlete-squat.jpg",
        "title": "DYNAMIC WARMUP & TWISTS",
        "muscles": "SHOULDERS • SPINE • HIPS",
        "cues": ("BRISK ARM SWINGS", "ROTATE TORSO GENTLY", "OPEN CHEST & RIB CAGE", "WARM JOINTS STEADILY"),
        "ai_prompt": "Animate this exact trainer performing a brisk standing dynamic warmup with controlled arm circles, shoulder rolls, and torso rotations step by step, steady full-body framing, seamless loop.",
    },
    "walk_jog": {
        "file": "walk-jog.mp4",
        "image": "athlete-jumping-jacks.jpg",
        "title": "BRISK WALK-JOG INTERVALS",
        "muscles": "CARDIO • CALVES • STAMINA",
        "cues": ("UPRIGHT POSTURE", "DRIVE KNEES IN CADENCE", "LAND SOFTLY MIDFOOT", "STEADY RHYTHMIC BREATH"),
        "ai_prompt": "Animate this exact trainer jogging lightly in place with natural alternating high-knee stride and synchronized arm swings step by step, steady full-body framing, seamless loop.",
    },
    "stretching": {
        "file": "stretching.mp4",
        "image": "athlete-childs-pose.jpg",
        "title": "FULL BODY RECOVERY STRETCH",
        "muscles": "POSTERIOR CHAIN • LATS",
        "cues": ("RELAX SHOULDERS DOWN", "DEEP DIAPHRAGM INHALE", "LENGTHEN SPINE GENTLY", "EXHALE TENSION AWAY"),
        "ai_prompt": "Animate this exact trainer performing gentle full-body cool-down stretches with overhead elongation and calm deep breathing, steady camera, seamless loop.",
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


def has_real_exercise_video(raw_key: str, title: str = "") -> bool:
    key = normalize_exercise_key(raw_key, title)
    path = VIDEOS_DIR / EXERCISE_VIDEO_SPECS[key]["file"]
    return path.exists() and path.stat().st_size > 20_000


def get_configured_video_provider() -> tuple[str, str] | None:
    """Returns (provider_name, api_key) if a true Image-to-Video AI key is configured."""
    explicit_provider = os.getenv("AERIVA_VIDEO_PROVIDER", "").strip().lower()
    explicit_key = os.getenv("AERIVA_VIDEO_API_KEY", "").strip()
    if explicit_key:
        return (explicit_provider or "runway", explicit_key)
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        return ("veo", gemini_key)
    runway_key = os.getenv("RUNWAY_API_KEY", "").strip()
    if runway_key:
        return ("runway", runway_key)
    fal_key = os.getenv("FAL_KEY", "").strip()
    if fal_key:
        return ("kling", fal_key)
    return None


def _generate_with_runway(api_key: str, img_path: Path, prompt: str, out_path: Path) -> bool:
    img_b64 = base64.b64encode(img_path.read_bytes()).decode()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Runway-Version": "2024-11-06",
    }
    resp = requests.post(
        "https://api.dev.runwayml.com/v1/image_to_video",
        headers=headers,
        json={
            "promptImage": f"data:image/jpeg;base64,{img_b64}",
            "promptText": prompt,
            "model": "gen4_turbo",
            "duration": 5,
            "ratio": "1280:720",
        },
        timeout=30,
    )
    resp.raise_for_status()
    task_id = resp.json().get("id")
    if not task_id:
        return False
    for _ in range(90):
        time.sleep(4)
        st = requests.get(f"https://api.dev.runwayml.com/v1/tasks/{task_id}", headers=headers, timeout=15).json()
        if st.get("status") == "SUCCEEDED" and st.get("output"):
            out_path.write_bytes(requests.get(st["output"][0], timeout=60).content)
            return True
        if st.get("status") in ("FAILED", "CANCELLED"):
            return False
    return False


def _generate_with_veo(api_key: str, img_path: Path, prompt: str, out_path: Path) -> bool:
    img_b64 = base64.b64encode(img_path.read_bytes()).decode()
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    resp = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/models/veo-2.0-generate-001:predictLongRunning",
        headers=headers,
        json={
            "instances": [{
                "prompt": prompt,
                "image": {"bytesBase64Encoded": img_b64, "mimeType": "image/jpeg"},
            }],
            "parameters": {"aspectRatio": "16:9", "durationSeconds": 6},
        },
        timeout=30,
    )
    resp.raise_for_status()
    op_name = resp.json().get("name")
    if not op_name:
        return False
    for _ in range(90):
        time.sleep(5)
        st = requests.get(f"https://generativelanguage.googleapis.com/v1beta/{op_name}", headers=headers, timeout=15).json()
        if st.get("done"):
            samples = st.get("response", {}).get("generateVideoResponse", {}).get("generatedSamples", [])
            if samples:
                uri = samples[0].get("video", {}).get("uri")
                if uri:
                    vid_resp = requests.get(uri, headers={"x-goog-api-key": api_key}, timeout=90)
                    vid_resp.raise_for_status()
                    out_path.write_bytes(vid_resp.content)
                    return True
            return False
    return False


def _generate_with_kling_fal(api_key: str, img_path: Path, prompt: str, out_path: Path) -> bool:
    img_b64 = base64.b64encode(img_path.read_bytes()).decode()
    headers = {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}
    resp = requests.post(
        "https://queue.fal.run/fal-ai/kling-video/v1.6/standard/image-to-video",
        headers=headers,
        json={
            "prompt": prompt,
            "image_url": f"data:image/jpeg;base64,{img_b64}",
            "duration": "5",
            "aspect_ratio": "16:9",
        },
        timeout=30,
    )
    resp.raise_for_status()
    status_url = resp.json().get("status_url")
    if not status_url:
        return False
    for _ in range(90):
        time.sleep(4)
        st = requests.get(status_url, headers=headers, timeout=15).json()
        if st.get("status") == "COMPLETED":
            result_url = st.get("response_url")
            res = requests.get(result_url, headers=headers, timeout=20).json() if result_url else st
            vid_url = (res.get("video") or {}).get("url")
            if vid_url:
                out_path.write_bytes(requests.get(vid_url, timeout=90).content)
                return True
            return False
        if st.get("status") in ("FAILED", "CANCELLED"):
            return False
    return False


def generate_exercise_video(raw_key: str, force: bool = False) -> Path | None:
    """
    Returns an existing real AI-generated .mp4 clip, or calls a configured
    Image-to-Video provider (Veo / Runway / Kling) using that exercise's athlete image.
    Returns None if no Video AI provider key is configured.
    """
    key = normalize_exercise_key(raw_key)
    spec = EXERCISE_VIDEO_SPECS[key]
    out_path = VIDEOS_DIR / spec["file"]
    if out_path.exists() and out_path.stat().st_size > 20_000 and not force:
        return out_path

    cfg = get_configured_video_provider()
    if not cfg:
        return None

    provider, api_key = cfg
    img_path = FRONTEND_DIR / spec["image"]
    if not img_path.exists():
        return None
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

    ok = False
    if provider == "veo":
        ok = _generate_with_veo(api_key, img_path, spec["ai_prompt"], out_path)
    elif provider == "kling":
        ok = _generate_with_kling_fal(api_key, img_path, spec["ai_prompt"], out_path)
    else:
        ok = _generate_with_runway(api_key, img_path, spec["ai_prompt"], out_path)

    return out_path if (ok and out_path.exists()) else None

"""
AERIVA AI — Real-Human AI Exercise Video Generator
Generates photorealistic looping MP4 videos of a REAL HUMAN fitness coach
performing each exercise step-by-step with proper form.

Supported AI Video providers (set one in .env):
  - GEMINI_API_KEY   -> Google Gemini Omni 1.2 Flash (via Gemini API plugin) or Veo
  - RUNWAY_API_KEY   -> Runway Gen-4 Turbo text-to-video
  - FAL_KEY          -> Kling text-to-video via Fal.ai
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
VIDEOS_DIR = FRONTEND_DIR / "videos"
OMNI_PLUGIN_SCRIPT = (
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "gemini-api"
    / "skills"
    / "gemini-omni-flash-api"
    / "scripts"
    / "video"
    / "generate_video.py"
)

EXERCISE_VIDEO_SPECS: Dict[str, dict] = {
    "pushup": {
        "file": "pushup.mp4",
        "image": "athlete-pushup.jpg",
        "title": "INCLINE / KNEE PUSH-UPS",
        "muscles": "CHEST • TRICEPS • CORE",
        "cues": ("PLANK READY · BRACE CORE", "LOWER CHEST TO 90°", "HOLD 90° · ELBOWS 45°", "PRESS UP & EXHALE"),
        "ai_prompt": "Photorealistic real human personal trainer in athletic gym wear performing strict push-ups on a fitness mat, side-angle full-body shot, lowering chest steadily to 90-degree elbow bend then pressing smoothly back up, bright clean studio gym, steady tripod camera, no text overlays, seamless loop.",
    },
    "squat": {
        "file": "squat.mp4",
        "image": "athlete-squat.jpg",
        "title": "BODYWEIGHT SQUATS TO REACH",
        "muscles": "QUADS • GLUTES • SHOULDERS",
        "cues": ("STAND TALL · CHEST UP", "HINGE HIPS & DESCEND", "90° PARALLEL HOLD", "DRIVE HEELS · REACH UP"),
        "ai_prompt": "Photorealistic real human fitness coach in athletic wear performing bodyweight squats to overhead arm reach, three-quarter front full-body view from head to sneakers, hinging hips back until thighs are parallel to floor then standing tall reaching arms overhead, bright modern gym, steady tripod camera, no text overlays, seamless loop.",
    },
    "plank": {
        "file": "plank.mp4",
        "image": "athlete-plank.jpg",
        "title": "FOREARM PLANK HOLD",
        "muscles": "DEEP CORE • SHOULDERS",
        "cues": ("ALIGN HEAD TO HEELS", "BRACE ABS · SQUEEZE GLUTES", "STEADY NASAL BREATHING", "HOLD NEUTRAL SPINE"),
        "ai_prompt": "Photorealistic real human athlete holding a perfect forearm plank on a dark exercise mat, side full-body view showing straight line from head to heels, subtle realistic breathing motion, bright clean gym studio, steady tripod camera, no text overlays, seamless loop.",
    },
    "jumping_jacks": {
        "file": "jumping-jacks.mp4",
        "image": "athlete-jumping-jacks.jpg",
        "title": "JUMPING JACKS CARDIO",
        "muscles": "FULL BODY • CARDIO",
        "cues": ("FEET TOGETHER · ARMS DOWN", "JUMP WIDE · SWEEP ARMS UP", "CLAP OVERHEAD PEAK", "LAND SOFTLY · RETURN"),
        "ai_prompt": "Photorealistic real human fitness trainer performing crisp full-body jumping jacks, front wide camera showing full body head to shoes, jumping feet wide while clapping arms overhead then returning smoothly with soft knees, bright clean gym studio, steady tripod camera, no text overlays, seamless loop.",
    },
    "cat_cow": {
        "file": "cat-cow.mp4",
        "image": "athlete-cat-cow.jpg",
        "title": "CAT-COW SPINAL FLOW",
        "muscles": "SPINE • LOWER BACK • CORE",
        "cues": ("TABLETOP NEUTRAL", "INHALE · ARCH COW POSE", "OPEN CHEST & TAILBONE", "EXHALE · ROUND CAT SPINE"),
        "ai_prompt": "Photorealistic real human yoga instructor on a mat performing slow controlled cat-cow spinal stretch, side full-body view, alternating between arching belly down with chest lifted and rounding upper spine high with chin tucked, serene sunlit studio, steady tripod camera, no text overlays, seamless loop.",
    },
    "glute_bridge": {
        "file": "glute-bridge.mp4",
        "image": "athlete-glute-bridge.jpg",
        "title": "GLUTE BRIDGE & CORE",
        "muscles": "GLUTES • HAMSTRINGS",
        "cues": ("FEET FLAT · KNEES BENT", "DRIVE HIPS UPWARD", "SQUEEZE GLUTES · 2S HOLD", "LOWER WITH CONTROL"),
        "ai_prompt": "Photorealistic real human fitness trainer lying on a mat with knees bent performing glute bridges, side full-body camera, driving hips smoothly upward into a straight shoulder-to-knee bridge, pausing briefly at the top, and lowering slowly, bright clean studio, steady tripod camera, no text overlays, seamless loop.",
    },
    "childs_pose": {
        "file": "childs-pose.mp4",
        "image": "athlete-childs-pose.jpg",
        "title": "CHILD'S POSE HIP OPENER",
        "muscles": "HIPS • LUMBAR • LATS",
        "cues": ("SINK HIPS TO HEELS", "EXTEND ARMS FORWARD", "DEEP BELLY INHALE", "RELEASE LOWER BACK"),
        "ai_prompt": "Photorealistic real human yoga coach resting in deep child's pose on a mat, side full-body view, hips settled onto heels with arms extended forward and gentle slow breathing expansion along the ribcage, calm sunlit studio, steady tripod camera, no text overlays, seamless loop.",
    },
    "surya_namaskar": {
        "file": "surya-namaskar.mp4",
        "image": "athlete-surya-namaskar.jpg",
        "title": "SURYA NAMASKAR FLOW",
        "muscles": "FULL BODY MOBILITY",
        "cues": ("INHALE · REACH HIGH", "EXHALE · FORWARD FOLD", "COBRA & DOWNWARD DOG", "RETURN TO HEART CENTER"),
        "ai_prompt": "Photorealistic real human yoga practitioner flowing smoothly through Sun Salutation (Surya Namaskar) on a mat, side full-body view, moving cleanly from overhead reach to forward fold, plank, cobra upward stretch, and downward facing dog, bright peaceful studio, steady tripod camera, no text overlays, seamless loop.",
    },
    "warmup": {
        "file": "warmup.mp4",
        "image": "athlete-squat.jpg",
        "title": "DYNAMIC WARMUP & TWISTS",
        "muscles": "SHOULDERS • SPINE • HIPS",
        "cues": ("BRISK ARM SWINGS", "ROTATE TORSO GENTLY", "OPEN CHEST & RIB CAGE", "WARM JOINTS STEADILY"),
        "ai_prompt": "Photorealistic real human athletic coach performing a standing dynamic warmup with controlled arm circles and torso twists, full-body front view head to sneakers, bright clean gym studio, steady tripod camera, no text overlays, seamless loop.",
    },
    "walk_jog": {
        "file": "walk-jog.mp4",
        "image": "athlete-jumping-jacks.jpg",
        "title": "BRISK WALK-JOG INTERVALS",
        "muscles": "CARDIO • CALVES • STAMINA",
        "cues": ("UPRIGHT POSTURE", "DRIVE KNEES IN CADENCE", "LAND SOFTLY MIDFOOT", "STEADY RHYTHMIC BREATH"),
        "ai_prompt": "Photorealistic real human athlete jogging lightly in place with rhythmic knee lift and natural opposite-arm swing, full-body three-quarter front view, bright clean studio gym, steady tripod camera, no text overlays, seamless loop.",
    },
    "stretching": {
        "file": "stretching.mp4",
        "image": "athlete-childs-pose.jpg",
        "title": "FULL BODY RECOVERY STRETCH",
        "muscles": "POSTERIOR CHAIN • LATS",
        "cues": ("RELAX SHOULDERS DOWN", "DEEP DIAPHRAGM INHALE", "LENGTHEN SPINE GENTLY", "EXHALE TENSION AWAY"),
        "ai_prompt": "Photorealistic real human fitness coach performing slow standing overhead reach and gentle side-bend cool-down stretches, full-body front view, calm bright studio gym, steady tripod camera, no text overlays, seamless loop.",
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
    """Returns (provider_name, api_key) if a true AI Video key is configured."""
    explicit_provider = os.getenv("AERIVA_VIDEO_PROVIDER", "").strip().lower()
    explicit_key = os.getenv("AERIVA_VIDEO_API_KEY", "").strip()
    if explicit_key:
        return (explicit_provider or "gemini_omni", explicit_key)
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        return ("gemini_omni", gemini_key)
    runway_key = os.getenv("RUNWAY_API_KEY", "").strip()
    if runway_key:
        return ("runway", runway_key)
    fal_key = os.getenv("FAL_KEY", "").strip()
    if fal_key:
        return ("kling", fal_key)
    return None


def _generate_with_gemini_omni(api_key: str, prompt: str, out_path: Path) -> bool:
    """Uses Gemini Omni 1.2 Flash text-to-video (real human trainer) via plugin script or Veo fallback."""
    if OMNI_PLUGIN_SCRIPT.exists():
        env = dict(os.environ)
        env["GEMINI_API_KEY"] = api_key
        res = subprocess.run(
            [
                sys.executable,
                str(OMNI_PLUGIN_SCRIPT),
                prompt,
                "--duration", "8",
                "--aspect-ratio", "16:9",
                "--resolution", "720p",
                "--output", str(out_path),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if res.returncode == 0 and out_path.exists() and out_path.stat().st_size > 20_000:
            return True
    return _generate_with_veo(api_key, prompt, out_path)


def _generate_with_runway(api_key: str, prompt: str, out_path: Path) -> bool:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Runway-Version": "2024-11-06",
    }
    resp = requests.post(
        "https://api.dev.runwayml.com/v1/text_to_video",
        headers=headers,
        json={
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


def _generate_with_veo(api_key: str, prompt: str, out_path: Path) -> bool:
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    resp = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/models/veo-2.0-generate-001:predictLongRunning",
        headers=headers,
        json={
            "instances": [{"prompt": prompt}],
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


def _generate_with_kling_fal(api_key: str, prompt: str, out_path: Path) -> bool:
    headers = {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}
    resp = requests.post(
        "https://queue.fal.run/fal-ai/kling-video/v1.6/standard/text-to-video",
        headers=headers,
        json={
            "prompt": prompt,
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
    Returns an existing real-human AI-generated .mp4 clip, or generates one
    via Gemini Omni 1.2 Flash / Veo / Runway / Kling if an API key is configured.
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
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

    ok = False
    if provider in ("gemini_omni", "omni", "gemini"):
        ok = _generate_with_gemini_omni(api_key, spec["ai_prompt"], out_path)
    elif provider == "veo":
        ok = _generate_with_veo(api_key, spec["ai_prompt"], out_path)
    elif provider == "kling":
        ok = _generate_with_kling_fal(api_key, spec["ai_prompt"], out_path)
    else:
        ok = _generate_with_runway(api_key, spec["ai_prompt"], out_path)

    return out_path if (ok and out_path.exists()) else None

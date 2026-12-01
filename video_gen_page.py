"""AI Video Generator — 3rd tool for AI Shorts Studio (PROTOTYPE).

Free text-to-video / image-to-video generation, up to 30 seconds.

Backend strategy (see BACKEND_TEST.md for the verified research):
  PRIMARY  : Public Hugging Face Spaces via gradio_client (works anonymously;
             a free HF token, when present, only raises the ZeroGPU quota).
  FALLBACK : Hugging Face Inference API (router.huggingface.co/hf-inference).
             Anonymous calls are rejected with HTTP 401 (verified 2026-12-02),
             so this route stays disabled until st.secrets["HF_TOKEN"] exists.

No paid service is used anywhere. No free model generates 30s in one call, so
longer videos are built from sequential ~5s clips stitched locally with FFmpeg
(same subprocess/shell-string style as clipping_page.py).

The HF token is read ONLY from Streamlit secrets (or the HF_TOKEN environment
variable for local testing). Never hardcode a token in this file.
"""

import base64
import math
import os
import shutil
import subprocess
import tempfile
import time

import streamlit as st

# gradio_client / requests are NEW dependencies (see requirements_notes.md).
# Import them lazily inside the backend functions so this page still renders
# (with an explanatory error) if they are not installed yet.


# ============================== config ==============================

CLIP_SECONDS = 5  # nominal length of one generated clip

# Chosen aspect -> final stitched canvas (width, height)
ASPECT_CANVAS = {
    "9:16 (Vertical)": (720, 1280),
    "16:9 (Landscape)": (1280, 720),
    "1:1 (Square)": (960, 960),
}

# Model registry. "route" is "space" (gradio) or "inference" (HF router).
# "modes" lists which tabs may use the model.
MODELS = {
    "LTX-Video — fast (official Lightricks Space)": {
        "route": "space",
        "space": "Lightricks/ltx-video-distilled",
        "modes": ("t2v", "i2v"),
        "note": "Fast distilled model. ~5s clips, 704x512 class output.",
    },
    "CogVideoX-5B — quality (official Z.ai Space)": {
        "route": "space",
        "space": "zai-org/CogVideoX-5B-Space",
        "modes": ("t2v", "i2v"),
        "note": "Fixed 720x480 output, ~6s clips. Slower but steadier motion.",
    },
    "Wan 2.2 Fast — image-to-video only (community Space)": {
        "route": "space",
        "space": "prithivMLmods/Wan2.2-Fast",
        "modes": ("i2v",),
        "note": "Community Space, experimental. Image-to-video only.",
    },
    "Wan 2.1 1.3B — HF Inference API (needs HF_TOKEN)": {
        "route": "inference",
        "model": "Wan-AI/Wan2.1-T2V-1.3B",
        "modes": ("t2v",),
        "note": "Serverless API fallback. ~5s at 480p. Uses the monthly free credit pool.",
    },
    "ZeroScope v2 — HF Inference API (needs HF_TOKEN)": {
        "route": "inference",
        "model": "cerspense/zeroscope_v2_576w",
        "modes": ("t2v",),
        "note": "Small/older model, 576x320. Last-resort fallback.",
    },
}

DEFAULT_NEGATIVE = "worst quality, inconsistent motion, blurry, jittery, distorted"


# ============================== secrets ==============================

def _get_hf_token():
    """Return the HF token from Streamlit secrets / env, or None.

    Never raises: st.secrets throws when no secrets file exists at all.
    """
    try:
        token = st.secrets["HF_TOKEN"]
        if token:
            return str(token).strip()
    except Exception:
        pass
    env_token = os.environ.get("HF_TOKEN")
    if env_token:
        return env_token.strip()
    return None


# ============================== backend: Spaces (gradio) ==============================

def _gradio_client(space_id, token):
    from gradio_client import Client

    # hf_token is optional: anonymous works, a free token raises ZeroGPU quota.
    try:
        return Client(space_id, hf_token=token)
    except TypeError:
        return Client(space_id)


def _extract_video_path(result):
    """gradio results vary: str path, {'path': ...} dict, or a tuple whose
    first element is one of those. Return a local file path or None."""
    if result is None:
        return None
    if isinstance(result, (list, tuple)):
        for item in result:
            path = _extract_video_path(item)
            if path:
                return path
        return None
    if isinstance(result, dict):
        return result.get("path") or result.get("video") or None
    if isinstance(result, str) and os.path.exists(result):
        return result
    return None


def _gen_clip_ltx(client, mode, prompt, negative, image_path, aspect, seed):
    """One clip from Lightricks/ltx-video-distilled.

    Endpoint signatures verified 2026-12-02 via /gradio_api/info.
    NOTE (unverified without submitting a job): the `mode` string for the
    /text_to_video endpoint is assumed to be "text-to-video" (the Space's
    shared default is "image-to-video"); ui_frames_to_use is left at the
    Space default of 9. If the first live test errors, check these two first.
    """
    from gradio_client import handle_file

    width, height = ASPECT_CANVAS[aspect]
    # LTX works in multiples of 32 and prefers modest sizes; scale canvas down.
    lw = max(320, (width // 4) // 32 * 32)
    lh = max(320, (height // 4) // 32 * 32)
    common = dict(
        prompt=prompt,
        negative_prompt=negative or DEFAULT_NEGATIVE,
        input_video_filepath=None,
        height_ui=lh,
        width_ui=lw,
        duration_ui=CLIP_SECONDS,
        ui_frames_to_use=9,
        seed_ui=int(seed),
        randomize_seed=True,
        ui_guidance_scale=1,
        improve_texture_flag=True,
    )
    if mode == "t2v":
        result = client.predict(
            input_image_filepath=None,
            mode="text-to-video",
            api_name="/text_to_video",
            **common,
        )
    else:
        result = client.predict(
            input_image_filepath=handle_file(image_path),
            mode="image-to-video",
            api_name="/image_to_video",
            **common,
        )
    return _extract_video_path(result)


def _gen_clip_cogvideox(client, mode, prompt, negative, image_path, aspect, seed):
    """One clip from zai-org/CogVideoX-5B-Space (/generate).

    image_input=None means text-to-video. Output is fixed 720x480 (~6s);
    the stitch step normalises it to the chosen aspect canvas.
    """
    from gradio_client import handle_file

    image_arg = handle_file(image_path) if (mode == "i2v" and image_path) else None
    result = client.predict(
        prompt=prompt,
        image_input=image_arg,
        video_input=None,
        video_strength=0.8,
        seed_value=-1,
        scale_status=False,
        rife_status=False,
        api_name="/generate",
    )
    return _extract_video_path(result)


def _gen_clip_wan_fast(client, mode, prompt, negative, image_path, aspect, seed):
    """One clip from prithivMLmods/Wan2.2-Fast (/generate_video, I2V only).

    The Space takes the image as a base64 string, not a file upload.
    """
    with open(image_path, "rb") as fh:
        image_b64 = base64.b64encode(fh.read()).decode("ascii")
    result = client.predict(
        image_b64=image_b64,
        prompt=prompt,
        steps=8,
        negative_prompt=negative or DEFAULT_NEGATIVE,
        duration_seconds=CLIP_SECONDS,
        guidance_scale=1.0,
        guidance_scale_2=1.0,
        seed=int(seed),
        randomize_seed=True,
        api_name="/generate_video",
    )
    return _extract_video_path(result)


_SPACE_GENERATORS = {
    "Lightricks/ltx-video-distilled": _gen_clip_ltx,
    "zai-org/CogVideoX-5B-Space": _gen_clip_cogvideox,
    "prithivMLmods/Wan2.2-Fast": _gen_clip_wan_fast,
}


# ============================== backend: HF Inference API (fallback) ==============================

def _gen_clip_inference(model_id, prompt, token, out_path, timeout=600):
    """One text-to-video clip via the HF router. Requires a token:
    anonymous calls return HTTP 401 (verified). Returns out_path or None."""
    import requests

    url = f"https://router.huggingface.co/hf-inference/models/{model_id}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload = {"inputs": prompt}
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = requests.post(url, headers=headers, json=payload, timeout=120)
        content_type = resp.headers.get("Content-Type", "")
        if resp.status_code == 200 and "video" in content_type:
            with open(out_path, "wb") as fh:
                fh.write(resp.content)
            return out_path
        if resp.status_code == 503:
            # Model loading on the free serverless pool — wait and retry.
            try:
                wait = float(resp.json().get("estimated_time", 20))
            except Exception:
                wait = 20
            time.sleep(min(wait, 60))
            continue
        raise RuntimeError(
            f"Inference API HTTP {resp.status_code}: {resp.text[:300]}"
        )
    raise RuntimeError("Inference API timed out (model stayed in loading state).")


# ============================== FFmpeg stitching ==============================

def _probe_duration(path):
    """Seconds (float) via ffprobe when available, else None."""
    if shutil.which("ffprobe"):
        r = subprocess.run(
            f'ffprobe -v error -show_entries format=duration '
            f'-of default=noprint_wrappers=1:nokey=1 "{path}"',
            shell=True, capture_output=True, text=True,
        )
        try:
            return float(r.stdout.strip())
        except Exception:
            return None
    return None


def _normalize_clip(src, dst, width, height):
    """Scale/pad one clip to the shared canvas so concat/xfade is safe."""
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
        f"fps=24,setsar=1,format=yuv420p"
    )
    cmd = (
        f'ffmpeg -y -i "{src}" -vf "{vf}" -an '
        f'-c:v libx264 -preset veryfast -crf 20 "{dst}"'
    )
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(dst)


def _stitch_clips(clip_paths, workdir, width, height, target_seconds, use_fades):
    """Normalise + join clips, trim to target_seconds. Returns final path or None."""
    norm = []
    for i, path in enumerate(clip_paths):
        dst = os.path.join(workdir, f"norm_{i:02d}.mp4")
        if _normalize_clip(path, dst, width, height):
            norm.append(dst)
    if not norm:
        return None

    joined = os.path.join(workdir, "joined.mp4")
    if len(norm) == 1 or not use_fades:
        # Concat demuxer (all clips share codec/size/fps after normalising).
        list_file = os.path.join(workdir, "concat.txt")
        with open(list_file, "w") as fh:
            for path in norm:
                fh.write(f"file '{path}'\n")
        cmd = (
            f'ffmpeg -y -f concat -safe 0 -i "{list_file}" '
            f'-c copy "{joined}"'
        )
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        if r.returncode != 0:
            return None
    else:
        # Crossfade chain: xfade between consecutive clips, 0.5s overlaps.
        fade = 0.5
        durations = [_probe_duration(p) or float(CLIP_SECONDS) for p in norm]
        inputs = " ".join(f'-i "{p}"' for p in norm)
        parts = []
        last_label = "0:v"
        offset = durations[0] - fade
        for i in range(1, len(norm)):
            out_label = f"xf{i}"
            parts.append(
                f"[{last_label}][{i}:v]xfade=transition=fade:"
                f"duration={fade}:offset={offset:.2f}[{out_label}]"
            )
            last_label = out_label
            offset += durations[i] - fade
        filter_complex = ";".join(parts)
        cmd = (
            f'ffmpeg -y {inputs} -filter_complex "{filter_complex}" '
            f'-map "[{last_label}]" -c:v libx264 -preset veryfast -crf 20 '
            f'"{joined}"'
        )
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        if r.returncode != 0:
            # Fall back to a plain concat rather than failing the whole job.
            return _stitch_clips(clip_paths, workdir, width, height,
                                 target_seconds, use_fades=False)

    final = os.path.join(workdir, "final.mp4")
    cmd = (
        f'ffmpeg -y -i "{joined}" -t {target_seconds} '
        f'-c:v libx264 -preset veryfast -crf 20 -movflags +faststart "{final}"'
    )
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if r.returncode == 0 and os.path.exists(final):
        return final
    return joined if os.path.exists(joined) else None


# ============================== page ==============================

def render_video_gen_page():
    st.markdown("""
        <style>
            .stApp { background-color: #0e0e10; color: #f3f4f6; }
            .block-container { max-width: 1440px; padding-top: 0.8rem; }
            .main-title { font-size: 28px; font-weight: 800; color: #ffffff; margin-bottom: 0px; letter-spacing: -0.5px; }
            .sub-text { font-size: 13px; color: #9ca3af; margin-bottom: 8px; }
            .panel-card { background: #17181c; border: 1px solid #26272c; border-radius: 14px; padding: 14px 16px; margin-bottom: 10px; }
            .panel-card h4 { color: #ffffff; margin: 0 0 4px 0; font-size: 16px; }
            .panel-card p { color: #9ca3af; margin: 0; font-size: 13px; }
            .mini-label { font-size: 11px; font-weight: 700; letter-spacing: 0.09em; text-transform: uppercase; color: #9ca3af; margin: 0 0 4px 0; }
            div.stButton > button { border-radius: 12px; font-weight: 650; background: #17181c; color: #f3f4f6; border: 1px solid #2a2b31; }
            div.stButton > button[kind="primary"] { background-color: #facc15; color: #111827; border: none; }
            [data-testid="stFileUploaderDropzone"] { border: 1.5px dashed #3f4046; border-radius: 14px; background: #17181c; }
            [data-testid="stTabs"] [data-baseweb="tab-list"] { gap: 6px; flex-wrap: wrap; }
            [data-testid="stTabs"] [data-baseweb="tab"] { background: #17181c; border: 1px solid #26272c; border-radius: 999px; padding: 4px 14px; color: #d1d5db; }
            [data-testid="stTabs"] [data-baseweb="tab"][aria-selected="true"] { background: #facc15; color: #111827; border-color: #facc15; }
            [data-testid="stTabs"] [data-baseweb="tab-highlight"] { background-color: transparent; }
            [data-testid="stTabs"] [data-baseweb="tab-border"] { background-color: transparent; }
            [data-testid="stVideo"] video { max-height: 62vh; object-fit: contain; background: #000; }
            hr { border-color: #26272c; margin: 0.4rem 0; }
        </style>
    """, unsafe_allow_html=True)

    st.markdown('<div class="main-title">🎬 AI Video Generator</div>',
                unsafe_allow_html=True)
    st.markdown(
        '<div class="sub-text">Free text-to-video & image-to-video — '
        'Hugging Face ke free models se, up to 30 seconds.</div>',
        unsafe_allow_html=True,
    )

    token = _get_hf_token()

    if not token:
        st.warning(
            "**HF_TOKEN set nahi hai.** Generation abhi sirf Hugging Face "
            "Spaces ke anonymous (sab se kam) quota par chalegi — queue lambi "
            "ho sakti hai aur ZeroGPU kabhi kabhi anonymous jobs reject kar "
            "deta hai. HF Inference API wala fallback route token ke baghair "
            "bilkul band hai (anonymous calls HTTP 401 se reject hoti hain).\n\n"
            "Behtar experience ke liye: huggingface.co par free account "
            "banayein, ek **Read** token generate karein, aur usay Streamlit "
            "app ki Settings → Secrets mein `HF_TOKEN = \"...\"` likh kar add "
            "kar dein. Token kabhi code mein na likhein."
        )

    st.info(
        "⏳ **Free service — sabr zaroori hai.** Har clip ~5 second ka banta "
        "hai; 30s video ke liye 6 clips sequence mein baneinge. Peak time par "
        "ek clip ko 1–5 minute bhi lag sakte hain, aur free daily quota khatam "
        "ho jaye to generation ruk jayegi. Ye Hugging Face ki free limits "
        "hain, app ki nahi."
    )

    tab_t2v, tab_i2v = st.tabs(["✍️ Text to Video", "🖼️ Image to Video"])

    def _controls(tab_key):
        """Shared prompt/model/duration controls; returns a settings dict."""
        prompt = st.text_area(
            "Prompt — scene describe karein (English best rehta hai)",
            key=f"vg_prompt_{tab_key}",
            height=90,
            placeholder="A drone shot flying over a green valley at sunset, cinematic",
        )
        negative = st.text_input(
            "Negative prompt (optional)",
            key=f"vg_negative_{tab_key}",
            placeholder=DEFAULT_NEGATIVE,
        )
        c1, c2, c3 = st.columns(3)
        with c1:
            duration = st.select_slider(
                "Duration (seconds)",
                options=[5, 10, 15, 20, 25, 30],
                value=10,
                key=f"vg_duration_{tab_key}",
            )
        with c2:
            aspect = st.selectbox(
                "Aspect ratio",
                list(ASPECT_CANVAS.keys()),
                key=f"vg_aspect_{tab_key}",
            )
        with c3:
            mode = "t2v" if tab_key == "t2v" else "i2v"
            model_names = [
                name for name, cfg in MODELS.items() if mode in cfg["modes"]
            ]
            model_name = st.selectbox(
                "Free model",
                model_names,
                key=f"vg_model_{tab_key}",
            )
        cfg = MODELS[model_name]
        st.caption(f"ℹ️ {cfg['note']}")
        if cfg["route"] == "inference" and not token:
            st.error(
                "Ye model HF Inference API use karta hai, jo baghair token ke "
                "kaam nahi karta. Upar wali hidayat par HF_TOKEN add karein, "
                "ya koi Space wala model chunein."
            )
        use_fades = st.checkbox(
            "Clip joints par fade transitions",
            value=True,
            key=f"vg_fades_{tab_key}",
        )
        n_clips = math.ceil(duration / CLIP_SECONDS)
        st.caption(
            f"Plan: {n_clips} clip(s) × ~{CLIP_SECONDS}s, phir FFmpeg se "
            f"jod kar {duration}s ki final video."
        )
        return {
            "prompt": prompt.strip(),
            "negative": negative.strip(),
            "duration": int(duration),
            "aspect": aspect,
            "model_name": model_name,
            "cfg": cfg,
            "use_fades": use_fades,
            "n_clips": n_clips,
        }

    with tab_t2v:
        t2v = _controls("t2v")
        t2v["mode"] = "t2v"
        t2v["image_path"] = None
        gen_t2v = st.button(
            "🚀 Generate Video", type="primary",
            use_container_width=True, key="vg_gen_t2v",
        )

    with tab_i2v:
        uploaded = st.file_uploader(
            "Start image upload karein (PNG/JPG)",
            type=["png", "jpg", "jpeg", "webp"],
            key="vg_image_upload",
        )
        image_path = None
        if uploaded is not None:
            st.image(uploaded, caption="Start image", width=280)
            tmp_img = os.path.join(
                tempfile.gettempdir(), f"vg_start_{uploaded.name}"
            )
            with open(tmp_img, "wb") as fh:
                fh.write(uploaded.getbuffer())
            image_path = tmp_img
        i2v = _controls("i2v")
        i2v["mode"] = "i2v"
        i2v["image_path"] = image_path
        gen_i2v = st.button(
            "🚀 Generate Video", type="primary",
            use_container_width=True, key="vg_gen_i2v",
        )

    settings = None
    if gen_t2v:
        settings = t2v
    elif gen_i2v:
        settings = i2v
    if settings is None:
        return

    # ---------- validation ----------
    if not settings["prompt"]:
        st.error("Pehle prompt likhein — baghair prompt ke video nahi banti.")
        return
    if settings["mode"] == "i2v" and not settings["image_path"]:
        st.error("Image to Video ke liye pehle ek start image upload karein.")
        return
    cfg = settings["cfg"]
    if cfg["route"] == "inference" and not token:
        st.error("HF_TOKEN maujood nahi — ye route band hai. Space wala model chunein.")
        return
    try:
        import gradio_client  # noqa: F401
    except Exception:
        if cfg["route"] == "space":
            st.error(
                "gradio_client install nahi hai. requirements.txt mein "
                "`gradio_client` add karke app reboot karein "
                "(requirements_notes.md dekhein)."
            )
            return

    # ---------- generation ----------
    workdir = tempfile.mkdtemp(prefix="vg_job_")
    width, height = ASPECT_CANVAS[settings["aspect"]]
    n_clips = settings["n_clips"]
    clip_paths = []
    failures = []

    client = None
    if cfg["route"] == "space":
        try:
            client = _gradio_client(cfg["space"], token)
        except Exception as exc:
            st.error(f"Space se connect nahi ho saka ({cfg['space']}): {exc}")
            return

    progress = st.progress(0.0)
    status = st.empty()
    for i in range(n_clips):
        status.info(
            f"🎞️ Clip {i + 1}/{n_clips} ban raha hai… free queue ki wajah se "
            "is mein kuch minute lag sakte hain."
        )
        seed = 1000 + i * 137
        try:
            if cfg["route"] == "space":
                gen_fn = _SPACE_GENERATORS[cfg["space"]]
                raw_path = gen_fn(
                    client, settings["mode"], settings["prompt"],
                    settings["negative"], settings["image_path"],
                    settings["aspect"], seed,
                )
                if not raw_path or not os.path.exists(raw_path):
                    raise RuntimeError("Space ne koi video file return nahi ki.")
                local_path = os.path.join(workdir, f"clip_{i:02d}.mp4")
                shutil.copyfile(raw_path, local_path)
            else:
                local_path = os.path.join(workdir, f"clip_{i:02d}.mp4")
                _gen_clip_inference(
                    cfg["model"], settings["prompt"], token, local_path
                )
            clip_paths.append(local_path)
        except Exception as exc:
            failures.append(f"Clip {i + 1}: {exc}")
        progress.progress((i + 1) / n_clips)

    if not clip_paths:
        status.empty()
        st.error(
            "Koi clip nahi ban saka. Free quota khatam ho sakta hai ya Space "
            "busy hai — thodi der baad dobara try karein.\n\n"
            + "\n".join(failures)
        )
        return

    if failures:
        st.warning(
            f"{len(failures)} clip fail hue — jo ban gaye unhi se video jod "
            "raha hoon, is liye final video target duration se chhoti ho "
            "sakti hai.\n\n" + "\n".join(failures)
        )

    status.info("🧩 Clips jod raha hoon (FFmpeg)…")
    final_path = _stitch_clips(
        clip_paths, workdir, width, height,
        settings["duration"], settings["use_fades"],
    )
    status.empty()
    if not final_path:
        st.error("Clips ban gaye lekin FFmpeg stitching fail ho gayi.")
        return

    st.success("✅ Video tayyar hai!")
    st.video(final_path)
    with open(final_path, "rb") as fh:
        st.download_button(
            "📥 Download Video (MP4)",
            data=fh.read(),
            file_name="ai_generated_video.mp4",
            mime="video/mp4",
            use_container_width=True,
        )

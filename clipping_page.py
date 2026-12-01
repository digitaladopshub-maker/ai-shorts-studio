import streamlit as st
import whisper
import subprocess
import sys
import os
import re
import shutil
import tempfile
import textwrap
import cv2
import zipfile
from PIL import Image, ImageDraw
from fonts import get_pro_font, get_font_family
from effects_engine import get_filter_ffmpeg_string, get_style_effect_ffmpeg_string
from subtitle_engine import get_subtitle_styling, get_subtitle_preset_config
from face_tracker import sample_face_track, build_crop_expressions
from multi_face_tracker import sample_active_face_track
from ai_engine.viral_detector import rank_transcript_segments
from youtube_downloader import download_video_from_url, get_deno_runtime


# ================= Phase 2: functional Opus-style helpers =================

# Font names verified against fonts.py get_font_family()'s map.
BRAND_FONT_NAMES = [
    "Impact", "Impactbrutas", "Impact Club", "IMPACTED", "Impacted2.0",
    "Impact-Extravagant", "BebasNeue-Regular", "Roboto-Bold", "Roboto-Regular",
    "Montserrat-VariableFont_wght", "Montserrat-Italic-VariableFont_wght",
    "Interact", "Popping-Cute", "AntonioZull-Brush",
    "San Antonio Charros_personal_use_only",
]

# label -> (min_duration, max_duration, target_duration) for AI ranking/manual default
CLIP_LENGTH_MAP = {
    "Auto (0-3m)": (8, 180, 30),
    "<30s": (8, 30, 22),
    "30s-59s": (30, 59, 45),
    "60s-89s": (60, 89, 75),
    "90s-3m": (90, 180, 120),
}

# Auto hook headline styles: ASS style variants (size is scaled by scale_h/1920).
HOOK_STYLES = {
    "Classic":   {"size": 64, "color": "&H00FFFFFF", "margin_v": 90,  "upper": False},
    "Editorial": {"size": 54, "color": "&H0000FFFF", "margin_v": 130, "upper": False},
    "Statement": {"size": 86, "color": "&H0000D7FF", "margin_v": 160, "upper": True},
    "Sunset":    {"size": 68, "color": "&H00356BFF", "margin_v": 110, "upper": True},
}

EMOJI_MAP = {
    "fire": "🔥", "money": "💰", "rich": "💰", "cash": "💰",
    "laugh": "😂", "funny": "😂", "haha": "😂", "lol": "😂",
    "love": "❤️", "win": "🏆", "winner": "🏆", "champion": "🏆",
    "shock": "😱", "wow": "😱", "omg": "😱", "crazy": "🤯",
    "secret": "🤫", "goal": "🎯", "success": "🚀", "rocket": "🚀",
    "king": "👑", "queen": "👑", "sad": "😢", "angry": "😡",
    "cool": "😎", "party": "🎉", "music": "🎵", "warning": "⚠️",
    "stop": "🛑", "question": "❓", "idea": "💡", "strong": "💪",
}

FILLER_WORDS = {"um", "uh", "erm", "hmm", "mm", "uhh", "umm"}

RECIPES = [
    "Clip gaming streams", "Clip long video", "Auto-edit talking videos",
    "Captions", "Reframe", "Upscale", "Social edits", "AI B-roll",
    "Clean up recording", "Translate & dub",
]

RECIPE_DESCRIPTIONS = {
    "Clip gaming streams": "AI finds the clutch plays and reactions. Facecam on top, game below.",
    "Clip long video": "AI finds the hooks and best moments, and turns them into viral shorts.",
    "Auto-edit talking videos": "Turn raw footage into a ready-to-post video with captions and viral hooks.",
    "Captions": "Add eye-catching animated captions in 1 click.",
    "Reframe": "AI auto reframes any video to fit every social platform. No manual cropping.",
    "Upscale": "Scale up and sharpen your clip for a cleaner, higher-quality finish.",
    "Social edits": "Add viral hooks and motion graphics to hold attention.",
    "AI B-roll": "Coming soon — needs a stock/AI service. Applies captions + motion settings only.",
    "Clean up recording": "Remove pauses & filler words, fix audio and color in 1 click.",
    "Translate & dub": "Translate captions to English. Voice dubbing is not available in the free version.",
}

# Recipe bundles write these plain session keys (widget keys are versioned, see sv).
_B = {"clipping": "opt_clipping", "captions": "opt_captions", "hook": "opt_auto_hook",
      "motion": "opt_motion", "emojis": "opt_emojis", "cleanup": "opt_cleanup",
      "enhance": "opt_enhance", "sfx": "opt_sfx", "zoom": "opt_zoom",
      "transitions": "opt_transitions", "color": "opt_color",
      "upscale": "opt_upscale", "translate": "opt_translate"}
_OFF = {"hook": False, "motion": False, "emojis": False, "cleanup": False,
        "enhance": False, "sfx": False, "zoom": False, "transitions": False,
        "color": False, "upscale": False, "translate": False}

RECIPE_BUNDLES = {
    "Clip long video": {**_OFF, "clipping": True, "captions": True, "hook": True,
                        "preset": "Hormozi Bold"},
    "Clip gaming streams": {**_OFF, "clipping": True, "captions": True, "motion": True,
                            "sfx": True, "zoom": True, "preset": "Gaming Energy"},
    "Auto-edit talking videos": {**_OFF, "clipping": True, "captions": True,
                                 "cleanup": True, "enhance": True, "hook": True,
                                 "color": True, "preset": "Podcast Pro"},
    "Captions": {**_OFF, "captions": True, "emojis": True},
    "Reframe": {**_OFF, "captions": False, "zoom": True, "format": "9:16 Vertical"},
    "Upscale": {**_OFF, "upscale": True},
    "Social edits": {**_OFF, "clipping": True, "captions": True, "motion": True,
                     "emojis": True, "hook": True, "transitions": True,
                     "preset": "TikTok Viral"},
    "AI B-roll": {**_OFF, "clipping": True, "captions": True, "motion": True},
    "Clean up recording": {**_OFF, "clipping": True, "captions": True, "cleanup": True,
                           "enhance": True, "color": True, "preset": "Minimal Clean"},
    "Translate & dub": {**_OFF, "clipping": True, "captions": True, "translate": True},
}


def _ass_time(t):
    t = max(0.0, float(t))
    h = int(t // 3600); m = int((t % 3600) // 60); s = t % 60
    return f"{h}:{m:02d}:{int(s):02d}.{int(round((s - int(s)) * 100)):02d}"


def _hex_to_ass_color(hex_color):
    """'#RRGGBB' -> ASS '&H00BBGGRR'. Falls back to white on bad input."""
    try:
        h = hex_color.lstrip("#")
        r, g, b = h[0:2], h[2:4], h[4:6]
        int(r + g + b, 16)
        return f"&H00{b}{g}{r}".upper()
    except Exception:
        return "&H00FFFFFF"


def _speech_cleanup(in_file, out_file, model, work_dir, clip_num):
    """Remove long silences (ffmpeg silencedetect) and short filler words
    (Whisper word timestamps) by rebuilding the clip from keep-ranges with
    trim/concat. Returns out_file on success, in_file on ANY failure."""
    try:
        cap = cv2.VideoCapture(in_file)
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        cap.release()
        if fps <= 0 or frames <= 0:
            return in_file
        duration = frames / fps

        det = subprocess.run(
            f'ffmpeg -i "{in_file}" -af silencedetect=noise=-35dB:d=0.55 -f null -',
            shell=True, capture_output=True, text=True)
        stderr = det.stderr or ""
        starts = [float(x) for x in re.findall(r"silence_start:\s*([\d.]+)", stderr)]
        ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", stderr)]
        drops = []
        for s, e in zip(starts, ends):
            s2, e2 = s + 0.08, e - 0.08  # keep a small pad of each silence
            if e2 > s2:
                drops.append((s2, e2))
        if len(starts) > len(ends):  # trailing silence runs to the end
            drops.append((starts[-1] + 0.08, duration))

        if model is not None:
            try:
                wav = os.path.join(work_dir, f"cleanup_audio_{clip_num}.wav")
                subprocess.run(f'ffmpeg -y -i "{in_file}" -vn -acodec pcm_s16le -ar 16000 -ac 1 "{wav}"',
                               shell=True, capture_output=True)
                res = model.transcribe(wav if os.path.exists(wav) else in_file,
                                       word_timestamps=True)
                for seg in res.get("segments", []):
                    for w in seg.get("words", []):
                        word = re.sub(r"[^a-z]", "", str(w.get("word", "")).lower())
                        dur = float(w.get("end", 0)) - float(w.get("start", 0))
                        if word in FILLER_WORDS and 0 < dur < 0.6:
                            drops.append((float(w["start"]), float(w["end"])))
            except Exception:
                pass  # silence-only cleanup still applies

        if not drops:
            return in_file
        drops.sort()
        merged = [list(drops[0])]
        for s, e in drops[1:]:
            if s <= merged[-1][1] + 0.05:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        keeps, cur = [], 0.0
        for s, e in merged:
            if s - cur >= 0.25:
                keeps.append((cur, s))
            cur = max(cur, e)
        if duration - cur >= 0.25:
            keeps.append((cur, duration))
        if not keeps or len(keeps) > 60:
            return in_file

        parts, labels = [], []
        for i, (a, b) in enumerate(keeps):
            parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
            parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
            labels.append(f"[v{i}][a{i}]")
        fc = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(keeps)}:v=1:a=1[vout][aout]"
        cmd = (f'ffmpeg -y -i "{in_file}" -filter_complex "{fc}" '
               f'-map "[vout]" -map "[aout]" -c:v libx264 -preset ultrafast -crf 20 -c:a aac "{out_file}"')
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        if r.returncode == 0 and os.path.exists(out_file) and os.path.getsize(out_file) > 0:
            return out_file
        return in_file
    except Exception:
        return in_file


def render_clipping_page():


    st.markdown("""
        <style>
            .stApp { background-color: #0e0e10; color: #f3f4f6; }
            .block-container { max-width: 1440px; padding-top: 0.8rem; }
            .main-title { font-size: 28px; font-weight: 800; color: #ffffff; margin-bottom: 0px; letter-spacing: -0.5px; }
            .sub-text { font-size: 13px; color: #9ca3af; margin-bottom: 8px; }
            .opus-card { background: #17181c; border: 1px solid #26272c; border-radius: 14px; padding: 16px 18px; margin-bottom: 14px; }
            .opus-card h4 { color: #ffffff; margin: 0 0 4px 0; font-size: 16px; }
            .opus-card p { color: #9ca3af; margin: 0; font-size: 13px; }
            .panel-card { background: #17181c; border: 1px solid #26272c; border-radius: 14px; padding: 14px 16px; margin-bottom: 10px; }
            .panel-card h4 { color: #ffffff; margin: 0 0 4px 0; font-size: 16px; }
            .panel-card p { color: #9ca3af; margin: 0; font-size: 13px; }
            .mini-label { font-size: 11px; font-weight: 700; letter-spacing: 0.09em; text-transform: uppercase; color: #9ca3af; margin: 0 0 4px 0; }
            .recipe-card { background: #1d1e23; border: 1px solid #2a2b31; border-radius: 14px; padding: 12px 14px; min-height: 92px; margin-bottom: 8px; }
            .recipe-card h5 { color: #ffffff; margin: 0 0 4px 0; font-size: 14px; }
            .recipe-card p { color: #9ca3af; margin: 0; font-size: 12px; line-height: 1.35; }
            .summary-row { display: flex; justify-content: space-between; gap: 12px; color: #d1d5db; font-size: 13px; padding: 4px 0; border-bottom: 1px solid #26272c; }
            .summary-row b { color: #ffffff; font-weight: 600; text-align: right; }
            .summary-grid { display: grid; grid-template-columns: 1fr 1fr; column-gap: 18px; }
            .summary-grid .summary-row:last-child { border-bottom: none; }
            div.stButton > button { border-radius: 12px; font-weight: 650; background: #17181c; color: #f3f4f6; border: 1px solid #2a2b31; }
            div.stButton > button[kind="primary"] { background-color: #facc15; color: #111827; border: none; }
            [data-testid="stFileUploaderDropzone"] { border: 1.5px dashed #3f4046; border-radius: 14px; background: #17181c; }
            [data-testid="stExpander"] { background: #17181c; border: 1px solid #26272c; border-radius: 14px; }
            hr { border-color: #26272c; margin: 0.4rem 0; }
            [data-testid="stVerticalBlock"] { gap: 0.55rem; }
            /* Settings tabs as pills; selectors are defensive (no-op if DOM differs). */
            [data-testid="stTabs"] [data-baseweb="tab-list"] { gap: 6px; flex-wrap: wrap; }
            [data-testid="stTabs"] [data-baseweb="tab"] { background: #17181c; border: 1px solid #26272c; border-radius: 999px; padding: 4px 14px; color: #d1d5db; }
            [data-testid="stTabs"] [data-baseweb="tab"][aria-selected="true"] { background: #facc15; color: #111827; border-color: #facc15; }
            [data-testid="stTabs"] [data-baseweb="tab-highlight"] { background-color: transparent; }
            [data-testid="stTabs"] [data-baseweb="tab-border"] { background-color: transparent; }
            /* Preview/gallery sirf reference hai — display hamesha screen ke andar rahe,
               chahe format 9:16 ho, 16:9 ho ya 1:1. Asal render size is se change nahi hota. */
            [data-testid="stImage"] img { max-height: 62vh; object-fit: contain; }
            [data-testid="stVideo"] video { max-height: 62vh; object-fit: contain; background: #000; }
        </style>
    """, unsafe_allow_html=True)

    if 'frame_time' not in st.session_state:
        st.session_state.frame_time = "0"

    if 'reset_trigger' not in st.session_state:
        st.session_state.reset_trigger = 0

    if 'manual_offset_x' not in st.session_state:
        st.session_state.manual_offset_x = 50

    if 'manual_offset_y' not in st.session_state:
        st.session_state.manual_offset_y = 50

    if 'generated_clips' not in st.session_state:
        st.session_state.generated_clips = []

    if 'podcast_mode' not in st.session_state:
        st.session_state.podcast_mode = False

    if 'recipe' not in st.session_state:
        st.session_state.recipe = "Clip long video"

    if 'brand_kit' not in st.session_state:
        st.session_state.brand_kit = "No brand kit"

    # --- Phase 2 state (functional settings; plain keys + versioned widget keys) ---
    if 'settings_version' not in st.session_state:
        st.session_state.settings_version = 0
    if 'show_recipes' not in st.session_state:
        st.session_state.show_recipes = False
    if 'show_brandkit' not in st.session_state:
        st.session_state.show_brandkit = False
    if 'show_recipe_settings' not in st.session_state:
        st.session_state.show_recipe_settings = True
    if 'brand_kits' not in st.session_state:
        st.session_state.brand_kits = {}
    if 'render_notes' not in st.session_state:
        st.session_state.render_notes = []
    if 'style_preset_choice' not in st.session_state:
        st.session_state.style_preset_choice = "Hormozi Bold"
    if 'style_effect_choice' not in st.session_state:
        st.session_state.style_effect_choice = "None"
    if 'opt_format' not in st.session_state:
        st.session_state.opt_format = "9:16 Vertical"
    _p2_defaults = {
        "opt_clipping": True, "opt_captions": True, "opt_auto_hook": False,
        "opt_hook_style": "Classic", "opt_motion": False, "opt_emojis": False,
        "opt_cleanup": False, "opt_enhance": False, "opt_sfx": False,
        "opt_zoom": False, "opt_transitions": False, "opt_color": False,
        "opt_upscale": False, "opt_translate": False,
        "opt_clip_length": "Auto (0-3m)", "opt_moments": "",
    }
    for _k, _v in _p2_defaults.items():
        if _k not in st.session_state:
            st.session_state[_k] = _v

    # Widget-key suffix: bumping settings_version (recipe applied) re-seeds every
    # versioned widget from the plain opt_* keys without Streamlit key conflicts.
    sv = f"{st.session_state.reset_trigger}_{st.session_state.settings_version}"

    DOWNLOAD_DIR = "downloads"
    if not os.path.exists(DOWNLOAD_DIR):
        os.makedirs(DOWNLOAD_DIR, exist_ok=True)

    # --- AUTO REGISTER FONTS TO SYSTEM FOR FFMPEG/LIBASS ---
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    LOCAL_FONT_DIR = os.path.join(BASE_DIR, "fonts")
    USER_FONT_DIR = os.path.expanduser("~/.local/share/fonts")
    os.makedirs(USER_FONT_DIR, exist_ok=True)

    if os.path.exists(LOCAL_FONT_DIR):
        for f_name in os.listdir(LOCAL_FONT_DIR):
            if f_name.endswith(".ttf"):
                src_p = os.path.join(LOCAL_FONT_DIR, f_name)
                dst_p = os.path.join(USER_FONT_DIR, f_name)
                if not os.path.exists(dst_p):
                    shutil.copy(src_p, dst_p)

    video_path = os.path.join(DOWNLOAD_DIR, "input_video.mp4")
    bg_music_path = os.path.join(DOWNLOAD_DIR, "bg_music.mp3")


    # --- HEADER SECTION ---
    st.markdown('<p class="main-title">🎬 AI Clipping Studio</p>', unsafe_allow_html=True)
    st.markdown('<p class="sub-text">Transform your long video into multiple highlight reels—in just one click!</p>', unsafe_allow_html=True)

    # --- RECIPE + BRAND KIT BUTTONS (panels open on click, like Opus) ---
    rb_col1, rb_col2 = st.columns(2, gap="large")
    with rb_col1:
        st.markdown('<div class="opus-card"><h4>🧩 Recipe</h4><p>Your recipe sets which edits run — selecting one applies its settings.</p></div>', unsafe_allow_html=True)
        if st.button(f"🧩 Recipe: {st.session_state.recipe}", key="recipe_open_btn", use_container_width=True):
            st.session_state.show_recipes = not st.session_state.show_recipes
            st.rerun()
    with rb_col2:
        st.markdown('<div class="opus-card"><h4>🎨 Brand kit</h4><p>Caption color, font and logo watermark — applied at render. Kits are saved for this session only.</p></div>', unsafe_allow_html=True)
        if st.button(f"🎨 Brand kit: {st.session_state.brand_kit}", key="brandkit_open_btn", use_container_width=True):
            st.session_state.show_brandkit = not st.session_state.show_brandkit
            st.rerun()

    # --- RECIPES PANEL (opens from the Recipe button) ---
    if st.session_state.show_recipes:
        st.markdown("#### Explore Recipes. Reuse anytime.")
        st.caption("Created by OpusClip — har recipe apni settings asal mein apply karti hai.")
        recipe_cols = st.columns(3, gap="medium")
        for r_idx, r_name in enumerate(RECIPES):
            with recipe_cols[r_idx % 3]:
                st.markdown(
                    f'<div class="recipe-card"><h5>{r_name}</h5><p>{RECIPE_DESCRIPTIONS[r_name]}</p></div>',
                    unsafe_allow_html=True,
                )
                if st.button(
                    "✅ Selected" if st.session_state.recipe == r_name else "Use recipe",
                    key=f"recipe_btn_{r_idx}",
                    use_container_width=True,
                ):
                    bundle = RECIPE_BUNDLES.get(r_name, {})
                    for _bk, _pk in _B.items():
                        if _bk in bundle:
                            st.session_state[_pk] = bundle[_bk]
                    if "preset" in bundle:
                        st.session_state.style_preset_choice = bundle["preset"]
                    if "format" in bundle:
                        st.session_state.opt_format = bundle["format"]
                    if st.session_state.opt_motion and st.session_state.style_effect_choice == "None":
                        st.session_state.style_effect_choice = "3D Zoom Pro"
                    st.session_state.recipe = r_name
                    st.session_state.show_recipes = False
                    st.session_state.settings_version += 1
                    st.rerun()

    # --- BRAND KIT PANEL (session-scoped, applied at render) ---
    if st.session_state.show_brandkit:
        st.markdown("#### 🎨 Brand kit")
        kit_names = ["No brand kit"] + list(st.session_state.brand_kits.keys())
        bk_idx = kit_names.index(st.session_state.brand_kit) if st.session_state.brand_kit in kit_names else 0
        bk_choice = st.selectbox("Active brand kit", kit_names, index=bk_idx, key=f"bk_active_{sv}")
        st.session_state.brand_kit = bk_choice
        st.markdown("**➕ New brand kit**")
        nk1, nk2 = st.columns(2)
        with nk1:
            new_kit_name = st.text_input("Kit name", key=f"bk_name_{sv}")
            new_kit_color = st.color_picker("Caption highlight color", value="#FFFF00", key=f"bk_color_{sv}")
        with nk2:
            new_kit_font = st.selectbox("Caption font", BRAND_FONT_NAMES, index=0, key=f"bk_font_{sv}")
            new_kit_logo = st.file_uploader("Logo / watermark (PNG)", type=["png"], key=f"bk_logo_{sv}")
        if st.button("💾 Save brand kit", key="bk_save_btn"):
            _name = (new_kit_name or "").strip()
            if _name:
                _logo_path = None
                if new_kit_logo is not None:
                    _safe = re.sub(r"[^A-Za-z0-9_-]+", "_", _name)
                    _logo_path = os.path.join(DOWNLOAD_DIR, f"brand_logo_{_safe}.png")
                    with open(_logo_path, "wb") as _lf:
                        _lf.write(new_kit_logo.getbuffer())
                st.session_state.brand_kits[_name] = {
                    "color": new_kit_color, "font": new_kit_font, "logo_path": _logo_path,
                }
                st.session_state.brand_kit = _name
                st.success(f"Brand kit '{_name}' saved (this session only) and activated.")
                st.rerun()
            else:
                st.warning("Pehle kit ka name likhein.")
        st.caption("Note: brand kits sirf is session ke liye save hotay hain — page band karne par khatam ho jayenge.")

    # --- MAIN LAYOUT SPLIT ---
    col_left, col_right = st.columns([1.15, 1.0], gap="large")

    with col_right:
        # --- 1. SUMMARY + CREATE SLOT ---
        # The container renders HERE (top of the right column, no scrolling to
        # reach Create), but it is filled AFTER the left column block, because
        # the Summary shows clip_mode, which the Clipping Mode widgets in the
        # left column assign. render_clicked is still assigned before the
        # render block that consumes it, and there is exactly one such button.
        summary_slot = st.container()

        # --- 2. OUTPUT FORMAT SECTION ---
        fmt_col1, fmt_col2 = st.columns([1.2, 2.8])
        with fmt_col1:
            st.markdown('<p class="mini-label" style="padding-top: 6px;">Output Format</p>', unsafe_allow_html=True)
        with fmt_col2:
            _fmt_options = ["9:16 Vertical", "16:9 Landscape", "1:1 Square"]
            output_format = st.radio(
                "Output Format Options",
                _fmt_options,
                index=_fmt_options.index(st.session_state.opt_format) if st.session_state.opt_format in _fmt_options else 0,
                horizontal=True,
                label_visibility="collapsed",
                key=f"fmt_{sv}"
            )
            st.session_state.opt_format = output_format

        if "9:16" in output_format:
            scale_w, scale_h = 1080, 1920
            crop_filter = "crop=ih*9/16:ih"
            preview_scale_w, preview_scale_h = 270, 480
        elif "16:9" in output_format:
            scale_w, scale_h = 1920, 1080
            crop_filter = "crop=iw:iw*9/16"
            preview_scale_w, preview_scale_h = 480, 270
        else:
            scale_w, scale_h = 1080, 1080
            crop_filter = "crop=min(iw\\,ih):min(iw\\,ih)"
            preview_scale_w, preview_scale_h = 350, 350

        # --- 3. SETTINGS TABS (always visible; plain session keys hold state) ---
        # Defaults first so every local below is assigned on every run; the tab
        # widgets then overwrite them from the opt_* session keys.
        enable_subs = st.session_state.opt_captions
        style_preset = st.session_state.style_preset_choice
        caption_align = "Bottom (Safe Zone)"
        words_per_line = 2
        clip_min_len, clip_max_len, clip_target_len = CLIP_LENGTH_MAP[st.session_state.opt_clip_length]

        tab_clip, tab_cap, tab_sound, tab_look, tab_tr = st.tabs(
            ["✂️ Clipping", "💬 Captions", "🔊 Sound", "✨ Look", "🌐 Translate"])

        with tab_clip:
            st.session_state.opt_clipping = st.checkbox(
                "Clipping (AI clip selection)", value=st.session_state.opt_clipping, key=f"tg_clipping_{sv}",
                help="Off ho to sirf Manual mode milega; On ho to Auto-Split AI bhi available hoga.")
            _cl_options = list(CLIP_LENGTH_MAP.keys())
            st.session_state.opt_clip_length = st.selectbox(
                "Clip length", _cl_options,
                index=_cl_options.index(st.session_state.opt_clip_length),
                key=f"cl_{sv}")
            clip_min_len, clip_max_len, clip_target_len = CLIP_LENGTH_MAP[st.session_state.opt_clip_length]
            st.session_state.opt_moments = st.text_input(
                "Moments to include (comma-separated keywords)", value=st.session_state.opt_moments,
                key=f"moments_{sv}",
                help="AI mode mein sirf wohi segments rank honge jin ke transcript mein ye words hon (agar koi match mile).")

        with tab_cap:
            enable_subs = st.checkbox("Add AI Subtitles to Video?", value=st.session_state.opt_captions, key=f"tg_captions_{sv}")
            st.session_state.opt_captions = enable_subs

            st.caption("Caption style — card select karein:")
            _preset_names = [
                "Hormozi Bold", "TikTok Viral", "MrBeast Impact", "Podcast Pro",
                "Minimal Clean", "Neon Pop", "Cinematic Premium", "YouTube Shorts Pro",
                "Gaming Energy", "Clean Highlight"
            ]
            _pc_cols = st.columns(2)
            for _pi, _pname in enumerate(_preset_names):
                _pcfg = get_subtitle_preset_config(_pname)
                with _pc_cols[_pi % 2]:
                    if st.button(
                        ("✅ " if st.session_state.style_preset_choice == _pname else "") + _pname,
                        key=f"preset_card_{_pi}", use_container_width=True):
                        st.session_state.style_preset_choice = _pname
                        st.rerun()
                    st.caption(f"{_pcfg['font']} · {_pcfg['size']}px · {_pcfg['text']}")
            style_preset = st.session_state.style_preset_choice

            s_col1, s_col2 = st.columns(2)
            with s_col1:
                caption_align = st.selectbox("Position", ["Bottom (Safe Zone)", "Middle-Center", "Top (Safe Zone)"], index=0)
            with s_col2:
                words_per_line_option = st.selectbox("Words Per Line", ["1 Word", "2 Words (Recommended)", "3 Words", "4 Words", "5 Words"], index=1)
                wpl_map = {"1 Word": 1, "2 Words (Recommended)": 2, "3 Words": 3, "4 Words": 4, "5 Words": 5}
                words_per_line = wpl_map[words_per_line_option]

            st.session_state.opt_auto_hook = st.checkbox(
                "Auto hook (headline overlay, first 3s)", value=st.session_state.opt_auto_hook, key=f"tg_hook_{sv}")
            if st.session_state.opt_auto_hook:
                _hs_options = list(HOOK_STYLES.keys())
                st.session_state.opt_hook_style = st.selectbox(
                    "Headline style", _hs_options,
                    index=_hs_options.index(st.session_state.opt_hook_style),
                    key=f"hs_{sv}")
            st.session_state.opt_emojis = st.checkbox(
                "AI Emojis (captions mein keyword par emoji)", value=st.session_state.opt_emojis, key=f"tg_emojis_{sv}")

        with tab_sound:
            st.session_state.opt_cleanup = st.checkbox(
                "Speech cleanup — remove pause & filler words", value=st.session_state.opt_cleanup, key=f"tg_cleanup_{sv}")
            st.session_state.opt_enhance = st.checkbox(
                "Enhance audio (loudnorm + dynamics)", value=st.session_state.opt_enhance, key=f"tg_enhance_{sv}")
            st.session_state.opt_sfx = st.checkbox(
                "Auto SFX (whoosh at start + pop at hook end)", value=st.session_state.opt_sfx, key=f"tg_sfx_{sv}")

            # Background music controls (moved here from the old expander).
            enable_bg_music = st.checkbox("Add Background Music Track?", value=False)
            bg_music_file = None
            if enable_bg_music:
                uploaded_music = st.file_uploader("Upload Background MP3 Audio File", type=["mp3", "wav"])
                if uploaded_music is not None:
                    with open(bg_music_path, "wb") as f:
                        f.write(uploaded_music.getbuffer())
                    st.success("Background Music Loaded!")
                    bg_music_file = bg_music_path

                ac1, ac2 = st.columns(2)
                with ac1:
                    orig_vol_pct = st.slider("Original Voice Volume (%)", min_value=0, max_value=200, value=100, step=5)
                    orig_vol = orig_vol_pct / 100.0
                with ac2:
                    bg_vol_pct = st.slider("Background Music Volume (%)", min_value=0, max_value=100, value=15, step=1)
                    bg_vol = bg_vol_pct / 100.0

        with tab_look:
            st.session_state.opt_motion = st.checkbox(
                "Motion graphics", value=st.session_state.opt_motion, key=f"tg_motion_{sv}",
                help="On karne par Style effect default '3D Zoom Pro' (animated pan/zoom) ho jata hai.")
            if st.session_state.opt_motion and st.session_state.style_effect_choice == "None":
                st.session_state.style_effect_choice = "3D Zoom Pro"
            st.session_state.opt_zoom = st.checkbox(
                "Auto Zoom (punch-in on the speaker)", value=st.session_state.opt_zoom, key=f"tg_zoom_{sv}")
            st.session_state.opt_transitions = st.checkbox(
                "Auto transitions (fade in / fade out)", value=st.session_state.opt_transitions, key=f"tg_trans_{sv}")
            st.session_state.opt_color = st.checkbox(
                "Auto Color Correction", value=st.session_state.opt_color, key=f"tg_color_{sv}")
            st.session_state.opt_upscale = st.checkbox(
                "Upscale (extra scale + sharpen step)", value=st.session_state.opt_upscale, key=f"tg_upscale_{sv}")

            # Video filter controls (moved here from the old expander).
            filter_category = st.selectbox("Filter Category", [
                "High Quality & Aesthetic Filters (For Face & Body)",
                "🎬 Cinematic & Vibe Filters (For Travel & Vlogs)",
                "🤖 Viral AI & Special Effects Filters"
            ], index=0, key=f"fc_{st.session_state.reset_trigger}")

            if filter_category == "High Quality & Aesthetic Filters (For Face & Body)":
                specific_filter_options = ["None", "iPhone HD", "HD Glamour Filter", "Flash CCD", "Universal Sunset", "Bold Glamour", "Bubblegum"]
            elif filter_category == "🎬 Cinematic & Vibe Filters (For Travel & Vlogs)":
                specific_filter_options = ["None", "Cinematic Glow / HD", "Green Lake", "Renoir / Reno", "Moon Rise", "Bad Bunny", "Cool Vibes"]
            else:
                specific_filter_options = ["None", "Cartoon Filter AI", "Barbie Girl AI / Princess", "Kid Teen Now Aged", "Falling Filter", "2016 Filter", "Velocity x Color AD", "Thermal Effect", "Dreamy Halo"]

            f_col1, f_col2 = st.columns(2)
            with f_col1:
                specific_filter = st.selectbox("Select Filter", specific_filter_options, index=0, key=f"sf_{st.session_state.reset_trigger}")
            with f_col2:
                _se_options = ["None", "AI Autofill", "Velocity (Auto Velocity)", "3D Zoom Pro", "Camera Shake", "VHS Glitch Overlay"]
                _se_idx = _se_options.index(st.session_state.style_effect_choice) if st.session_state.style_effect_choice in _se_options else 0
                style_effect = st.selectbox("Style and Effects", _se_options, index=_se_idx, key=f"se_{sv}")
                st.session_state.style_effect_choice = style_effect

            v_col1, v_col2 = st.columns(2)
            with v_col1:
                enable_flip = st.checkbox("🔄 Horizontal Flip", value=False, key=f"flp_{st.session_state.reset_trigger}")
            with v_col2:
                video_speed = st.selectbox("Video Speed", ["1.0x (Normal)", "1.1x (Fast Viral)", "1.25x (Super Fast)"], index=0, key=f"spd_{st.session_state.reset_trigger}")
                speed_val = 1.0 if "1.0x" in video_speed else (1.1 if "1.1x" in video_speed else 1.25)

            if st.button("🔄 Reset Video Filters & Effects"):
                st.session_state.reset_trigger += 1
                st.rerun()

        with tab_tr:
            st.session_state.opt_translate = st.checkbox(
                "Caption translation (Whisper translate)", value=st.session_state.opt_translate, key=f"tg_translate_{sv}")
            st.caption("Note: Whisper translate hamesha English output deta hai.")
            st.checkbox("Voice dubbing", value=False, disabled=True, key=f"tg_dub_{sv}")
            st.caption("Not available in the free version (needs a paid TTS service).")

        subtitle_config = get_subtitle_preset_config(style_preset)
        font_choice = subtitle_config["font"]
        font_size = subtitle_config["size"]



    with col_left:
        if not os.path.exists(video_path):
            st.markdown('<div class="panel-card"><h4>📥 Add your video</h4><p>Drop a link or upload a file — YouTube, Facebook, Instagram and more.</p></div>', unsafe_allow_html=True)
            option = st.radio("Input Method:", ("Upload MP4 File", "Paste URL (YouTube / FB / Insta)"))

            if option == "Paste URL (YouTube / FB / Insta)":
                def _request_url_fetch():
                    st.session_state.url_fetch_requested = True

                video_url = st.text_input(
                    "Video URL Paste Karein:",
                    key="video_url_input",
                    on_change=_request_url_fetch,
                    placeholder="Link paste karke Enter dabayein — download khud start ho jayega",
                )
                st.caption("Ek hi action: URL paste karein aur Enter dabayein, fetch khud start ho jayegi — alag Fetch button ki zaroorat nahi. Agar cookies.txt lagani hai to pehle neeche woh upload karein, phir URL paste karein.")
                cookies_upload = st.file_uploader(
                    "Optional: YouTube cookies.txt (sirf tab jab YouTube block kare — file sirf is session ke liye temp save hoti hai, GitHub par commit nahi hoti)",
                    type=["txt"],
                    key="yt_cookies_upload",
                )
                cookies_file = None
                if cookies_upload is not None:
                    cookies_file = os.path.join(tempfile.gettempdir(), "yt_cookies.txt")
                    with open(cookies_file, "wb") as cf:
                        cf.write(cookies_upload.getbuffer())
                if video_url and st.session_state.pop("url_fetch_requested", False):
                    with st.spinner("Downloading Video (Please wait)..."):
                        if os.path.exists(video_path):
                            os.remove(video_path)

                        # yt-dlp's EJS npm component requires Deno or Bun, not Node.
                        # The deno Python package supplies a current Deno binary and
                        # yt-dlp[default] installs the matching yt-dlp-ejs scripts.
                        deno_runtime = get_deno_runtime()
                        if not deno_runtime:
                            st.error("YouTube downloader runtime missing. Please check that requirements.txt installed the deno package.")
                        else:
                            # Phase 1 downloader v2: for YouTube URLs this tries a
                            # chain of free player clients (default, web_safari, tv,
                            # ios, android, web_embedded, mweb) internally, uses the
                            # optional cookies.txt when provided, and returns the
                            # combined error output if every attempt fails.
                            result = download_video_from_url(
                                video_url, video_path, deno_runtime,
                                fallback=False, cookies_file=cookies_file
                            )

                            if result.returncode == 0 and os.path.exists(video_path) and os.path.getsize(video_path) > 0:
                                st.success("Video Successfully Downloaded & Saved!")
                                st.rerun()
                            else:
                                st.error("Download failed! Detailed Error:")
                                error_text = (
                                    (result.stderr or "") + "\n" +
                                    (result.stdout or "")
                                ).strip() or "Unknown error occurred during download."
                                st.code(error_text[-2400:])
                                st.info("Tip: Agar YouTube 'Sign in to confirm you are not a bot' jaisa error de raha hai, to upar wale optional box mein apni YouTube cookies.txt file upload karke dobara try karein — ye bilkul free hai aur file sirf is session ke liye rehti hai.")

            elif option == "Upload MP4 File":
                uploaded_file = st.file_uploader("Upload MP4 File", type=["mp4"])
                if uploaded_file is not None:
                    with open(video_path, "wb") as f:
                        f.write(uploaded_file.getbuffer())
                    st.session_state.generated_clips = []
                    st.success("File Uploaded & Saved!")
                    st.rerun()
        else:
            target_time = "0"
            vf_preview_parts = []

            # Automatic face-aware preview. Full rendering analyses each clip at
            # regular intervals and interpolates a smooth crop path.
            cap_meta = cv2.VideoCapture(video_path)
            src_w = int(cap_meta.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            src_h = int(cap_meta.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            cap_meta.release()
            if "9:16" in output_format and src_w > 0 and src_h > 0:
                if st.session_state.podcast_mode:
                    preview_track, preview_speaker_info = sample_active_face_track(
                        video_path, 0, 2.4, sample_interval=0.6, max_width=480
                    )
                    if not preview_track:
                        preview_track = sample_face_track(video_path, 0, 2.4, sample_interval=0.6)
                else:
                    preview_track = sample_face_track(video_path, 0, 2.4, sample_interval=0.6)
                if preview_track:
                    face_cx, face_cy = preview_track[0][1], preview_track[0][2]
                    crop_w = "min(iw\\,ih*9/16)"
                    crop_h = "min(ih\\,iw*16/9)"
                    crop_x = f"clip({face_cx:.2f}-{crop_w}/2\\,0\\,iw-({crop_w}))"
                    crop_y = f"clip({face_cy:.2f}-{crop_h}*0.42\\,0\\,ih-({crop_h}))"
                    vf_preview_parts = [f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y}"]
                else:
                    vf_preview_parts = [crop_filter]
            else:
                vf_preview_parts = [crop_filter]

            if enable_flip:
                vf_preview_parts.append("hflip")

            f_str = get_filter_ffmpeg_string(filter_category, specific_filter)
            if f_str:
                vf_preview_parts.append(f_str)

            e_str = get_style_effect_ffmpeg_string(style_effect)
            if e_str:
                vf_preview_parts.append(e_str)

            vf_preview_parts.append(f"scale={preview_scale_w}:{preview_scale_h}")
            vf_preview_str = ",".join(vf_preview_parts)

            dynamic_preview_path = os.path.join(DOWNLOAD_DIR, f"preview_frame_{st.session_state.manual_offset_x}_{st.session_state.manual_offset_y}.jpg")

            subprocess.run(
                f'ffmpeg -y -ss {target_time} -i "{video_path}" -vframes 1 -vf "{vf_preview_str}" "{dynamic_preview_path}"',
                shell=True, capture_output=True
            )

            # Preview first; all tracking controls/status live BELOW it so they
            # never overlap or cover the uploaded video in narrow Streamlit columns.
            if os.path.exists(dynamic_preview_path):
                img = Image.open(dynamic_preview_path)
                draw = ImageDraw.Draw(img)

                if enable_subs:
                    text_color, outline_color, _, _, _ = get_subtitle_styling(style_preset)
                    w, h = img.size
                    sample_words = ["CLIPPING", "PREVIEW", "VIRAL", "STUDIO"]
                    raw_text = " ".join(sample_words[:words_per_line])
                    wrap_width = max(8, int(16 - (font_size / 3)))
                    wrapped_lines = textwrap.wrap(raw_text, width=wrap_width)
                    wrapped_text = "\n".join(wrapped_lines)
                    preview_calc_size = int(font_size * (preview_scale_h / scale_h))
                    font = get_pro_font(font_choice, preview_calc_size)
                    if "Top" in caption_align:
                        y_pos = int(h * 0.18)
                    elif "Middle-Center" in caption_align:
                        y_pos = int(h * 0.5)
                    else:
                        y_pos = int(h - int(h * 0.22))
                    x_pos = int(w / 2)
                    draw.multiline_text(
                        (x_pos, y_pos), wrapped_text, font=font, fill=text_color,
                        anchor="mm", align="center", stroke_width=max(1, int(subtitle_config["outline_width"] * (preview_scale_h / scale_h) * 2.2)), stroke_fill=outline_color
                    )

                # Display sirf ek reference hai: height 520px par cap karke aspect
                # ratio wohi rakha hai, taake preview screen se bahar na jaye.
                _disp_w = int(min(340, 520 * img.size[0] / max(1, img.size[1])))
                st.image(img, width=_disp_w, caption=f"Live Preview | {output_format} (sirf reference — asal video full size render hogi)")

            st.toggle("Podcast Mode", key="podcast_mode")

            if st.button("❌ Remove / Change Video", use_container_width=True):
                os.remove(video_path)
                if os.path.exists(dynamic_preview_path):
                    os.remove(dynamic_preview_path)
                st.session_state.generated_clips = []
                st.rerun()

            # --- BATCH DOWNLOAD BUTTON (WITHOUT HEADER) ---
            st.markdown("---")

            has_clips = len(st.session_state.generated_clips) > 0
            zip_path = os.path.join(DOWNLOAD_DIR, "all_shorts_clips.zip")

            zip_data = b""
            if has_clips:
                with zipfile.ZipFile(zip_path, 'w') as zipf:
                    for c_num, f_path in st.session_state.generated_clips:
                        if os.path.exists(f_path):
                            zipf.write(f_path, arcname=os.path.basename(f_path))
                if os.path.exists(zip_path):
                    with open(zip_path, "rb") as fp:
                        zip_data = fp.read()

            st.download_button(
                label="📥 Download All Shorts (ZIP)",
                data=zip_data if has_clips else b"",
                file_name="AI_Clipping_Studio_Batch.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True,
                disabled=not has_clips
            )

            if has_clips:
                st.success("ZIP file Ready to Download")
            else:
                st.info("Render 1 or more clips")

        # --- CLIPPING MODE (with the video, in the left column; rendered on
        # every run, whether or not a video is loaded) ---
        st.markdown("### Clipping Mode")
        if st.session_state.opt_clipping:
            clip_mode = st.selectbox("Clipping Mode", ["Manual", "Auto-Split AI"], label_visibility="collapsed")
        else:
            clip_mode = "Manual"
            st.caption("Clipping toggle off hai — sirf Manual mode available hai.")

        clip_ranges = []
        if clip_mode == "Manual":
            num_clips = st.number_input("Short Clips Quantity", min_value=1, max_value=10, value=1)
            _manual_default = "28" if st.session_state.opt_clip_length == "Auto (0-3m)" else str(clip_target_len)
            for i in range(int(num_clips)):
                c1, c2 = st.columns(2)
                with c1:
                    s_start = st.text_input(f"Clip {i+1} Start (s)", value=str(i*30), key=f"start_{i}")
                with c2:
                    s_dur = st.text_input(f"Clip {i+1} Duration", value=_manual_default, key=f"dur_{i}_{sv}")
                clip_ranges.append((s_start, s_dur))
        else:
            target_clip_len = clip_target_len
            max_auto_clips = st.selectbox("Number of AI Shorts", [3, 5, 10], index=0)
            st.info(f"AI transcript analysis se {st.session_state.opt_clip_length} range ke high-potential, non-duplicate moments select karega.")

    # --- SUMMARY + CREATE (fills summary_slot at the top of the right column;
    # placed here so clip_mode, assigned just above, is available — and still
    # before the render block that consumes render_clicked) ---
    with summary_slot:
        st.markdown('<p class="mini-label">Summary</p>', unsafe_allow_html=True)
        _onoff = lambda v: "On" if v else "Off"
        st.markdown(
            f'''<div class="panel-card">
            <div class="summary-row"><span>Output format</span><b>{output_format}</b></div>
            <div class="summary-row"><span>Recipe</span><b>{st.session_state.recipe}</b></div>
            <div class="summary-row"><span>Brand kit</span><b>{st.session_state.brand_kit}</b></div>
            <div class="summary-row"><span>Captions</span><b>{style_preset if enable_subs else "Off"}</b></div>
            <div class="summary-row"><span>Clipping mode</span><b>{clip_mode}</b></div>
            <div class="summary-row"><span>Clip length</span><b>{st.session_state.opt_clip_length}</b></div>
            <div class="summary-grid">
            <div>
            <div class="summary-row"><span>Auto hook</span><b>{_onoff(st.session_state.opt_auto_hook)}</b></div>
            <div class="summary-row"><span>Motion graphics</span><b>{_onoff(st.session_state.opt_motion)}</b></div>
            <div class="summary-row"><span>AI Emojis</span><b>{_onoff(st.session_state.opt_emojis)}</b></div>
            <div class="summary-row"><span>Speech cleanup</span><b>{_onoff(st.session_state.opt_cleanup)}</b></div>
            <div class="summary-row"><span>Enhance audio</span><b>{_onoff(st.session_state.opt_enhance)}</b></div>
            <div class="summary-row"><span>Auto SFX</span><b>{_onoff(st.session_state.opt_sfx)}</b></div>
            </div>
            <div>
            <div class="summary-row"><span>Auto Zoom</span><b>{_onoff(st.session_state.opt_zoom)}</b></div>
            <div class="summary-row"><span>Auto transitions</span><b>{_onoff(st.session_state.opt_transitions)}</b></div>
            <div class="summary-row"><span>Color correction</span><b>{_onoff(st.session_state.opt_color)}</b></div>
            <div class="summary-row"><span>Upscale</span><b>{_onoff(st.session_state.opt_upscale)}</b></div>
            <div class="summary-row"><span>Caption translation</span><b>{_onoff(st.session_state.opt_translate)}</b></div>
            </div>
            </div>
            </div>''',
            unsafe_allow_html=True,
        )
        render_clicked = st.button("🚀 Create — Render Shorts Batch Now", type="primary", use_container_width=True)
        st.caption("By continuing, you confirm you have rights to use this video.")

    # --- RENDERING & EXPORT GALLERY ---
    if os.path.exists(video_path) and render_clicked:
        tasks = []
        if clip_mode == "Manual" and 'clip_ranges' in locals():
            for idx, (s_st, s_du) in enumerate(clip_ranges):
                try:
                    t_start, t_dur = max(0, int(s_st)), max(1, int(s_du))
                except (TypeError, ValueError):
                    t_start, t_dur = idx * 30, 28
                tasks.append((idx + 1, t_start, t_dur))

        # Whisper is used locally for captions and/or transcript-based AI clipping.
        needs_transcript = clip_mode == "Auto-Split AI"
        model = None
        transcript_segments = []
        needs_model = (enable_subs or needs_transcript or st.session_state.opt_auto_hook
                       or st.session_state.opt_cleanup)
        if needs_model:
            try:
                with st.spinner("Loading local Whisper model for analysis..."):
                    model = whisper.load_model("base")
            except Exception as exc:
                st.error(f"Whisper model load failed: {exc}")

        if needs_transcript and model is not None:
            try:
                with st.spinner("AI poori video ka transcript aur context analyze kar raha hai..."):
                    full_result = model.transcribe(video_path, word_timestamps=False, verbose=False)
                    transcript_segments = full_result.get("segments", [])
                _rank_segments = transcript_segments
                _kw_text = (st.session_state.opt_moments or "").strip()
                if _kw_text:
                    _kws = [k.strip().lower() for k in _kw_text.split(",") if k.strip()]
                    _matched = [s for s in transcript_segments
                                if any(k in (s.get("text") or "").lower() for k in _kws)]
                    if _matched:
                        _rank_segments = _matched
                ranked = rank_transcript_segments(
                    _rank_segments, target_duration=float(clip_target_len),
                    max_clips=int(max_auto_clips), min_duration=int(clip_min_len)
                )
                ranked = [r for r in ranked if r["duration"] <= clip_max_len * 1.3]
                if ranked:
                    tasks = [(idx + 1, int(item["start"]), max(1, int(round(item["duration"]))))
                             for idx, item in enumerate(ranked)]
                    st.markdown("### AI Context & Viral Moment Analysis")
                    st.caption("Score transcript signals par based hai: hook, context, complete thought, coherence aur Whisper speech confidence. Yeh virality ki guarantee nahi.")
                    for idx, item in enumerate(ranked, 1):
                        with st.expander(
                            f"Clip {idx} — AI Selection Score {item['score']}/100 · "
                            f"{int(item['start'])}s–{int(item['end'])}s",
                            expanded=(idx == 1)
                        ):
                            st.write(item["text"][:700])
                            if item.get("reason"):
                                st.caption("Selection signals: " + item["reason"])
                            factor_cols = st.columns(3)
                            factor_items = list(item.get("factors", {}).items())
                            for factor_idx, (factor_name, factor_value) in enumerate(factor_items):
                                with factor_cols[factor_idx % 3]:
                                    st.metric(factor_name.replace("_", " ").title(), f"{factor_value}/100")
                else:
                    st.warning("Transcript se reliable clip windows nahi milay. Automatic fallback timestamps use honge.")
            except Exception as exc:
                st.warning(f"AI transcript analysis complete nahi ho saka; fallback clipping use hogi. Details: {exc}")

        if not tasks and clip_mode == "Auto-Split AI":
            cap = cv2.VideoCapture(video_path)
            total_duration = (cap.get(cv2.CAP_PROP_FRAME_COUNT) / max(cap.get(cv2.CAP_PROP_FPS), 1))
            cap.release()
            fallback_count = min(int(max_auto_clips), max(1, int(total_duration // max(1, int(clip_target_len)))))
            tasks = [(i + 1, i * int(clip_target_len), int(clip_target_len)) for i in range(fallback_count)]

        st.session_state.generated_clips = []
        st.session_state.render_notes = []
        active_kit = None
        if st.session_state.brand_kit != "No brand kit":
            active_kit = st.session_state.brand_kits.get(st.session_state.brand_kit)

        with st.spinner("Processing High-Quality Professional Shorts (Fast Speed)..."):
            total_tasks = len(tasks)
            for i, (clip_num, start_sec, duration_sec) in enumerate(tasks):
                cropped_file = os.path.join(DOWNLOAD_DIR, f"cropped_{clip_num}.mp4")
                final_file = os.path.join(DOWNLOAD_DIR, f"final_short_{clip_num}.mp4")

                render_vf_parts = []
                cap_meta = cv2.VideoCapture(video_path)
                src_w = int(cap_meta.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                src_h = int(cap_meta.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                cap_meta.release()

                if "9:16" in output_format and src_w > 0 and src_h > 0:
                    if st.session_state.podcast_mode:
                        face_samples, speaker_info = sample_active_face_track(
                            video_path, start_sec, duration_sec, sample_interval=0.65, max_width=480
                        )
                        if not face_samples:
                            face_samples = sample_face_track(video_path, start_sec, duration_sec,
                                                             sample_interval=0.65, max_width=480)
                    else:
                        face_samples = sample_face_track(
                            video_path, start_sec, duration_sec, sample_interval=0.65, max_width=480
                        )
                    crop_w = "min(iw\\,ih*9/16)"
                    crop_h = "min(ih\\,iw*16/9)"
                    fallback_cx = src_w * (st.session_state.manual_offset_x / 100.0)
                    fallback_cy = src_h * (st.session_state.manual_offset_y / 100.0)
                    if face_samples:
                        crop_x, crop_y = build_crop_expressions(
                            face_samples, crop_w, crop_h, src_w, src_h,
                            fallback_x=f"clip({fallback_cx:.2f}-{crop_w}/2\\,0\\,iw-({crop_w}))",
                            fallback_y=f"clip({fallback_cy:.2f}-{crop_h}*0.42\\,0\\,ih-({crop_h}))"
                        )
                    else:
                        crop_x = f"clip({fallback_cx:.2f}-{crop_w}/2\\,0\\,iw-({crop_w}))"
                        crop_y = f"clip({fallback_cy:.2f}-{crop_h}*0.42\\,0\\,ih-({crop_h}))"
                    render_vf_parts = [f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y}"]
                else:
                    render_vf_parts = [crop_filter]

                # Auto Zoom: punch-in crop (1.18x) in two time windows, centered
                # on the crop/face area (x center, y at 0.42 like the face crop).
                if st.session_state.opt_zoom:
                    _zoom_expr = "1+0.18*between(t\\,3\\,9)+0.18*between(t\\,15\\,21)"
                    render_vf_parts.insert(1, f"crop=w='iw/({_zoom_expr})':h='ih/({_zoom_expr})':x='(iw-ow)/2':y='(ih-oh)*0.42'")

                if enable_flip:
                    render_vf_parts.append("hflip")

                f_str = get_filter_ffmpeg_string(filter_category, specific_filter)
                if f_str:
                    render_vf_parts.append(f_str)

                e_str = get_style_effect_ffmpeg_string(style_effect)
                if e_str:
                    render_vf_parts.append(e_str)

                if st.session_state.opt_color:
                    render_vf_parts.append("eq=contrast=1.08:saturation=1.12:brightness=0.02,unsharp=5:5:0.6")

                render_vf_parts.append(f"scale={scale_w}:{scale_h}")

                if st.session_state.opt_upscale:
                    render_vf_parts.append(f"scale={int(scale_w*1.5)}:{int(scale_h*1.5)},unsharp=5:5:0.8,scale={scale_w}:{scale_h}")

                # Motion graphics: effects_engine has no string for "3D Zoom Pro",
                # so its animated pan/zoom (Ken Burns) is applied here directly.
                if style_effect == "3D Zoom Pro":
                    render_vf_parts.append(f"scale={int(scale_w*1.15)}:{int(scale_h*1.15)},crop={scale_w}:{scale_h}:x='(iw-ow)/2+12*sin(t*0.7)':y='(ih-oh)/2+10*cos(t*0.5)'")

                if st.session_state.opt_transitions:
                    _vf_out = max(0.0, duration_sec / max(speed_val, 0.01) - 0.45)
                    render_vf_parts.append(f"fade=t=in:st=0:d=0.4,fade=t=out:st={_vf_out:.2f}:d=0.4")

                if speed_val != 1.0:
                    render_vf_parts.append(f"setpts=PTS/{speed_val}")

                render_vf_str = ",".join(render_vf_parts)

                # Audio chain: speed, then Enhance audio, then transition fades.
                audio_parts = [f"atempo={speed_val}" if speed_val != 1.0 else "anull"]
                if st.session_state.opt_enhance:
                    audio_parts.append("loudnorm=I=-14:TP=-1.5:LRA=11")
                    audio_parts.append("dynaudnorm")
                if st.session_state.opt_transitions:
                    _af_out = max(0.0, duration_sec / max(speed_val, 0.01) - 0.45)
                    audio_parts.append("afade=t=in:st=0:d=0.4")
                    audio_parts.append(f"afade=t=out:st={_af_out:.2f}:d=0.4")
                audio_filter_str = ",".join(audio_parts)

                crop_cmd = (
                    f'ffmpeg -y -ss {start_sec} -i "{video_path}" -t {duration_sec} '
                    f'-vf "{render_vf_str}" -af "{audio_filter_str}" '
                    f'-c:v libx264 -preset ultrafast -crf 20 -c:a aac "{cropped_file}"'
                )
                crop_result = subprocess.run(crop_cmd, shell=True, capture_output=True, text=True)
                if crop_result.returncode != 0 or not os.path.exists(cropped_file):
                    st.error(f"Clip {clip_num} render failed: {(crop_result.stderr or 'FFmpeg error')[-1200:]}")
                    continue

                mixed_audio_file = os.path.join(DOWNLOAD_DIR, f"mixed_{clip_num}.mp4")
                if enable_bg_music and os.path.exists(bg_music_path):
                    mix_cmd = (
                        f'ffmpeg -y -i "{cropped_file}" -stream_loop -1 -i "{bg_music_path}" '
                        f'-filter_complex "[0:a]volume={orig_vol}[a1];[1:a]volume={bg_vol}[a2];[a1][a2]amix=inputs=2:duration=first[aout]" '
                        f'-map 0:v -map "[aout]" -c:v copy -c:a aac "{mixed_audio_file}"'
                    )
                    subprocess.run(mix_cmd, shell=True)
                    if os.path.exists(mixed_audio_file):
                        cropped_file = mixed_audio_file

                # Speech cleanup: rebuild clip without pauses/fillers BEFORE
                # the subtitle transcription below (falls back silently).
                if st.session_state.opt_cleanup:
                    cleaned_file = os.path.join(DOWNLOAD_DIR, f"cleaned_{clip_num}.mp4")
                    _cleaned = _speech_cleanup(cropped_file, cleaned_file, model, DOWNLOAD_DIR, clip_num)
                    if _cleaned != cropped_file:
                        cropped_file = _cleaned
                        st.session_state.render_notes.append(f"Clip {clip_num}: Speech cleanup applied — pauses & filler words removed.")

                # Auto SFX: ffmpeg-synthesized whoosh at t=0 + soft pop at t=3s.
                if st.session_state.opt_sfx:
                    sfx_file = os.path.join(DOWNLOAD_DIR, f"sfx_{clip_num}.mp4")
                    sfx_cmd = (
                        f'ffmpeg -y -i "{cropped_file}" '
                        f'-f lavfi -i "anoisesrc=d=0.4:c=pink:a=0.6" '
                        f'-f lavfi -i "aevalsrc=0.6*sin(2*PI*160*t)*exp(-40*t):d=0.2:s=44100" '
                        f'-filter_complex "[1:a]bandpass=f=900:width_type=h:w=600,afade=t=in:st=0:d=0.05,afade=t=out:st=0.25:d=0.15,volume=0.5[whoosh];'
                        f'[2:a]adelay=3000|3000,volume=0.6[pop];'
                        f'[0:a][whoosh][pop]amix=inputs=3:duration=first:dropout_transition=0[aout]" '
                        f'-map 0:v -map "[aout]" -c:v copy -c:a aac "{sfx_file}"'
                    )
                    subprocess.run(sfx_cmd, shell=True, capture_output=True)
                    if os.path.exists(sfx_file) and os.path.getsize(sfx_file) > 0:
                        cropped_file = sfx_file

                if model and (enable_subs or st.session_state.opt_auto_hook):
                    whisper_audio_path = os.path.join(DOWNLOAD_DIR, f"whisper_audio_{clip_num}.wav")
                    subprocess.run(f'ffmpeg -y -i "{cropped_file}" -vn -acodec pcm_s16le -ar 16000 -ac 1 "{whisper_audio_path}"', shell=True, capture_output=True)

                    align_map = {"Top (Safe Zone)": "6", "Middle-Center": "5", "Bottom (Safe Zone)": "2"}
                    align_val = align_map[caption_align]

                    text_col, _, _, _, ass_color = get_subtitle_styling(style_preset)
                    if active_kit and active_kit.get("color"):
                        ass_color = _hex_to_ass_color(active_kit["color"])
                    ass_font_name = get_font_family(font_choice)
                    if active_kit and active_kit.get("font"):
                        ass_font_name = get_font_family(active_kit["font"])
                    subtitle_config = get_subtitle_preset_config(style_preset)

                    _transcribe_kwargs = {"word_timestamps": True}
                    if st.session_state.opt_translate:
                        _transcribe_kwargs["task"] = "translate"
                    result = model.transcribe(whisper_audio_path if os.path.exists(whisper_audio_path) else cropped_file, **_transcribe_kwargs)

                    # Auto hook: headline from the first transcript segment.
                    hook_text = ""
                    if st.session_state.opt_auto_hook:
                        for _seg in result.get("segments", []):
                            _t = (_seg.get("text") or "").strip()
                            if _t:
                                hook_text = " ".join(_t.split()[:7])
                                break
                        if hook_text and HOOK_STYLES[st.session_state.opt_hook_style]["upper"]:
                            hook_text = hook_text.upper()
                        hook_text = hook_text.replace("\\", "").replace("{", "").replace("}", "")
                        if not hook_text:
                            st.session_state.render_notes.append(f"Clip {clip_num}: Auto hook skipped — transcript text nahi mila.")

                    if enable_subs or hook_text:
                        ass_file = os.path.join(DOWNLOAD_DIR, f"subs_{clip_num}.ass")

                        with open(ass_file, "w", encoding="utf-8") as f:
                            f.write(f"[Script Info]\nScriptType: v4.00+\nPlayResX: {scale_w}\nPlayResY: {scale_h}\n\n")
                            f.write("[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")

                            margin_v_val = int(scale_h * 0.12) if "Bottom" in caption_align else (int(scale_h * 0.1) if "Top" in caption_align else int(scale_h * 0.5))
                            render_ass_fontsize = int(subtitle_config["size"] * (scale_h / 1920))
                            ass_bold = -1 if subtitle_config["bold"] else 0
                            ass_italic = -1 if subtitle_config["italic"] else 0
                            outline_color_ass = "&H00000000"
                            outline_width = subtitle_config["outline_width"]
                            shadow_width = subtitle_config["shadow"]

                            f.write(f"Style: Default,{ass_font_name},{render_ass_fontsize},{ass_color},&H00000000,{outline_color_ass},&H80000000,{ass_bold},{ass_italic},0,0,100,100,0,0,{subtitle_config['border_style']},{outline_width},{shadow_width},{align_val},160,160,{margin_v_val},1\n")
                            if hook_text:
                                _hs = HOOK_STYLES[st.session_state.opt_hook_style]
                                _hook_size = int(_hs["size"] * (scale_h / 1920))
                                _hook_mv = int(_hs["margin_v"] * (scale_h / 1920))
                                f.write(f"Style: Hook,{ass_font_name},{_hook_size},{_hs['color']},&H00000000,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,1,8,60,60,{_hook_mv},1\n")
                            f.write("\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")

                            if hook_text:
                                f.write(f"Dialogue: 1,{_ass_time(0)},{_ass_time(min(3.0, float(duration_sec)))},Hook,,0,0,0,,{hook_text}\n")

                            if enable_subs:
                                for segment in result['segments']:
                                    if 'words' in segment:
                                        words = segment['words']
                                        for j in range(0, len(words), words_per_line):
                                            chunk = words[j:j + words_per_line]
                                            start_t = chunk[0]['start']
                                            end_t = chunk[-1]['end']
                                            raw_str = " ".join([w['word'].strip() for w in chunk]).upper()

                                            render_wrap_width = max(10, int(18 - (font_size / 4)))
                                            wrapped_chunk = textwrap.wrap(raw_str, width=render_wrap_width)
                                            text_str = "\\N".join(wrapped_chunk)

                                            if st.session_state.opt_emojis:
                                                _low = raw_str.lower()
                                                for _kw, _emo in EMOJI_MAP.items():
                                                    if _kw in _low:
                                                        text_str = text_str + " " + _emo
                                                        break

                                            s_tot_m, s_s = divmod(start_t, 60)
                                            s_h, s_m = divmod(s_tot_m, 60)

                                            e_tot_m, e_s = divmod(end_t, 60)
                                            e_h, e_m = divmod(e_tot_m, 60)

                                            s_str = f"{int(s_h)}:{int(s_m):02d}:{int(s_s):02d}.{int((start_t%1)*100):02d}"
                                            e_str = f"{int(e_h)}:{int(e_m):02d}:{int(e_s):02d}.{int((end_t%1)*100):02d}"

                                            f.write(f"Dialogue: 0,{s_str},{e_str},Default,,0,0,0,,{text_str}\n")

                        base_dir = os.path.dirname(os.path.abspath(__file__))
                        fonts_dir = os.path.join(base_dir, "fonts")

                        sub_cmd = (
                            f'ffmpeg -y -i "{cropped_file}" '
                            f'-vf "ass={ass_file}:fontsdir={fonts_dir}" '
                            f'-c:v libx264 -preset ultrafast -c:a aac "{final_file}"'
                        )
                        subprocess.run(sub_cmd, shell=True)
                    else:
                        if os.path.exists(final_file):
                            os.remove(final_file)
                        os.rename(cropped_file, final_file)
                else:
                    if os.path.exists(final_file):
                        os.remove(final_file)
                    os.rename(cropped_file, final_file)

                # Brand kit logo watermark: overlay pass after subtitle burn-in.
                if (active_kit and active_kit.get("logo_path") and os.path.exists(active_kit["logo_path"])
                        and os.path.exists(final_file) and os.path.getsize(final_file) > 0):
                    branded_file = os.path.join(DOWNLOAD_DIR, f"branded_{clip_num}.mp4")
                    _logo_w = max(48, int(scale_w * 0.12))
                    logo_cmd = (
                        f'ffmpeg -y -i "{final_file}" -i "{active_kit["logo_path"]}" '
                        f'-filter_complex "[1:v]scale={_logo_w}:-1[logo];[0:v][logo]overlay=W-w-16:H-h-16[vout]" '
                        f'-map "[vout]" -map 0:a -c:v libx264 -preset ultrafast -crf 20 -c:a copy "{branded_file}"'
                    )
                    subprocess.run(logo_cmd, shell=True, capture_output=True)
                    if os.path.exists(branded_file) and os.path.getsize(branded_file) > 0:
                        final_file = branded_file

                if os.path.exists(final_file) and os.path.getsize(final_file) > 0:
                    st.session_state.generated_clips.append((clip_num, final_file))
                else:
                    st.warning(f"Clip {clip_num} export file generate nahi hui.")

        st.rerun()

    if st.session_state.render_notes:
        for _note in st.session_state.render_notes:
            st.info(_note)

    if st.session_state.generated_clips:
        st.subheader("Export Gallery")
        cols = st.columns(3)
        for idx, (c_num, filepath) in enumerate(st.session_state.generated_clips):
            col_target = cols[idx % 3]
            with col_target:
                st.markdown(f"**🎬 Short Clip {c_num}**")
                st.video(filepath)

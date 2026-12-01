import streamlit as st
import whisper
import subprocess
import sys
import os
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


def render_clipping_page():


    st.markdown("""
        <style>
            .stApp { background-color: #0e0e10; color: #f3f4f6; }
            .block-container { padding-top: 1.2rem; }
            .main-title { font-size: 34px; font-weight: 800; color: #ffffff; margin-bottom: 0px; letter-spacing: -0.5px; }
            .sub-text { font-size: 14px; color: #9ca3af; margin-bottom: 18px; }
            .opus-card { background: #17181c; border: 1px solid #26272c; border-radius: 18px; padding: 16px 18px; margin-bottom: 14px; }
            .opus-card h4 { color: #ffffff; margin: 0 0 4px 0; font-size: 16px; }
            .opus-card p { color: #9ca3af; margin: 0; font-size: 13px; }
            .recipe-card { background: #1d1e23; border: 1px solid #2a2b31; border-radius: 16px; padding: 12px 14px; min-height: 92px; margin-bottom: 8px; }
            .recipe-card h5 { color: #ffffff; margin: 0 0 4px 0; font-size: 14px; }
            .recipe-card p { color: #9ca3af; margin: 0; font-size: 12px; line-height: 1.35; }
            .summary-row { display: flex; justify-content: space-between; gap: 12px; color: #d1d5db; font-size: 13px; padding: 5px 0; border-bottom: 1px solid #26272c; }
            .summary-row b { color: #ffffff; font-weight: 600; text-align: right; }
            div.stButton > button { border-radius: 12px; font-weight: 650; }
            div.stButton > button[kind="primary"] { background-color: #facc15; color: #111827; border: none; }
            [data-testid="stFileUploaderDropzone"] { border: 1.5px dashed #3f4046; border-radius: 16px; background: #17181c; }
            [data-testid="stExpander"] { background: #17181c; border: 1px solid #26272c; border-radius: 16px; }
            hr { border-color: #26272c; }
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

    # --- EXPLORE RECIPES (preset selector, display + sensible defaults) ---
    st.markdown("#### Explore Recipes. Reuse anytime.")
    recipe_options = [
        "Clip long video", "Clip gaming streams", "Auto-edit talking videos",
        "Captions", "Reframe", "Social edits",
    ]
    recipe_descriptions = {
        "Clip long video": "AI finds the hooks and best moments, and turns them into viral shorts.",
        "Clip gaming streams": "AI finds the clutch plays and reactions. Facecam on top, game below.",
        "Auto-edit talking videos": "Turn raw footage into a ready-to-post video with captions and viral hooks.",
        "Captions": "Add eye-catching animated captions in 1 click.",
        "Reframe": "AI auto reframes any video to fit every social platform. No manual cropping.",
        "Social edits": "Add viral hooks and motion graphics to hold attention.",
    }
    recipe_cols = st.columns(3, gap="medium")
    for r_idx, r_name in enumerate(recipe_options):
        with recipe_cols[r_idx % 3]:
            st.markdown(
                f'<div class="recipe-card"><h5>{r_name}</h5><p>{recipe_descriptions[r_name]}</p></div>',
                unsafe_allow_html=True,
            )
            if st.button(
                "✅ Selected" if st.session_state.recipe == r_name else "Use recipe",
                key=f"recipe_btn_{r_idx}",
                use_container_width=True,
            ):
                st.session_state.recipe = r_name
                st.rerun()

    # --- RECIPE + BRAND KIT CARDS ---
    rb_col1, rb_col2 = st.columns(2, gap="large")
    with rb_col1:
        st.markdown('<div class="opus-card"><h4>🧩 Recipe</h4><p>Your recipe sets which edits run.</p></div>', unsafe_allow_html=True)
        st.selectbox("Recipe", recipe_options, key="recipe")
    with rb_col2:
        st.markdown('<div class="opus-card"><h4>🎨 Brand kit</h4><p>Your brand kit sets the look — logo, intro, outro and caption style. (Phase 1: display only)</p></div>', unsafe_allow_html=True)
        st.selectbox("Brand kit", ["No brand kit", "My Brand Kit (coming in Phase 2)"], key="brand_kit")

    # --- MAIN LAYOUT SPLIT ---
    col_left, col_right = st.columns([1.4, 1.0], gap="large")

    with col_right:
        # --- 1. OUTPUT FORMAT SECTION ---
        fmt_col1, fmt_col2 = st.columns([1.2, 2.8])
        with fmt_col1:
            st.markdown("<h4 style='padding-top: 5px;'>Output Format</h4>", unsafe_allow_html=True)
        with fmt_col2:
            output_format = st.radio(
                "Output Format Options", 
                ["9:16 Vertical", "16:9 Landscape", "1:1 Square"], 
                horizontal=True, 
                label_visibility="collapsed"
            )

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

        st.markdown("---")

        # --- 2. SUBTITLE SETTING ---
        st.markdown("### Subtitle")
        enable_subs = st.checkbox("Add AI Subtitles to Video?", value=True)

        style_preset = st.selectbox("Viral Subtitle Presets", [
            "Hormozi Bold", "TikTok Viral", "MrBeast Impact", "Podcast Pro",
            "Minimal Clean", "Neon Pop", "Cinematic Premium", "YouTube Shorts Pro",
            "Gaming Energy", "Clean Highlight"
        ], index=0, help="Har preset apna font, size, colors aur outline automatically set karta hai.")
        subtitle_config = get_subtitle_preset_config(style_preset)
        font_choice = subtitle_config["font"]
        font_size = subtitle_config["size"]

        s_col1, s_col2 = st.columns(2)
        with s_col1:
            caption_align = st.selectbox("Position", ["Bottom (Safe Zone)", "Middle-Center", "Top (Safe Zone)"], index=0)
        with s_col2:
            words_per_line_option = st.selectbox("Words Per Line", ["1 Word", "2 Words (Recommended)", "3 Words", "4 Words", "5 Words"], index=1)
            wpl_map = {"1 Word": 1, "2 Words (Recommended)": 2, "3 Words": 3, "4 Words": 4, "5 Words": 5}
            words_per_line = wpl_map[words_per_line_option]

        st.markdown("---")

        # --- 3. CLIPPING MODE ---
        st.markdown("### Clipping Mode")
        clip_mode = st.selectbox("Clipping Mode", ["Manual", "Auto-Split AI"], label_visibility="collapsed")

        clip_ranges = []
        if clip_mode == "Manual":
            num_clips = st.number_input("Short Clips Quantity", min_value=1, max_value=10, value=1)
            for i in range(int(num_clips)):
                c1, c2 = st.columns(2)
                with c1:
                    s_start = st.text_input(f"Clip {i+1} Start (s)", value=str(i*30), key=f"start_{i}")
                with c2:
                    s_dur = st.text_input(f"Clip {i+1} Duration", value="28", key=f"dur_{i}")
                clip_ranges.append((s_start, s_dur))
        else:
            target_clip_len = st.selectbox("Target Duration (Sec)", [10, 20, 30, 40, 50, 60, 70, 80, 90, 100], index=2)
            max_auto_clips = st.selectbox("Number of AI Shorts", [3, 5, 10], index=0)
            st.info("AI transcript analysis se high-potential, non-duplicate moments select karega.")

        st.markdown("---")

        # --- 4. VIDEO & AUDIO SETTINGS ---
        with st.expander("🎥 Video Filters & 🎵 Audio Settings"):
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
                style_effect = st.selectbox("Style and Effects", ["None", "AI Autofill", "Velocity (Auto Velocity)", "3D Zoom Pro", "Camera Shake", "VHS Glitch Overlay"], index=0, key=f"se_{st.session_state.reset_trigger}")

            v_col1, v_col2 = st.columns(2)
            with v_col1:
                enable_flip = st.checkbox("🔄 Horizontal Flip", value=False, key=f"flp_{st.session_state.reset_trigger}")
            with v_col2:
                video_speed = st.selectbox("Video Speed", ["1.0x (Normal)", "1.1x (Fast Viral)", "1.25x (Super Fast)"], index=0, key=f"spd_{st.session_state.reset_trigger}")
                speed_val = 1.0 if "1.0x" in video_speed else (1.1 if "1.1x" in video_speed else 1.25)

            if st.button("🔄 Reset Video Filters & Effects"):
                st.session_state.reset_trigger += 1
                st.rerun()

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

        # --- 5. SUMMARY PANEL (Opus-style, right column) ---
        st.markdown("---")
        st.markdown("### Summary")
        st.markdown(
            f'''<div class="opus-card">
            <div class="summary-row"><span>Output format</span><b>{output_format}</b></div>
            <div class="summary-row"><span>Recipe</span><b>{st.session_state.recipe}</b></div>
            <div class="summary-row"><span>Brand kit</span><b>{st.session_state.brand_kit}</b></div>
            <div class="summary-row"><span>Captions</span><b>{style_preset if enable_subs else "Off"}</b></div>
            <div class="summary-row"><span>Clipping mode</span><b>{clip_mode}</b></div>
            </div>''',
            unsafe_allow_html=True,
        )
        render_clicked = st.button("🚀 Create — Render Shorts Batch Now", type="primary", use_container_width=True)
        st.caption("By continuing, you confirm you have rights to use this video.")

    with col_left:
        if not os.path.exists(video_path):
            st.markdown('<div class="opus-card"><h4>📥 Add your video</h4><p>Drop a link or upload a file — YouTube, Facebook, Instagram and more.</p></div>', unsafe_allow_html=True)
            option = st.radio("Input Method:", ("Upload MP4 File", "Paste URL (YouTube / FB / Insta)"))

            if option == "Paste URL (YouTube / FB / Insta)":
                video_url = st.text_input("Video URL Paste Karein:")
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
                if video_url and st.button("Fetch & Download Video"):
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

                st.image(img, use_container_width=True, caption=f"Live Preview | {output_format}")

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
        if enable_subs or needs_transcript:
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
                ranked = rank_transcript_segments(
                    transcript_segments, target_duration=float(target_clip_len),
                    max_clips=int(max_auto_clips), min_duration=min(8, int(target_clip_len))
                )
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
            fallback_count = min(int(max_auto_clips), max(1, int(total_duration // max(1, int(target_clip_len)))))
            tasks = [(i + 1, i * int(target_clip_len), int(target_clip_len)) for i in range(fallback_count)]

        st.session_state.generated_clips = []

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

                if enable_flip:
                    render_vf_parts.append("hflip")

                f_str = get_filter_ffmpeg_string(filter_category, specific_filter)
                if f_str:
                    render_vf_parts.append(f_str)

                e_str = get_style_effect_ffmpeg_string(style_effect)
                if e_str:
                    render_vf_parts.append(e_str)

                render_vf_parts.append(f"scale={scale_w}:{scale_h}")

                if speed_val != 1.0:
                    render_vf_parts.append(f"setpts=PTS/{speed_val}")

                render_vf_str = ",".join(render_vf_parts)
                audio_filter_str = f"atempo={speed_val}" if speed_val != 1.0 else "anull"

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

                if enable_subs and model:
                    whisper_audio_path = os.path.join(DOWNLOAD_DIR, f"whisper_audio_{clip_num}.wav")
                    subprocess.run(f'ffmpeg -y -i "{cropped_file}" -vn -acodec pcm_s16le -ar 16000 -ac 1 "{whisper_audio_path}"', shell=True, capture_output=True)

                    align_map = {"Top (Safe Zone)": "6", "Middle-Center": "5", "Bottom (Safe Zone)": "2"}
                    align_val = align_map[caption_align]

                    text_col, _, _, _, ass_color = get_subtitle_styling(style_preset)
                    ass_font_name = get_font_family(font_choice)
                    subtitle_config = get_subtitle_preset_config(style_preset)

                    result = model.transcribe(whisper_audio_path if os.path.exists(whisper_audio_path) else cropped_file, word_timestamps=True)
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

                        f.write(f"Style: Default,{ass_font_name},{render_ass_fontsize},{ass_color},&H00000000,{outline_color_ass},&H80000000,{ass_bold},{ass_italic},0,0,100,100,0,0,{subtitle_config['border_style']},{outline_width},{shadow_width},{align_val},160,160,{margin_v_val},1\n\n")
                        f.write("[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")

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

                if os.path.exists(final_file) and os.path.getsize(final_file) > 0:
                    st.session_state.generated_clips.append((clip_num, final_file))
                else:
                    st.warning(f"Clip {clip_num} export file generate nahi hui.")

        st.rerun()

    if st.session_state.generated_clips:
        st.subheader("Export Gallery")
        cols = st.columns(3)
        for idx, (c_num, filepath) in enumerate(st.session_state.generated_clips):
            col_target = cols[idx % 3]
            with col_target:
                st.markdown(f"**🎬 Short Clip {c_num}**")
                st.video(filepath)
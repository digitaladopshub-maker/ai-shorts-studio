import streamlit as st
st.set_page_config(page_title="AI Shorts Studio", page_icon="🎬", layout="wide", initial_sidebar_state="collapsed")
st.markdown("""<style>.stApp{background-color:#0e0e10;color:#f3f4f6}.block-container{padding-top:2rem;max-width:1200px}.hero{padding:1.4rem 1.6rem;border-radius:20px;background:linear-gradient(120deg,#17181c,#26272c);border:1px solid #2a2b31;color:white;margin-bottom:1rem}.hero h1{margin:0;font-size:2rem}.hero p{margin:.45rem 0 0;color:#9ca3af}div.stButton>button{border-radius:12px;font-weight:650;min-height:3rem}</style>""",unsafe_allow_html=True)
if "active_page" not in st.session_state: st.session_state.active_page="Home"
st.markdown('<div class="hero"><h1>🎬 AI Shorts Studio</h1><p>Clipping, Live Streaming aur AI Video Generation — teen tools ek hi dashboard mein.</p></div>',unsafe_allow_html=True)
if st.session_state.active_page=="Home":
    st.subheader("Apna tool select karein")
    c1,c2,c3=st.columns(3,gap="large")
    with c1:
        st.markdown("### ✂️ Clipping Studio"); st.write("Long video upload karein, highlights banayein, AI subtitles aur export gallery use karein.")
        if st.button("Open Clipping Studio",use_container_width=True): st.session_state.active_page="Clipping"; st.rerun()
    with c2:
        st.markdown("### 📡 Live Streaming"); st.write("Video file, YouTube Live RTMP settings, stream duration aur FFmpeg controls.")
        if st.button("Open Live Streaming",use_container_width=True): st.session_state.active_page="Live Streaming"; st.rerun()
    with c3:
        st.markdown("### 🎬 AI Video Generator"); st.write("Prompt ya image se free AI video banayein — text-to-video aur image-to-video, 30 seconds tak.")
        if st.button("Open Video Generator",use_container_width=True): st.session_state.active_page="Video Generator"; st.rerun()
elif st.session_state.active_page=="Clipping":
    if st.button("← Home"): st.session_state.active_page="Home"; st.rerun()
    from clipping_page import render_clipping_page
    render_clipping_page()
elif st.session_state.active_page=="Live Streaming":
    if st.button("← Home"): st.session_state.active_page="Home"; st.rerun()
    from streaming_page import render_streaming_page
    render_streaming_page()
elif st.session_state.active_page=="Video Generator":
    if st.button("← Home"): st.session_state.active_page="Home"; st.rerun()
    from video_gen_page import render_video_gen_page
    render_video_gen_page()
else:
    st.session_state.active_page="Home"; st.rerun()

# Performance optimization notes — v7

This update preserves the existing clipping workflow, upload/URL source selection, multi-destination RTMP tee output, and live graphics controls. Changes are limited to the streaming pipeline and its documentation.

## Changes

- Reduced the transparent RGBA overlay input from 5 FPS to 2 FPS. The overlay remains available throughout the stream so new graphics can still be added or edited without restarting FFmpeg.
- Reduced raw overlay pipe traffic from approximately 17.6 MiB/s to 7.0 MiB/s (about 60% less), before other processing overhead. This is an internal server pipe, not internet upload bandwidth.
- Cached loaded fonts and decoded/resized photo assets. Photo cache entries are invalidated when the source file modification time changes.
- Reduced the overlay input thread queue from 64 to 8 frames to avoid unnecessary buffering.
- Limited FFmpeg filter-complex threading and x264 encoder threads to keep resource use more predictable on small hosts.
- Added zero-latency x264 tuning and a 60-frame GOP for the 30 FPS output.
- Increased starting video bitrates to 6000 kbps (1080p), 3500 kbps (720p), and 1800 kbps (480p), with corresponding max-rate buffer settings. Audio is 160 kbps AAC.

## Important trade-offs and limits

- Overlay animation/ticker movement now refreshes at 2 FPS, so ticker motion is less fluid than the previous 5 FPS. The main encoded video remains 30 FPS.
- Higher 1080p bitrate can improve compression quality but requires more outbound bandwidth. With multiple RTMP destinations, server outbound traffic increases with each destination even though video encoding is shared.
- Streamlit Community Cloud resource limits, process lifecycle, network egress, source quality, and destination ingest conditions can still cause dropped frames or quality changes. This update cannot guarantee uninterrupted 1080p streaming on Community Cloud.
- The app was syntax-checked and its existing test suite passed: 14 tests. A real multi-hour RTMP test must still be run in the target Streamlit deployment.

## Deployment

Replace the existing repository files with the contents of this ZIP, commit/push to GitHub, and allow Streamlit Community Cloud to redeploy. Re-enter RTMP keys in the current session; keys are not stored persistently. Test with one destination first, then add additional destinations and monitor the FFmpeg log and Streamlit resource warnings.

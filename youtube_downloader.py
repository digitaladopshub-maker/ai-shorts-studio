"""Shared yt-dlp downloader configuration for supported social platforms.

Phase 1 (free resources only): YouTube downloads from cloud IPs are often
blocked by YouTube's bot check, while other platforms usually are not. For
YouTube URLs this module now tries a chain of yt-dlp player clients
(default, web_safari, tv, ios, android, web_embedded, mweb) before giving
up, and it can use a cookies.txt file when one is available:

- passed explicitly via the ``cookies_file`` argument, or
- pointed to by the ``YT_COOKIES_FILE`` environment variable, or
- present as ``cookies.txt`` next to the app / in the working directory, or
- present as ``yt_cookies.txt`` in the system temp directory (where the
  clipping page saves an optionally uploaded cookies file for the session).

Cookies files are only read from disk at download time; they are never
committed to this repository by this module.
"""

import os
import shutil
import subprocess
import sys
import tempfile

# Browser-like user agent helps some extractors avoid the simplest bot walls.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# Player clients tried, in order, for YouTube URLs. ``None`` means yt-dlp's
# own default client selection.
YOUTUBE_PLAYER_CLIENT_CHAIN = [
    None,
    "web_safari",
    "tv",
    "ios",
    "android",
    "web_embedded",
    "mweb",
]


def get_deno_runtime():
    """Return an explicit Deno executable path, or None if unavailable."""
    try:
        import deno
        runtime = deno.find_deno_bin()
        if runtime and os.path.isfile(runtime):
            return runtime
    except Exception:
        pass
    return shutil.which("deno")


def is_youtube_url(url):
    """Return True for youtube.com / youtu.be style URLs."""
    if not url:
        return False
    lowered = str(url).lower()
    return (
        "youtube.com" in lowered
        or "youtu.be" in lowered
        or "youtube-nocookie.com" in lowered
    )


def resolve_cookies_file(cookies_file=None):
    """Return the first existing cookies file path, or None.

    Lookup order: explicit argument, YT_COOKIES_FILE env var, ./cookies.txt,
    <tempdir>/yt_cookies.txt.
    """
    candidates = []
    if cookies_file:
        candidates.append(cookies_file)
    env_path = os.environ.get("YT_COOKIES_FILE")
    if env_path:
        candidates.append(env_path)
    candidates.append(os.path.join(os.getcwd(), "cookies.txt"))
    candidates.append(os.path.join(tempfile.gettempdir(), "yt_cookies.txt"))
    for candidate in candidates:
        try:
            if candidate and os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
                return candidate
        except OSError:
            continue
    return None


def build_ytdlp_command(url, output_path, deno_runtime, fallback=False,
                        player_client=None, cookies_file=None):
    """Build a yt-dlp command using Deno + the bundled yt-dlp-ejs scripts.

    ``fallback=True`` keeps the original behaviour of forcing YouTube's
    web_safari player client. ``player_client`` (used by the fallback chain)
    takes precedence when given.
    """
    command = [
        sys.executable, "-m", "yt_dlp",
        "--no-check-certificates",
        "--geo-bypass",
        "--no-playlist",
        "--retries", "3",
        "--fragment-retries", "3",
        "--user-agent", USER_AGENT,
        "--format", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "--output", output_path,
    ]
    if deno_runtime:
        command.extend(["--js-runtimes", f"deno:{deno_runtime}"])
    effective_cookies = resolve_cookies_file(cookies_file)
    if effective_cookies:
        command.extend(["--cookies", effective_cookies])
    client = player_client
    if client is None and fallback:
        client = "web_safari"
    if client:
        command.extend(["--extractor-args", f"youtube:player_client={client}"])
    command.append(url)
    return command


def _run_once(url, output_path, deno_runtime, player_client=None,
              fallback=False, cookies_file=None):
    """Run yt-dlp once and return its completed process result."""
    return subprocess.run(
        build_ytdlp_command(
            url, output_path, deno_runtime,
            fallback=fallback, player_client=player_client,
            cookies_file=cookies_file,
        ),
        capture_output=True,
        text=True,
    )


def download_video_from_url(url, output_path, deno_runtime, fallback=False,
                            cookies_file=None):
    """Run yt-dlp and return its completed process result.

    Backward compatible with the original two-call flow:

    - Non-YouTube URLs: a single attempt, exactly as before (they already
      work). ``fallback=True`` forces the web_safari client, as before.
    - YouTube URLs with ``fallback=False``: tries the player-client chain
      and returns the first successful result. If every client fails, the
      returned result carries the combined error output of all attempts so
      the UI can show a clear, detailed error.
    - YouTube URLs with ``fallback=True``: a single web_safari attempt,
      exactly like the original fallback call.
    """
    if not is_youtube_url(url):
        if fallback and os.path.exists(output_path):
            os.remove(output_path)
        return _run_once(url, output_path, deno_runtime,
                         fallback=fallback, cookies_file=cookies_file)

    if fallback:
        if os.path.exists(output_path):
            os.remove(output_path)
        return _run_once(url, output_path, deno_runtime,
                         player_client="web_safari",
                         cookies_file=cookies_file)

    last_result = None
    combined_errors = []
    for attempt_index, client in enumerate(YOUTUBE_PLAYER_CLIENT_CHAIN):
        if attempt_index > 0 and os.path.exists(output_path):
            os.remove(output_path)
        result = _run_once(url, output_path, deno_runtime,
                           player_client=client, cookies_file=cookies_file)
        if result.returncode == 0:
            return result
        last_result = result
        label = client or "default"
        combined_errors.append(
            f"--- player_client={label} ---\n"
            + ((result.stderr or "") + "\n" + (result.stdout or "")).strip()
        )

    if last_result is None:  # Chain is never empty; defensive fallback.
        return _run_once(url, output_path, deno_runtime,
                         cookies_file=cookies_file)

    combined_text = "\n".join(part for part in combined_errors if part.strip())
    return subprocess.CompletedProcess(
        args=last_result.args,
        returncode=last_result.returncode,
        stdout="",
        stderr=(
            "YouTube download failed with all free player-client fallbacks. "
            "YouTube often blocks cloud server IPs with a "
            "'Sign in to confirm you are not a bot' check. Free fix: upload "
            "your YouTube cookies.txt in the optional cookies box and try "
            "again.\n" + combined_text
        ),
    )

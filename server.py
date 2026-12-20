import base64
import os
import re
import tempfile
import urllib.parse
import urllib.request
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import yt_dlp

app = FastAPI(title="Media Extractor API", version="0.4.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

ALLOWED_PROXY_HOSTS = (
    "cdninstagram.com",
    "fbcdn.net",
    "twimg.com",
    "tiktokcdn.com",
    "tiktokcdn-us.com",
    "musical.ly",
)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


class ExtractRequest(BaseModel):
    url: str
    platform: Optional[str] = None
    contactEmail: Optional[str] = None


def write_cookies_if_present() -> Optional[str]:
    b64 = os.getenv("YT_COOKIES_B64", "").strip()
    if not b64:
        return None
    try:
        raw = base64.b64decode(b64)
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
        tmp.write(raw)
        tmp.close()
        return tmp.name
    except Exception:
        return None


def cleanup_file(path: Optional[str]) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def build_cookie_header(cookie_path: Optional[str]) -> Optional[str]:
    if not cookie_path or not os.path.exists(cookie_path):
        return None
    cookies = []
    try:
        with open(cookie_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if not line or line.startswith("#"):
                    continue
                parts = line.strip().split("\t")
                if len(parts) >= 7 and ("instagram.com" in parts[0] or "facebook.com" in parts[0]):
                    cookies.append(f"{parts[5]}={parts[6]}")
    except OSError:
        return None
    return "; ".join(cookies) if cookies else None


def is_allowed_proxy_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and any(
            host == h or host.endswith(f".{h}") for h in ALLOWED_PROXY_HOSTS
        )
    except Exception:
        return False


def extract_images_fallback(url: str, cookie_path: Optional[str] = None) -> list[dict]:
    headers = dict(DEFAULT_HEADERS)
    cookie_header = build_cookie_header(cookie_path)
    if cookie_header:
        headers["Cookie"] = cookie_header

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=12) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return []

    found_urls = []
    patterns = [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'"display_url":"([^"]+)"',
    ]
    for pattern in patterns:
        for match in re.findall(pattern, html, flags=re.IGNORECASE):
            clean = match.replace("&amp;", "&").replace("\\u0026", "&").replace("\\/", "/")
            if clean.startswith("http") and clean not in found_urls:
                found_urls.append(clean)

    formats = []
    for idx, img_url in enumerate(found_urls[:6], start=1):
        proxy_url = img_url
        if is_allowed_proxy_url(img_url):
            proxy_url = f"/api/proxy?url={urllib.parse.quote(img_url, safe='')}&filename=image_{idx}.jpg"
        formats.append({
            "label": f"Download Image {idx}" if len(found_urls) > 1 else "Download Image",
            "ext": "jpg",
            "url": proxy_url,
        })
    return formats


@app.get("/")
def health():
    return {"status": "ok", "service": "Media Extractor API"}


@app.get("/api/proxy")
def proxy_media(
    url: str = Query(...),
    filename: str = Query("media.jpg"),
):
    if not is_allowed_proxy_url(url):
        raise HTTPException(status_code=400, detail="Unsupported media host.")

    headers = dict(DEFAULT_HEADERS)
    headers["Referer"] = "https://www.instagram.com/"
    req = urllib.request.Request(url, headers=headers)

    try:
        resp = urllib.request.urlopen(req, timeout=15)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Proxy fetch failed: {str(exc)}")

    content_type = resp.headers.get("Content-Type") or "application/octet-stream"
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "media.jpg"

    def stream():
        try:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            resp.close()

    return StreamingResponse(
        stream(),
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@app.post("/api/extract")
def extract_media(req: ExtractRequest):
    url = (req.url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL is required.")

    cookie_path = write_cookies_if_present()
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "ignore_no_formats_error": True,
        "http_headers": DEFAULT_HEADERS,
    }
    if cookie_path:
        ydl_opts["cookiefile"] = cookie_path

    info = None
    yt_error = None

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        yt_error = str(exc)
    finally:
        cleanup_file(cookie_path)

    combined_videos = []
    video_only = []
    audios = []
    seen = set()

    if info:
        for fmt in reversed(info.get("formats") or []):
            fmt_url = fmt.get("url")
            ext = (fmt.get("ext") or "").lower()
            if not fmt_url or ext == "mhtml":
                continue

            height = fmt.get("height")
            vcodec = fmt.get("vcodec")
            acodec = fmt.get("acodec")
            has_video = bool(vcodec and vcodec != "none")
            has_audio = bool(acodec and acodec != "none")

            key = (ext, height, has_video, has_audio, fmt_url)
            if key in seen:
                continue
            seen.add(key)

            if has_video and has_audio:
                label = f"MP4 {height}p (Audio+Video)" if height else "MP4 (Audio+Video)"
                combined_videos.append({"label": label, "ext": ext or "mp4", "url": fmt_url})
            elif has_video:
                label = f"MP4 {height}p (Video Only)" if height else "MP4 (Video Only)"
                video_only.append({"label": label, "ext": ext or "mp4", "url": fmt_url})
            elif has_audio:
                audios.append({"label": f"{(ext or 'AUDIO').upper()} (Audio)", "ext": ext or "mp3", "url": fmt_url})

    formats = combined_videos[:3] + audios[:1]
    if not combined_videos:
        formats += video_only[:2]

    if not formats:
        cookie_retry_path = write_cookies_if_present()
        try:
            formats = extract_images_fallback(url, cookie_retry_path)
        finally:
            cleanup_file(cookie_retry_path)

    if not formats and info and info.get("thumbnail"):
        thumb = info["thumbnail"]
        proxy_thumb = (
            f"/api/proxy?url={urllib.parse.quote(thumb, safe='')}&filename=thumbnail.jpg"
            if is_allowed_proxy_url(thumb)
            else thumb
        )
        formats.append({"label": "Download Image", "ext": "jpg", "url": proxy_thumb})

    if not formats:
        raise HTTPException(
            status_code=400,
            detail=f"Unable to extract media from this link. yt-dlp error: {yt_error or 'No formats found'}",
        )

    thumbnail = info.get("thumbnail") if info else formats[0]["url"]
    return {
        "title": (info.get("title") if info else None) or "Extracted Media",
        "thumbnail": thumbnail,
        "formats": formats,
    }
    

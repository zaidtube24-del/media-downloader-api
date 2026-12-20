import base64
import os
import tempfile
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import yt_dlp

app = FastAPI(title="Media Extractor API", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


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


@app.get("/")
def health():
    return {"status": "ok", "service": "Media Extractor API"}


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
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    }

    if cookie_path:
        ydl_opts["cookiefile"] = cookie_path

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unable to extract media from this link. yt-dlp error: {str(exc)}",
        )
    finally:
        if cookie_path and os.path.exists(cookie_path):
            try:
                os.remove(cookie_path)
            except OSError:
                pass

    raw_formats = info.get("formats") or []
    formats = []
    seen = set()

    for fmt in reversed(raw_formats):
        fmt_url = fmt.get("url")
        ext = (fmt.get("ext") or "").lower()
        if not fmt_url or ext == "mhtml":
            continue

        height = fmt.get("height")
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")

        if vcodec != "none" and height:
            label = f"MP4 {height}p"
        elif acodec != "none":
            label = (ext or "AUDIO").upper()
        else:
            continue

        key = (label, fmt_url)
        if key in seen:
            continue
        seen.add(key)

        formats.append({"label": label, "ext": ext or "mp4", "url": fmt_url})
        if len(formats) >= 6:
            break

    if not formats and info.get("url"):
        ext = (info.get("ext") or "mp4").lower()
        formats.append({"label": ext.upper(), "ext": ext, "url": info["url"]})

    return {
        "title": info.get("title") or "Extracted Media",
        "thumbnail": info.get("thumbnail"),
        "formats": formats,
    }
  

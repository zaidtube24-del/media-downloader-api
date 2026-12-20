import json
import subprocess
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Media Extractor API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://mediadownloader.shop", "https://www.mediadownloader.shop"],
    allow_credentials=True,
    allow_methods=["POST", "OPTIONS"],
    allow_headers=["*"],
)

class ExtractRequest(BaseModel):
    url: str
    platform: str | None = None
    contactEmail: str | None = None

@app.post("/api/extract")
def extract_media(req: ExtractRequest, x_contact_email: str | None = Header(default=None)):
    url = req.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Invalid URL")

    try:
        cmd = ["yt-dlp", "-J", "--no-playlist", url]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if proc.returncode != 0:
            raise HTTPException(status_code=400, detail="Unable to extract media from this link")

        info = json.loads(proc.stdout)
        formats = []

        for f in info.get("formats", []):
            f_url = f.get("url")
            ext = f.get("ext")
            vcodec = f.get("vcodec")
            acodec = f.get("acodec")
            height = f.get("height")
            if f_url and ext in ("mp4", "m4a", "mp3") and (vcodec != "none" or acodec != "none"):
                label = f"{ext.upper()} {height}p" if height else ext.upper()
                formats.append({"label": label, "url": f_url})

        seen = set()
        clean_formats = []
        for item in reversed(formats):
            if item["label"] not in seen:
                seen.add(item["label"])
                clean_formats.append(item)
            if len(clean_formats) >= 5:
                break

        return {
            "title": info.get("title") or "Extracted Media",
            "thumbnail": info.get("thumbnail"),
            "formats": clean_formats,
            "supportEmail": x_contact_email or req.contactEmail or "mediadownloader8@gmail.com",
        }
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="Extraction timed out")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Server extraction error")
      

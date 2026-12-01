"""يخترع قصة، يحوّلها لفيديو Short عمودي (صوت + صور + ترجمة)، ويرفعها على يوتيوب.

المتطلبات (في GitHub Actions بتتثبت تلقائي): ffmpeg, edge-tts, requests, google-api-python-client
المفاتيح (Secrets): GEMINI_API_KEY, PIXABAY_API_KEY, YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
"""
import asyncio
import datetime
import json
import os
import pathlib
import random
import re
import subprocess
import tempfile

import edge_tts
import requests
from googleapiclient.http import MediaFileUpload

from common import load, save, youtube

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "")  # اتركه فاضي ليختار أحدث Flash تلقائيًا
VOICE = os.environ.get("TTS_VOICE", "ar-SA-HamedNeural")
PRIVACY = os.environ.get("PRIVACY", "public")  # public | unlisted | private
W, H, FPS = 1080, 1920, 30

GENRES = [
    "قصة رعب قصيرة",
    "قصة حقيقية غريبة",
    "قصة مؤثرة بعبرة",
    "لغز وجريمة",
    "قصة تشويق وغموض",
    "حكاية من التراث",
    "قصة نهايتها صادمة",
]


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)]
    )
    return float(out.strip())


# ---------------------------------------------------------------- 1) القصة
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
SKIP = ("lite", "image", "tts", "live", "audio", "embedding", "vision", "robotics",
        "computer", "customtools", "thinking", "exp", "learnlm")


def candidate_models():
    """يسأل جوجل عن الموديلات المتاحة ويرتب Flash من الأحدث للأقدم."""
    key = os.environ["GEMINI_API_KEY"]
    names = [GEMINI_MODEL] if GEMINI_MODEL else []
    found = []
    try:
        r = requests.get(f"{GEMINI_BASE}/models", params={"key": key, "pageSize": 200}, timeout=30)
        r.raise_for_status()
        for m in r.json().get("models", []):
            n = m["name"].split("/")[-1]
            if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in n \
                    and not any(s in n for s in SKIP):
                found.append(n)
    except Exception as e:
        print("تعذر جلب قائمة الموديلات:", e)

    def version(n):
        nums = re.findall(r"\d+(?:\.\d+)?", n)
        return float(nums[0]) if nums else 0.0

    stable = sorted([n for n in found if "preview" not in n], key=version, reverse=True)
    preview = sorted([n for n in found if "preview" in n], key=version, reverse=True)
    names += stable + preview + ["gemini-flash-latest"]
    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def call_gemini(prompt):
    last = None
    for model in candidate_models():
        try:
            r = requests.post(
                f"{GEMINI_BASE}/models/{model}:generateContent",
                params={"key": os.environ["GEMINI_API_KEY"]},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 1.0},
                },
                timeout=120,
            )
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            print("الموديل المستخدم:", model)
            return text
        except Exception as e:
            print(f"فشل الموديل {model}: {e}")
            last = e
    raise RuntimeError(f"كل موديلات Gemini فشلت، آخر خطأ: {last}")


def make_story(past_titles, hot_keywords):
    genre = random.choice(GENRES)
    kws = random.sample(hot_keywords, min(5, len(hot_keywords))) if hot_keywords else []
    prompt = f"""اكتب {genre} أصلية بالعربية الفصحى المبسطة لفيديو قصير مدته 45 إلى 55 ثانية (حوالي 120-140 كلمة).
القواعد:
- أول جملة لازم تشد المشاهد فورًا (سؤال أو حدث غريب).
- القصة كاملة بنهاية واضحة، بدون عنف مفرط أو محتوى غير لائق.
- قسّم القصة إلى 8-10 جمل قصيرة.
- لكل جملة اكتب كلمة بحث بالإنجليزية (2-3 كلمات) تصف مشهدًا بصريًا مناسبًا لصورة عمودية.
- استلهم من كلمات البحث الرائجة دي لو مناسبة: {', '.join(kws) or 'لا يوجد'}.
- لا تكرر هذه العناوين السابقة: {', '.join(past_titles[-30:]) or 'لا يوجد'}.
أرجع JSON فقط بالشكل:
{{"title": "عنوان جذاب أقل من 70 حرف",
  "description": "وصف قصير من سطرين",
  "tags": ["قصص", "..."],
  "sentences": [{{"text": "الجملة", "search": "english visual term"}}]}}"""

    text = call_gemini(prompt)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    story = json.loads(text)
    assert len(story["sentences"]) >= 5, "القصة قصيرة جدًا"
    return story


# ---------------------------------------------------------------- 2) الصور
def fetch_image(term, dest):
    key = os.environ["PIXABAY_API_KEY"]

    def search(q):
        r = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": key,
                "q": q,
                "image_type": "photo",
                "orientation": "vertical",
                "safesearch": "true",
                "per_page": 20,
                "min_width": 700,
            },
            timeout=30,
        )
        r.raise_for_status()
        return r.json().get("hits") or []

    hits = search(term) or search("dark mystery night")  # احتياطي: كلمة عامة
    url = random.choice(hits[:10])["largeImageURL"]
    dest.write_bytes(requests.get(url, timeout=60).content)


# ---------------------------------------------------------------- 3) الصوت
async def tts(text, dest):
    await edge_tts.Communicate(text, VOICE, rate="+0%").save(str(dest))


# ---------------------------------------------------------------- 4) الترجمة (ASS)
def ts(t):
    h, m = int(t // 3600), int(t % 3600 // 60)
    return f"{h}:{m:02d}:{t % 60:05.2f}"


def write_ass(items, path):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Default,Noto Naskh Arabic,78,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,80,80,420,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    lines, t = [], 0.0
    for it in items:
        lines.append(f"Dialogue: 0,{ts(t)},{ts(t + it['dur'])},Default,,0,0,0,,{it['text']}")
        t += it["dur"]
    path.write_text(head + "\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------- 5) التجميع
def build_video(story, work):
    items = []
    for i, s in enumerate(story["sentences"]):
        img, mp3, clip = work / f"{i}.jpg", work / f"{i}.mp3", work / f"{i}.mp4"
        fetch_image(s["search"], img)
        asyncio.run(tts(s["text"], mp3))
        dur = duration(mp3) + 0.15
        frames = int(dur * FPS) + 1
        zoom_in = i % 2 == 0
        z = "min(zoom+0.0006,1.15)" if zoom_in else "if(eq(on,0),1.15,max(zoom-0.0006,1.0))"
        run([
            "ffmpeg", "-y", "-loop", "1", "-i", str(img), "-t", f"{dur:.2f}",
            "-vf",
            f"scale=1350:2400:force_original_aspect_ratio=increase,crop=1350:2400,"
            f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
            f"eq=brightness=-0.12,format=yuv420p",
            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", str(clip),
        ])
        items.append({"text": s["text"], "dur": dur, "clip": clip, "mp3": mp3})

    (work / "clips.txt").write_text("".join(f"file '{it['clip']}'\n" for it in items))
    (work / "audio.txt").write_text("".join(f"file '{it['mp3']}'\n" for it in items))
    ass = work / "subs.ass"
    write_ass(items, ass)

    out = work / "final.mp4"
    run([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(work / "clips.txt"),
        "-f", "concat", "-safe", "0", "-i", str(work / "audio.txt"),
        "-vf", f"ass={ass}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(out),
    ])
    return out


# ---------------------------------------------------------------- 6) الرفع
def upload(path, story):
    yt = youtube()
    tags = [t for t in story.get("tags", [])][:15]
    body = {
        "snippet": {
            "title": story["title"][:95],
            "description": story["description"] + "\n\n#Shorts #قصص",
            "tags": tags,
            "categoryId": "24",
            "defaultLanguage": "ar",
        },
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False},
    }
    req = yt.videos().insert(
        part="snippet,status", body=body, media_body=MediaFileUpload(str(path), resumable=True)
    )
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def main():
    log = load("uploads.json", [])
    kw = [k["keyword"] for k in load("keywords.json", {}).get("keywords", [])[:30]]
    story = make_story([x["title"] for x in log], kw)
    print("القصة:", story["title"])

    with tempfile.TemporaryDirectory() as d:
        video = build_video(story, pathlib.Path(d))
        vid = upload(video, story)

    log.append(
        {
            "id": vid,
            "title": story["title"],
            "at": datetime.datetime.utcnow().isoformat() + "Z",
            "text": " ".join(s["text"] for s in story["sentences"]),
        }
    )
    save("uploads.json", log[-500:])
    print("تم الرفع: https://youtube.com/shorts/" + vid)


if __name__ == "__main__":
    main()

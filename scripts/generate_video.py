"""يخترع قصة كرتون 3D بشخصيات ثابتة، يحوّلها لفيديو Short عمودي (صوت + صور + ترجمة)، ويرفعها على يوتيوب.

الصور: Cloudflare Workers AI (FLUX.1 schnell) مجانًا. لو فشل أي مشهد يرجع لصورة Pixabay.

المتطلبات (في GitHub Actions بتتثبت تلقائي): ffmpeg, edge-tts, requests, google-api-python-client
المفاتيح (Secrets): GEMINI_API_KEY, CF_ACCOUNT_ID, CF_API_TOKEN, PIXABAY_API_KEY,
                    YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
"""
import asyncio
import base64
import datetime
import json
import os
import pathlib
import random
import re
import subprocess
import tempfile
import time

import edge_tts
import requests
from googleapiclient.http import MediaFileUpload

from common import load, save, youtube

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "")  # اتركه فاضي ليختار أحدث Flash تلقائيًا
VOICE = os.environ.get("TTS_VOICE", "ar-EG-ShakirNeural")  # مصري: ar-EG-ShakirNeural (راجل) | ar-EG-SalmaNeural (ست)
PRIVACY = os.environ.get("PRIVACY", "public")  # public | unlisted | private
USE_GEMINI_TTS = os.environ.get("USE_GEMINI_TTS", "1") == "1"  # صوت Gemini المصري (أفضل من edge-tts)
GEMINI_TTS_MODELS = [m.strip() for m in os.environ.get(
    "GEMINI_TTS_MODELS", "gemini-3.8-flash-tts,gemini-3.8-flash-lite-tts").split(",") if m.strip()]
GEMINI_TTS_VOICE = os.environ.get("GEMINI_TTS_VOICE", "")  # اتركه فاضي ليختار صوت مصري تلقائيًا
GEMINI_TTS_STYLE = os.environ.get("GEMINI_TTS_STYLE", "warm and engaging storyteller, natural pace")
CF_STEPS = int(os.environ.get("CF_STEPS", "6"))  # خطوات FLUX (4 أسرع وأرخص، 8 أعلى جودة)
W, H, FPS = 1080, 1920, 30

STYLE = (
    "3D animated cartoon movie style, Pixar-like characters, soft warm cinematic lighting, "
    "highly detailed, vibrant colors, shallow depth of field, Egyptian setting, "
    "no text, no letters, no watermark"
)

GENRES = [
    "قصة مؤثرة بعبرة",
    "حكاية من التراث",
    "قصة مغامرة وتشويق مناسبة لكل الأعمار",
    "قصة طريفة بنهاية مفاجئة",
    "لغز بسيط بنهاية ذكية",
    "قصة عن الصداقة والوفاء",
    "قصة نهايتها صادمة بدون عنف",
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
    prompt = f"""اكتب {genre} أصلية بالعامية المصرية لفيديو كرتون 3D قصير مدته 45 إلى 55 ثانية (حوالي 120-140 كلمة).
القواعد:
- اللغة: عامية مصرية طبيعية 100% زي حكواتي مصري بيحكي لصحابه (مثلًا: "كان فيه واحد اسمه..."، "فجأة لقى...")، من غير كلمات فصحى ثقيلة.
- الأسلوب: جمل قصيرة وسهلة النطق، وبدون رموز أو إيموجي أو أقواس.
- أول جملة لازم تشد المشاهد فورًا (سؤال أو حدث غريب).
- القصة كاملة بنهاية واضحة، بدون عنف أو محتوى غير لائق.
- الشخصيات مصرية (2 إلى 3 شخصيات فقط).
- قسّم القصة إلى 8-10 جمل قصيرة.
- characters: لكل شخصية وصف ثابت بالإنجليزية (العمر، الجنس، الشعر، لون البشرة، الملابس بالتفصيل، 20-30 كلمة)،
  وهذا الوصف هو اللي هيتكرر في كل مشهد تظهر فيه الشخصية عشان شكلها يفضل ثابت.
- لكل جملة:
  scene: وصف المشهد بالإنجليزية (المكان، الفعل، تعبير الوجه، زاوية الكاميرا) في 15-25 كلمة، بدون أسماء شخصيات.
  chars: أسماء الشخصيات اللي في المشهد (من characters).
  search: كلمة بحث بالإنجليزية (2-3 كلمات) لصورة احتياطية.
- استلهم من كلمات البحث الرائجة دي لو مناسبة: {', '.join(kws) or 'لا يوجد'}.
- لا تكرر هذه العناوين السابقة: {', '.join(past_titles[-30:]) or 'لا يوجد'}.
أرجع JSON فقط بالشكل:
{{"title": "عنوان جذاب أقل من 70 حرف",
  "description": "وصف قصير من سطرين",
  "tags": ["قصص", "..."],
  "characters": [{{"name": "Ahmed", "look": "english fixed description"}}],
  "sentences": [{{"text": "الجملة", "scene": "english scene", "chars": ["Ahmed"], "search": "english term"}}]}}"""

    text = call_gemini(prompt)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    story = json.loads(text)
    assert len(story["sentences"]) >= 5, "القصة قصيرة جدًا"
    return story


# ---------------------------------------------------------------- 2) الصور
def build_image_prompt(story, s):
    looks = {c["name"]: c["look"] for c in story.get("characters", []) if "name" in c and "look" in c}
    names = [n for n in s.get("chars", []) if n in looks]
    people = " ".join(f"{looks[n]}." for n in names)
    prompt = f"{STYLE}. {people} Scene: {s.get('scene', s['search'])}. Centered composition."
    return prompt[:1900]  # حد Cloudflare للبرومبت 2048 حرف


def cf_image(prompt, dest):
    """يولّد صورة من Cloudflare FLUX. يرمي خطأ لو فشل."""
    acc, token = os.environ.get("CF_ACCOUNT_ID"), os.environ.get("CF_API_TOKEN")
    if not acc or not token:
        raise RuntimeError("CF_ACCOUNT_ID أو CF_API_TOKEN مش موجودين")
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    last = None
    for attempt in range(3):
        try:
            r = requests.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json={"prompt": prompt, "steps": CF_STEPS},
                timeout=120,
            )
            if r.headers.get("content-type", "").startswith("image"):
                dest.write_bytes(r.content)
                return
            r.raise_for_status()
            data = r.json()
            img = data["result"]["image"]
            dest.write_bytes(base64.b64decode(img))
            return
        except Exception as e:
            last = e
            if attempt < 2:
                time.sleep(4 * (attempt + 1))
    raise RuntimeError(f"Cloudflare فشل: {last}")


def pixabay_image(term, dest):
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


def fetch_image(story, s, dest):
    """يرجّع 'ai' لو الصورة من الذكاء الاصطناعي (مربعة) أو 'photo' لو من Pixabay (عمودية)."""
    try:
        cf_image(build_image_prompt(story, s), dest)
        return "ai"
    except Exception as e:
        print("رجوع لـ Pixabay:", e)
        pixabay_image(s["search"], dest)
        return "photo"


# ---------------------------------------------------------------- 3) الصوت
ACTIVE_VOICE = VOICE
VOICE_FALLBACKS = ["ar-EG-ShakirNeural", "ar-EG-SalmaNeural", "ar-SA-HamedNeural"]


def clean_text(text):
    """يشيل الرموز اللي ممكن تبوّظ النطق أو تخلي الخدمة تقفل الاتصال."""
    text = re.sub(r"[*#_`~<>\[\]{}|\\]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or "."


async def _tts_once(text, voice, dest):
    await edge_tts.Communicate(clean_text(text), voice, rate="+0%").save(str(dest))


async def tts(text, dest):
    last = None
    for attempt in range(4):
        try:
            await _tts_once(text, ACTIVE_VOICE, dest)
            if pathlib.Path(dest).exists() and pathlib.Path(dest).stat().st_size > 1000:
                return
            raise RuntimeError("ملف الصوت فاضي")
        except Exception as e:
            last = e
            print(f"فشل الصوت (محاولة {attempt + 1}/4): {e}")
            await asyncio.sleep(3 * (attempt + 1))
    raise RuntimeError(f"edge-tts فشل بعد 4 محاولات: {last}")


_TTS_STATE = {"model": None, "voice": None}


def gemini_pick_voice():
    """يختار صوت مصري من مكتبة أصوات Gemini (أو الصوت اللي حددته في GEMINI_TTS_VOICE)."""
    if GEMINI_TTS_VOICE:
        return GEMINI_TTS_VOICE
    if _TTS_STATE["voice"]:
        return _TTS_STATE["voice"]
    voice = "Charon"
    try:
        r = requests.get(
            f"{GEMINI_BASE}/voices",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            params={"language_code": "ar-EG", "type": "prebuilt", "gender": "male", "page_size": 20},
            timeout=30,
        )
        r.raise_for_status()
        voices = r.json().get("voices") or []
        print("أصوات مصرية متاحة:", [v.get("id") or v.get("display_name") for v in voices])
        if voices and (voices[0].get("id") or voices[0].get("name")):
            voice = voices[0].get("id") or voices[0].get("name")
    except Exception as e:
        print("تعذر جلب أصوات مصرية، هستخدم الصوت الافتراضي:", e)
    _TTS_STATE["voice"] = voice
    print("صوت Gemini:", voice)
    return voice


def _gemini_tts_request(model, text, voice, dest):
    body = {
        "model": model,
        "input": [{
            "type": "user_input",
            "content": [{
                "type": "text",
                "text": clean_text(text),
                "annotations": [{"type": "speech_metadata", "style": GEMINI_TTS_STYLE}],
            }],
        }],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }
    last = None
    for attempt in range(3):
        r = requests.post(
            f"{GEMINI_BASE}/interactions",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"], "Content-Type": "application/json"},
            json=body,
            timeout=180,
        )
        if r.status_code in (429, 500, 503):
            last = f"{r.status_code}: {r.text[:200]}"
            time.sleep(8 * (attempt + 1))
            continue
        if r.status_code != 200:
            raise RuntimeError(f"{r.status_code}: {r.text[:300]}")
        data = r.json()
        audio = None
        for st in data.get("steps", []):
            if st.get("type") == "model_output":
                for c in st.get("content", []):
                    if c.get("type") == "audio" and c.get("data"):
                        audio = c["data"]
        if not audio:
            raise RuntimeError("الرد مفيهوش صوت")
        raw = base64.b64decode(audio)
        if len(raw) < 1000:
            raise RuntimeError("ملف الصوت صغير جدًا")
        dest.write_bytes(raw)
        return
    raise RuntimeError(f"Gemini TTS مشغول/محدود: {last}")


def gemini_tts(text, voice, dest):
    models = [_TTS_STATE["model"]] if _TTS_STATE["model"] else GEMINI_TTS_MODELS
    last = None
    for m in models:
        try:
            _gemini_tts_request(m, text, voice, dest)
            _TTS_STATE["model"] = m
            return
        except Exception as e:
            print(f"موديل الصوت {m} فشل: {e}")
            last = e
    raise RuntimeError(f"كل موديلات Gemini TTS فشلت: {last}")


def make_audio(story, work):
    """يرجّع قايمة ملفات صوت (واحد لكل جملة). يجرّب Gemini TTS الأول وبعدين edge-tts."""
    sents = story["sentences"]
    if USE_GEMINI_TTS:
        try:
            voice = gemini_pick_voice()
            paths = []
            for i, s in enumerate(sents):
                p = work / f"{i}.wav"
                gemini_tts(s["text"], voice, p)
                paths.append(p)
            print("محرك الصوت: Gemini TTS")
            return paths
        except Exception as e:
            print("Gemini TTS فشل، رجوع لـ edge-tts:", e)
    pick_voice(work)
    paths = []
    for i, s in enumerate(sents):
        p = work / f"{i}.mp3"
        asyncio.run(tts(s["text"], p))
        paths.append(p)
    print("محرك الصوت: edge-tts")
    return paths


def pick_voice(work):
    """يجرّب الأصوات بالترتيب (الصوت المطلوب أولًا) ويثبّت أول صوت يشتغل لكل الفيديو."""
    global ACTIVE_VOICE
    order = []
    for v in [VOICE] + VOICE_FALLBACKS:
        if v not in order:
            order.append(v)
    for v in order:
        for attempt in range(2):
            try:
                asyncio.run(_tts_once("كان يا ما كان", v, work / "probe.mp3"))
                if (work / "probe.mp3").stat().st_size > 1000:
                    ACTIVE_VOICE = v
                    print("الصوت المستخدم:", v)
                    return
            except Exception as e:
                print(f"الصوت {v} فشل (محاولة {attempt + 1}): {e}")
                time.sleep(3)
    raise RuntimeError("كل أصوات edge-tts فشلت من السيرفر ده")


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
def zoom_expr(i):
    return "min(zoom+0.0006,1.15)" if i % 2 == 0 else "if(eq(on,0),1.15,max(zoom-0.0006,1.0))"


def make_clip(img, kind, i, dur, clip):
    frames = int(dur * FPS) + 1
    z = zoom_expr(i)
    if kind == "photo":
        # صورة عمودية: تملا الشاشة كلها
        run([
            "ffmpeg", "-y", "-loop", "1", "-i", str(img), "-t", f"{dur:.2f}",
            "-vf",
            f"scale=1350:2400:force_original_aspect_ratio=increase,crop=1350:2400,"
            f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
            f"eq=brightness=-0.12,format=yuv420p",
            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", str(clip),
        ])
    else:
        # صورة الذكاء الاصطناعي (مربعة): في النص فوق خلفية نفس الصورة مموهة
        fc = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
            f"boxblur=30:5,eq=brightness=-0.15[b];"
            f"[fg]scale=1620:1620,"
            f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{W}:fps={FPS}[f];"
            f"[b][f]overlay=0:180,format=yuv420p[v]"
        )
        run([
            "ffmpeg", "-y", "-loop", "1", "-i", str(img), "-t", f"{dur:.2f}",
            "-filter_complex", fc, "-map", "[v]",
            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", str(clip),
        ])


def build_video(story, work):
    audio_files = make_audio(story, work)
    items = []
    for i, s in enumerate(story["sentences"]):
        img, mp3, clip = work / f"{i}.jpg", audio_files[i], work / f"{i}.mp4"
        kind = fetch_image(story, s, img)
        dur = duration(mp3) + 0.15
        make_clip(img, kind, i, dur, clip)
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
            "description": story["description"] + "\n\n#Shorts #قصص #كرتون",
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

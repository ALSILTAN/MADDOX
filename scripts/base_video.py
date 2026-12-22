"""يخترع فيديوهات كرتون 3D ويرفعها على يوتيوب.

MODE=short  : فيديو Short عمودي واحد (1080x1920).
MODE=series : حلقة واحدة من مسلسل مستمر، فيديو طويل أفقي (1920x1080).
              حالة المسلسل (الشخصيات وملخصات الحلقات) محفوظة في docs/data/series.json.

الصور: Cloudflare Workers AI (FLUX.1 schnell). لو فشل أي مشهد يرجع لصورة Pixabay.
الصوت: Gemini TTS (صوت مصري).

المفاتيح (Secrets): GEMINI_API_KEY, CF_ACCOUNT_ID, CF_API_TOKEN, PIXABAY_API_KEY,
                    YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
"""
import base64
import datetime
import json
import math
import os
import pathlib
import random
import re
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo

import requests
from googleapiclient.http import MediaFileUpload

from common import load, save, youtube

MODE = os.environ.get("MODE", "short")  # short | series
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "")  # اتركه فاضي ليختار أحدث Flash تلقائيًا
PRIVACY = os.environ.get("PRIVACY", "public")  # public | unlisted | private
GEMINI_TTS_MODELS = [m.strip() for m in os.environ.get(
    "GEMINI_TTS_MODELS", "gemini-3.8-flash-tts,gemini-3.8-flash-lite-tts").split(",") if m.strip()]
GEMINI_TTS_VOICE = os.environ.get("GEMINI_TTS_VOICE", "")  # اتركه فاضي ليختار صوت مصري تلقائيًا
GEMINI_TTS_STYLE = os.environ.get("GEMINI_TTS_STYLE", (
    "Speak in authentic colloquial Egyptian Arabic with a Cairo street accent, like a friendly Egyptian "
    "storyteller talking to friends. Not Modern Standard Arabic. Pronounce the letter jeem as a hard 'g', "
    "and qaf as a glottal stop, with natural Egyptian rhythm and intonation. Energetic and expressive, "
    "with short suspenseful pauses and excitement at the big moments."))
CF_STEPS = int(os.environ.get("CF_STEPS", "6"))  # خطوات FLUX (4 أسرع وأرخص، 8 أعلى جودة)
SERIES_EPISODES = int(os.environ.get("SERIES_EPISODES", "8"))  # عدد حلقات كل مسلسل
REVIEW_SCRIPT = os.environ.get("REVIEW_SCRIPT", "1") == "1"  # تحليل السيناريو قبل التنفيذ (طلب Gemini واحد أو أكتر)
REVIEW_IMAGES = os.environ.get("REVIEW_IMAGES", "1") == "1"  # فحص الصور وإعادة توليد المعيوب
REVIEW_MIN = float(os.environ.get("REVIEW_MIN", "7"))  # أقل تقييم مقبول للسيناريو (من 10)
MUSIC = os.environ.get("MUSIC", "1") == "1"  # موسيقى خلفية هادية (بتتولّد بـ ffmpeg، بدون حقوق)
CTA = os.environ.get("CTA", "1") == "1"  # جملة لايك واشتراك في آخر الفيديو + أول تعليق من القناة
THUMBNAILS = os.environ.get("THUMBNAILS", "1") == "1"  # غلاف بالذكاء الاصطناعي للفيديوهات الطويلة
LEARN_MIN_VIDEOS = int(os.environ.get("LEARN_MIN_VIDEOS", "12"))  # أقل عدد فيديوهات بإحصائيات قبل ما نستنتج حاجة

FORMATS = {
    "short": {"name": "short", "W": 1080, "H": 1920, "FPS": 30, "font": 78, "margin_v": 420, "margin_lr": 80,
              "layout": "blur", "seg": 3.0, "min_sec": 15},
    "long": {"name": "long", "W": 1920, "H": 1080, "FPS": 24, "font": 60, "margin_v": 60, "margin_lr": 160,
             "layout": "cover", "seg": 4.0, "min_sec": 180},
}

STYLE = (
    "3D animated Pixar-style movie still, expressive large eyes, detailed emotional facial expression, "
    "soft cinematic low-key lighting with warm lamp glow, realistic fabric and skin shading, "
    "shallow depth of field, Egyptian setting, no text, no letters, no watermark"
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

# قصص الكنوز والألغاز كانت الأعلى في احتفاظ المشاهدين في أرقام القناة (عينة صغيرة)، فبتتكرر أكتر.
FAVORED_GENRES = [
    "قصة مغامرة عن كنز مفقود وسر مخفي، مناسبة لكل الأعمار",
    "لغز غامض بنهاية ذكية وفيه سر مخفي",
]

# ميعاد النشر بتوقيت القاهرة (HH:MM). فاضي = تشغيل يدوي، يترفع فورًا.
SLOT = os.environ.get("SLOT", "")


def slot_info(now=None):
    """يرجّع (مفتاح الميعاد، وقت النشر UTC). وقت النشر None يعني انشر فورًا."""
    if not SLOT:
        return None, None
    now = now or datetime.datetime.now(ZoneInfo("Africa/Cairo"))
    day = now.date()
    if now.hour < 4:  # تشغيلة اتأخرت لبعد نص الليل، تبع اليوم اللي فات
        day -= datetime.timedelta(days=1)
    h, m = map(int, SLOT.split(":"))
    target = datetime.datetime(day.year, day.month, day.day, h, m, tzinfo=ZoneInfo("Africa/Cairo"))
    publish_at = None
    if PRIVACY == "public" and target - now > datetime.timedelta(minutes=15):
        publish_at = target.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{day.isoformat()}T{SLOT}", publish_at


def pick_genre():
    return random.choice(GENRES + FAVORED_GENRES * 3)


SERIES_GENRES = [
    "مغامرة وكنز وألغاز",
    "لغز غامض في حارة مصرية",
    "رحلة عبر الزمن في مصر القديمة",
    "دراما عائلية مؤثرة فيها تشويق",
    "مغامرة أصدقاء في مدينة قديمة",
]

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
SKIP = ("lite", "image", "tts", "live", "audio", "embedding", "vision", "robotics",
        "computer", "customtools", "thinking", "exp", "learnlm")
_TTS_STATE = {"model": None, "voice": None}
_LEARN = {"text": ""}  # ملاحظات من أداء الفيديوهات السابقة بتتحط في برومبت القصة (فاضية لحد ما البيانات تكفي)

def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)]
    )
    return float(out.strip())

# ---------------------------------------------------------------- القصة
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

def call_gemini(prompt, extra_parts=None):
    last = None
    for model in candidate_models():
        try:
            r = requests.post(
                f"{GEMINI_BASE}/models/{model}:generateContent",
                params={"key": os.environ["GEMINI_API_KEY"]},
                json={
                    "contents": [{"parts": [{"text": prompt}] + (extra_parts or [])}],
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

def make_story(past_titles, hot_keywords, fb=""):
    genre = pick_genre()
    kws = random.sample(hot_keywords, min(5, len(hot_keywords))) if hot_keywords else []
    prompt = f"""اكتب {genre} أصلية بالعامية المصرية لفيديو كرتون 3D قصير مدته 45 إلى 55 ثانية (حوالي 120-140 كلمة).
القواعد:
- اللغة: عامية مصرية طبيعية 100% زي حكواتي مصري بيحكي لصحابه (مثلًا: "كان فيه واحد اسمه..."، "فجأة لقى...")، من غير كلمات فصحى ثقيلة.
- الأسلوب: جمل قصيرة وسهلة النطق، وبدون رموز أو إيموجي أو أقواس.
- الشد والحماس (مهم جدًا): ابدأ من أغرب أو أخطر لحظة في القصة (مثلًا اللحظة اللي بيلاقي فيها الكنز أو بيسمع الصوت الغريب) في أول جملة، وبعدين ارجع احكي إزاي وصل لهنا. ممنوع أي مقدمة أو تحية أو "كان يا ما كان". أول جملة لازم تخلّي المشاهد يسأل "إيه ده؟" في أول 3 ثواني.
- جمل قصيرة وقوية وإيقاع سريع، وكل 15 إلى 20 ثانية لازم يحصل حدث جديد أو معلومة تفتح فضول (سؤال من غير إجابة فورية) عشان المشاهد يكمّل.
- لازم تكون فيه لحظة توتر ولحظة مفاجأة واضحة في النص، وإحساس قوي (خوف، لهفة، فرحة، حزن).
- من غير حشو أو تكرار، وآخر جملة تفتح سؤال أو تشويق يخلّي المشاهد يكتب رأيه في التعليقات.
- القصة كاملة بنهاية واضحة، بدون عنف أو محتوى غير لائق.
- الشخصيات مصرية (2 إلى 3 شخصيات فقط).
- قسّم القصة إلى 8-10 جمل قصيرة.
- characters: لكل شخصية وصف ثابت بالإنجليزية (العمر، الجنس، الشعر، لون البشرة، الملابس بالتفصيل، 20-30 كلمة)،
  وهذا الوصف هو اللي هيتكرر في كل مشهد تظهر فيه الشخصية عشان شكلها يفضل ثابت.
- لكل جملة:
  scene: وصف المشهد بالإنجليزية في 15-25 كلمة، بدون أسماء شخصيات، ويبدأ بنوع اللقطة (close-up أو medium shot أو wide shot) ثم المكان والإضاءة والفعل وتعبير الوجه والإحساس بوضوح (مثلًا tearful, worried, smiling softly)، ونوّع نوع اللقطة بين الجمل.
  chars: أسماء الشخصيات اللي في المشهد (من characters).
  search: كلمة بحث بالإنجليزية (2-3 كلمات) لصورة احتياطية.
- استلهم من كلمات البحث الرائجة دي لو مناسبة: {', '.join(kws) or 'لا يوجد'}.
- لا تكرر هذه العناوين السابقة: {', '.join(past_titles[-30:]) or 'لا يوجد'}.
- العنوان: جذاب بالعامية ويعبّر عن اللي بيحصل في القصة فعلًا، ومتبدأش دايمًا بكلمة "سر" (نوّع الصيغ). ممنوع العناوين المضللة.
- tags: من 6 لـ 8 كلمات مرتبطة بالقصة فعلًا بس (النوع والموضوع والمكان). ممنوع كلمة "حقيقية" أو "حقيقي" لأن القصة متألفة، وممنوع أسماء قنوات أو مسلسلات حد تاني، وممنوع أي حاجة عن الإعلانات.
- الكتابة: اكتب الكلام زي ما بيتنطق بالمصري الدارج (إزاي، دلوقتي، عشان، ده، دي، إيه، ليه، كده، لسه، مش). ممنوع كلمات الفصحى زي: ماذا، لماذا، كيف، هذا، لقد، سوف، حيث.
- thumb_text: كلمتين أو تلاتة بالعامية للغلاف فيها صدمة أو فضول. thumb_scene: وصف بالإنجليزية (15-25 كلمة) لأكتر لحظة درامية في القصة كـ close-up بتعبير وجه قوي.
- comment: سؤال قصير للمشاهدين عن القصة (بيتكتب كأول تعليق من القناة).
{_LEARN['text']}
{fb}
أرجع JSON فقط بالشكل:
{{"title": "عنوان جذاب أقل من 70 حرف",
  "description": "وصف قصير من سطرين",
  "tags": ["قصص", "..."],
  "thumb_text": "كلمتين للغلاف",
  "thumb_scene": "english dramatic close-up description",
  "comment": "سؤال قصير للمشاهدين",
  "characters": [{{"name": "Ahmed", "look": "english fixed description"}}],
  "sentences": [{{"text": "الجملة", "scene": "english scene", "chars": ["Ahmed"], "search": "english term"}}]}}"""

    text = call_gemini(prompt)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    story = json.loads(text)
    story["genre"] = genre
    assert len(story["sentences"]) >= 5, "القصة قصيرة جدًا"
    return story


# ---------------------------------------------------------------- الصور
def build_image_prompt(story, s, fmt):
    looks = {c["name"]: c["look"] for c in story.get("characters", []) if "name" in c and "look" in c}
    names = [n for n in s.get("chars", []) if n in looks]
    people = " ".join(f"{looks[n]}." for n in names)
    comp = ("Wide cinematic 16:9 composition, subject centered in frame."
            if fmt["name"] == "long" else "Centered composition.")
    prompt = f"{STYLE}. {people} Scene: {s.get('scene', s['search'])}. {comp}"
    return prompt[:1900]  # حد Cloudflare للبرومبت 2048 حرف


def pixabay_image(term, dest, orientation="vertical"):
    key = os.environ["PIXABAY_API_KEY"]

    def search(q):
        r = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": key,
                "q": q,
                "image_type": "photo",
                "orientation": orientation,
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


def fetch_image(story, s, dest, fmt):
    """يرجّع 'ai' لو الصورة من الذكاء الاصطناعي أو 'photo' لو من Pixabay."""
    try:
        cf_image(build_image_prompt(story, s, fmt), dest)
        return "ai"
    except Exception as e:
        print("رجوع لـ Pixabay:", e)
        pixabay_image(s["search"], dest, "horizontal" if fmt["name"] == "long" else "vertical")
        return "photo"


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

# ---------------------------------------------------------------- الصوت
def clean_text(text):
    """يشيل الرموز اللي ممكن تبوّظ النطق أو تخلي الخدمة تقفل الاتصال."""
    text = re.sub(r"[*#_`~<>\[\]{}|\\]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or "."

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

def make_audio(texts, work):
    """texts: قايمة نصوص (فقرة لكل عنصر). يرجّع ملف صوت لكل فقرة بصوت Gemini TTS المصري."""
    voice = gemini_pick_voice()
    paths = []
    for i, t in enumerate(texts):
        p = work / f"a{i}.wav"
        gemini_tts(t, voice, p)
        paths.append(p)
    print("محرك الصوت: Gemini TTS")
    return paths


def ts(t):
    h, m = int(t // 3600), int(t % 3600 // 60)
    return f"{h}:{m:02d}:{t % 60:05.2f}"

# ---------------------------------------------------------------- الترجمة (ASS)
def write_ass(items, path, fmt):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {fmt['W']}
PlayResY: {fmt['H']}
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Default,Noto Naskh Arabic,{fmt['font']},&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,{fmt['margin_lr']},{fmt['margin_lr']},{fmt['margin_v']},1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    lines, t = [], 0.0
    for it in items:
        lines.append(f"Dialogue: 0,{ts(t)},{ts(t + it['dur'])},Default,,0,0,0,,\u200f{it['text']}\u200f")
        t += it["dur"]
    hook = items[0].get("hook") if items else None
    if hook:  # جملة خطاف كبيرة فوق في أول ثانيتين
        lines.append(f"Dialogue: 1,{ts(0)},{ts(2)},Default,,0,0,260,,"
                     f"{{\\an8\\fs130\\c&H00E5FF&\\bord10}}\u200f{clean_text(hook)[:30]}\u200f")
    path.write_text(head + "\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------- تحليل ما قبل النشر
def review_story(story, fmt):
    """تحليل السيناريو قبل الإنتاج: قوة البداية، الاستبقاء، المشاعر، الوضوح + اقتراح عناوين."""
    text = "\n".join(f"{i + 1}. {x['text']}" for i, x in enumerate(story["sentences"]))
    kind = "فيديو Short قصير" if fmt["name"] == "short" else "حلقة مسلسل كرتون طويلة (6-7 دقايق)"
    prompt = f"""إنت خبير نمو قنوات يوتيوب عربية. قيّم سيناريو {kind} ده بصرامة من وجهة نظر مشاهد بيقرر يكمّل ولا يطلع.
العنوان الحالي: {story['title']}
السيناريو:
{text}

أعطي درجات من 10 (كن صارم ومتحفظ في التقييم):
- hook: قوة أول 3 ثواني (أول جملتين)
- retention: هل فيه أسئلة مفتوحة وأحداث جديدة تمنع الملل
- emotion: قوة المشاعر والحماس والمفاجأة
- clarity: وضوح القصة وسهولة الفهم
- overall: التقييم العام
و issues: أهم 3 مشاكل محددة بجمل قصيرة بالعربي (مع رقم الجملة لو أمكن)،
و title_options: 3 عناوين بديلة جذابة بالعامية المصرية أقل من 60 حرف، بدون كذب أو تضليل، ومتبدأش أي عنوان بكلمة "سر"،
و best_title: رقم أفضل عنوان منهم (0 إلى 2).
JSON فقط: {{"hook":0,"retention":0,"emotion":0,"clarity":0,"overall":0,"issues":["..."],"title_options":["..."],"best_title":0}}"""
    return gemini_json(prompt, tries=2)


def best_story(make_fn, fmt):
    """يكتب السيناريو، يحلله، ولو ضعيف يعيد كتابته بالملاحظات (حتى مرتين) ويختار الأفضل."""
    story = make_fn("")
    if not REVIEW_SCRIPT:
        return story
    best, best_score = story, -1.0
    for attempt in range(3):
        try:
            rev = review_story(story, fmt)
            score, hook = float(rev.get("overall", 0)), float(rev.get("hook", 0))
        except Exception as e:
            print("تحليل السيناريو فشل (هكمل من غيره):", e)
            break
        print(f"تقييم السيناريو: عام {score} | بداية {hook} | استبقاء {rev.get('retention')} | "
              f"مشاعر {rev.get('emotion')} | وضوح {rev.get('clarity')}")
        print("ملاحظات:", rev.get("issues"))
        story["review"] = rev
        if score > best_score:
            best, best_score = story, score
        if (score >= REVIEW_MIN and hook >= REVIEW_MIN) or attempt == 2:
            break
        fb = ("ملاحظات على النسخة السابقة لازم تتعالج في النسخة الجديدة: " + " | ".join(map(str, rev.get("issues", [])))
              + ". ركّز خصوصًا على قوة أول جملتين وعلى الأحداث المفاجئة.")
        try:
            story = make_fn(fb)
        except Exception as e:
            print("إعادة الكتابة فشلت:", e)
            break
    rev = best.get("review") or {}
    try:
        t = rev["title_options"][int(rev.get("best_title", 0))]
        if isinstance(t, str) and 5 <= len(t) <= 80:
            best["title"] = t
    except Exception:
        pass
    return best


def thumb_b64(path):
    out = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=384:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
    )
    return base64.b64encode(out).decode()


def review_images(paths):
    """يفحص الصور بـ Gemini ويرجّع أرقام الصور المعيوبة (وجوه مشوهة، أصابع، حروف ظاهرة...)."""
    bad = set()
    for start in range(0, len(paths), 12):
        batch = paths[start:start + 12]
        prompt = ("افحص صور الكرتون 3D دي. علّم الصورة فقط لو فيها عيب واضح: وجه مشوّه أو غريب، أيدي أو أصابع زيادة "
                  "أو مشوهة، أجسام مدموجة، أو حروف/كتابة ظاهرة في الصورة. تجاهل العيوب الفنية البسيطة. "
                  'أرجع JSON فقط: {"bad": [أرقام الصور المعيوبة]} (قايمة فاضية لو مفيش).')
        parts = []
        for k, p in enumerate(batch):
            parts.append({"text": f"صورة رقم {start + k}:"})
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": thumb_b64(p)}})
        try:
            text = call_gemini(prompt, parts)
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
            for i in json.loads(text).get("bad", []):
                if isinstance(i, int) and start <= i < start + len(batch):
                    bad.add(i)
        except Exception as e:
            print("فحص الصور فشل لدفعة (هكمل):", e)
    return sorted(bad)


# ---------------------------------------------------------------- المونتاج
def image_size(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "csv=p=0:s=x", str(path)]
    ).decode().strip()
    w, h = out.split("x")
    return int(w), int(h)


def motion(j, n):
    """حركة كاميرا متنوعة: زوم داخل، زوم خارج، بان يمين/شمال، وضربة زوم قوية على الوش."""
    inc = 0.16 / max(n, 1)
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    k = j % 5
    if k == 0:
        return f"min(zoom+{inc:.6f},1.18)", cx, cy
    if k == 1:
        return f"if(eq(on,0),1.18,max(zoom-{inc:.6f},1.0))", cx, cy
    if k == 2:
        return "1.15", f"(iw-iw/zoom)*on/{n}", cy
    if k == 3:
        return "1.15", f"(iw-iw/zoom)*(1-on/{n})", cy
    return f"min(zoom+{inc * 1.6:.6f},1.3)", cx, "(ih-ih/zoom)*0.35"


def make_clip(img, kind, j, nframes, clip, fmt):
    """كليب قصير بحركة كاميرا، عدد فريماته nframes بالظبط."""
    W, H, FPS = fmt["W"], fmt["H"], fmt["FPS"]
    z, x, y = motion(j, nframes)
    layout = "cover" if (kind == "photo" or fmt["layout"] == "cover") else "blur"
    fh = 0
    if layout == "blur":
        iw, ih = image_size(img)
        fh = int(round(W * ih / iw)) // 2 * 2
        if fh > H or fh < 2:
            layout = "cover"
    enc = ["-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", str(clip)]
    if layout == "cover":
        sw, sh = int(W * 1.25) // 2 * 2, int(H * 1.25) // 2 * 2
        bright = "-0.10" if kind == "photo" else "-0.03"
        vf = (
            f"scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
            f"zoompan=z='{z}':d={nframes}:x='{x}':y='{y}':s={W}x{H}:fps={FPS},"
            f"eq=brightness={bright},format=yuv420p"
        )
        run(["ffmpeg", "-y", "-loop", "1", "-i", str(img), "-frames:v", str(nframes), "-vf", vf] + enc)
    else:
        # صورة الذكاء الاصطناعي في النص فوق خلفية نفس الصورة مموهة (للفيديو العمودي)
        bw, bh = int(W * 1.5) // 2 * 2, int(fh * 1.5) // 2 * 2
        oy = max(0, (H - fh) // 2 - 240)
        fc = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
            f"boxblur=30:5,eq=brightness=-0.15[b];"
            f"[fg]scale={bw}:{bh},"
            f"zoompan=z='{z}':d={nframes}:x='{x}':y='{y}':s={W}x{fh}:fps={FPS}[f];"
            f"[b][f]overlay=0:{oy},format=yuv420p[v]"
        )
        run(["ffmpeg", "-y", "-loop", "1", "-i", str(img), "-frames:v", str(nframes),
             "-filter_complex", fc, "-map", "[v]"] + enc)


def make_music(path, dur):
    """موسيقى خلفية هادية (طبقات نغمات منخفضة مع تموّج بطيء) بتتولّد بـ ffmpeg، فمفيش مشاكل حقوق."""
    cmd = ["ffmpeg", "-y"]
    for f in (55, 82.41, 110, 164.81):
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={f}:duration={dur + 2:.1f}:sample_rate=24000"]
    cmd += ["-filter_complex", "amix=inputs=4:normalize=0,lowpass=f=500,tremolo=f=0.2:d=0.5,volume=0.8",
            "-ac", "1", str(path)]
    run(cmd)


def render_final(work, clips, audio_files, items, fmt):
    W, H, FPS = fmt["W"], fmt["H"], fmt["FPS"]
    total = sum(it["dur"] for it in items)
    (work / "clips.txt").write_text("".join(f"file '{c}'\n" for c in clips))
    (work / "audio.txt").write_text("".join(f"file '{a}'\n" for a in audio_files))
    ass = work / "subs.ass"
    write_ass(items, ass, fmt)

    # الصورة: تصحيح ألوان خفيف + فينيت + شريط تقدم أصفر تحت + ترجمة + فيد
    vf = (
        f"[0:v]eq=contrast=1.05:saturation=1.12,vignette=angle=0.55[g];"
        f"color=c=0xFFC107:s={W}x8:r={FPS}:d={total:.2f}[bar];"
        f"[g][bar]overlay=x='-w+w*t/{total:.2f}':y={H - 8}:shortest=1[o];"
        f"[o]ass={ass},fade=t=in:st=0:d=0.4,fade=t=out:st={max(0.0, total - 0.7):.2f}:d=0.7[v]"
    )
    # الصوت: توحيد مستوى الصوت + موسيقى بتخفت تلقائيًا لما الراوي يتكلم
    fade = f"afade=t=in:d=0.3,afade=t=out:st={max(0.0, total - 0.7):.2f}:d=0.7"
    inputs = ["-f", "concat", "-safe", "0", "-i", str(work / "clips.txt"),
              "-f", "concat", "-safe", "0", "-i", str(work / "audio.txt")]
    if MUSIC:
        music = work / "music.wav"
        make_music(music, total)
        inputs += ["-i", str(music)]
        af = (
            f"[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,asplit=2[vo][sc];"
            f"[2:a]aresample=48000,volume=0.10[m];"
            f"[m][sc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=500[md];"
            f"[vo][md]amix=inputs=2:duration=first:normalize=0,{fade}[a]"
        )
    else:
        af = f"[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,{fade}[a]"
    out = work / "final.mp4"
    run(["ffmpeg", "-y"] + inputs + [
        "-filter_complex", vf + ";" + af, "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(out),
    ])
    return out


def build_video(story, work, fmt):
    FPS = fmt["FPS"]
    for s in story["sentences"]:
        s["text"] = egyptianize(s["text"])
    # نجمّع الجمل في فقرات: صوت واحد لكل فقرة، وصورة لكل جملة
    groups, order = {}, []
    for s in story["sentences"]:
        k = s["para"]
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(s)
    groups = [groups[k] for k in order]

    audio_files = make_audio([" ".join(s["text"] for s in g) for g in groups], work)

    # 1) خطة المشاهد: عدد فريمات كل جملة بالتناسب مع طولها داخل فقرتها
    plan, k = [], 0
    for g, apath in zip(groups, audio_files):
        pdur = duration(apath)
        total = max(len(g), round(pdur * FPS))
        chars = [max(1, len(s["text"])) for s in g]
        tot, cum, prev = sum(chars), 0, 0
        for s, c in zip(g, chars):
            cum += c
            n = max(1, round(total * cum / tot) - prev)
            prev += n
            plan.append({"s": s, "n": n, "img": work / f"{k}.jpg", "kind": None})
            k += 1

    # 2) توليد الصور
    for p in plan:
        p["kind"] = fetch_image(story, p["s"], p["img"], fmt)
    print(f"اتولّد {len(plan)} صورة")

    # 3) فحص الصور وإعادة توليد المعيوب مرة واحدة
    if REVIEW_IMAGES:
        try:
            bad = review_images([p["img"] for p in plan])
            print("صور معيوبة:", bad)
            for i in bad[:12]:
                try:
                    plan[i]["kind"] = fetch_image(story, plan[i]["s"], plan[i]["img"], fmt)
                except Exception as e:
                    print(f"إعادة توليد الصورة {i} فشلت (هسيب القديمة):", e)
        except Exception as e:
            print("فحص الصور اتخطّى:", e)

    # 4) كليبات: كل جملة بتتقسم لقطعتين أو أكتر (كل 3-4 ثواني) بحركة كاميرا مختلفة = مونتاج سريع
    items, clips, j = [], [], 0
    for p in plan:
        segs = max(1, math.ceil(p["n"] / (fmt["seg"] * FPS)))
        base, extra = divmod(p["n"], segs)
        for si in range(segs):
            nf = base + (1 if si < extra else 0)
            clip = work / f"c{j}.mp4"
            make_clip(p["img"], p["kind"], j, nf, clip, fmt)
            clips.append(clip)
            j += 1
        items.append({"text": p["s"]["text"], "dur": p["n"] / FPS})
    print(f"اتعمل {len(clips)} لقطة")
    if fmt["name"] == "short" and str(story.get("thumb_text") or "").strip():
        items[0]["hook"] = str(story["thumb_text"])

    return render_final(work, clips, audio_files, items, fmt)


def analyze_video(path, fmt):
    """فحص الفيديو النهائي قبل النشر: صوت موجود؟ المدة؟ سكتات طويلة؟ شاشة سودا؟"""
    d = duration(path)
    has_audio = bool(subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type",
         "-of", "csv=p=0", str(path)]).strip())
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "silencedetect=n=-45dB:d=2.5",
         "-vf", "blackdetect=d=1.5:pic_th=0.98", "-f", "null", "-"],
        capture_output=True, text=True)
    silences = r.stderr.count("silence_start")
    blacks = r.stderr.count("black_start")
    print(f"تحليل الفيديو: مدة {d:.0f} ثانية | صوت {'موجود' if has_audio else 'مفقود'} | "
          f"سكتات طويلة {silences} | شاشة سودا {blacks}")
    if not has_audio:
        raise RuntimeError("الفيديو من غير صوت، مش هنرفعه")
    if d < fmt["min_sec"]:
        raise RuntimeError(f"الفيديو قصير جدًا ({d:.0f} ثانية)، مش هنرفعه")
    if blacks > 2 or silences > 3:
        raise RuntimeError("الفيديو فيه مشاكل (شاشة سودا أو سكتات طويلة)، مش هنرفعه")
    return {"duration": d, "silences": silences, "blacks": blacks}


# ---------------------------------------------------------------- المسلسل
def gemini_json(prompt, tries=3):
    last = None
    for _ in range(tries):
        try:
            text = call_gemini(prompt)
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
            return json.loads(text)
        except Exception as e:
            last = e
            print("رد Gemini مش JSON سليم، هعيد:", e)
    raise RuntimeError(f"Gemini فشل بعد {tries} محاولات: {last}")


def new_series(past_titles, hot_keywords):
    genre = random.choice(SERIES_GENRES)
    kws = random.sample(hot_keywords, min(5, len(hot_keywords))) if hot_keywords else []
    n = SERIES_EPISODES
    prompt = f"""اخترع مسلسل كرتون 3D بالعامية المصرية من {n} حلقات، النوع: {genre}.
القواعد:
- مناسب لكل الأعمار، بدون عنف أو محتوى غير لائق.
- 3 إلى 4 شخصيات مصرية رئيسية، لكل شخصية وصف ثابت بالإنجليزية (العمر، الجنس، الشعر، لون البشرة، الملابس بالتفصيل، 20-30 كلمة).
- outline: {n} جمل، كل جملة هي أحداث حلقة واحدة بالترتيب، كل حلقة تنتهي بتشويق يخلّي المشاهد يستنى اللي بعدها، والحلقة الأخيرة فيها نهاية الحكاية.
- استلهم من كلمات البحث الرائجة دي لو مناسبة: {', '.join(kws) or 'لا يوجد'}.
- لا تكرر هذه العناوين السابقة: {', '.join(past_titles[-30:]) or 'لا يوجد'}.
أرجع JSON فقط بالشكل:
{{"series_title": "اسم المسلسل أقل من 40 حرف",
  "premise": "فكرة المسلسل في 3 جمل",
  "characters": [{{"name": "Ahmed", "look": "english fixed description"}}],
  "outline": ["أحداث الحلقة 1", "..."]}}"""
    d = gemini_json(prompt)
    assert len(d["characters"]) >= 2 and len(d["outline"]) >= 3, "المسلسل ناقص"
    return {
        "title": d["series_title"],
        "premise": d["premise"],
        "characters": d["characters"],
        "outline": d["outline"][:n],
        "total": len(d["outline"][:n]),
        "episodes": [],
        "genre": genre,
        "started": datetime.datetime.utcnow().isoformat() + "Z",
    }


def make_episode(series, fb=""):
    n = len(series["episodes"]) + 1
    final = n == series["total"]
    prev = "\n".join(f"الحلقة {e['n']}: {e['summary']}" for e in series["episodes"]) or "لا يوجد (دي الحلقة الأولى)"
    chars = "\n".join(f"- {c['name']}: {c['look']}" for c in series["characters"])
    prompt = f"""إنت كاتب مسلسل كرتون 3D مصري. اكتب الحلقة رقم {n} من {series['total']} من مسلسل "{series['title']}" بالعامية المصرية.
فكرة المسلسل: {series['premise']}
الشخصيات الثابتة:
{chars}
ملخص الحلقات اللي فاتت:
{prev}
أحداث الحلقة دي (من خطة المسلسل): {series['outline'][n - 1]}

القواعد:
- اللغة: عامية مصرية طبيعية 100% زي حكواتي مصري بيحكي، من غير فصحى ثقيلة، وبدون رموز أو إيموجي أو أقواس.
- الطول: حوالي 850 إلى 1000 كلمة (يعني 6 إلى 7 دقايق).
- {'ابدأ بتلخيص سريع جدًا (جملتين) للي حصل في الحلقة اللي فاتت، وبعدين كمّل.' if n > 1 else 'ابدأ بجملة تشد المشاهد فورًا وتعرّفه بالشخصيات.'}
- الشد والحماس (مهم جدًا): أول جملة (أول 3 ثواني) لازم تكون صادمة أو سر أو سؤال محيّر، ممنوع أي مقدمة أو تحية.
- جمل قصيرة وقوية وإيقاع سريع، وكل 15 إلى 20 ثانية لازم يحصل حدث جديد أو معلومة تفتح فضول (سؤال من غير إجابة فورية) عشان المشاهد يكمّل.
- لازم تكون فيه لحظة توتر ولحظة مفاجأة واضحة في النص، وإحساس قوي (خوف، لهفة، فرحة، حزن).
- من غير حشو أو تكرار، وآخر جملة تفتح سؤال أو تشويق يخلّي المشاهد يكتب رأيه في التعليقات.
- {'دي الحلقة الأخيرة: اختم الحكاية بنهاية واضحة ومرضية.' if final else 'اختم الحلقة بتشويق (cliffhanger) يخلّي المشاهد يستنى الحلقة الجاية.'}
- قسّم الحلقة لـ 8 إلى 10 فقرات، كل فقرة 3 إلى 5 جمل قصيرة سهلة النطق.
- لكل جملة:
  scene: وصف المشهد بالإنجليزية في 15-25 كلمة، بدون أسماء شخصيات، ويبدأ بنوع اللقطة (close-up أو medium shot أو wide shot) ثم المكان والإضاءة والفعل وتعبير الوجه والإحساس بوضوح (مثلًا tearful, worried, smiling softly)، ونوّع نوع اللقطة بين الجمل.
  chars: أسماء الشخصيات اللي في المشهد (من القايمة فوق).
  search: كلمة بحث بالإنجليزية (2-3 كلمات) لصورة احتياطية.
- لو في شخصية جديدة صغيرة اكتبها في new_characters بنفس طريقة الوصف الثابت.
- الكتابة: اكتب الكلام زي ما بيتنطق بالمصري الدارج (إزاي، دلوقتي، عشان، ده، دي، إيه، ليه، كده، لسه، مش). ممنوع كلمات الفصحى زي: ماذا، لماذا، كيف، هذا، لقد، سوف، حيث.
- thumb_text: كلمتين أو تلاتة بالعامية لغلاف الحلقة فيها صدمة أو فضول. thumb_scene: وصف بالإنجليزية (15-25 كلمة) لأكتر لحظة درامية في الحلقة كـ close-up بتعبير وجه قوي.
- comment: سؤال قصير للمشاهدين عن الحلقة (بيتكتب كأول تعليق من القناة).
{_LEARN['text']}
{fb}
أرجع JSON فقط بالشكل:
{{"title": "عنوان الحلقة أقل من 40 حرف",
  "description": "وصف قصير من سطرين",
  "tags": ["مسلسل", "..."],
  "thumb_text": "كلمتين للغلاف",
  "thumb_scene": "english dramatic close-up description",
  "comment": "سؤال قصير للمشاهدين",
  "summary": "ملخص أحداث الحلقة دي في 3 جمل عشان نفتكرها في الحلقات الجاية",
  "new_characters": [],
  "paragraphs": [{{"sentences": [{{"text": "الجملة", "scene": "english scene", "chars": ["Ahmed"], "search": "english term"}}]}}]}}"""
    last = None
    for _ in range(3):
        d = gemini_json(prompt)
        sentences = []
        for pi, p in enumerate(d["paragraphs"]):
            for s in p["sentences"]:
                s["para"] = pi
                sentences.append(s)
        words = sum(len(s["text"].split()) for s in sentences)
        if len(sentences) >= 20 and words >= 450:
            d["sentences"] = sentences
            d["characters"] = series["characters"] + [c for c in d.get("new_characters", []) if "name" in c and "look" in c]
            d["episode_no"] = n
            print(f"الحلقة {n}: {len(sentences)} جملة، {words} كلمة")
            return d
        last = f"الحلقة قصيرة ({len(sentences)} جملة، {words} كلمة)"
        print(last, "- هعيد الكتابة")
    raise RuntimeError(last)


# ---------------------------------------------------------------- لهجة، دعوة للتفاعل، غلاف
# شبكة أمان بسيطة: الأساس إن Gemini يكتب مصري من الأصل، ودي بتبدّل كلمات الفصحى الشائعة لو فلتت.
MSA_TO_EGY = {"ماذا": "إيه", "لماذا": "ليه", "كيف": "إزاي", "الآن": "دلوقتي", "هذا": "ده", "هذه": "دي"}


def egyptianize(text):
    return re.sub(r"[؀-ۿ]+", lambda m: MSA_TO_EGY.get(m.group(0), m.group(0)), text)


CTA_SHORT = [
    "لو القصة عجبتك دوس لايك واشترك عشان توصلك الحكايات الجاية.",
    "لو حبيت الحكاية اعمل لايك واشترك في القناة.",
    "اشترك واعمل لايك عشان تلحق حكاية بكرة.",
]
CTA_EPISODE = [
    "لو الحلقة عجبتك اعمل لايك واشترك عشان توصلك الحلقة الجاية.",
    "اعمل لايك واشترك عشان ما تفوتكش الحلقة الجاية.",
]
CTA_FINAL = [
    "لو المسلسل عجبك اعمل لايك واشترك عشان توصلك حكايات جديدة.",
]


def add_cta(story, fmt, final=False):
    """يضيف جملة لايك واشتراك قصيرة في آخر جملة (مش في الأول، عشان ما نخسرش المشاهد)."""
    if not CTA:
        return
    pool = CTA_SHORT if fmt["name"] == "short" else (CTA_FINAL if final else CTA_EPISODE)
    last = story["sentences"][-1]
    last["text"] = last["text"].rstrip() + " " + random.choice(pool)


def thumb_ass(text, path):
    path.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Default,Noto Naskh Arabic,120,&H0000E5FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,10,3,2,60,60,50,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
Dialogue: 0,0:00:00.00,0:00:05.00,Default,,0,0,0,,{clean_text(text)[:30]}
""", encoding="utf-8")


def make_thumbnail(story, work, video):
    """غلاف 1280x720: صورة FLUX درامية + عنوان قصير بخط كبير. لو FLUX فشل بنستخدم لقطة من الفيديو."""
    src = work / "thumb_src.jpg"
    scene = story.get("thumb_scene")
    try:
        if not scene:
            raise RuntimeError("مفيش thumb_scene")
        look = " ".join(c["look"] for c in story.get("characters", [])[:1] if "look" in c)
        prompt = (f"{STYLE}. Dramatic close-up thumbnail composition, intense emotion, vivid saturated colors, "
                  f"strong contrast, subject on the right third with empty space on the left. {look}. Scene: {scene}")
        cf_image(prompt[:1900], src)
    except Exception as e:
        print("غلاف FLUX فشل، هاخد لقطة من الفيديو:", e)
        run(["ffmpeg", "-y", "-ss", "3", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(src)])
    out = work / "thumb.jpg"
    vf = ("scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
          "eq=contrast=1.12:saturation=1.25,vignette=angle=0.5")
    text = story.get("thumb_text") or ""
    if text.strip():
        ass = work / "thumb.ass"
        thumb_ass(text, ass)
        vf += f",ass={ass}"
    run(["ffmpeg", "-y", "-i", str(src), "-vf", vf, "-frames:v", "1", "-q:v", "3", str(out)])
    return out


def set_thumbnail(yt, vid, path):
    try:
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(path), mimetype="image/jpeg")).execute()
        print("الغلاف اتحط")
    except Exception as e:
        print("تعذر وضع الغلاف (غالبًا القناة محتاجة توثيق بالموبايل، أو الصلاحية ناقصة):", e)


def post_first_comment(yt, vid, text):
    """أول تعليق من القناة بسؤال للمشاهدين. تثبيته لازم يدوي من Studio (الـ API مفيهوش تثبيت)."""
    try:
        yt.commentThreads().insert(
            part="snippet",
            body={"snippet": {"videoId": vid, "topLevelComment": {"snippet": {"textOriginal": text[:500]}}}},
        ).execute()
        print("اتكتب أول تعليق")
    except Exception as e:
        print("تعذر كتابة أول تعليق (غالبًا الصلاحية ناقصة):", e)


def post_upload(yt, vid, story, fmt, work, video, scheduled=False):
    if THUMBNAILS and fmt["name"] == "long":
        try:
            set_thumbnail(yt, vid, make_thumbnail(story, work, video))
        except Exception as e:
            print("الغلاف فشل (مش مشكلة):", e)
    # الفيديو المجدول بيبقى private لحد ميعاده، والتعليقات مقفولة عليه
    if CTA and story.get("comment") and not scheduled:
        post_first_comment(yt, vid, str(story["comment"]))


# ---------------------------------------------------------------- متابعة الأداء
def collect_stats(log):
    """يقرأ مشاهدات ولايكات فيديوهاتنا (من 48 ساعة لحد 14 يوم من الرفع) ويسجّلها في uploads.json."""
    now = datetime.datetime.utcnow()
    due = []
    for x in log:
        try:
            age = (now - datetime.datetime.fromisoformat(str(x["at"]).rstrip("Z"))).total_seconds() / 3600
        except Exception:
            continue
        if x.get("id") and (48 <= age <= 14 * 24 or ("views" not in x and age >= 48)):
            due.append(x)
    if not due:
        return
    try:
        yt = youtube()
        for i in range(0, len(due), 50):
            chunk = due[i:i + 50]
            r = yt.videos().list(part="statistics", id=",".join(x["id"] for x in chunk)).execute()
            by = {it["id"]: it.get("statistics", {}) for it in r.get("items", [])}
            for x in chunk:
                st = by.get(x["id"])
                if st:
                    x["views"] = int(st.get("viewCount", 0))
                    x["likes"] = int(st.get("likeCount", 0))
                    x["comments"] = int(st.get("commentCount", 0))
                    x["stats_at"] = now.isoformat() + "Z"
    except Exception as e:
        print("تعذر قراءة إحصائيات الفيديوهات (غالبًا صلاحية youtube.readonly ناقصة في التوكن):", e)


def build_report(log):
    done = [x for x in log if "views" in x]
    rep = {
        "updated": datetime.datetime.utcnow().isoformat() + "Z",
        "videos_with_stats": len(done),
        "enough_data": len(done) >= LEARN_MIN_VIDEOS,
    }

    def group(key_fn):
        g = {}
        for x in done:
            k = key_fn(x)
            if k is not None:
                g.setdefault(str(k), []).append(x["views"])
        return {k: {"n": len(v), "avg_views": round(sum(v) / len(v), 1)} for k, v in sorted(g.items())}

    rep["by_genre"] = group(lambda x: x.get("genre"))
    rep["by_hour_utc"] = group(lambda x: int(x["at"][11:13]) if len(str(x.get("at", ""))) >= 13 else None)
    rep["by_format"] = group(lambda x: x.get("format"))
    ranked = sorted(done, key=lambda x: x["views"], reverse=True)
    pick = lambda xs: [{"title": x["title"], "views": x["views"], "genre": x.get("genre")} for x in xs]
    rep["top"] = pick(ranked[:5])
    rep["bottom"] = pick(ranked[-5:] if len(ranked) > 5 else [])
    if not rep["enough_data"]:
        rep["note"] = (f"البيانات لسه قليلة ({len(done)} فيديو بإحصائيات، محتاجين {LEARN_MIN_VIDEOS} على الأقل). "
                       "مفيش استنتاج عن أحسن ميعاد أو نوع لسه.")
    return rep


def learning_hint(rep):
    """ملاحظات للبرومبت من أنجح وأضعف فيديوهات القناة، لكن بس لما البيانات تكفي."""
    if not rep.get("enough_data") or not rep.get("top"):
        return ""
    top = " | ".join(f"{x['title']} ({x['views']} مشاهدة)" for x in rep["top"][:3])
    bottom = " | ".join(f"{x['title']} ({x['views']} مشاهدة)" for x in rep.get("bottom", [])[:3])
    return (f"- من أداء قناتنا: أنجح فيديوهات: {top}. أضعفها: {bottom}. اتعلم من نوع الفكرة والبداية في الأنجح "
            "وابعد عن أسلوب الأضعف، لكن ممنوع تنسخ قصة قديمة.")


# ---------------------------------------------------------------- الرفع
# كلمات ممنوعة في التاجز: تضليل (القصص متألفة) أو أسماء مسلسلات حد تاني أو مواضيع مش مناسبة للمحتوى.
BAD_TAG_WORDS = ("حقيق", "بدون اعلان", "بدون إعلان", "جريمة", "لولي", "دوما")
FICTION_LINE = "القصة خيالية والأحداث والشخصيات متألفة."


def clean_tags(tags):
    out = []
    for t in ["قصص", "كرتون", "حكايات"] + list(tags or []):
        t = str(t).replace("_", " ").strip()
        if t and not any(w in t for w in BAD_TAG_WORDS) and t not in out:
            out.append(t)
    return out[:10]


def upload(yt, path, story, fmt, title=None, publish_at=None):
    tags = clean_tags(story.get("tags", []))
    base = "#Shorts #قصص #كرتون" if fmt["name"] == "short" else "#مسلسل #كرتون #قصص"
    extra = " ".join("#" + t.replace(" ", "_") for t in tags[3:6])
    hashtags = (base + " " + extra).strip()
    body = {
        "snippet": {
            "title": (title or story["title"])[:95],
            "description": story["description"] + "\n\n" + FICTION_LINE + "\n\n" + hashtags,
            "tags": tags,
            "categoryId": "24",
            "defaultLanguage": "ar",
        },
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False},
    }
    if publish_at:
        body["status"].update(privacyStatus="private", publishAt=publish_at)
    req = yt.videos().insert(
        part="snippet,status", body=body, media_body=MediaFileUpload(str(path), resumable=True)
    )
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def add_to_playlist(yt, series, vid):
    """قايمة تشغيل لكل مسلسل (محاولة اختيارية، لو فشلت الفيديو بيفضل مرفوع عادي)."""
    try:
        if not series.get("playlist_id"):
            r = yt.playlists().insert(
                part="snippet,status",
                body={"snippet": {"title": series["title"][:150], "description": series["premise"][:500]},
                      "status": {"privacyStatus": PRIVACY}},
            ).execute()
            series["playlist_id"] = r["id"]
        yt.playlistItems().insert(
            part="snippet",
            body={"snippet": {"playlistId": series["playlist_id"],
                              "resourceId": {"kind": "youtube#video", "videoId": vid}}},
        ).execute()
    except Exception as e:
        print("تعذر إضافة الحلقة لقايمة تشغيل (مش مشكلة):", e)


def run_short(log, kw):
    fmt = FORMATS["short"]
    story = best_story(lambda fb: make_story([x["title"] for x in log], kw, fb), fmt)
    for i, s in enumerate(story["sentences"]):
        s["para"] = i  # فقرة لكل جملة في الـ Short
    add_cta(story, fmt)
    print("القصة:", story["title"])
    with tempfile.TemporaryDirectory() as d:
        video = build_video(story, pathlib.Path(d), fmt)
        analyze_video(video, fmt)
        yt = youtube()
        key, publish_at = slot_info()
        vid = upload(yt, video, story, fmt, publish_at=publish_at)
        post_upload(yt, vid, story, fmt, pathlib.Path(d), video, scheduled=bool(publish_at))
    log.append({
        "id": vid, "title": story["title"], "format": "short", "genre": story.get("genre"),
        "at": publish_at or datetime.datetime.utcnow().isoformat() + "Z",
        "slot": key,
        "text": " ".join(s["text"] for s in story["sentences"]),
    })
    save("uploads.json", log[-500:])
    print("تم الرفع: https://youtube.com/shorts/" + vid, "| النشر:", publish_at or "فورًا")


def run_series(log, kw):
    fmt = FORMATS["long"]
    state = load("series.json", {})
    series = state.get("active")
    if not series or len(series["episodes"]) >= series["total"]:
        past = [x["title"] for x in state.get("finished", [])]
        series = new_series(past, kw)
        print("مسلسل جديد:", series["title"])
    story = best_story(lambda fb: make_episode(series, fb), fmt)
    n = story["episode_no"]
    add_cta(story, fmt, final=(n == series["total"]))
    title = f"{series['title']} | الحلقة {n}: {story['title']}"
    print("العنوان:", title)

    with tempfile.TemporaryDirectory() as d:
        video = build_video(story, pathlib.Path(d), fmt)
        analyze_video(video, fmt)
        yt = youtube()
        key, publish_at = slot_info()
        vid = upload(yt, video, story, fmt, title, publish_at=publish_at)
        post_upload(yt, vid, story, fmt, pathlib.Path(d), video, scheduled=bool(publish_at))
    add_to_playlist(yt, series, vid)

    series["characters"] = story["characters"]
    series["episodes"].append({"n": n, "title": story["title"], "summary": story["summary"], "id": vid})
    if len(series["episodes"]) >= series["total"]:
        state.setdefault("finished", []).append({"title": series["title"], "episodes": series["episodes"]})
        state["active"] = None
    else:
        state["active"] = series
    save("series.json", state)

    log.append({
        "id": vid, "title": title, "format": "long", "series": series["title"], "episode": n,
        "genre": series.get("genre"),
        "at": publish_at or datetime.datetime.utcnow().isoformat() + "Z",
        "slot": key,
        "text": " ".join(s["text"] for s in story["sentences"]),
    })
    save("uploads.json", log[-500:])
    print("تم الرفع: https://youtube.com/watch?v=" + vid)


def main():
    if MODE == "tidy":
        import tidy_channel
        tidy_channel.main(clean_tags, FICTION_LINE)
        return
    log = load("uploads.json", [])
    collect_stats(log)
    rep = build_report(log)
    try:
        save("report.json", rep)
        save("uploads.json", log[-500:])
    except Exception as e:
        print("تعذر حفظ التقرير:", e)
    _LEARN["text"] = learning_hint(rep)
    print("تقرير الأداء:", rep.get("note") or f"{rep['videos_with_stats']} فيديو بإحصائيات")
    kw = [k["keyword"] for k in load("keywords.json", {}).get("keywords", [])[:30]]
    key, _ = slot_info()
    if key and any(x.get("slot") == key for x in log):
        print(f"ميعاد {key} اترفعله فيديو قبل كده، مش هنرفع تاني.")
        return
    if MODE == "series":
        run_series(log, kw)
    else:
        run_short(log, kw)


if __name__ == "__main__":
    main()

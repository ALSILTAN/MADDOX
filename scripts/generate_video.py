"""ملف التشغيل: بيستخدم base_video.py (السكريبت الأصلي) وعليه التحسينات. الاتنين لازم يبقوا في scripts."""
import base_video as g

# 1) الصورة في الـ Short تملى الشاشة كلها بدل مربع في النص (جزء من الجناب بيتقص)
g.FORMATS["short"]["layout"] = "cover"


# 2) حركة كاميرا أوضح، وهزة في أول لقطة
def motion(j, n):
    n = max(n, 1)
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if j == 0:
        return "1.2", f"{cx}+if(lt(on,18),22*sin(on*2.3),0)", f"{cy}+if(lt(on,18),18*cos(on*2.9),0)"
    return [
        (f"1+0.25*on/{n}", cx, cy),                  # تقريب
        (f"1.25-0.25*on/{n}", cx, cy),               # بعاد
        ("1.22", f"(iw-iw/zoom)*on/{n}", cy),        # يمين
        ("1.22", f"(iw-iw/zoom)*(1-on/{n})", cy),    # شمال
        (f"1+0.35*on/{n}", cx, "(ih-ih/zoom)*0.35"),  # تقريب قوي على الوش
    ][j % 5]


g.motion = motion

# 3) أغلب القصص حكايات حارة وبركة وعبرة
g.FAVORED_GENRES = [
    "حكاية حارة مصرية عن البركة بعبرة (فرن بلدي)",
    "حكاية حارة مصرية من التراث بعبرة (سبيل مية)",
    "حكاية عطار في حارة قديمة فيها بركة وعبرة",
    "حكاية صنايعي في ورشة بالحارة عن الأمانة والرزق",
]

# 4) قاعدة الافتتاحية
RULE = ('\n- أول جملة: حاجة ممنوعة واتكسرت أو لحظة غريبة تشد، من غير مقدمة. '
        'مثال للأسلوب بس (ماتنسخوش): "أبويا قالي ماتبيعش آخر رغيف أبدًا... وأنا بعته."'
        '\n- الطول (بدل المدة المكتوبة فوق): 30 إلى 40 ثانية، حوالي 80 إلى 100 كلمة.'
        '\n- حل اللغز أو المفاجأة مايظهرش غير في آخر جملتين.')

# 4ب) عالم ثابت: نفس الحارة ونفس الشخصيات في كل الـ Shorts
CAST = {
    "Saber": ("عم صابر الفران، طيب وحكيم",
              "60 year old Egyptian baker, short white hair and white moustache, tan skin, round kind face, "
              "beige galabeya with rolled sleeves and a flour-dusted brown apron"),
    "Karim": ("كريم، شاب طموح ومتهور وبيغلط ويتعلم",
              "22 year old Egyptian young man, curly black hair, light brown skin, thin build, "
              "faded blue denim jacket over a white t-shirt, dark jeans"),
    "Nadia": ("أم كريم، ست قوية وقلبها كبير",
              "50 year old Egyptian woman, warm brown eyes, light brown skin, dark green headscarf, "
              "long maroon house dress with small white flowers"),
}
WORLD = ("\n- كل القصص في نفس العالم: حارة الفران. استخدم شخصية أو اتنين على الأقل من دول، "
         "وممكن شخصية جديدة واحدة: "
         + " | ".join(f"{k} = {v[0]}" for k, v in CAST.items())
         + ". في characters و chars اكتب اسمهم بالإنجليزي زي ما هو، وفي نص الحكاية بالعربي."
         "\n- كل قصة مفهومة لوحدها من غير ما المشاهد يكون شاف اللي قبلها.")
_make_story = g.make_story


def make_story(titles, kws, fb=""):
    story = _make_story(titles, kws, fb + RULE + WORLD)
    for c in story.get("characters", []):  # الشكل ثابت من الكود مش من Gemini
        if c.get("name") in CAST:
            c["look"] = CAST[c["name"]][1]
    return story


g.make_story = make_story

# 5) الصور: نطبع سبب الفشل الحقيقي، ومانرفعش فيديو فيه صور فوتوغرافية بديلة
def cf_image(prompt, dest):
    acc, token = g.os.environ.get("CF_ACCOUNT_ID"), g.os.environ.get("CF_API_TOKEN")
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    last = ""
    for wait in (20, 60, 0):
        try:
            r = g.requests.post(url, headers={"Authorization": f"Bearer {token}"},
                                json={"prompt": prompt, "steps": g.CF_STEPS}, timeout=120)
            if r.status_code == 200:
                if r.headers.get("content-type", "").startswith("image"):
                    dest.write_bytes(r.content)
                else:
                    dest.write_bytes(g.base64.b64decode(r.json()["result"]["image"]))
                return
            last = f"{r.status_code}: {r.text[:300]}"
        except Exception as e:
            last = str(e)
        print("Cloudflare:", last)
        if "3036" in last:      # الحصة اليومية خلصت، مفيش فايدة من الإعادة
            break
        g.time.sleep(wait)
    raise RuntimeError(f"صورة الكرتون فشلت، مش هنرفع الفيديو. السبب: {last}")


def fetch_image(story, s, dest, fmt):
    cf_image(g.build_image_prompt(story, s, fmt), dest)
    return "ai"


g.cf_image = cf_image
g.fetch_image = fetch_image

# 6) المدة المكتوبة في البرومبت الأصلي نفسه تبقى أقصر
_call_gemini = g.call_gemini
g.call_gemini = lambda prompt, extra_parts=None: _call_gemini(
    prompt.replace("45 إلى 55 ثانية (حوالي 120-140 كلمة)", "30 إلى 40 ثانية (حوالي 80-100 كلمة)"), extra_parts)

if __name__ == "__main__":
    g.main()

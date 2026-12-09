"""تحسينات فوق generate_video.py من غير ما نعدّل فيه. التشغيل: python run.py"""
import generate_video as g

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
        'مثال للأسلوب بس (ماتنسخوش): "أبويا قالي ماتبيعش آخر رغيف أبدًا... وأنا بعته."')
_make_story = g.make_story
g.make_story = lambda titles, kws, fb="": _make_story(titles, kws, fb + RULE)

if __name__ == "__main__":
    g.main()

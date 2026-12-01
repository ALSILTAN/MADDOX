# استوديو القصص — موقع + أتمتة يوتيوب مجانية

موقع لوحة تحكم لقناتك + نظام بيخترع **5 قصص فيديو (Shorts) يوميًا** وبيرفعها في أوقات مختلفة، وبيجمع المشاهدات والإحصائيات وبيقترح كلمات مفتاحية. كله على خدمات مجانية.

## الهيكل

| الملف | وظيفته |
|---|---|
| `docs/index.html` | لوحة التحكم (GitHub Pages) |
| `scripts/generate_video.py` | يكتب القصة (Gemini) ← صوت (edge-tts) ← صور (Pexels) ← فيديو (ffmpeg) ← رفع |
| `scripts/stats.py` | يجيب مشاهدات/لايكات/تعليقات كل فيديو والمشتركين |
| `scripts/keywords.py` | اقتراحات بحث يوتيوب + الفيديوهات الرائجة |
| `.github/workflows/generate.yml` | 5 تشغيلات يوميًا (07، 10، 13، 16، 19 UTC) |
| `.github/workflows/stats.yml` | تحديث الإحصائيات كل 3 ساعات |

## خطوات التشغيل (مرة واحدة)

### 1) ارفع المشروع على GitHub
أنشئ Repository جديد (يفضل Public علشان GitHub Actions يبقى بلا حدود، وGitHub Pages مجاني) وارفع كل محتويات المجلد.

### 2) فعّل YouTube API
1. ادخل [Google Cloud Console](https://console.cloud.google.com) وأنشئ Project.
2. من **APIs & Services → Library** فعّل **YouTube Data API v3**.
3. من **OAuth consent screen**: اختار External، وضيف إيميلك في **Test users**.
4. من **Credentials → Create Credentials → OAuth client ID → Desktop app**، نزّل ملف JSON وسمّيه `client_secret.json`.
5. (اختياري للرائج) أنشئ **API key** من نفس الصفحة.

### 3) استخرج Refresh Token
على جهازك:
```bash
pip install google-auth-oauthlib
python scripts/get_token.py client_secret.json
```
سجّل دخول بحساب القناة، وانسخ القيم الثلاث اللي هتظهر.

> ملاحظة: طول ما التطبيق في وضع Testing، الـ Refresh Token بينتهي بعد 7 أيام. علشان يفضل شغال، اضغط **Publish app** في OAuth consent screen (مش لازم مراجعة لاستخدامك الشخصي، هتظهر شاشة تحذير "unverified" وتكمل عادي).

### 4) مفاتيح الذكاء الاصطناعي والصور (مجانية)
- **Gemini:** من [aistudio.google.com/apikey](https://aistudio.google.com/apikey)
- **Pexels:** من [pexels.com/api](https://www.pexels.com/api/)

### 5) ضيف الـ Secrets
في الريبو: **Settings → Secrets and variables → Actions → New repository secret**:

`YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`, `GEMINI_API_KEY`, `PEXELS_API_KEY`, و`YT_API_KEY` (اختياري).

### 6) فعّل الموقع
**Settings → Pages →** Source: *Deploy from a branch* → Branch: `main` / Folder: `/docs`.
بعد دقيقة الموقع يبقى على `https://USERNAME.github.io/REPO/`.

### 7) شغّل أول مرة
**Actions → update-stats → Run workflow** (علشان البيانات تظهر)، وبعدها **generate-video → Run workflow** تجربة.

## تحذيرات مهمة

- **الفيديوهات ممكن تتقفل Private:** مشاريع API الجديدة غير المراجعة من جوجل بتتحول فيديوهاتها المرفوعة لـ Private. الحل: قدّم على **YouTube API Services Audit** (نموذج مجاني من جوجل). لحد ما يتقبل، افتح الفيديو من YouTube Studio وغيّره Public يدويًا. اللوحة بتعرض علامة ⚠ على الفيديوهات الخاصة.
- **الكوتة:** رفع الفيديو = 1600 وحدة، والمجاني 10,000 يوميًا، يعني **5 فيديوهات = 8000**. اترك المتبقي للإحصائيات (استهلاكها بسيط جدًا). ما تزودش على 5.
- **المحتوى المكرر:** يوتيوب بيقيّد القنوات اللي محتواها مُنتج بكميات بدون قيمة. المولّد بيمنع تكرار العناوين، بس راجع الفيديوهات دورياً وعدّل الـ prompt في `generate_video.py` (قائمة `GENRES` والتعليمات) علشان القصص تفضل متنوعة وبجودة.
- **مواعيد GitHub Actions** ممكن تتأخر دقايق. المواعيد بتوقيت UTC، عدّلها في `generate.yml`.
- **حدود Actions:** في الريبو الـ Public مجاني بلا حدود. لو Private عندك 2000 دقيقة شهريًا، و5 فيديوهات يوميًا هتستهلك معظمها.
- الفيديو بصيغة Short عمودي. لو عايز تغيّر الصوت: متغير `TTS_VOICE` (مثلًا `ar-EG-ShakirNeural`).

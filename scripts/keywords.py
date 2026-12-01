"""بحث الكلمات المفتاحية: اقتراحات بحث يوتيوب + الفيديوهات الرائجة. مجاني."""
import datetime
import os
import time

import requests

from common import load, save

SEEDS = [
    "قصة",
    "قصص",
    "قصة حقيقية",
    "قصة رعب",
    "قصة مؤثرة",
    "قصص قبل النوم",
    "حكايات",
    "قصة قصيرة",
    "قصص عبرة",
    "قصص غريبة",
    "قصة جريمة",
    "قصص الأنبياء",
]
SUFFIXES = ["", " ا", " ب", " ت", " م", " ع", " ل", " ح", " ك"]
URL = "https://suggestqueries.google.com/complete/search"


def suggest(q):
    try:
        r = requests.get(
            URL, params={"client": "firefox", "ds": "yt", "q": q, "hl": "ar"}, timeout=15
        )
        return r.json()[1]
    except Exception:
        return []


def trending():
    key = os.environ.get("YT_API_KEY")
    if not key:
        return []
    try:
        r = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "snippet,statistics",
                "chart": "mostPopular",
                "regionCode": os.environ.get("REGION", "EG"),
                "maxResults": 50,
                "key": key,
            },
            timeout=20,
        ).json()
        return [
            {
                "title": v["snippet"]["title"],
                "channel": v["snippet"]["channelTitle"],
                "views": int(v["statistics"].get("viewCount", 0)),
            }
            for v in r.get("items", [])
        ]
    except Exception:
        return []


def main():
    scores = {}
    for seed in SEEDS:
        for suf in SUFFIXES:
            res = suggest(seed + suf)
            for rank, kw in enumerate(res):
                # كلما كانت الكلمة أعلى في الاقتراحات وتكررت من أكثر من بذرة زاد وزنها
                scores[kw] = scores.get(kw, 0) + (10 - rank)
            time.sleep(0.15)

    kws = sorted(scores.items(), key=lambda x: -x[1])[:100]
    data = {
        "updated": datetime.datetime.utcnow().isoformat() + "Z",
        "keywords": [{"keyword": k, "score": s} for k, s in kws],
        "trending": trending(),
    }
    save("keywords.json", data)
    print(f"تم حفظ {len(kws)} كلمة مفتاحية")


if __name__ == "__main__":
    main()

"""يجمع إحصائيات القناة والفيديوهات ويحفظها في docs/data/ للوحة التحكم."""
import datetime

from common import load, save, youtube


def main():
    yt = youtube()

    ch = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()["items"][0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]

    ids, token = [], None
    while True:
        r = yt.playlistItems().list(
            part="contentDetails", playlistId=uploads, maxResults=50, pageToken=token
        ).execute()
        ids += [i["contentDetails"]["videoId"] for i in r["items"]]
        token = r.get("nextPageToken")
        if not token:
            break

    videos = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(
            part="snippet,statistics,status", id=",".join(ids[i : i + 50])
        ).execute()
        for v in r["items"]:
            s = v.get("statistics", {})
            videos.append(
                {
                    "id": v["id"],
                    "title": v["snippet"]["title"],
                    "published": v["snippet"]["publishedAt"],
                    "thumb": v["snippet"]["thumbnails"].get("medium", {}).get("url", ""),
                    "privacy": v["status"]["privacyStatus"],
                    "views": int(s.get("viewCount", 0)),
                    "likes": int(s.get("likeCount", 0)),
                    "comments": int(s.get("commentCount", 0)),
                }
            )
    videos.sort(key=lambda v: v["published"], reverse=True)

    cs = ch["statistics"]
    channel = {
        "title": ch["snippet"]["title"],
        "subscribers": int(cs.get("subscriberCount", 0)),
        "views": int(cs.get("viewCount", 0)),
        "videos": int(cs.get("videoCount", 0)),
        "updated": datetime.datetime.utcnow().isoformat() + "Z",
    }
    save("stats.json", {"channel": channel, "videos": videos})

    # سجل يومي للرسم البياني
    hist = load("history.json", [])
    today = datetime.date.today().isoformat()
    row = {
        "date": today,
        "views": channel["views"],
        "subscribers": channel["subscribers"],
        "videos": channel["videos"],
    }
    if hist and hist[-1]["date"] == today:
        hist[-1] = row
    else:
        hist.append(row)
    save("history.json", hist[-400:])
    print(f"تم: {len(videos)} فيديو، {channel['views']} مشاهدة")


if __name__ == "__main__":
    main()

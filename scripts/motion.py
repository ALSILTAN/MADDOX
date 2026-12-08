"""تحريك الصور الثابتة: زووم وتحريك كاميرا وانتقالات وهزة (ffmpeg فقط، فيديو بدون صوت)."""
import subprocess


def _move(i, n, shake):
    p = f"(on/{max(n - 1, 1)})"          # تقدم المشهد من 0 إلى 1
    cx, cy = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    if shake:                            # هزة في أول 0.6 ثانية تقريباً
        return ("1.15", f"{cx}+if(lt(on,18),30*sin(on*2.3),0)",
                f"{cy}+if(lt(on,18),24*cos(on*2.9),0)")
    return [
        (f"1+0.18*{p}", cx, cy),                       # تقريب
        (f"1.18-0.18*{p}", cx, cy),                    # بعاد
        ("1.15", f"(iw-iw/zoom)*{p}", cy),             # يمين
        ("1.15", f"(iw-iw/zoom)*(1-{p})", cy),         # شمال
    ][i % 4]


def animate(images, durations, out, shake_scene=None, size=(1080, 1920), fps=30, fade=0.3):
    """images: مسارات الصور، durations: مدة كل مشهد بالثواني (أكبر من fade)."""
    if not images or len(images) != len(durations):
        raise ValueError("عدد الصور لازم يساوي عدد المدد")
    w, h = size
    cmd, filters = ["ffmpeg", "-y", "-loglevel", "error"], []
    for i, (img, dur) in enumerate(zip(images, durations)):
        extra = fade if i < len(images) - 1 else 0     # عشان المدة الكلية تفضل مظبوطة مع الصوت
        n = round((dur + extra) * fps)
        z, x, y = _move(i, n, i == shake_scene)
        cmd += ["-i", str(img)]
        filters.append(
            f"[{i}:v]scale={w*2}:{h*2}:force_original_aspect_ratio=increase,crop={w*2}:{h*2},"
            f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={w}x{h}:fps={fps},"
            f"setsar=1,format=yuv420p,settb=AVTB[v{i}]")
    last, offset = "v0", 0.0
    for i in range(1, len(images)):
        offset += durations[i - 1]
        filters.append(f"[{last}][v{i}]xfade=transition=fade:duration={fade}:offset={offset:.3f}[x{i}]")
        last = f"x{i}"
    cmd += ["-filter_complex", ";".join(filters), "-map", f"[{last}]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", str(out)]
    subprocess.run(cmd, check=True)
    return out

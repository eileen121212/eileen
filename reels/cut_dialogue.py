#!/usr/bin/env python3
"""1인 2역 대화형 릴스: 따로 찍은 두 영상(A·B)을 대사 단위로 잘라 번갈아 붙이기.

촬영
  A 영상: 한 역할(예: 엄마)의 대사만 순서대로. 대사 사이 2초 쉬기
  B 영상: 다른 역할(예: 린세무사)의 대사만 순서대로. 대사 사이 2초 쉬기

사용법
  python3 reels/cut_dialogue.py 엄마.mp4 세무사.mp4                  # A,B,A,B… 번갈아
  python3 reels/cut_dialogue.py 엄마.mp4 세무사.mp4 --order ABABABAB --out 합본.mp4
  잘못 잘리면 직접 지정:  --a-cuts "0.5-3.2,6.0-8.1"  --b-cuts "..." (초 단위)
  그다음: python3 reels/make_reel.py 합본.mp4   (자막·하단 문구·소리 맞춤)

쉬는 구간(무음)으로 대사를 찾아요. 찾은 대사 수가 --order와 다르면 멈추고 구간 목록을 보여줘요.
"""
import argparse, os, re, subprocess, sys, tempfile

W, H, FPS = 1080, 1920, 30
PAD = 0.15  # 대사 앞뒤 여유(초)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"실패: {' '.join(cmd[:4])}…\n{r.stderr[-800:]}")
    return r


def duration(path):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                      "-of", "csv=p=0", path]).stdout.strip())


def speech_segments(path, noise, min_sil):
    """무음 구간 사이를 대사로 보고 (시작, 끝) 목록을 돌려줘요."""
    err = run(["ffmpeg", "-hide_banner", "-i", path, "-af",
               f"silencedetect=noise={noise}dB:d={min_sil}", "-f", "null", "-"]).stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    total = duration(path)
    segs, cur = [], 0.0
    for s, e in zip(starts, ends + [total] * (len(starts) - len(ends))):
        if s - cur > 0.3:
            segs.append((cur, s))
        cur = e
    if total - cur > 0.3:
        segs.append((cur, total))
    return [(max(0, s - PAD), min(total, e + PAD)) for s, e in segs]


def parse_cuts(text):
    out = []
    for part in text.split(","):
        s, e = part.strip().split("-")
        out.append((float(s), float(e)))
    return out


def show(name, segs):
    return f"{name}: " + ", ".join(f"{s:.1f}-{e:.1f}" for s, e in segs)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("a", help="A 역할 영상 (먼저 말하는 사람)")
    p.add_argument("b", help="B 역할 영상")
    p.add_argument("--order", default=None, help="말하는 순서, 예: ABABABAB (기본: A부터 번갈아)")
    p.add_argument("--a-cuts")
    p.add_argument("--b-cuts")
    p.add_argument("--noise", type=float, default=-35, help="무음 기준 dB (주변 소음 크면 -30)")
    p.add_argument("--min-silence", type=float, default=1.2, help="대사 구분 쉬는 시간(초)")
    p.add_argument("--out", default="합본.mp4")
    a = p.parse_args()

    sa = parse_cuts(a.a_cuts) if a.a_cuts else speech_segments(a.a, a.noise, a.min_silence)
    sb = parse_cuts(a.b_cuts) if a.b_cuts else speech_segments(a.b, a.noise, a.min_silence)
    order = (a.order or "AB" * max(len(sa), len(sb)))[: len(sa) + len(sb)].upper()
    if order.count("A") != len(sa) or order.count("B") != len(sb):
        sys.exit("대사 수가 순서와 안 맞아요.\n"
                 f"순서 {order}: A {order.count('A')}개, B {order.count('B')}개 필요\n"
                 f"{show('A', sa)}\n{show('B', sb)}\n"
                 "→ --order를 고치거나, --a-cuts/--b-cuts로 직접 지정하거나, --min-silence를 바꿔 보세요.")

    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
          f"setsar=1,fps={FPS},format=yuv420p")
    tmp = tempfile.mkdtemp(prefix="dialogue_")
    parts, ia, ib = [], iter(sa), iter(sb)
    for n, who in enumerate(order):
        src, (s, e) = (a.a, next(ia)) if who == "A" else (a.b, next(ib))
        part = os.path.join(tmp, f"{n:02d}.mp4")
        run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{s:.3f}", "-to", f"{e:.3f}",
             "-i", src, "-vf", vf, "-af", "aresample=48000", "-ac", "2",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             "-c:a", "aac", "-b:a", "192k", part])
        parts.append(part)
        print(f"{n + 1:2d}. {who} {s:5.1f}~{e:5.1f}초")
    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w") as f:
        f.writelines(f"file '{x}'\n" for x in parts)
    run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst,
         "-c", "copy", "-movflags", "+faststart", a.out])
    print(f"합본 {duration(a.out):.1f}초 -> {a.out}\n다음: python3 reels/make_reel.py {a.out}")


if __name__ == "__main__":
    main()

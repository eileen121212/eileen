#!/usr/bin/env python3
"""릴스 자동 편집: 받아쓰기 -> 자막(ASS) -> 1080x1920 맞춤, 소리 크기 맞춤, 자막 입히기.

사용법
  python3 reels/make_reel.py 원본.mp4                 # 받아쓰기부터 끝까지
  python3 reels/make_reel.py 원본.mp4 --subs 자막.srt  # 고친 자막으로 다시 뽑기
  옵션: --out 결과.mp4  --bgm 배경음.mp3  --footer "하단 고정 문구"  --model small

결과: <이름>_자막.srt (고칠 때 쓰는 자막), <이름>_완성.mp4
"""
import argparse, os, re, subprocess, sys

import numpy as np

W, H = 1080, 1920
MAX_LINE = 14   # 한 줄 최대 글자 수
MAX_LINES = 2


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"명령 실패: {' '.join(cmd)}\n{r.stderr[-2000:]}")
    return r.stdout


def load_audio(path):
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-f", "s16le",
                          "-ac", "1", "-ar", "16000", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def transcribe(path, model_name):
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from faster_whisper import WhisperModel
    m = WhisperModel(model_name, device="cpu", compute_type="int8")
    segs, _ = m.transcribe(load_audio(path), language="ko", word_timestamps=True,
                           vad_filter=True, beam_size=5)
    words = [(w.start, w.end, w.word) for s in segs for w in (s.words or [])]
    return chunk(words)


def chunk(words):
    """단어를 자막 한 장(최대 2줄)씩 묶는다. 문장부호나 0.6초 쉼에서 끊는다."""
    cues, cur = [], []
    def flush():
        if cur:
            cues.append((cur[0][0], cur[-1][1], "".join(w for _, _, w in cur).strip()))
            cur.clear()
    for i, w in enumerate(words):
        if cur and (len("".join(x for _, _, x in cur + [w]).strip()) > MAX_LINE * MAX_LINES
                    or w[0] - cur[-1][1] > 0.6):
            flush()
        cur.append(w)
        if re.search(r"[.?!]$", w[2].strip()):
            flush()
    flush()
    return cues


def wrap(text):
    words, lines, line = text.split(), [], ""
    for w in words:
        if line and len(line) + 1 + len(w) > MAX_LINE:
            lines.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    lines.append(line)
    return r"\N".join(lines)


def ts_srt(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def ts_ass(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_srt(cues, path):
    with open(path, "w", encoding="utf-8") as f:
        for i, (a, b, t) in enumerate(cues, 1):
            f.write(f"{i}\n{ts_srt(a)} --> {ts_srt(b)}\n{t}\n\n")


def read_srt(path):
    cues = []
    for block in re.split(r"\n\s*\n", open(path, encoding="utf-8").read().strip()):
        lines = block.strip().splitlines()
        m = next((re.match(r"(\S+)\s*-->\s*(\S+)", l) for l in lines if "-->" in l), None)
        if not m:
            continue
        def sec(s):
            h, mi, rest = s.replace(",", ".").split(":")
            return int(h) * 3600 + int(mi) * 60 + float(rest)
        text = " ".join(l for l in lines[lines.index(m.string) + 1:]).strip()
        cues.append((sec(m.group(1)), sec(m.group(2)), text))
    return cues


def write_ass(cues, path, footer, dur):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Pretendard ExtraBold,76,&H00FFFFFF,&H00FFFFFF,&H00192C40,&H80000000,0,0,0,0,100,100,0,0,1,7,0,2,80,80,520,1
Style: Foot,Pretendard,34,&H00FFFFFF,&H00FFFFFF,&H00192C40,&H80000000,0,0,0,0,100,100,0,0,1,3,0,2,60,60,170,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    esc = lambda s: s.replace("{", "(").replace("}", ")")
    with open(path, "w", encoding="utf-8") as f:
        f.write(head)
        for a, b, t in cues:
            # 살짝 커졌다 돌아오는 팝 효과
            f.write(f"Dialogue: 1,{ts_ass(a)},{ts_ass(b)},Cap,,0,0,0,,"
                    r"{\fscx92\fscy92\t(0,120,\fscx100\fscy100)}" f"{wrap(esc(t))}\n")
        if footer:
            f.write(f"Dialogue: 0,{ts_ass(0)},{ts_ass(dur)},Foot,,0,0,0,,{esc(footer)}\n")


def duration(path):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                      "-of", "csv=p=0", path]).strip())


def render(src, ass, out, bgm):
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
          f"setsar=1,ass={ass}")
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", src]
    if bgm:
        cmd += ["-stream_loop", "-1", "-i", bgm,
                "-filter_complex",
                f"[0:v]{vf}[v];[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[va];"
                "[1:a]volume=0.12[ba];[va][ba]amix=inputs=2:duration=first:normalize=0[a]",
                "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-vf", vf, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", out]
    run(cmd)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("video")
    p.add_argument("--subs", help="고친 자막(.srt)으로 다시 뽑기")
    p.add_argument("--out")
    p.add_argument("--bgm")
    p.add_argument("--footer", default="")
    p.add_argument("--model", default="small")
    a = p.parse_args()
    base = os.path.splitext(a.video)[0]
    srt = a.subs or base + "_자막.srt"
    if a.subs:
        cues = read_srt(a.subs)
    else:
        cues = transcribe(a.video, a.model)
        write_srt(cues, srt)
    ass = base + "_자막.ass"
    write_ass(cues, ass, a.footer, duration(a.video))
    out = a.out or base + "_완성.mp4"
    render(a.video, ass, out, a.bgm)
    print(f"자막 {len(cues)}개 -> {srt}\n완성 -> {out}")


if __name__ == "__main__":
    main()

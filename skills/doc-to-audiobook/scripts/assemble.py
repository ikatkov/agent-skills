#!/usr/bin/env python3
"""Assemble narrated chunks into PROJECT/site/: audiobook.mp3 (ID3 chapters), chapters.json, index.html.

Usage: python3 -I assemble.py PROJECT [--wpm 165] [--bitrate 64k]
Per chunk: trim edge silence, cap long pauses, then time-stretch (pitch-preserving ffmpeg atempo)
so every chunk lands at exactly --wpm (default: audio.json "wpm", else 165). Gemini narrates at
~130-165 wpm and varies per chunk, so per-chunk pacing gives an even listen.
Metadata for the player comes from audio.json: title, subtitle, source_url, source_label.
"""
import argparse, json, re, shutil, subprocess, sys, tempfile, wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
SR = 24000
PART_GAP, CHAPTER_GAP = 0.45, 1.3


def secs(p):
    with wave.open(str(p)) as w:
        return w.getnframes() / w.getframerate()


def ff(*args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"ffmpeg failed: {r.stderr[:500]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", type=Path)
    ap.add_argument("--wpm", type=float)
    ap.add_argument("--bitrate", default="64k")
    a = ap.parse_args()
    if not shutil.which("ffmpeg"):
        sys.exit("error: ffmpeg is required")
    proj = a.project
    cfg = json.loads((proj / "audio.json").read_text()) if (proj / "audio.json").exists() else {}
    wpm = a.wpm or cfg.get("wpm", 165)
    chunks = json.loads((proj / "build" / "chunks.json").read_text())
    missing = [c["file"] for c in chunks if not (proj / "build" / "chunks" / c["file"]).exists()]
    if missing:
        sys.exit(f"error: {len(missing)} chunk(s) missing, run tts_chunks.py first: {missing[:3]}")
    tmp = Path(tempfile.mkdtemp(prefix="assemble_"))

    trim = ("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05:"
            "stop_periods=-1:stop_duration=0.7:stop_threshold=-45dB:stop_silence=0.55,"
            "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse")
    pieces = []
    for c in chunks:
        t_wav, p_wav = tmp / f"t{c['idx']}.wav", tmp / f"p{c['idx']}.wav"
        ff("-i", str(proj / "build" / "chunks" / c["file"]), "-af", trim, "-ar", str(SR), "-ac", "1", str(t_wav))
        now = c["words"] / secs(t_wav) * 60
        factor = min(max(wpm / now, 0.8), 1.45)
        ff("-i", str(t_wav), "-af", f"atempo={factor:.4f}", "-ar", str(SR), "-ac", "1", str(p_wav))
        pieces.append((c, p_wav, secs(p_wav)))
        warn = ""
        if factor > 1.2 or factor < 0.9:
            warn = ("  <- large stretch; for a more natural take delete this WAV, re-run tts_chunks.py "
                    "(Gemini's pace varies per take), check.py, then assemble again")
        print(f"  {c['file']}: {now:5.1f} wpm x{factor:.3f}{warn}")

    gaps = {g: tmp / f"gap{g}.wav" for g in (PART_GAP, CHAPTER_GAP)}
    for g, p in gaps.items():
        ff("-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", str(g), "-c:a", "pcm_s16le", str(p))
    lines, chapters, t = [], [], 0.0
    for i, (c, p, dur) in enumerate(pieces):
        if c["part"] == 1:
            if i:
                lines.append(f"file '{gaps[CHAPTER_GAP]}'"); t += CHAPTER_GAP
            chapters.append({"n": c["chapter"], "title": c["chapter_title"], "start": round(t, 2), "paras": []})
        elif i:
            lines.append(f"file '{gaps[PART_GAP]}'"); t += PART_GAP
        lines.append(f"file '{p}'"); t += dur
        chapters[-1]["paras"].extend(x for x in re.split(r"\n\s*\n|\n", c["display"]) if x.strip())
    (tmp / "concat.txt").write_text("\n".join(lines) + "\n")
    full = tmp / "full.wav"
    ff("-f", "concat", "-safe", "0", "-i", str(tmp / "concat.txt"), "-c:a", "pcm_s16le", str(full))
    total = secs(full)

    title = cfg.get("title", "Audiobook")
    meta = [";FFMETADATA1", f"title={title}", f"artist={cfg.get('author', 'Narrated by Gemini TTS')}",
            f"album={cfg.get('source_label', title)}", "genre=Speech"]
    for i, ch in enumerate(chapters):
        end = chapters[i + 1]["start"] if i + 1 < len(chapters) else total
        meta += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(ch['start']*1000)}", f"END={int(end*1000)}",
                 "title=" + ch["title"].replace("=", "\\=").replace(";", "\\;")]
    (tmp / "meta.txt").write_text("\n".join(meta) + "\n")
    site = proj / "site"; site.mkdir(exist_ok=True)
    mp3 = site / "audiobook.mp3"
    ff("-i", str(full), "-i", str(tmp / "meta.txt"), "-map_metadata", "1", "-map_chapters", "1",
       "-c:a", "libmp3lame", "-b:a", a.bitrate, "-ac", "1", "-id3v2_version", "3", str(mp3))

    words = sum(c["words"] for c in chunks)
    voice = ", ".join(f"{k}: {v}" for k, v in cfg["speakers"].items()) if cfg.get("speakers") else cfg.get("voice", "Charon")
    (site / "chapters.json").write_text(json.dumps({
        "title": title, "subtitle": cfg.get("subtitle", ""), "source_url": cfg.get("source_url", ""),
        "source_label": cfg.get("source_label", ""), "voice": voice, "mp3": mp3.name,
        "duration": round(total, 2), "wpm": round(words / total * 60, 1), "chapters": chapters}, indent=1))
    shutil.copy(HERE.parent / "assets" / "player.html", site / "index.html")
    shutil.rmtree(tmp)
    print(f"{mp3}: {total/60:.1f} min, {len(chapters)} chapters, {words} words, "
          f"{words/total*60:.1f} wpm overall, {mp3.stat().st_size/1e6:.1f} MB")


if __name__ == "__main__":
    main()

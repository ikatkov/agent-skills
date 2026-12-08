#!/usr/bin/env python3
"""Narrate PROJECT/script.md into PROJECT/build/chunks/*.wav with Gemini TTS.

Usage: python3 -I tts_chunks.py PROJECT [--workers 4] [--dry]
- script.md: "## Chapter title" headings, blank-line-separated paragraphs. Two-host mode
  (audio.json "speakers") expects every paragraph to be a "Name: text" line.
- audio.json (all optional): voice, model, style, speakers {"Alex":"Charon","Sam":"Kore"},
  spoken {regex: replacement} applied only to the text sent to TTS.
Resumable and edit-safe: chunk files carry a hash of their text, so re-running only
(re)generates chunks that are missing or changed. Chunks whose pace says "repeated or dropped
text" are regenerated automatically.
"""
import argparse, hashlib, json, re, sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gemini  # noqa: E402

MAX_WORDS = 450        # ~3 min per call; long calls drift
MIN_TAIL = 120         # merge a tiny trailing part into the previous chunk
PACE_OK = (1.8, 3.3)   # words/sec band for raw TTS; outside => model repeated or dropped text
DEFAULTS = {"voice": "Charon", "model": "gemini-3.8-flash-tts",
            "style": "calm, warm, clear and engaged, like a thoughtful nonfiction audiobook narrator; "
                     "moderate, unhurried pace", "speakers": None, "spoken": {}}


def load_config(project):
    cfg = dict(DEFAULTS)
    p = project / "audio.json"
    if p.exists():
        cfg.update(json.loads(p.read_text()))
    return cfg


def spoken(text, cfg):
    for pat, rep in cfg["spoken"].items():
        text = re.sub(pat, rep, text)
    return text


def strip_labels(text, speakers):
    if not speakers:
        return text
    return re.sub(rf"^\s*({'|'.join(map(re.escape, speakers))})\s*:\s*", "", text, flags=re.M)


def parse_chunks(project, cfg):
    chapters, cur = [], None
    for line in (project / "script.md").read_text().splitlines():
        if line.startswith("## "):
            cur = {"title": line[3:].strip(), "paras": []}; chapters.append(cur)
        elif line.strip() and cur is not None:
            cur["paras"].append(line.strip())
    if not chapters:
        sys.exit("error: script.md has no '## ' chapter headings")
    speakers = cfg["speakers"]
    chunks = []
    for ci, ch in enumerate(chapters, 1):
        parts, buf, n = [], [], 0
        for p in ch["paras"]:
            w = len(p.split())
            if buf and n + w > MAX_WORDS:
                parts.append(buf); buf, n = [], 0
            buf.append(p); n += w
        if buf:
            parts.append(buf)
        if len(parts) > 1 and sum(len(p.split()) for p in parts[-1]) < MIN_TAIL:
            parts[-2].extend(parts.pop())
        m = re.match(r"^(\d+)[.)]\s*(.*)$", ch["title"])
        announce = f"Chapter {m.group(1)}. {m.group(2)}." if m else f"{ch['title']}."
        for pi, paras in enumerate(parts, 1):
            display = ("\n" if speakers else "\n\n").join(paras)
            tts_text = display
            if pi == 1:
                head = f"{next(iter(speakers))}: {announce}" if speakers else announce
                tts_text = head + ("\n" if speakers else "\n\n") + display
            tts_text = spoken(tts_text, cfg)
            h = hashlib.sha1(json.dumps([tts_text, cfg["voice"], cfg["model"], cfg["style"], speakers]).encode()).hexdigest()[:8]
            chunks.append({"idx": len(chunks), "chapter": ci, "chapter_title": ch["title"], "part": pi,
                           "display": display, "tts_text": tts_text,
                           "words": len(strip_labels(tts_text, speakers).split()),
                           "file": f"c{ci:02d}_p{pi}_{h}.wav"})
    return chunks


def work(c, cfg, out_dir):
    out = out_dir / c["file"]
    if out.exists() and out.stat().st_size > 1000:
        return c, "cached", gemini.wav_seconds(out)
    last = None
    for attempt in range(4):
        try:
            wav = gemini.synth(c["tts_text"], cfg["model"], cfg["voice"], cfg["style"], cfg["speakers"])
        except gemini.QuotaExhausted:
            raise                       # same for every chunk: stop the whole run
        except RuntimeError as e:
            return c, f"FAILED: {e}", 0.0
        secs = gemini.wav_seconds(wav)
        if PACE_OK[0] <= c["words"] / secs <= PACE_OK[1]:
            tmp = out.with_suffix(".tmp"); tmp.write_bytes(wav); tmp.rename(out)
            return c, f"ok (attempt {attempt+1})", secs
        last = f"bad pace {c['words']/secs:.2f} w/s"
    return c, f"FAILED: {last}", 0.0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", type=Path)
    ap.add_argument("--workers", type=int, default=4, help="<=4 keeps under the 10 req/min Tier-1 quota")
    ap.add_argument("--dry", action="store_true", help="only show the chunk plan")
    a = ap.parse_args()
    cfg = load_config(a.project)
    chunks = parse_chunks(a.project, cfg)
    out_dir = a.project / "build" / "chunks"; out_dir.mkdir(parents=True, exist_ok=True)
    (a.project / "build" / "chunks.json").write_text(json.dumps(chunks, indent=1))
    total = sum(c["words"] for c in chunks)
    todo = sum(not (out_dir / c["file"]).exists() for c in chunks)
    print(f"{len(chunks)} chunks ({todo} to generate), {total} words (~{total/165:.0f} min at 165 wpm). "
          f"Each generation is one request; Tier 1 allows 100/day per TTS model, retries included.", flush=True)
    if a.dry:
        for c in chunks:
            print(f"  [{c['idx']:2d}] {c['file']} {c['words']}w  {c['chapter_title'][:60]}")
        return
    failed = 0
    with ThreadPoolExecutor(a.workers) as ex:
        for fut in as_completed([ex.submit(work, c, cfg, out_dir) for c in chunks]):
            try:
                c, status, secs = fut.result()
            except gemini.QuotaExhausted as e:
                ex.shutdown(cancel_futures=True)
                sys.exit(f"STOPPED: {e}")
            wpm = c["words"] / secs * 60 if secs else 0
            print(f"[{c['idx']:2d}] {c['file']} {c['words']:4d}w {secs:6.1f}s {wpm:5.1f}wpm {status}", flush=True)
            failed += status.startswith("FAILED")
    if failed:
        sys.exit(f"{failed} chunk(s) failed; re-run to retry (finished chunks are cached)")


if __name__ == "__main__":
    main()

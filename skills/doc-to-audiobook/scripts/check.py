#!/usr/bin/env python3
"""Verify narration by transcribing every chunk back with Gemini and comparing to the script.

Usage: python3 -I check.py PROJECT [--min 0.88] [--fix] [--workers 4]
Writes build/chunks/<chunk>.wav.txt transcripts and build/check.json. Exit 1 if any chunk is
below --min. With --fix, failing chunk WAVs are deleted so `tts_chunks.py` regenerates them.
Typical good takes score 0.92-1.0; small diffs are mostly numbers transcribed as digits.
A repeated passage shows up as heard >> source words; a truncated one as heard << source.
"""
import argparse, difflib, json, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gemini  # noqa: E402
from tts_chunks import strip_labels, load_config  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", type=Path)
    ap.add_argument("--min", type=float, default=0.88)
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    cfg = load_config(a.project)
    chunks = json.loads((a.project / "build" / "chunks.json").read_text())
    cdir = a.project / "build" / "chunks"

    def one(c):
        wav = cdir / c["file"]
        if not wav.exists():
            return c, None, "", "missing"
        try:
            heard = gemini.transcribe(wav.read_bytes())
        except gemini.QuotaExhausted:
            raise                       # same for every chunk: handled once in main()
        except RuntimeError as e:
            return c, None, "", f"transcription failed: {e}"
        (cdir / (c["file"] + ".txt")).write_text(heard)
        src = strip_labels(c["tts_text"], cfg["speakers"])
        return c, gemini.similarity(src, heard), heard, src

    report, bad = [], 0
    with ThreadPoolExecutor(a.workers) as ex:
        try:
            results = list(ex.map(one, chunks))
        except gemini.QuotaExhausted as e:
            sys.exit(f"STOPPED: {e}")
    for c, sim, heard, src in results:
        if sim is None:
            print(f"[{c['idx']:2d}] {c['file']} {src.upper() if src == 'missing' else src}"); bad += 1; continue
        sw, hw = gemini.norm_words(src), gemini.norm_words(heard)
        flag = "" if sim >= a.min else "  <-- BELOW THRESHOLD"
        print(f"[{c['idx']:2d}] {c['file']} similarity={sim:.3f} src={len(sw)} tokens heard={len(hw)} tokens{flag}")
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=sw, b=hw, autojunk=False).get_opcodes():
            if op != "equal" and max(i2 - i1, j2 - j1) >= 5:
                print(f"     {op}: script='{' '.join(sw[i1:i2])[:100]}' heard='{' '.join(hw[j1:j2])[:100]}'")
        report.append({"file": c["file"], "similarity": round(sim, 3), "src_words": len(sw), "heard_words": len(hw)})
        if sim < a.min:
            bad += 1
            if a.fix:
                (cdir / c["file"]).unlink(missing_ok=True)
    (a.project / "build" / "check.json").write_text(json.dumps(report, indent=1))
    lo = min((r["similarity"] for r in report), default=0)
    print(f"{len(report)} checked, min similarity {lo:.3f}, {bad} problem(s)"
          + (" — deleted; re-run tts_chunks.py" if a.fix and bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

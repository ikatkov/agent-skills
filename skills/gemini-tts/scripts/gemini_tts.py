#!/usr/bin/env python3
"""Gemini text-to-speech CLI. Python stdlib only; ffmpeg needed only for non-WAV output or --wpm.

Examples:
  gemini_tts.py "Hello there." -o hello.mp3
  gemini_tts.py -f chapter.txt -o chapter.mp3 --voice Charon --wpm 165 --check
  gemini_tts.py -f dialog.txt -o talk.mp3 --speakers "Alex:Charon,Sam:Kore"   # lines like "Alex: ..."
  gemini_tts.py --list-models
  gemini_tts.py --voices

Long text is split at paragraph/sentence boundaries into <=450-word chunks, generated in parallel,
pace-checked (re-generated if the model repeated or dropped text), optionally transcribed back
(--check), optionally time-stretched to a target words-per-minute (--wpm), then joined.
Reads the key from GEMINI_API_KEY (or GOOGLE_API_KEY) and sends it as a header, never in the URL.
"""
import argparse, base64, difflib, io, json, os, re, subprocess, sys, tempfile, time
import urllib.error, urllib.request, wave
from concurrent.futures import ThreadPoolExecutor

API = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
CHECK_MODEL = os.environ.get("GEMINI_CHECK_MODEL", "gemini-3.8-flash")
DEFAULT_STYLE = "calm, warm, clear and engaged; moderate, unhurried pace"
MAX_WORDS = 450            # ~3 min of speech; one call can return ~11 min but long calls drift
PACE_OK = (1.8, 3.3)       # words/sec band for raw TTS output; outside => repeated or dropped text
GAP_S = 0.45               # silence inserted between chunks

VOICES = {  # prebuilt voice: (Google's one-word character, perceived gender, checked Dec 2026)
    "Zephyr": ("bright", "F"), "Puck": ("upbeat", "M"), "Charon": ("informative", "M"),
    "Kore": ("firm", "F"), "Fenrir": ("excitable", "M"), "Leda": ("youthful", "F"),
    "Orus": ("firm", "M"), "Aoede": ("breezy", "F"), "Callirrhoe": ("easy-going", "F"),
    "Autonoe": ("bright", "F"), "Enceladus": ("breathy", "M"), "Iapetus": ("clear", "M"),
    "Umbriel": ("easy-going", "M"), "Algieba": ("smooth", "M"), "Despina": ("smooth", "F"),
    "Erinome": ("clear", "F"), "Algenib": ("gravelly", "M"), "Rasalgethi": ("informative", "M"),
    "Laomedeia": ("upbeat", "F"), "Achernar": ("soft", "F"), "Alnilam": ("firm", "M"),
    "Schedar": ("even", "M"), "Gacrux": ("mature", "F"), "Pulcherrima": ("forward", "F"),
    "Achird": ("friendly", "M"), "Zubenelgenubi": ("casual", "M"), "Vindemiatrix": ("gentle", "F"),
    "Sadachbia": ("lively", "M"), "Sadaltager": ("knowledgeable", "M"), "Sulafat": ("warm", "F"),
}


def die(msg, code=1):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def api_key():
    k = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not k:
        die("set GEMINI_API_KEY (or GOOGLE_API_KEY)")
    return k


def call(method, path, body=None, timeout=600):
    req = urllib.request.Request(f"{API}/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": api_key()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def tts_models():
    d = call("GET", "models?pageSize=200")
    return [m["name"].split("/", 1)[1] for m in d.get("models", []) if "tts" in m["name"]]


# ---------- text handling ----------

def words(s):
    return re.findall(r"[A-Za-z0-9']+", s)


def split_units(text, speakers):
    """Paragraphs (or speaker lines); oversized paragraphs are split by sentence."""
    if speakers:
        units = [ln.strip() for ln in text.splitlines() if ln.strip()]
    else:
        units = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out = []
    for u in units:
        if len(words(u)) <= MAX_WORDS:
            out.append(u); continue
        buf, n = [], 0
        for s in re.split(r"(?<=[.!?])\s+", u):
            w = len(words(s))
            if buf and n + w > MAX_WORDS:
                out.append(" ".join(buf)); buf, n = [], 0
            buf.append(s); n += w
        if buf:
            out.append(" ".join(buf))
    return out


def pack_chunks(units, speakers):
    chunks, buf, n = [], [], 0
    joiner = "\n" if speakers else "\n\n"
    for u in units:
        w = len(words(u))
        if buf and n + w > MAX_WORDS:
            chunks.append(joiner.join(buf)); buf, n = [], 0
        buf.append(u); n += w
    if buf:
        chunks.append(joiner.join(buf))
    return chunks


def prompt_for(text, style, speakers):
    # This "director's notes" layout reads the transcript exactly once. Avoid phrasing like
    # "Read the following... do not read these instructions": it made the model read text twice.
    who = f"Conversation between {' and '.join(speakers)}" if speakers else "Audiobook narrator"
    return (f"# AUDIO PROFILE: {who}\n### DIRECTOR'S NOTES\nStyle: {style}. Read the transcript once.\n"
            f"#### TRANSCRIPT\n{text}")


# ---------- audio handling ----------

def to_pcm(b64, mime):
    """Return (pcm_s16le_mono_bytes, sample_rate). Gemini may return WAV or raw L16 PCM."""
    data = base64.b64decode(b64)
    if data[:4] == b"RIFF":
        with wave.open(io.BytesIO(data)) as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1:
                die(f"unexpected WAV format: {w.getsampwidth()*8}-bit, {w.getnchannels()} ch")
            return w.readframes(w.getnframes()), w.getframerate()
    m = re.search(r"rate=(\d+)", mime or "")
    return data, int(m.group(1)) if m else 24000


def wav_bytes(pcm, rate):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm)
    return buf.getvalue()


def ffmpeg(args, inp=None):
    try:
        return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
                              input=inp, capture_output=True, check=True).stdout
    except FileNotFoundError:
        die("ffmpeg not found (needed for non-WAV output and --wpm)")


def stretch(pcm, rate, factor):
    """Pitch-preserving speed change via ffmpeg atempo (fine for speech in ~0.8x-1.4x)."""
    out = ffmpeg(["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0",
                  "-af", f"atempo={factor:.4f}", "-f", "s16le", "-ar", str(rate), "-ac", "1", "pipe:1"], pcm)
    return out


# ---------- API calls ----------

def speaker_turns(text, speakers):
    """'Name: words' lines -> [(Name, words)]; unlabeled lines continue the previous speaker."""
    turns, cur = [], next(iter(speakers))
    for ln in text.splitlines():
        m = re.match(rf"^\s*({'|'.join(map(re.escape, speakers))})\s*:\s*(.*)$", ln)
        if m:
            cur, ln = m.group(1), m.group(2)
        if ln.strip():
            if turns and turns[-1][0] == cur and not m:
                turns[-1] = (cur, turns[-1][1] + " " + ln.strip())
            else:
                turns.append((cur, ln.strip()))
    return turns


def synth(text, model, voice, style, speakers):
    if speakers:
        cfg = {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [
            {"speaker": s, "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": v}}} for s, v in speakers.items()]}}
        # Gemini 3.x TTS: one text part per turn, each tagged with speechMetadata.speaker.
        # No place for a style note (system instructions are rejected), so --style is ignored here.
        parts = [{"text": t, "speechMetadata": {"speaker": s}} for s, t in speaker_turns(text, speakers)]
    else:
        cfg = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}
        parts = [{"text": prompt_for(text, style, [])}]
    gen = {"responseModalities": ["AUDIO"], "speechConfig": cfg}
    try:
        r = call("POST", f"models/{model}:generateContent", {"contents": [{"parts": parts}], "generationConfig": gen})
    except urllib.error.HTTPError as e:
        if not (speakers and e.code == 400):
            raise
        # Older (2.5) TTS models: one prompt with "Name: ..." lines instead of tagged parts.
        classic = f"TTS the following conversation between {' and '.join(speakers)}:\n{text}"
        r = call("POST", f"models/{model}:generateContent",
                 {"contents": [{"parts": [{"text": classic}]}], "generationConfig": gen})
    part = r["candidates"][0]["content"]["parts"][0]["inlineData"]
    return to_pcm(part["data"], part.get("mimeType"))


def transcribe(pcm, rate):
    body = {"contents": [{"parts": [
        {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(wav_bytes(pcm, rate)).decode()}},
        {"text": "Transcribe this audio verbatim. Output only the spoken words."}]}]}
    r = call("POST", f"models/{CHECK_MODEL}:generateContent", body)
    return "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"])


def similarity(a, b):
    norm = lambda s: [w.lower() for w in words(s)]
    return difflib.SequenceMatcher(a=norm(a), b=norm(b), autojunk=False).ratio()


def strip_labels(text, speakers):
    if not speakers:
        return text
    return re.sub(rf"^\s*({'|'.join(map(re.escape, speakers))})\s*:", "", text, flags=re.M)


def retry_delay(msg):
    """Seconds from a 429 body's 'Please retry in 33.2s' / '15h1m6.9s' / '500ms', else None."""
    m = re.search(r"retry in ([\d.hms]+)", msg)
    if not m:
        return None
    units = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    return sum(float(n) * units[u] for n, u in re.findall(r"([\d.]+)(ms|h|m|s)", m.group(1))) or None


def make_chunk(i, text, a, speakers):
    spoken_words = len(words(strip_labels(text, speakers)))
    last = None
    for attempt in range(5):
        try:
            pcm, rate = synth(text, a.model, a.voice, a.style, speakers)
            secs = len(pcm) / 2 / rate
            wps = spoken_words / secs if secs else 0
            if not (PACE_OK[0] <= wps <= PACE_OK[1]) and attempt < 3:
                last = f"pace {wps:.2f} w/s"; continue          # repeated or truncated: regenerate
            sim = None
            if a.check:
                sim = similarity(strip_labels(text, speakers), transcribe(pcm, rate))
                if sim < 0.85 and attempt < 3:
                    last = f"transcript similarity {sim:.2f}"; continue
            return {"i": i, "pcm": pcm, "rate": rate, "secs": secs, "words": spoken_words, "sim": sim,
                    "attempts": attempt + 1}
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:1500]
            if e.code == 404:
                die(f"model '{a.model}' not found. Try --list-models. ({msg})")
            if e.code in (400, 401, 403):
                die(f"HTTP {e.code}: {msg}")
            last = f"HTTP {e.code}"
            if e.code == 429:
                delay = retry_delay(msg)
                if re.search(r"per_?day", msg, re.I) or (delay and delay > 300):
                    lim = re.search(r"limit: (\d+)", msg)
                    die(f"daily request quota used up for {a.model}"
                        + (f" ({lim.group(1)} requests/day on this tier)" if lim else "")
                        + (f"; resets in about {delay/3600:.1f} h" if delay else "; resets at midnight Pacific")
                        + ". Retrying won't help: wait, pick another model with -m (each has its own quota; "
                          "see --list-models), or raise the API tier (https://ai.dev/rate-limit).", 2)
                if delay:  # per-minute quota (Tier 1: 10 req/min/model): wait as told
                    time.sleep(delay + 1); continue
        except Exception as e:  # network hiccups, malformed responses
            last = f"{type(e).__name__}: {e}"
        time.sleep(4 * (attempt + 1) ** 2)
    die(f"chunk {i} failed after retries ({last})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text", nargs="?", help="text to speak (or use -f, or pipe on stdin)")
    ap.add_argument("-f", "--file", help="read text from file")
    ap.add_argument("-o", "--output", default="speech.mp3", help=".wav, .mp3, .m4a, .ogg/.opus")
    ap.add_argument("-v", "--voice", default="Charon", help="prebuilt voice (see --voices)")
    ap.add_argument("-m", "--model", default=DEFAULT_MODEL)
    ap.add_argument("--style", default=DEFAULT_STYLE, help="director's note, e.g. 'brisk, upbeat'")
    ap.add_argument("--speakers", help="multi-speaker map 'Name:Voice,Name2:Voice2' (max 2)")
    ap.add_argument("--wpm", type=float, help="time-stretch each chunk to this words/minute")
    ap.add_argument("--check", action="store_true", help="transcribe each chunk back and verify it")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--voices", action="store_true")
    a = ap.parse_args()

    if a.voices:
        for v, (d, sex) in VOICES.items():
            print(f"{v:14s} {sex}  {d}")
        print("Good narrators: Charon (M), Iapetus (M), Sadaltager (M), Kore (F), Erinome (F). "
              "Two hosts: pair an M and an F voice, e.g. Charon + Kore.")
        return
    if a.list_models:
        print("\n".join(tts_models()))
        return
    text = a.text or (open(a.file).read() if a.file else (sys.stdin.read() if not sys.stdin.isatty() else ""))
    if not text.strip():
        die("no text given")
    speakers = None
    if a.speakers:
        speakers = dict(p.split(":", 1) for p in a.speakers.split(","))
        if len(speakers) > 2:
            die("Gemini multi-speaker supports at most 2 speakers per request")
    elif a.voice not in VOICES:
        print(f"warning: '{a.voice}' is not a known prebuilt voice", file=sys.stderr)

    chunks = pack_chunks(split_units(text, speakers), speakers)
    with ThreadPoolExecutor(a.workers) as ex:
        results = list(ex.map(lambda ic: make_chunk(ic[0], ic[1], a, speakers), enumerate(chunks)))

    rate = results[0]["rate"]
    gap = b"\x00\x00" * int(rate * GAP_S)
    pieces = []
    for r in results:
        pcm = r["pcm"]
        if a.wpm:
            factor = min(max(a.wpm / (r["words"] / r["secs"] * 60), 0.75), 1.5)
            pcm = stretch(pcm, rate, factor)
        pieces.append(pcm)
    pcm = gap.join(pieces)
    total = len(pcm) / 2 / rate
    total_words = sum(r["words"] for r in results)

    out = a.output
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    wav = wav_bytes(pcm, rate)
    ext = os.path.splitext(out)[1].lower()
    if ext == ".wav":
        open(out, "wb").write(wav)
    else:
        codec = {".mp3": ["-c:a", "libmp3lame", "-b:a", "64k"], ".m4a": ["-c:a", "aac", "-b:a", "64k"],
                 ".ogg": ["-c:a", "libopus", "-b:a", "40k"], ".opus": ["-c:a", "libopus", "-b:a", "40k"]}.get(ext)
        if not codec:
            die(f"unsupported output extension {ext}")
        ffmpeg(["-f", "wav", "-i", "pipe:0", *codec, out], wav)

    print(json.dumps({
        "output": os.path.abspath(out), "seconds": round(total, 1), "words": total_words,
        "wpm": round(total_words / total * 60, 1), "chunks": len(results), "model": a.model,
        "voice": a.speakers or a.voice,
        "chunk_report": [{"chunk": r["i"], "secs": round(r["secs"], 1), "attempts": r["attempts"],
                          **({"similarity": round(r["sim"], 3)} if r["sim"] is not None else {})} for r in results],
    }, indent=1))


if __name__ == "__main__":
    main()

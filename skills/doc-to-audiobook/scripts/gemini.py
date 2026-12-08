"""Shared Gemini helpers for doc-to-audiobook (stdlib only). See the gemini-tts skill for API details."""
import base64, difflib, io, json, os, re, sys, time, urllib.error, urllib.request, wave

API = "https://generativelanguage.googleapis.com/v1beta"
CHECK_MODEL = os.environ.get("GEMINI_CHECK_MODEL", "gemini-3.8-flash")


def api_key():
    k = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not k:
        sys.exit("error: set GEMINI_API_KEY (or GOOGLE_API_KEY)")
    return k


def call(method, path, body=None, timeout=600):
    req = urllib.request.Request(f"{API}/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": api_key()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


class QuotaExhausted(RuntimeError):
    """A per-day request quota is used up. Retrying is pointless until it resets (midnight Pacific)."""


def retry_delay(msg):
    """Seconds from a 429 body's 'Please retry in 33.2s' / '15h1m6.9s' / '500ms', else None."""
    m = re.search(r"retry in ([\d.hms]+)", msg)
    if not m:
        return None
    units = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    return sum(float(n) * units[u] for n, u in re.findall(r"([\d.]+)(ms|h|m|s)", m.group(1))) or None


def quota_exhausted(path, msg, delay):
    model = path.split("/")[-1].split(":")[0]
    lim = re.search(r"limit: (\d+)", msg)
    when = f"in about {delay / 3600:.1f} h" if delay else "at midnight Pacific"
    return QuotaExhausted(
        f"daily request quota used up for {model}" + (f" ({lim.group(1)} requests/day on this tier)" if lim else "")
        + f"; it resets {when}. Retrying won't help. Options: wait; set another TTS model in audio.json "
        "\"model\" (each model has its own quota, e.g. gemini-3.8-flash-lite-tts); or raise the API tier "
        "(usage: https://ai.dev/rate-limit). Finished chunks are cached, so a re-run resumes.")


def call_with_retry(path, body, tries=5):
    """POST with backoff. A 429 per-minute limit (Tier 1 TTS: 10 req/min/model) is waited out as the
    error says; a per-day limit (Tier 1 TTS: 100 req/day/model) raises QuotaExhausted at once."""
    last = None
    for attempt in range(tries):
        try:
            return call("POST", path, body)
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:1500]
            if e.code in (400, 401, 403, 404):
                raise RuntimeError(f"HTTP {e.code}: {msg}") from None
            last = f"HTTP {e.code}"
            if e.code == 429:
                delay = retry_delay(msg)
                if re.search(r"per_?day", msg, re.I) or (delay and delay > 300):
                    raise quota_exhausted(path, msg, delay) from None
                if delay:
                    time.sleep(delay + 1); continue
        except Exception as e:  # network hiccup / malformed response
            last = f"{type(e).__name__}: {e}"
        time.sleep(4 * (attempt + 1) ** 2)
    raise RuntimeError(f"gave up after {tries} tries ({last})")


def to_wav(b64, mime):
    """Gemini returns WAV (RIFF) on current models, raw L16 PCM on some others; always return WAV bytes."""
    data = base64.b64decode(b64)
    if data[:4] == b"RIFF":
        return data
    m = re.search(r"rate=(\d+)", mime or "")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(int(m.group(1)) if m else 24000); w.writeframes(data)
    return buf.getvalue()


def wav_seconds(data_or_path):
    f = io.BytesIO(data_or_path) if isinstance(data_or_path, (bytes, bytearray)) else str(data_or_path)
    with wave.open(f) as w:
        return w.getnframes() / w.getframerate()


def director_prompt(text, style):
    # This layout reads the transcript exactly once. "Read the following ... do not read these
    # instructions" made gemini TTS read the whole text twice.
    return (f"# AUDIO PROFILE: Audiobook narrator\n### DIRECTOR'S NOTES\nStyle: {style}. "
            f"Read the transcript once.\n#### TRANSCRIPT\n{text}")


def speaker_turns(text, speakers):
    turns, cur = [], next(iter(speakers))
    pat = re.compile(rf"^\s*({'|'.join(map(re.escape, speakers))})\s*:\s*(.*)$")
    for ln in text.splitlines():
        m = pat.match(ln)
        if m:
            cur, ln = m.group(1), m.group(2)
        if ln.strip():
            if turns and turns[-1][0] == cur and not m:
                turns[-1] = (cur, turns[-1][1] + " " + ln.strip())
            else:
                turns.append((cur, ln.strip()))
    return turns


def synth(text, model, voice, style, speakers=None):
    """Return WAV bytes. speakers: {"Alex": "Charon", "Sam": "Kore"} for two-host mode (max 2)."""
    if speakers:
        cfg = {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [
            {"speaker": s, "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": v}}} for s, v in speakers.items()]}}
        # Gemini 3.x: one part per turn tagged with speechMetadata.speaker (no style/system prompt allowed).
        parts = [{"text": t, "speechMetadata": {"speaker": s}} for s, t in speaker_turns(text, speakers)]
    else:
        cfg = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}
        parts = [{"text": director_prompt(text, style)}]
    gen = {"responseModalities": ["AUDIO"], "speechConfig": cfg}
    try:
        r = call_with_retry(f"models/{model}:generateContent", {"contents": [{"parts": parts}], "generationConfig": gen})
    except RuntimeError as e:
        if not (speakers and "HTTP 400" in str(e)):
            raise
        classic = f"TTS the following conversation between {' and '.join(speakers)}:\n{text}"  # 2.5 models
        r = call_with_retry(f"models/{model}:generateContent",
                            {"contents": [{"parts": [{"text": classic}]}], "generationConfig": gen})
    part = r["candidates"][0]["content"]["parts"][0]["inlineData"]
    return to_wav(part["data"], part.get("mimeType"))


def transcribe(wav_bytes):
    body = {"contents": [{"parts": [
        {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(wav_bytes).decode()}},
        {"text": "Transcribe this audio verbatim. Output only the spoken words, no timestamps or commentary."}]}]}
    r = call_with_retry(f"models/{CHECK_MODEL}:generateContent", body)
    return "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"])


def norm_words(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def similarity(a, b):
    return difflib.SequenceMatcher(a=norm_words(a), b=norm_words(b), autojunk=False).ratio()

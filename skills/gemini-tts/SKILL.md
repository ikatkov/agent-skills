---
name: gemini-tts
description: Generate speech audio from text with the Google Gemini API (text-to-speech), single narrator or two-speaker dialogue, with pacing control and self-verification. Use when asked to "read this aloud", "make an MP3/voiceover/narration", "text to speech", "TTS", or when another workflow needs Gemini audio. Requires GEMINI_API_KEY.
---

# Gemini TTS

One stdlib-only script does everything: `scripts/gemini_tts.py` inside this skill's directory (Python 3; `ffmpeg` only for non-WAV output or `--wpm`). Prefer it over hand-rolling requests; it already handles the gotchas below.

## Quick start

```bash
S=<this skill's base directory>/scripts/gemini_tts.py   # e.g. ~/.claude/skills/gemini-tts/scripts/gemini_tts.py
python3 $S "Hello there." -o hello.mp3                         # quick clip
python3 $S -f chapter.txt -o chapter.mp3 --wpm 165 --check     # long text, paced, verified
python3 $S -f dialog.txt -o talk.mp3 --speakers "Alex:Charon,Sam:Kore"   # lines "Alex: ..."
python3 $S --list-models        # TTS models this key can use
python3 $S --voices             # 30 prebuilt voices
```

It prints a JSON summary (`seconds`, `wpm`, per-chunk `attempts`/`similarity`). Exit code 1 means failure. Only hand audio to the user after a zero exit.

Options: `-v/--voice` (default `Charon`), `-m/--model` (default `gemini-3.8-flash-tts`, or `$GEMINI_TTS_MODEL`), `--style "brisk, upbeat"` (director's note, single voice only), `--workers` (default 4), and `-o` ending in `.wav|.mp3|.m4a|.ogg|.opus`.

**Sizing:** duration ≈ spoken words ÷ wpm × 60, plus 0.45 s per extra chunk. At `--wpm 165`, 165 words is about 1 minute. `words`/`wpm` in the summary exclude speaker labels.

### Dialog input (`--speakers`)

```text
Alex: So what is prompt caching?
Sam: The API reuses the processed prefix of your prompt,
so repeated context is cheaper and faster.
Alex: And when does it help most?
```

- One turn starts with `Name:` at the start of a line. Names must match the `--speakers` map exactly (case-sensitive). Unlabeled lines continue the previous speaker. Blank lines are optional.
- Two speakers maximum. `-v` and `--style` are ignored in dialog mode. `--check` and `--wpm` work.
- Pick one male and one female voice so listeners can tell them apart (see the voice table below).

## What the script does (and why)

1. **Chunks** text into ≤450-word pieces at paragraph or sentence boundaries. One call can return about 11 minutes, but long calls drift, and a failed chunk costs less to retry.
2. **Prompts** with the "director's notes" layout (`# AUDIO PROFILE … ### DIRECTOR'S NOTES … Read the transcript once. #### TRANSCRIPT`).
3. **Pace-guards** each chunk: if raw speech falls outside 1.8–3.3 words/sec, the model repeated or dropped text, so it regenerates.
4. `--check`: transcribes each chunk back with `gemini-3.8-flash` and regenerates when word similarity is below 0.85. Expect 0.92–1.0 on a good take; mismatches are mostly numbers written as digits.
5. `--wpm N`: stretches each chunk to exactly N wpm with ffmpeg `atempo` (keeps pitch; clean up to about 1.3×). Gemini narrates at about 130–165 wpm natively and varies per chunk, so prompting "faster" is unreliable.
6. Joins the chunks with 0.45 s gaps and encodes the output (MP3 64 kbps mono is plenty for speech).

## Raw API (if you must call it yourself)

```bash
curl -s "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-tts:generateContent" \
  -H "x-goog-api-key: $GEMINI_API_KEY" -H "Content-Type: application/json" -d '{
  "contents": [{"parts": [{"text": "# AUDIO PROFILE: Narrator\n### DIRECTOR'"'"'S NOTES\nStyle: calm, clear. Read the transcript once.\n#### TRANSCRIPT\nHello there."}]}],
  "generationConfig": {"responseModalities": ["AUDIO"],
    "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}}}}'
```

- Audio is in `candidates[0].content.parts[0].inlineData` (`data` is base64, plus `mimeType`). Current models return a **WAV with a RIFF header** (`audio/wav`, 24 kHz, 16-bit, mono). Older or other models return **raw PCM** (`audio/L16;…rate=24000`), which you must wrap in a WAV header yourself. Check for the `RIFF` magic bytes; don't assume either.
- **Two speakers on Gemini 3.x:** send one text part per turn, each tagged: `{"text": "...", "speechMetadata": {"speaker": "Alex"}}`. Add `"speechConfig": {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [{"speaker": "Alex", "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}}, ...]}}`. Untagged parts return HTTP 400 "must specify speech_metadata.speaker". `systemInstruction` returns 400 too, so you can't pass a style note. The 2.5 preview models take the classic single prompt `"TTS the following conversation between Alex and Sam:\nAlex: …"`. The script tries the 3.x form and falls back to the classic one. Maximum 2 speakers.
- Send the key in the `x-goog-api-key` header, never in a `?key=` URL, and never echo it.

## Limits and quotas (verified Dec 2026)

| Thing | Value |
|---|---|
| Input / output per call | 8,192 text tokens / 16,384 audio tokens (~25 audio tokens/sec, so ~11 min max) |
| Latency | ~35–50 s per 450-word chunk |
| Rate limit (Tier 1) | **10 requests/min per model**. A 429 response says "Please retry in Ns"; the script waits that long. Keep `--workers` ≤ 4; regenerations count against the limit too. |
| Daily limit (Tier 1) | **100 requests/day per model** (one request = one ≤450-word chunk, retries included), so ~45k words/day, or about 2 long audiobooks with retries. Resets at midnight Pacific. The 429 names the `..._per_day` metric with a "retry in 15h…" delay; the script exits at once (code 2) instead of retrying. **Each model has its own quota**: `-m gemini-3.8-flash-lite-tts` still works when the default is exhausted (verified). Usage: https://ai.dev/rate-limit |
| Inline audio for `--check` | ~20 MB request limit, so transcribe per chunk (~3 min WAV), not the whole file |

Models seen: `gemini-3.8-flash-tts` (default, best), `gemini-3.8-flash-lite-tts`, `gemini-3.1-flash-tts-preview`, `gemini-2.5-{flash,pro}-preview-tts`. Run `--list-models` and don't trust remembered names.

## Voices

All 30 work on `gemini-3.8-flash-tts`. Gender is as perceived by listening checks (Dec 2026); the word is Google's own description of the voice's character. `--voices` prints this table.

| Male | | Female | |
|---|---|---|---|
| **Charon** | informative (default) | **Kore** | firm |
| **Iapetus** | clear | **Erinome** | clear |
| **Sadaltager** | knowledgeable | Despina | smooth |
| Schedar | even | Gacrux | mature |
| Rasalgethi | informative | Sulafat | warm |
| Orus | firm | Vindemiatrix | gentle |
| Alnilam | firm | Achernar | soft |
| Algieba | smooth | Aoede | breezy |
| Umbriel | easy-going | Callirrhoe | easy-going |
| Achird | friendly | Pulcherrima | forward |
| Zubenelgenubi | casual | Zephyr | bright |
| Algenib | gravelly | Autonoe | bright |
| Enceladus | breathy | Laomedeia | upbeat |
| Puck | upbeat | Leda | youthful |
| Fenrir | excitable | | |
| Sadachbia | lively | | |

The **bold** voices are good narrators. For two hosts, pair a male and a female voice (e.g. Charon + Kore) so listeners can tell who is talking.

## Gotchas (learned the hard way)

1. **Double reading.** A prompt like "Read the transcript below aloud… Do not read these instructions" made the model read the whole text **twice** (2× duration, half the wpm). Use the director's-notes layout. The pace guard catches this anyway.
2. **Write for the ear before calling TTS.** Spell awkward tokens as you want them heard: `MCP` → "M C P", `arXiv` → "archive", `AGENTS.md` → "agents dot M D", `kubectl` → "kube control". Write numbers in words where precision matters. Keep a substitution map rather than editing the visible transcript.
3. **Don't judge by file size or exit code alone.** Check duration against word count (pace) and, for anything long, transcribe back (`--check`). You cannot listen; this is your ears.
4. **User pace preference.** If the user states one (e.g. 160–170 wpm), pass `--wpm`. A player's speed control is a complement, not a substitute.
5. **Budget requests before big runs.** A 30-minute narration is ~11 chunks; checks use a different model (`gemini-3.8-flash`). Re-generating everything "just to be safe" can burn the 100/day TTS quota; regenerate only the chunks that failed.
6. **Large jobs:** for documents and audiobooks (chapters, ear-rewrite, player page, serving), use the `doc-to-audiobook` skill, which builds on this one.

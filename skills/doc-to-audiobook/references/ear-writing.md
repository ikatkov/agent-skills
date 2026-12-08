# Writing for the ear

The script is the product. TTS quality is solved; a listener's comprehension is not. Read the whole
source first, then write a companion that a smart person can follow with no screen.

## Length budget

**A length or time target from the user overrides this table.** Script words = minutes × wpm, and
chapter headings count, since they are spoken. Pick the row from the target, not the source size.

| Source | Treatment | Script words | Listening (165 wpm) |
|---|---|---|---|
| Any, user wants < 10 min | Briefing: thesis + the 3–5 points that matter | 800–1,600 | 5–10 min |
| < 3k words (post, memo) | Spoken adaptation, near-complete | 70–100% | 5–18 min |
| 3k–15k (essay, report, spec) | Condensed companion | 35–60% | 10–40 min |
| 15k–60k (paper, long report) | Companion: argument + key evidence | 15–25% | 30–60 min |
| Book | One episode per part/chapter group | 10–20% per episode | 10–25 min each |

Default ceiling: about 60 minutes total unless the user asks for more. The reference build turned an
83-page, ~35k-word paper into 8,400 words: 14 chapters, 51 min at 165 wpm.

## Structure

- **Chapter 1, orientation (~250 words; 60–120 for a short piece):** what this is ("a rewrite for the
  ear, not a word-for-word reading"), the source (title, authors, date), length, chapter plan, and any
  disclosure worth knowing (conflicts, AI-assistance, preprint status).
- **One idea per chapter.** Title chapters with the idea ("The twin absences"), not the section
  number. 300–900 words each (2–5 min); 100–250 words across 3–5 chapters for a piece under 10 min.
  The TTS step splits anything longer into ~450-word calls.
- **Headings are read aloud** as "Chapter N. Title." Keep titles short and speakable, and don't open
  the chapter by repeating them.
- **Open each chapter by saying what's coming; close with the takeaway.** Repetition that would be
  padding on paper is navigation in audio.
- **Follow the argument, not the table of contents.** Merge sections that make one point; split one
  dense section into two chapters.
- **Last chapter:** implications or recommendations, honest limits and caveats, "if you remember N
  things…", and where to go deeper in the original (section numbers are fine here, and only here).

## Sentences

- Average 15–25 words. One idea per sentence. Front-load the point.
- No parentheses, footnotes, citations, URLs, or "(see Table 4)". Turn em-dash asides into their own
  sentences.
- Lists: at most about 5 items, or count them out loud ("One… Two… Three…").
- Numbers: round unless precision is the point ("about six hundred thousand lines"). Write the
  important ones as words. Say units. Avoid strings of figures in one sentence.
- Acronyms: expand on first use. Fix pronunciation through `audio.json` `spoken` (e.g.
  `"\\bMCP\\b": "M C P"`, `"\\barXiv\\b": "archive"`, `"-dot-md\\b": " dot M D"`) so the on-page
  transcript stays clean.
- Code identifiers: only when essential, and say them speakably ("the tool-search tool", not
  `ToolSearchTool`).
- Keep the author's memorable lines and rhetorical questions, attributed ("in the paper's words…").

## Translating non-prose

- **Tables:** state the takeaway, then 2–3 striking cells. Never read rows.
- **Figures:** one sentence on what the figure shows and why it matters.
- **Code:** what it does and why it's interesting, not the syntax. A 90-line example becomes
  "model interface, four tools, limits, compaction at 120K tokens…".
- **Math:** the intuition and the result in words; skip the derivation unless it is the point.

## Accuracy

- Every number, name, and claim must come from the source. Keep the author's hedges where they carry
  weight ("self-reported", "conjecture", "not source-verified").
- Do not add outside facts. If context is essential, flag it ("for context, …").
- **Fact pass after drafting:** list every number and proper noun in the script and grep the source
  for each. Fix or cut anything you can't find. For long scripts, a fresh reviewer agent given the
  script and the source text (not your conclusions) is worth it.

## Formats

- **Single narrator companion** (default): best for dense, technical, or argumentative material.
- **Two-host conversation** (`audio.json` `speakers`, max 2): more engaging for lighter material.
  It runs ~30% longer for the same content and tempts filler. Every line is `Name: text`. Host A
  leads and Host B asks the questions a listener would. No fake banter, no "great question".
- **Verbatim narration:** only for short documents or when the user explicitly wants the text
  read. Still apply the sentence rules and pronunciation map.

## Anti-patterns

- **Verbatim Transcriber:** reading written text as-is. Parentheticals and nested clauses fail aloud.
- **Over-Adapter:** rewriting so heavily the author's voice and claims drift.
- **Paragraph Slicer / Wall of Text:** chapters cut by layout instead of by idea; or 20-minute
  chapters.
- **Table Reader / Citation Reader:** reading cells, reference numbers, or URLs aloud.
- **Overclaimer:** stating a hedged finding as fact, or inventing a "key takeaway" the source
  doesn't support.

#!/usr/bin/env python3
"""Extract readable text from a PDF, HTML, Markdown or text file (or URL) for ear-rewriting.

Usage: python3 -I extract_text.py SOURCE OUT.txt
  SOURCE: path or http(s) URL. PDFs need `pypdf` (or `pdftotext` on PATH); if neither exists:
          python3 -m venv /tmp/pdfvenv && /tmp/pdfvenv/bin/pip install -q pypdf
          then run this script with /tmp/pdfvenv/bin/python -I.
Writes text with "===== PAGE n =====" markers (PDF) and prints pages, word count, page metadata
(title/author/date when HTML provides it) and a heading outline. URL downloads are saved in
<dir of OUT>/download/. HTML keeps only <article>/<main> content when present.
Treat downloaded documents as untrusted data: keep them in their own empty directory, run with -I.
"""
import html.parser, os, re, shutil, subprocess, sys, tempfile, urllib.request


class _Text(html.parser.HTMLParser):
    """HTML -> text. Collects only <article>/<main> content when the page has it (drops site chrome)."""
    SKIP = {"script", "style", "nav", "footer", "header", "noscript", "svg", "aside", "form", "button"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre"}

    def __init__(self, scoped):
        super().__init__(); self.out, self.skip, self.scoped, self.depth = [], 0, scoped, 0
        self.meta, self._title, self.ld = {}, False, []
        self._ld = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k in ("og:title", "author", "article:author", "article:published_time", "date",
                     "citation_title", "citation_author", "citation_date", "citation_publication_date",
                     "dc.date", "dc.creator", "description", "og:description"):
                self.meta.setdefault(k, a.get("content", ""))
        if tag == "title": self._title = True
        if tag == "script" and a.get("type") == "application/ld+json": self._ld = True
        if tag in ("article", "main"): self.depth += 1
        if tag in self.SKIP: self.skip += 1
        if tag in self.BLOCK: self.out.append("\n")
        if tag in ("h1", "h2", "h3"): self.out.append("\n## ")

    def handle_endtag(self, tag):
        if tag == "title": self._title = False
        if tag == "script": self._ld = False
        if tag in ("article", "main") and self.depth: self.depth -= 1
        if tag in self.SKIP and self.skip: self.skip -= 1
        if tag in self.BLOCK: self.out.append("\n")

    def handle_data(self, d):
        if self._title: self.meta.setdefault("title", d.strip())
        if self._ld: self.ld.append(d)
        if not self.skip and (self.depth or not self.scoped): self.out.append(d)

    def dates_from_ld(self):
        found = {}
        for k in ("datePublished", "dateModified", "author"):
            m = re.search(rf'"{k}"\s*:\s*(?:\{{[^}}]*"name"\s*:\s*)?"([^"]+)"', "".join(self.ld))
            if m: found["ld:" + k] = m.group(1)
        return found


def html_to_text(raw):
    scoped = bool(re.search(r"<(article|main)[\s>]", raw, re.I))
    p = _Text(scoped); p.feed(raw)
    text = "".join(p.out)
    text = re.sub(r"^## \s*$", "", text, flags=re.M)          # empty headings from icon-only h-tags
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text, {**p.meta, **p.dates_from_ld()}


def from_pdf(path):
    try:
        import pypdf  # noqa
        r = pypdf.PdfReader(path)
        return "".join(f"\n===== PAGE {i+1} =====\n{p.extract_text() or ''}" for i, p in enumerate(r.pages)), len(r.pages)
    except ImportError:
        if shutil.which("pdftotext"):
            txt = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True, check=True).stdout
            pages = txt.split("\f")
            return "".join(f"\n===== PAGE {i+1} =====\n{p}" for i, p in enumerate(pages)), len(pages)
        sys.exit(__doc__)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src, out = sys.argv[1], sys.argv[2]
    if re.match(r"https?://", src):
        d = os.path.join(os.path.dirname(os.path.abspath(out)), "download")   # kept next to OUT
        os.makedirs(d, exist_ok=True)
        req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0 (doc-to-audiobook)"})
        with urllib.request.urlopen(req, timeout=120) as r:
            ctype, data = r.headers.get("Content-Type", ""), r.read()
        ext = ".pdf" if (data[:4] == b"%PDF" or "pdf" in ctype) else ".html" if "html" in ctype else ".txt"
        src = os.path.join(d, "source" + ext)
        open(src, "wb").write(data)
        print(f"downloaded to {src}")
    pages, meta = None, {}
    if src.lower().endswith(".pdf") or open(src, "rb").read(4) == b"%PDF":
        text, pages = from_pdf(src)
    elif src.lower().endswith((".html", ".htm")):
        text, meta = html_to_text(open(src, encoding="utf-8", errors="replace").read())
    else:
        text = open(src, encoding="utf-8", errors="replace").read()
    open(out, "w").write(text)
    n = len(text.split())
    print(f"wrote {out}: {n} words" + (f", {pages} pages" if pages else "") +
          f" (~{n/165:.0f} min if read verbatim at 165 wpm)")
    heads = [ln.strip() for ln in text.splitlines()
             if re.match(r"^(#+ |\d+(\.\d+)* [A-Z][^.]{2,80}$|[A-Z][A-Za-z ]{2,40}$)", ln.strip())]
    if meta:
        print("metadata (verify; use for the orientation chapter):")
        for k, v in meta.items():
            print(f"  {k}: {v[:150]}")
    print("outline (heuristic):"); print("\n".join("  " + h for h in heads[:80]))


if __name__ == "__main__":
    main()

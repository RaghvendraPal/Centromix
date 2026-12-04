#!/usr/bin/env python3
"""Draw the diagrams of the "How it works" page as static SVG files. Run it only when a diagram changes (the page itself is static):

    python3 scripts/render_diagrams.py            # every frontend/content/diagrams/*.mmd -> frontend/static/diagrams/*.svg
    python3 scripts/render_diagrams.py 20 21      # only the diagrams whose file name starts with these numbers

Needs Google Chrome (headless) and a Mermaid build (mermaid.min.js, MIT). Set MERMAID_JS to its path, or it is looked up in
node_modules / the npx cache. Nothing is downloaded and nothing runs when the app runs: the app only shows the finished SVG files.
The SVGs use plain SVG text (no foreignObject), so they look the same in every browser."""
import glob
import html
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC, OUT = ROOT / "frontend/content/diagrams", ROOT / "frontend/static/diagrams"
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body><pre id="out"></pre>
<script src="file://%(lib)s"></script>
<script>
const DIAGRAMS = %(diagrams)s;
(async () => {
  mermaid.initialize({ startOnLoad: false, securityLevel: "loose", theme: "base", htmlLabels: false,
    fontFamily: "Helvetica, Arial, sans-serif",
    themeVariables: { primaryColor: "#E8F0FB", primaryBorderColor: "#0B3D91", primaryTextColor: "#14233A", lineColor: "#5B6B7F",
      secondaryColor: "#F6F8FC", tertiaryColor: "#FFFFFF", noteBkgColor: "#FFF8E6", noteBorderColor: "#E0B84F", fontSize: "15px" },
    flowchart: { htmlLabels: false, useMaxWidth: false, curve: "basis", nodeSpacing: 40, rankSpacing: 50 },
    sequence: { useMaxWidth: false, mirrorActors: false, wrap: false, width: 160, noteMargin: 12, messageMargin: 36 },
    class: { htmlLabels: false, useMaxWidth: false }, er: { useMaxWidth: false }, state: { useMaxWidth: false } });
  const out = {};
  for (const [name, code] of Object.entries(DIAGRAMS)) {
    try { out[name] = (await mermaid.render("d" + name.replace(/\\W/g, "_"), code)).svg; }
    catch (e) { out[name] = "ERROR: " + (e && e.message ? e.message : e); }
  }
  document.getElementById("out").textContent = JSON.stringify(out);
})();
</script></body></html>"""


def find_mermaid() -> str:
    if os.environ.get("MERMAID_JS"):
        return os.environ["MERMAID_JS"]
    for pattern in (str(ROOT / "node_modules/mermaid/dist/mermaid.min.js"), os.path.expanduser("~/.npm/_npx/*/node_modules/mermaid/dist/mermaid.min.js"),
                    "/usr/local/lib/node_modules/mermaid/dist/mermaid.min.js"):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    sys.exit("Mermaid was not found: set MERMAID_JS=/path/to/mermaid.min.js")


def finish(svg: str) -> str:
    """Give the SVG a fixed size from its viewBox (so an <img> shows it at its natural size) and make it standalone."""
    m = re.search(r'viewBox="([\d.\-]+) ([\d.\-]+) ([\d.\-]+) ([\d.\-]+)"', svg)
    w, h = (round(float(m.group(3))), round(float(m.group(4)))) if m else (1000, 600)
    svg = re.sub(r'(<svg[^>]*?)\swidth="[^"]*"', r"\1", svg, count=1)
    svg = re.sub(r'(<svg[^>]*?)\sheight="[^"]*"', r"\1", svg, count=1)
    svg = re.sub(r'(<svg[^>]*?)\sstyle="[^"]*"', r"\1", svg, count=1)
    svg = svg.replace("<svg ", f'<svg width="{w}" height="{h}" ', 1)
    if 'xmlns:xlink' not in svg.split(">", 1)[0]:
        svg = svg.replace("<svg ", '<svg xmlns:xlink="http://www.w3.org/1999/xlink" ', 1)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + svg


def main() -> int:
    want = sys.argv[1:]
    files = [f for f in sorted(SRC.glob("*.mmd")) if not want or any(f.name.startswith(w) for w in want)]
    if not files:
        sys.exit("no diagram sources match")
    if not Path(CHROME).exists():
        sys.exit(f"Chrome not found at {CHROME} (set CHROME=...)")
    diagrams = {f.stem: f.read_text() for f in files}
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "render.html"
        page.write_text(PAGE % {"lib": find_mermaid(), "diagrams": json.dumps(diagrams)})
        dom = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", "--allow-file-access-from-files", "--virtual-time-budget=90000",
                              f"--user-data-dir={tmp}/profile", "--dump-dom", f"file://{page}"], capture_output=True, text=True, timeout=180).stdout
    m = re.search(r'<pre id="out">(.*?)</pre>', dom, re.S)
    if not m or not m.group(1).strip():
        sys.exit("Chrome produced no output (is another Chrome using the profile? try again)")
    results = json.loads(html.unescape(m.group(1)))
    OUT.mkdir(parents=True, exist_ok=True)
    failed = 0
    for name, svg in results.items():
        if svg.startswith("ERROR:"):
            print(f"  FAILED  {name}: {svg[:200]}")
            failed += 1
            continue
        (OUT / f"{name}.svg").write_text(finish(svg))
        print(f"  ok      {name}.svg  ({len(svg) // 1024} KB)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

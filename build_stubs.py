#!/usr/bin/env python3
"""
build_stubs.py - build the GitHub Pages output for trifractal_labs.

Copies the site into an output folder (default: _site) and adds, for every
feature tile in oiria.html, a static stub page at oiria/<id>/index.html with
its own title, description, Open Graph and Twitter Card tags, plus a
sitemap.xml. Browsers with JavaScript jump from a stub straight to
oiria.html#<id>, which opens that tile's expanded sub-page. Crawlers and
link-preview bots (Discord, X, ...) read the stub's metadata and content.

Nothing generated here is committed: the GitHub Actions workflow runs this
on every push to main and deploys the output folder.

Usage:
  python3 build_stubs.py [--out _site] [--base-url https://trifractallabs.github.io] [--check]

Python 3 standard library only. JavaScript is parsed, never executed.
"""

import argparse
import html
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))
SOURCE_PAGE = "oiria.html"
TILES_VAR = "FEATURE_TILES"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REQUIRED_FIELDS = ("id", "title")
KNOWN_STATUS = ("done", "wip", "planned")

SITE_NAME = "trifractal_labs"
OG_IMAGE = "assets/logo/oiria-logo-b-v2.png"  # PNG: reliable in Discord/X previews
THEME_COLOR = "#7a00e6"

BT = chr(96)  # backtick

# names never copied into the output
EXCLUDE_NAMES = {"_site", "build_stubs.py", "__pycache__", "node_modules"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", "~", ".bak", ".swp", ".orig", ".tmp")


class BuildError(Exception):
    pass


# ---------------------------------------------------------------------------
# Small parser for a JavaScript array/object literal (no execution).
# Supports: // and /* */ comments, 'single' and "double" strings, template
# literals with escapes, numbers, true/false/null, unquoted or quoted keys,
# trailing commas, nested arrays and objects.
# ---------------------------------------------------------------------------

class JSLiteralParser:
    def __init__(self, text, offset=0):
        self.s = text
        self.i = offset

    def error(self, msg):
        line = self.s.count("\n", 0, self.i) + 1
        col = self.i - (self.s.rfind("\n", 0, self.i) + 1) + 1
        raise BuildError("%s in %s (line %d, column %d)" % (msg, SOURCE_PAGE, line, col))

    def skip(self):
        s, n = self.s, len(self.s)
        while self.i < n:
            c = s[self.i]
            if c in " \t\r\n\f\v\u00a0\ufeff":
                self.i += 1
            elif s.startswith("//", self.i):
                j = s.find("\n", self.i)
                self.i = n if j < 0 else j + 1
            elif s.startswith("/*", self.i):
                j = s.find("*/", self.i + 2)
                if j < 0:
                    self.error("unterminated block comment")
                self.i = j + 2
            else:
                return

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else ""

    def parse_value(self):
        self.skip()
        c = self.peek()
        if c == "":
            self.error("unexpected end of input")
        if c == "[":
            return self.parse_array()
        if c == "{":
            return self.parse_object()
        if c in "'\"":
            return self.parse_string(c)
        if c == BT:
            return self.parse_template()
        m = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?").match(self.s, self.i)
        if m:
            self.i = m.end()
            txt = m.group(0)
            return float(txt) if any(ch in txt for ch in ".eE") else int(txt)
        for word, val in (("true", True), ("false", False), ("null", None), ("undefined", None)):
            nxt = self.s[self.i + len(word):self.i + len(word) + 1]
            if self.s.startswith(word, self.i) and not re.match(r"[\w$]", nxt or " "):
                self.i += len(word)
                return val
        self.error("unexpected character %r" % c)

    def parse_array(self):
        self.i += 1  # [
        out = []
        while True:
            self.skip()
            if self.peek() == "]":
                self.i += 1
                return out
            if self.peek() == "":
                self.error("unterminated array")
            out.append(self.parse_value())
            self.skip()
            if self.peek() == ",":
                self.i += 1
            elif self.peek() == "]":
                self.i += 1
                return out
            else:
                self.error("expected ',' or ']' in array")

    def parse_object(self):
        self.i += 1  # {
        out = {}
        while True:
            self.skip()
            if self.peek() == "}":
                self.i += 1
                return out
            if self.peek() == "":
                self.error("unterminated object")
            key = self.parse_key()
            self.skip()
            if self.peek() != ":":
                self.error("expected ':' after key %r" % key)
            self.i += 1
            if key in out:
                raise BuildError("duplicate key %r in tile object" % key)
            out[key] = self.parse_value()
            self.skip()
            if self.peek() == ",":
                self.i += 1
            elif self.peek() == "}":
                self.i += 1
                return out
            else:
                self.error("expected ',' or '}' in object")

    def parse_key(self):
        c = self.peek()
        if c in "'\"":
            return self.parse_string(c)
        m = re.compile(r"[A-Za-z_$][\w$]*").match(self.s, self.i)
        if not m:
            self.error("expected object key")
        self.i = m.end()
        return m.group(0)

    def read_escape(self):
        # self.i points at the backslash
        s = self.s
        self.i += 1
        if self.i >= len(s):
            self.error("unterminated escape")
        c = s[self.i]
        self.i += 1
        if c == "\n":
            return ""  # line continuation
        if c == "\r":
            if self.peek() == "\n":
                self.i += 1
            return ""
        simple = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v"}
        if c in simple:
            return simple[c]
        if c == "0" and not self.peek().isdigit():
            return "\0"
        if c == "x":
            h = s[self.i:self.i + 2]
            if not re.fullmatch(r"[0-9a-fA-F]{2}", h):
                self.error("bad \\x escape")
            self.i += 2
            return chr(int(h, 16))
        if c == "u":
            if self.peek() == "{":
                j = s.find("}", self.i)
                if j < 0 or not re.fullmatch(r"[0-9a-fA-F]{1,6}", s[self.i + 1:j]):
                    self.error("bad \\u{} escape")
                h = s[self.i + 1:j]
                self.i = j + 1
                return chr(int(h, 16))
            h = s[self.i:self.i + 4]
            if not re.fullmatch(r"[0-9a-fA-F]{4}", h):
                self.error("bad \\u escape")
            self.i += 4
            code = int(h, 16)
            if 0xD800 <= code <= 0xDBFF and s.startswith("\\u", self.i):
                h2 = s[self.i + 2:self.i + 6]
                if re.fullmatch(r"[0-9a-fA-F]{4}", h2) and 0xDC00 <= int(h2, 16) <= 0xDFFF:
                    self.i += 6
                    return chr(0x10000 + ((code - 0xD800) << 10) + (int(h2, 16) - 0xDC00))
            return chr(code)
        # backslash, backtick, quotes, slash and any other escaped character: the character itself
        return c

    def parse_string(self, q):
        self.i += 1
        out = []
        while True:
            if self.i >= len(self.s):
                self.error("unterminated string")
            c = self.s[self.i]
            if c == q:
                self.i += 1
                return "".join(out)
            if c == "\\":
                out.append(self.read_escape())
                continue
            if c in "\r\n":
                self.error("newline in string")
            out.append(c)
            self.i += 1

    def parse_template(self):
        self.i += 1
        out = []
        while True:
            if self.i >= len(self.s):
                self.error("unterminated template literal")
            c = self.s[self.i]
            if c == BT:
                self.i += 1
                return "".join(out)
            if c == "\\":
                out.append(self.read_escape())
                continue
            if self.s.startswith("${", self.i):
                self.error("template literal interpolation ${...} is not supported")
            if c == "\r":  # JS normalizes line endings in template literals
                if self.s.startswith("\r\n", self.i):
                    self.i += 1
                out.append("\n")
                self.i += 1
                continue
            out.append(c)
            self.i += 1


def extract_tiles(page_html):
    decls = list(re.finditer(r"\b(?:const|let|var)\s+" + TILES_VAR + r"\s*=\s*", page_html))
    if not decls:
        raise BuildError("could not find '%s = [...]' in %s" % (TILES_VAR, SOURCE_PAGE))
    if len(decls) > 1:
        raise BuildError("found %d '%s =' declarations in %s; expected 1" % (len(decls), TILES_VAR, SOURCE_PAGE))
    p = JSLiteralParser(page_html, decls[0].end())
    p.skip()
    if p.peek() != "[":
        p.error("%s is not an array" % TILES_VAR)
    return p.parse_array()


def validate_tiles(tiles):
    if not isinstance(tiles, list) or not tiles:
        raise BuildError("0 tiles parsed from %s" % TILES_VAR)
    seen = set()
    clean = []
    for n, t in enumerate(tiles, 1):
        if not isinstance(t, dict):
            raise BuildError("tile #%d is not an object" % n)
        for f in REQUIRED_FIELDS:
            if not isinstance(t.get(f), str) or not t.get(f).strip():
                raise BuildError("tile #%d is missing required field '%s'" % (n, f))
        tid = t["id"]
        if not ID_RE.match(tid):
            raise BuildError("tile #%d (%s) has unsafe id %r: must match %s" % (n, t["title"], tid, ID_RE.pattern))
        if tid in seen:
            raise BuildError("duplicate tile id %r" % tid)
        seen.add(tid)
        status = t.get("status") or "wip"
        if not isinstance(status, str):
            raise BuildError("tile %r: status must be a string" % tid)
        for f in ("tag", "summary", "details", "link", "media", "content"):
            if t.get(f) is not None and not isinstance(t.get(f), str):
                raise BuildError("tile %r: field '%s' must be a string" % (tid, f))
        clean.append({
            "id": tid,
            "title": t["title"].strip(),
            "status": status if status in KNOWN_STATUS else "wip",
            "tag": (t.get("tag") or "").strip(),
            "summary": (t.get("summary") or "").strip(),
            "details": (t.get("details") or "").strip(),
            "link": (t.get("link") or "").strip(),
            "media": (t.get("media") or "").strip(),
            "content": t.get("content") or "",
        })
    return clean


# ---------------------------------------------------------------------------
# Markdown -> HTML (same subset as oiria.html). HTML is escaped first.
# ---------------------------------------------------------------------------

def esc(s):
    return html.escape(str(s), quote=True)


def safe_url(u):
    u = u.strip()
    return u if re.match(r"^(https?://|\./|/(?!/)|#|\.\./)", u, re.I) else None


def rebase_relative(u, prefix):
    """Relative ./ links in oiria.html are relative to the site root; stubs live two levels down."""
    if u.startswith("./"):
        return prefix + u[2:]
    return u


def inline_md(s, prefix):
    codes = []

    def stash(m):
        codes.append(m.group(1))
        return "\x00%d\x00" % (len(codes) - 1)

    s = re.sub(BT + r"([^" + BT + r"]+)" + BT, stash, s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)

    def link(m):
        label, url = m.group(1), m.group(2)
        href = safe_url(url.replace("&amp;", "&"))
        if not href:
            return label
        href = rebase_relative(href, prefix)
        ext = ' target="_blank" rel="noopener"' if re.match(r"^https?://", href, re.I) else ""
        return '<a href="%s"%s>%s</a>' % (esc(href), ext, label)

    s = re.sub(r"\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)", link, s)
    return re.sub(r"\x00(\d+)\x00", lambda m: "<code>%s</code>" % codes[int(m.group(1))], s)


def render_markdown(src, prefix="../../"):
    fence_re = re.compile(r"^\s*" + BT * 3)
    fence_lang_re = re.compile(r"^\s*" + BT * 3 + r"\s*([\w+-]*)")
    lines = esc(str(src or "").replace("\r", "")).split("\n")
    out, para, lst, code, lang = [], [], [], None, ""

    def flush_para():
        if para:
            out.append("<p>" + inline_md(" ".join(para), prefix) + "</p>")
            para.clear()

    def flush_list():
        if lst:
            out.append("<ul>" + "".join("<li>" + inline_md(li, prefix) + "</li>" for li in lst) + "</ul>")
            lst.clear()

    for raw in lines:
        line = raw.rstrip()
        if code is not None:
            if fence_re.match(line):
                attr = ' data-lang="%s"' % lang if lang else ""
                out.append("<pre%s><code>%s</code></pre>" % (attr, "\n".join(code)))
                code = None
            else:
                code.append(raw)
            continue
        fence = fence_lang_re.match(line)
        if fence:
            flush_para(); flush_list()
            code, lang = [], fence.group(1) or ""
            continue
        if not line.strip():
            flush_para(); flush_list()
            continue
        m = re.match(r"^###\s+(.*)", line)
        if m:
            flush_para(); flush_list(); out.append("<h3>" + inline_md(m.group(1), prefix) + "</h3>"); continue
        m = re.match(r"^##\s+(.*)", line)
        if m:
            flush_para(); flush_list(); out.append("<h2>" + inline_md(m.group(1), prefix) + "</h2>"); continue
        m = re.match(r"^\s*[-*]\s+(.*)", line)
        if m:
            flush_para(); lst.append(m.group(1)); continue
        flush_list()
        para.append(line.strip())
    if code is not None:
        out.append("<pre><code>%s</code></pre>" % "\n".join(code))
    flush_para(); flush_list()
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

STUB_CSS = """
:root { --purple:#7a00e6; --red:#e01b24; --ice:#eef4ff; --black:#08080c; --purple-soft:#b47cff; --red-soft:#ff5a61; --dim:rgba(238,244,255,.62); }
* { box-sizing: border-box; }
html { background: var(--black); }
body { margin:0; min-height:100vh; background:
  linear-gradient(rgba(122,0,230,.05) 1px, transparent 1px) 0 0 / 32px 32px,
  linear-gradient(90deg, rgba(122,0,230,.05) 1px, transparent 1px) 0 0 / 32px 32px, var(--black);
  color: var(--ice); font-family: 'Rajdhani','Segoe UI',system-ui,sans-serif; font-size:18px;
  display:flex; flex-direction:column; align-items:center; padding:28px 16px 56px; overflow-x:hidden; }
a { color: var(--ice); text-decoration: underline; text-decoration-color: var(--red); text-underline-offset: 3px; }
a:hover { color: var(--red-soft); }
:focus-visible { outline: 2px solid var(--red); outline-offset: 2px; }
.panel { position:relative; width:100%; max-width:780px; background:rgba(8,8,12,.95); border:1px solid var(--purple); box-shadow:8px 8px 0 0 var(--red); }
.inner-wrap { position:relative; clip-path: polygon(0 0, calc(100% - 22px) 0, 100% 22px, 100% 100%, 22px 100%, 0 calc(100% - 22px)); }
.inner-wrap::after { content:''; position:absolute; top:0; right:0; width:22px; height:22px;
  background: linear-gradient(45deg, transparent calc(50% - 1px), var(--red) calc(50% - 1px) calc(50% + 1px), transparent calc(50% + 1px)); pointer-events:none; }
.corner { position:absolute; width:12px; height:12px; pointer-events:none; z-index:3; }
.corner.tl { top:0; left:0; border-top:3px solid var(--red); border-left:3px solid var(--red); }
.corner.bl { bottom:0; left:0; border-bottom:3px solid var(--ice); border-left:3px solid var(--ice); }
.corner.br { bottom:0; right:0; border-bottom:3px solid var(--red); border-right:3px solid var(--red); }
.chrome, .foot { display:flex; justify-content:space-between; align-items:center; gap:12px; font-family:'JetBrains Mono',ui-monospace,Menlo,Consolas,monospace;
  font-size:11px; letter-spacing:.14em; text-transform:uppercase; color:var(--dim); }
.chrome { padding:7px 28px; border-bottom:1px solid var(--purple); background:rgba(122,0,230,.14); }
.chrome a { text-decoration:none; color:var(--ice); font-weight:600; }
.chrome a b { color: var(--red-soft); }
.chrome .back { color: var(--dim); font-weight:400; }
.body { padding:22px 28px 24px; }
.meta { display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:10px; }
.cat { font-family:'JetBrains Mono',ui-monospace,Menlo,Consolas,monospace; font-size:11px; letter-spacing:.16em; text-transform:uppercase; color:var(--dim); }
.st { display:inline-block; padding:0 6px; border:1px solid; font-family:'JetBrains Mono',ui-monospace,Menlo,Consolas,monospace; font-size:10.5px; font-weight:600; letter-spacing:.12em; line-height:1.7; white-space:nowrap; }
.st::before { content:'// '; }
.st-done { border-color:rgba(238,244,255,.55); color:var(--ice); background:rgba(238,244,255,.08); }
.st-wip { border-color:var(--purple); color:var(--purple-soft); background:rgba(122,0,230,.16); }
.st-planned { border-color:var(--red); color:var(--red-soft); background:rgba(224,27,36,.14); }
h1 { margin:0 0 14px; font-family:'Orbitron','Rajdhani',sans-serif; font-weight:700; font-size:clamp(20px, 3.2vw, 28px); line-height:1.2; letter-spacing:.04em; text-shadow:2px 2px 0 var(--purple); }
.media { margin:0 0 16px; border:1px solid rgba(238,244,255,.25); background:#000; }
.media img { display:block; width:100%; height:auto; }
.lead { margin:0 0 6px; padding:0 0 0 14px; border-left:2px solid rgba(122,0,230,.8); font-size:19px; font-weight:500; line-height:1.4; color:rgba(238,244,255,.95); }
.sub { margin:0 0 6px 16px; font-size:16px; line-height:1.35; color:var(--dim); }
.md { font-size:17.5px; font-weight:500; line-height:1.45; color:rgba(238,244,255,.9); }
.md h2 { margin:20px 0 8px; font-family:'Orbitron','Rajdhani',sans-serif; font-weight:700; font-size:13px; letter-spacing:.18em; text-transform:uppercase; display:flex; align-items:center; gap:10px; }
.md h2::before { content:'//'; color:var(--red-soft); font-family:'JetBrains Mono',ui-monospace,monospace; font-weight:400; }
.md h2::after { content:''; flex:1 1 0; height:1px; background:rgba(122,0,230,.7); }
.md h3 { margin:16px 0 6px; font-family:'JetBrains Mono',ui-monospace,monospace; font-weight:600; font-size:13px; letter-spacing:.08em; color:var(--purple-soft); }
.md p { margin:0 0 10px; }
.md ul { margin:0 0 10px; padding-left:0; list-style:none; }
.md li { position:relative; padding-left:18px; margin:0 0 4px; }
.md li::before { content:''; position:absolute; left:2px; top:.55em; width:6px; height:6px; background:var(--red); }
code { font-family:'JetBrains Mono',ui-monospace,Menlo,Consolas,monospace; font-size:.84em; color:var(--purple-soft); background:rgba(122,0,230,.12); padding:0 4px; }
pre { margin:0 0 12px; padding:10px 12px; overflow-x:auto; background:rgba(0,0,0,.45); border:1px solid rgba(122,0,230,.55); border-left:3px solid var(--purple); }
pre code { display:block; padding:0; background:none; color:var(--ice); font-size:13px; line-height:1.5; white-space:pre; }
pre[data-lang]::before { content:attr(data-lang); display:block; margin-bottom:6px; font-family:'JetBrains Mono',ui-monospace,monospace; font-size:10px; letter-spacing:.14em; text-transform:uppercase; color:var(--dim); }
strong { color:var(--ice); font-weight:700; }
.actions { display:flex; flex-wrap:wrap; gap:10px; margin-top:18px; padding-top:14px; border-top:1px solid rgba(122,0,230,.45); }
.btn { display:flex; flex-direction:column; gap:2px; min-width:220px; max-width:100%; padding:9px 12px 8px; border:1px solid rgba(238,244,255,.3);
  background: repeating-linear-gradient(135deg, rgba(238,244,255,.05) 0 1px, transparent 1px 6px), rgba(8,8,12,.6);
  font-family:'JetBrains Mono',ui-monospace,Menlo,Consolas,monospace; text-decoration:none; clip-path: polygon(0 0, calc(100% - 10px) 0, 100% 10px, 100% 100%, 0 100%); }
.btn:hover, .btn:focus-visible { border-color: var(--red); }
.btn .lbl { font-size:13px; font-weight:600; letter-spacing:.12em; text-transform:uppercase; }
.btn .sub { font-size:10px; letter-spacing:.12em; text-transform:uppercase; color:var(--purple-soft); overflow-wrap:anywhere; }
.foot { margin:8px 0 0; padding:8px 28px 10px; border-top:1px solid var(--purple); text-transform:none; letter-spacing:.06em; }
.foot a { color: var(--dim); text-decoration:none; }
.foot .credit { color: var(--purple-soft); text-transform:uppercase; letter-spacing:.14em; }
@media (max-width:600px) {
  body { padding:18px 10px 40px; font-size:17px; }
  .panel { box-shadow:5px 5px 0 0 var(--red); }
  .chrome { padding:7px 16px; font-size:10px; letter-spacing:.08em; }
  .body { padding:16px 16px 18px; }
  .lead { font-size:17.5px; padding-left:11px; }
  .md { font-size:16.5px; }
  .btn { width:100%; min-width:0; }
  .foot { padding:9px 16px 10px; flex-direction:column; align-items:flex-start; gap:4px; }
}
"""


def stub_url(base, tid):
    return "%s/oiria/%s/" % (base, quote(tid, safe="-"))


def render_stub(t, base):
    tid = t["id"]
    if not ID_RE.match(tid):
        raise BuildError("unsafe id %r" % tid)
    prefix = "../../"
    page_url = stub_url(base, tid)
    overlay = prefix + "oiria.html#" + quote(tid, safe="-")
    title = "%s \u2014 OIRIA OS // %s" % (t["title"], SITE_NAME)
    desc = t["summary"] or t["details"] or ("OIRIA OS feature: " + t["title"])
    image = base + "/" + OG_IMAGE

    media_html = ""
    if t["media"]:
        m = t["media"]
        src = None
        if re.match(r"^https?://", m, re.I):
            src = m
        elif m.startswith("./"):
            src = prefix + m[2:]
        elif not m.startswith("/") and ":" not in m.split("/")[0]:
            src = prefix + m
        if src:
            media_html = '<figure class="media"><img src="%s" alt="%s"></figure>' % (esc(src), esc(t["title"]))

    actions = ['<a class="btn" href="%s"><span class="lbl">open in oiria os page -&gt;</span><span class="sub">oiria.html#%s</span></a>' % (esc(overlay), esc(tid))]
    if t["link"] and safe_url(t["link"]):
        href = rebase_relative(t["link"], prefix)
        ext = re.match(r"^https?://", href, re.I)
        actions.append('<a class="btn" href="%s"%s><span class="lbl">%s</span><span class="sub">%s</span></a>' % (
            esc(href), ' target="_blank" rel="noopener"' if ext else "",
            "open link // new tab -&gt;" if ext else "open -&gt;",
            esc(re.sub(r"^https?://", "", href, flags=re.I))))

    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="UTF-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
        "<title>%s</title>" % esc(title),
        '<meta name="description" content="%s">' % esc(desc),
        '<meta name="theme-color" content="%s">' % THEME_COLOR,
        '<link rel="canonical" href="%s">' % esc(page_url),
        '<meta property="og:type" content="article">',
        '<meta property="og:site_name" content="%s">' % esc(SITE_NAME),
        '<meta property="og:title" content="%s">' % esc(title),
        '<meta property="og:description" content="%s">' % esc(desc),
        '<meta property="og:url" content="%s">' % esc(page_url),
        '<meta property="og:image" content="%s">' % esc(image),
        '<meta property="og:image:alt" content="OIRIA OS logo">',
        '<meta name="twitter:card" content="summary_large_image">',
        '<meta name="twitter:title" content="%s">' % esc(title),
        '<meta name="twitter:description" content="%s">' % esc(desc),
        '<meta name="twitter:image" content="%s">' % esc(image),
        '<link rel="icon" href="%sfavicon.ico" sizes="16x16 32x32 48x48">' % prefix,
        '<link rel="preconnect" href="https://fonts.googleapis.com">',
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>',
        '<link href="https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700;900&family=Rajdhani:wght@500;600;700&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">',
        "<!-- JS browsers jump into the overlay on oiria.html. replace() keeps this stub out of history, so Back does not loop. -->",
        '<script>window.location.replace("%s");</script>' % overlay,
        "<style>%s</style>" % STUB_CSS,
        "</head>",
        "<body>",
        '<main class="panel">',
        '<div class="inner-wrap">',
        '<span class="corner tl"></span><span class="corner bl"></span><span class="corner br"></span>',
        '<div class="chrome"><a href="%sindex.html">trifractal<b>_</b>labs <span>// oiria_os</span></a><a class="back" href="%soiria.html">&larr; oiria os</a></div>' % (prefix, prefix),
        '<article class="body">',
        '<div class="meta"><span class="cat">%s</span><span class="st st-%s">%s</span></div>' % (esc(t["tag"]), esc(t["status"]), esc(t["status"])),
        "<h1>%s</h1>" % esc(t["title"]),
    ]
    if media_html:
        parts.append(media_html)
    if t["summary"]:
        parts.append('<p class="lead">%s</p>' % esc(t["summary"]))
    if t["details"]:
        parts.append('<p class="sub">%s</p>' % esc(t["details"]))
    md = render_markdown(t["content"], prefix)
    if md:
        parts.append('<div class="md">\n%s\n</div>' % md)
    parts.append('<div class="actions">%s</div>' % "".join(actions))
    parts += [
        "</article>",
        '<footer class="foot"><a href="%sindex.html">&larr; trifractal_labs home</a><span class="credit">%s</span></footer>' % (prefix, esc(SITE_NAME)),
        "</div>",
        "</main>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(parts)


def render_sitemap(base, tiles):
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="%s">' % ns]
    urls = [base + "/", base + "/hypersteel.html", base + "/hypersteel-system.html", base + "/oiria.html"] + [stub_url(base, t["id"]) for t in tiles]
    for u in urls:
        lines.append("  <url><loc>%s</loc></url>" % esc(u))
    lines.append("</urlset>")
    return "\n".join(lines) + "\n", urls


def excluded(name, out_name):
    if name.startswith("."):
        return True
    if name in EXCLUDE_NAMES or name == out_name:
        return True
    if name.endswith(EXCLUDE_SUFFIXES):
        return True
    return False


def copy_site(src_root, out):
    out_name = os.path.basename(out)
    copied = []
    for dirpath, dirnames, filenames in os.walk(src_root):
        rel = os.path.relpath(dirpath, src_root)
        dirnames[:] = sorted(d for d in dirnames
                             if not excluded(d, out_name)
                             and not os.path.islink(os.path.join(dirpath, d))
                             and os.path.abspath(os.path.join(dirpath, d)) != out)
        for f in sorted(filenames):
            if excluded(f, out_name):
                continue
            s = os.path.join(dirpath, f)
            if os.path.islink(s):
                continue
            d = os.path.join(out, f if rel == "." else os.path.join(rel, f))
            if not inside(d, out):
                raise BuildError("output path escapes the output folder: %s" % d)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)
            copied.append(os.path.relpath(d, out))
    return copied


def inside(path, root):
    return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the GitHub Pages output with per-tile OIRIA OS stub pages.")
    ap.add_argument("--out", default="_site", help="output folder (default: _site)")
    ap.add_argument("--base-url", default="https://trifractallabs.github.io", help="public site URL without trailing slash")
    ap.add_argument("--check", action="store_true", help="print 'checks passed' after the built-in sanity checks")
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")

    try:
        out = os.path.abspath(os.path.join(ROOT, args.out))
        if out == ROOT or inside(ROOT, out):
            raise BuildError("output folder must not be the repo root or a parent of it")
        if os.path.basename(out).startswith("."):
            raise BuildError("output folder must not be a dot-directory")

        src_page = os.path.join(ROOT, SOURCE_PAGE)
        if not os.path.isfile(src_page):
            raise BuildError("%s not found" % SOURCE_PAGE)
        with open(src_page, encoding="utf-8") as fh:
            tiles = validate_tiles(extract_tiles(fh.read()))

        if os.path.isdir(out):
            shutil.rmtree(out)
        os.makedirs(out)
        copied = copy_site(ROOT, out)

        for t in tiles:
            d = os.path.join(out, "oiria", t["id"])
            if not inside(d, out):
                raise BuildError("output path escapes the output folder")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
                fh.write(render_stub(t, base))

        sitemap, urls = render_sitemap(base, tiles)
        with open(os.path.join(out, "sitemap.xml"), "w", encoding="utf-8") as fh:
            fh.write(sitemap)

        # ---- sanity checks (always on) ----
        for must in ("index.html", "oiria.html", "hypersteel.html"):
            if not os.path.isfile(os.path.join(out, must)):
                raise BuildError("output is missing %s" % must)
        for t in tiles:
            p = os.path.join(out, "oiria", t["id"], "index.html")
            if not os.path.isfile(p) or os.path.getsize(p) == 0:
                raise BuildError("stub for %r missing or empty" % t["id"])
            with open(p, encoding="utf-8") as fh:
                s = fh.read()
            if 'rel="canonical"' not in s or 'property="og:title"' not in s or "location.replace(" not in s:
                raise BuildError("stub for %r is missing canonical/og/redirect" % t["id"])
            if "javascript:" in s.lower():
                raise BuildError("stub for %r contains a javascript: URL" % t["id"])
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        tree = ET.parse(os.path.join(out, "sitemap.xml"))
        locs = tree.getroot().findall(ns + "url/" + ns + "loc")
        if len(locs) != len(urls):
            raise BuildError("sitemap has %d urls, expected %d" % (len(locs), len(urls)))
        for bad in (".git", ".github", "build_stubs.py"):
            if os.path.exists(os.path.join(out, bad)):
                raise BuildError("output wrongly contains %s" % bad)

        print("copied %d site files" % len(copied))
        print("generated %d stub pages:" % len(tiles))
        for t in tiles:
            print("  oiria/%s/  (%s)" % (t["id"], t["status"]))
        print("sitemap.xml: %d urls" % len(locs))
        if args.check:
            print("checks passed")
        return 0
    except BuildError as e:
        print("build_stubs.py: error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

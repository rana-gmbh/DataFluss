"""Formatted text: a multi-line text field with {"format": "markdown"} in its config holds a small Markdown,
shown formatted on the record page and on a published site. The text itself stays plain text, so lists,
exports, filters, formulas and sync treat it like any other multi-line text.

What it understands (the toolbar of templates/tables/_markdown_widget.html writes the same):

    # Heading, ## Subheading, ### …          **bold**  *italic*  ++underlined++  ~~struck~~  `code`
    - item / 1. item (indent by two spaces)    [text](https://…)  bare https://… addresses
    > quote                                    [[Article]] or [[Article|text]]: another record of the table
    --- (a line)                               \\* a character that would otherwise format

Nothing else: no HTML of its own (every < and & is escaped), no pictures, only http(s) and mailto links.
So whatever comes in, from a person or an import, the output holds only the tags this module writes.

[[Article]] links are resolved when the text is shown (`render(text, wiki=…)`): to the record of the table
with that title, else to where `wiki` says (tables/wikipedia.py: the Wikipedia the article came from), else
shown as a link to an article that does not exist yet.
"""
import html
import re
from urllib.parse import quote

MAX_DEPTH = 3          # quotes in quotes
MAX_LENGTH = 400_000   # characters rendered; the rest is cut (an imported article is far shorter)

HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
RULE = re.compile(r"^ {0,3}([-*_])([ \t]*\1){2,}[ \t]*$")
QUOTE = re.compile(r"^ {0,3}>[ ]?(.*)$")
ITEM = re.compile(r"^([ \t]*)([-*+]|\d{1,9}[.)])[ \t]+(.*)$")

PLACE = re.compile(r"\x00(\d+)\x00")
ESCAPE = re.compile(r"\\([\\`*_\[\]{}()#+\-.!~>|<])")
CODE = re.compile(r"`([^`\n]+)`")
WIKI = re.compile(r"\[\[([^\[\]|\n]{1,250})(?:\|([^\[\]\n]{1,250}))?\]\]")
LINK = re.compile(r"\[([^\[\]\n]{0,500})\]\(<?((?:[^()\s<>]|\([^()\s<>]*\)){1,2000})>?\)")  # one level of (…) in an address
AUTO = re.compile(r"(?<![\w/\"'=])(https?://(?:[^\s<>()\[\]\"']|\([^\s<>()\[\]\"']*\))+)", re.IGNORECASE)
EMPHASIS = (
    (re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*"), "strong"),
    (re.compile(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)"), "strong"),
    (re.compile(r"\+\+(?=\S)(.+?)(?<=\S)\+\+"), "u"),
    (re.compile(r"~~(?=\S)(.+?)(?<=\S)~~"), "s"),
    (re.compile(r"(?<![*\w])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![*\w])"), "em"),
    (re.compile(r"(?<!\w)_(?=[^\s_])(.+?)(?<=[^\s_])_(?!\w)"), "em"),
)
SAFE_URL = re.compile(r"^(https?://[^\s]+|mailto:[^\s@]+@[^\s]+)$", re.IGNORECASE)
TRAILING = ".,;:!?'\""


def is_formatted(field):
    return getattr(field, "type", "") == "textarea" and ((getattr(field, "config", None) or {}).get("format") == "markdown")


# ---------------------------------------------------------------- inline

def _link(href, inner, external=True, kind=""):
    # A placeholder of code or an escape (inline() keep) must never reach an attribute: _restore would put its
    # markup there unescaped, and a `"` in it would end the attribute.
    href = PLACE.sub("", href).replace("\x00", "")
    attrs = ' rel="noopener nofollow" target="_blank"' if external else ""
    css = f' class="md-{kind}"' if kind else ""
    return f'<a href="{html.escape(href, quote=True)}"{css}{attrs}>{inner}</a>'


def _wiki_link(target, label, wiki):
    target = PLACE.sub("", target).replace("\x00", "")  # as in _link: the title goes into an attribute
    title = re.sub(r"\s+", " ", target.replace("_", " ")).strip()
    text = html.escape((label or title).strip(), quote=False)
    if not title:
        return text
    found = wiki(title) if wiki else None
    if found and found.get("href"):
        kind = found.get("kind") or "local"
        return _link(found["href"], text, external=kind == "external", kind=f"wiki-{kind}")
    return f'<span class="md-wiki-missing" title="{html.escape(title, quote=True)}">{text}</span>'


def inline(text, wiki=None, links=True, slots=None):
    """One line or paragraph of text as safe HTML. `slots`: those of the text a link's label comes from."""
    nested = slots is not None
    slots = slots if nested else []

    def keep(markup):
        slots.append(markup)
        return f"\x00{len(slots) - 1}\x00"

    if not nested:
        text = text.replace("\x00", "")
    text = ESCAPE.sub(lambda m: keep(html.escape(m.group(1), quote=False)), text)
    text = CODE.sub(lambda m: keep(f"<code>{html.escape(m.group(1), quote=False)}</code>"), text)
    if links:
        text = WIKI.sub(lambda m: keep(_wiki_link(m.group(1), m.group(2), wiki)), text)

        def link(m):
            href = m.group(2).strip()
            label = m.group(1).strip() or href
            if not SAFE_URL.match(href):
                return keep(html.escape(m.group(0), quote=False))
            return keep(_link(href, inline(label, wiki, links=False, slots=slots)))

        text = LINK.sub(link, text)

        def auto(m):
            url = m.group(1)
            tail = ""
            while url and url[-1] in TRAILING:
                url, tail = url[:-1], url[-1] + tail
            return keep(_link(url, html.escape(url, quote=False))) + tail

        text = AUTO.sub(auto, text)
    text = html.escape(text, quote=False)
    for pattern, tag in EMPHASIS:
        text = pattern.sub(rf"<{tag}>\1</{tag}>", text)
    return text if nested else _restore(text, slots)


def _restore(text, slots):
    for _round in range(4):  # a link's text may hold escapes and code of its own
        if "\x00" not in text:
            break
        text = PLACE.sub(lambda m: slots[int(m.group(1))] if int(m.group(1)) < len(slots) else "", text)
    return text.replace("\x00", "")


# ---------------------------------------------------------------- blocks

def _list(items, wiki):
    """Items [(indent, ordered, text)] as nested lists."""
    out, stack = [], []  # stack: [indent, tag]
    for indent, ordered, text in items:
        tag = "ol" if ordered else "ul"
        while stack and stack[-1][0] > indent:
            out.append(f"</li></{stack.pop()[1]}>")
        if stack and stack[-1][0] == indent and stack[-1][1] != tag:
            out.append(f"</li></{stack.pop()[1]}>")
        if stack and stack[-1][0] == indent:
            out.append("</li>")
        elif not stack or stack[-1][0] < indent:
            stack.append([indent, tag])
            out.append(f"<{tag}>")
        out.append("<li>" + inline(text, wiki))
    while stack:
        out.append(f"</li></{stack.pop()[1]}>")
    return "".join(out)


def render(text, wiki=None, depth=0):
    """The Markdown text as safe HTML (a string of block elements; empty for no text)."""
    text = (text or "")[:MAX_LENGTH].replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    out, paragraph, items, quoted = [], [], [], []

    def flush():
        if paragraph:
            out.append("<p>" + "<br>\n".join(inline(line.strip(), wiki) for line in paragraph) + "</p>")
            paragraph.clear()
        if items:
            out.append(_list(items, wiki))
            items.clear()
        if quoted:
            inner = render("\n".join(quoted), wiki, depth + 1) if depth < MAX_DEPTH else "<p>" + inline(" ".join(quoted), wiki) + "</p>"
            out.append(f"<blockquote>{inner}</blockquote>")
            quoted.clear()

    for line in lines:
        if not line.strip():
            flush()
            continue
        if quoted or (not items and QUOTE.match(line)):
            match = QUOTE.match(line)
            if match:
                quoted.append(match.group(1))
                continue
            flush()
        if RULE.match(line) and not paragraph:
            flush()
            out.append("<hr>")
            continue
        match = HEADING.match(line)
        if match:
            flush()
            level = min(len(match.group(1)) + 1, 6)  # the record's title is the page's only h1
            out.append(f"<h{level}>{inline(match.group(2), wiki)}</h{level}>")
            continue
        match = ITEM.match(line)
        if match and (items or not paragraph):
            indent = len(match.group(1).replace("\t", "  "))
            items.append((indent, match.group(2)[0].isdigit(), match.group(3)))
            continue
        if items:  # a line under an item continues it
            indent, ordered, previous = items[-1]
            items[-1] = (indent, ordered, f"{previous} {line.strip()}")
            continue
        paragraph.append(line)
    flush()
    return "\n".join(out)


def preview(text, limit=1000):
    """The start of the text without its marks, for a list."""
    text = WIKI.sub(lambda m: m.group(2) or m.group(1), text or "")
    text = LINK.sub(lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"^\s*(#{1,6}|>|[-*+]|\d{1,9}[.)])\s+", "", text, flags=re.M)
    text = re.sub(r"\*\*|__|\+\+|~~|`|(?<!\\)\*", "", text)
    text = re.sub(r"\\(.)", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def wiki_titles(text):
    """The article titles of the text's [[…]] links, in order, once each."""
    return list(dict.fromkeys(re.sub(r"\s+", " ", m.group(1).replace("_", " ")).strip() for m in WIKI.finditer(text or "")))


def wikipedia_url(lang, title):
    return f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'), safe='()/,:')}"


# ---------------------------------------------------------------- a record's links

def resolver(record, href=None):
    """`wiki` for render(): [[Title]] leads to the record of the same table with that title (Wikipedia
    capitalises only the first letter, so case does not matter), else, for an article taken from Wikipedia,
    to that Wikipedia's article. `href(url)` turns a record's address into another one (a published site:
    "" when that record is not published)."""
    from django.db.models import Q

    from .models import Record

    cache = {}
    fallback = _fallback_language(record)

    def find(title):
        key = title.split("#", 1)[0].strip().casefold()
        if key not in cache:
            found = Record.objects.filter(Q(title__iexact=title.split("#", 1)[0].strip()), table_id=record.table_id).exclude(pk=record.pk).only("pk").first() \
                if key else None
            if found is None and key == (record.title or "").casefold():
                found = record
            cache[key] = found
        found = cache[key]
        if found is not None:
            url = f"/tabellen/{record.table.key}/{found.pk}/"
            url = href(url) if href else url
            if url:
                return {"href": url, "kind": "local"}
        if fallback:
            return {"href": wikipedia_url(fallback, title), "kind": "external"}
        return None

    return find


def _fallback_language(record):
    from . import wikipedia

    return wikipedia.language_of(record)

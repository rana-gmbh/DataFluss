"""Articles from Wikipedia for own tables, such as the template "Persönliches Wiki".

Only the MediaWiki Action API of the chosen language's Wikipedia is used (https://de.wikipedia.org/w/api.php),
over https with the standard library and a descriptive User-Agent, as Wikimedia asks; no key is needed.
The page never talks to Wikipedia itself: search, thumbnails and the import go through the server.

Which fields an article fills is the table's business, in Table.look["wikipedia"] (tables/look.py):

    {"fields": {"title": "f_titel", "description": …, "text": …, "url": …, "wikipedia_id": …,
                "main_image": …, "images": …, "credits": …, "synced": …}}

- text: a formatted multi-line field (tables/markdown.py). The article's HTML becomes that Markdown: headings,
  paragraphs, lists, quotes, bold, italic and links. Tables, infoboxes, references, navigation boxes and
  pictures are left out (pictures come as files). A link to another article becomes [[Article|text]], which
  leads to the wiki's own article of that name where there is one and to Wikipedia otherwise.
- wikipedia_id: "de/12345", the language and the page id, so a renamed article is still found.
- main_image, images: the article's main picture and up to MAX_IMAGES further ones, re-encoded here (at most
  MAX_SIDE pixels, no metadata). Wikimedia's PNG rendering of an SVG is taken like any picture; an SVG
  itself never is.
- credits: where the text comes from and under which licence (CC BY-SA 4.0, with a link to the authors),
  and per picture its author and licence from the file's description page (Commons "extmetadata"), so
  wherever the record is shown, the attribution is shown with it.

Taking an article over again ("Mit Wikipedia aktualisieren") replaces what Wikipedia gave before; everything
else of the record (notes, categories, own links, documents) stays. map_article is a plain function of the
API's answers, so it can be tested without network.
"""
import html
import io
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import formats, timezone
from django.utils.text import slugify
from django.utils.translation import get_language, gettext as _

API = "https://{lang}.wikipedia.org/w/api.php"
SITE = "https://{lang}.wikipedia.org"
IMAGE_HOSTS = ("upload.wikimedia.org", "thumb.wikimedia.org")
USER_AGENT = "DataFluss (+https://datafluss.de)"
TIMEOUT = 20
MAX_ANSWER = 8 * 1024 * 1024
MAX_IMAGE = 15 * 1024 * 1024
MAX_IMAGES = 8      # further pictures besides the main one
MAX_SIDE = 1600     # pixels; pictures are scaled down to this
THUMB_WIDTH = 1280  # asked of Wikimedia's thumbnails
MIN_WIDTH = 120     # smaller pictures in an article are icons, flags and the like
LICENSE_URLS = {"de": "https://creativecommons.org/licenses/by-sa/4.0/deed.de", "": "https://creativecommons.org/licenses/by-sa/4.0/"}
# The Wikipedias offered in the search, with their names in their own language.
LANGUAGES = {
    "de": "Deutsch", "en": "English", "fr": "Français", "es": "Español", "it": "Italiano", "nl": "Nederlands",
    "pl": "Polski", "pt": "Português", "sv": "Svenska", "da": "Dansk", "cs": "Čeština", "ru": "Русский",
    "ja": "日本語", "zh": "中文",
}
UI_LANGUAGE = {"de": "de", "en": "en", "zh-hans": "zh", "zh-hant": "zh"}
ZH_VARIANT = {"zh-hans": "zh-cn", "zh-hant": "zh-tw"}
REF = re.compile(r"^([a-z]{2,3})/(\d{1,12})$")
IMAGE_TYPES = {"JPEG": "jpg", "MPO": "jpg", "PNG": "png", "GIF": "png", "WEBP": "jpg"}


class WikipediaError(Exception):
    """The message is shown to the person searching or importing. `missing`: there is no such article (any more)."""

    def __init__(self, message, missing=False):
        super().__init__(message)
        self.missing = missing


# ---------------------------------------------------------------- talking to Wikipedia

def _context():
    from sync.client import _context as context  # the computer's own certificate store in the app

    try:
        return context()
    except Exception:
        return ssl.create_default_context()


def _open(url, limit=MAX_ANSWER, accept="application/json"):
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT, "Api-User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=_context() if url.startswith("https:") else None) as response:
            body = response.read(limit + 1)
            if len(body) > limit:
                raise WikipediaError(_("Wikipedia hat eine zu große Antwort geschickt."))
            return body, response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise WikipediaError(_("Diesen Artikel gibt es in der Wikipedia nicht (mehr)."), missing=True)
        if exc.code == 429:
            raise WikipediaError(_("Wikipedia bittet um eine kurze Pause. Bitte gleich noch einmal versuchen."))
        raise WikipediaError(_("Wikipedia antwortet mit einem Fehler (%(code)s). Bitte später noch einmal versuchen.") % {"code": exc.code})
    except (urllib.error.URLError, TimeoutError, OSError):
        raise WikipediaError(_("Wikipedia ist nicht erreichbar. Besteht eine Internetverbindung?"))


def call(lang, **params):
    """GET the Action API of one Wikipedia as JSON (format 2)."""
    if lang not in LANGUAGES:
        raise WikipediaError(_("Unbekannte Sprache."))
    if lang == "zh" and (variant := ZH_VARIANT.get((get_language() or "").lower())):
        params.setdefault("variant", variant)
    query = urllib.parse.urlencode({"format": "json", "formatversion": "2", "maxlag": "5",
                                    **{k: v for k, v in params.items() if v not in (None, "")}})
    body, _type = _open(f"{API.format(lang=lang)}?{query}")
    try:
        answer = json.loads(body)
    except ValueError:
        raise WikipediaError(_("Wikipedia hat unerwartet geantwortet. Bitte später noch einmal versuchen."))
    error = answer.get("error") if isinstance(answer, dict) else None
    if error:
        if error.get("code") in ("missingtitle", "nosuchpageid", "invalidtitle"):
            raise WikipediaError(_("Diesen Artikel gibt es in der Wikipedia nicht (mehr)."), missing=True)
        if error.get("code") == "maxlag":
            raise WikipediaError(_("Wikipedia bittet um eine kurze Pause. Bitte gleich noch einmal versuchen."))
        raise WikipediaError(_("Wikipedia antwortet mit einem Fehler (%(code)s). Bitte später noch einmal versuchen.") % {"code": str(error.get("code"))[:40]})
    return answer if isinstance(answer, dict) else {}


def default_language():
    return UI_LANGUAGE.get((get_language() or "de").lower(), "de")


def language_choices():
    """[(code, name)] for the search, the language of the screen first."""
    first = default_language()
    return [(first, LANGUAGES[first])] + [(code, name) for code, name in LANGUAGES.items() if code != first]


def _plain(markup, limit=500):
    """Text of a bit of HTML (a search snippet, an author from Commons)."""
    text = re.sub(r"<[^>]*>", " ", markup or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()[:limit]


def search(query, lang):
    """Articles for a search: [{"id", "title", "description", "snippet", "thumb"}], best first."""
    query = (query or "").strip()[:200]
    if not query:
        return []
    answer = call(lang, action="query", generator="search", gsrsearch=query, gsrlimit=12, gsrnamespace=0,
                  prop="pageimages|description", piprop="thumbnail", pithumbsize=120, pilimit=12, redirects=1)
    pages = (answer.get("query") or {}).get("pages") or []
    found = []
    for page in sorted(pages, key=lambda p: p.get("index", 999)):
        if not page.get("pageid") or page.get("missing"):
            continue
        thumb = (page.get("thumbnail") or {}).get("source") or ""
        found.append({"id": int(page["pageid"]), "title": str(page.get("title") or ""), "description": _plain(page.get("description"), 200),
                      "thumb": thumb if image_url_allowed(thumb) else ""})
    return found


def image_url_allowed(url):
    parts = urllib.parse.urlsplit(url or "")
    return parts.scheme in ("https", "http") and parts.netloc in IMAGE_HOSTS and not parts.path.lower().endswith(".svg")


def fetch_image(url, limit=MAX_IMAGE):
    """(bytes, extension) of a picture at Wikimedia, re-encoded: never larger than MAX_SIDE, without metadata."""
    if not image_url_allowed(url):
        raise WikipediaError(_("Ungültige Bildadresse."))
    body, _type = _open(url, limit=limit, accept="image/*")
    return reencode(body)


def reencode(body):
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(body)) as image:
            kind = IMAGE_TYPES.get(image.format or "")
            if kind is None:
                raise ValueError(image.format)
            image.seek(0)
            picture = ImageOps.exif_transpose(image)
            picture.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            if kind == "png" or picture.mode in ("RGBA", "LA", "P"):
                if picture.mode not in ("RGBA", "RGB", "L", "LA"):
                    picture = picture.convert("RGBA")
                picture.save(out, "PNG", optimize=True)
                return out.getvalue(), "png"
            picture.convert("RGB").save(out, "JPEG", quality=85, optimize=True)
            return out.getvalue(), "jpg"
    except WikipediaError:
        raise
    except Exception:
        raise WikipediaError(_("Wikipedia hat kein Bild geschickt."))


# ---------------------------------------------------------------- an article as Markdown

NAMESPACES = {  # links to these are no articles (the prefix before the colon, in the languages offered)
    "datei", "file", "bild", "image", "media", "medium", "kategorie", "category", "spezial", "special", "hilfe", "help",
    "wikipedia", "wp", "portal", "vorlage", "template", "benutzer", "benutzerin", "user", "diskussion", "talk",
    "modul", "module", "mediawiki", "draft", "fichier", "catégorie", "modèle", "aide", "spécial", "utilisateur",
    "archivo", "categoría", "plantilla", "ayuda", "especial", "usuario", "categoria", "aiuto", "speciale", "utente",
    "bestand", "categorie", "sjabloon", "plik", "kategoria", "szablon", "arquivo", "predefinição", "fil", "mall",
    "soubor", "kategorie", "šablona", "файл", "категория", "шаблон", "ファイル", "カテゴリ", "文件", "分类", "分類",
    "file talk", "user talk", "wikt", "wiktionary", "commons", "s", "q", "n", "b", "v", "voy", "species", "d", "m", "meta",
}
SKIP_TAGS = {"script", "style", "table", "figure", "noscript", "math", "audio", "video", "object", "iframe", "svg", "map", "template", "link", "meta"}
SKIP_CLASSES = {
    "mw-editsection", "reference", "references", "reflist", "mw-references-wrap", "navbox", "navbox-styles", "vertical-navbox", "noprint",
    "metadata", "ambox", "mbox-small", "toc", "mw-empty-elt", "thumb", "tright", "tleft", "gallery", "infobox", "sistersitebox",
    "shortdescription", "mw-cite-backlink", "noexcerpt", "portalbox", "sidebar", "mwe-math-mathml-inline", "mwe-math-mathml-display",
    "mwe-math-mathml-a11y", "hatnote", "dablink", "rellink", "printfooter", "catlinks", "authority-control", "mw-indicators",
    "coordinates", "geo-nondefault", "plainlinks-print", "navigation-not-searchable", "wikidata-link", "mw-kartographer-container",
    "box-Begriffsklärungshinweis", "sisterproject", "mw-collapsible-content", "skin-invert-image", "Person", "BKS",
}
SKIP_IDS = {"coordinates", "toc", "normdaten", "catlinks", "Vorlage_Begriffsklärungshinweis"}
VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "source", "area", "col", "embed", "param", "track", "base"}
INLINE = {"b": "**", "strong": "**", "i": "*", "em": "*", "u": "++", "ins": "++", "s": "~~", "del": "~~", "strike": "~~"}
BLOCKS = {"p", "div", "section", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd", "blockquote", "pre", "center", "hr"}


def escape(text):
    """Plain text that the Markdown of tables/markdown.py shows as it is."""
    text = re.sub(r"([\\`*\[\]])", r"\\\1", text)
    text = text.replace("++", r"\+\+").replace("~~", r"\~\~")
    return re.sub(r"(?<!\w)_|_(?!\w)", r"\\_", text)


def _unescape(text):
    return re.sub(r"\\(.)", r"\1", text)


def _article_title(href):
    """The article an internal link leads to ("Berlin", "Berlin#Geschichte"), or None for anything else."""
    if not href.startswith("/wiki/"):
        return None
    title = urllib.parse.unquote(href[len("/wiki/"):]).replace("_", " ").strip()
    prefix, colon, _rest = title.partition(":")
    if not title or (colon and prefix.strip().casefold() in NAMESPACES):
        return None
    return title


class _Converter(HTMLParser):
    """The HTML of action=parse as Markdown, and the pictures the article shows ([file title] in order)."""

    def __init__(self, lang):
        super().__init__(convert_charrefs=True)
        self.lang = lang
        self.blocks = []        # [(kind, text)]; kind "item" for list items, joined without a blank line
        self.current = []       # pieces of the block being written
        self.skip = 0           # depth inside a subtree that is left out
        self.marks = []         # [(tag, start index in current, marker or link)]
        self.lists = []         # ["ul" | "ol"] of the lists around
        self.quote = 0
        self.heading = 0
        self.item = None        # the marker of a list item whose first line is not written yet
        self.term = False
        self.pre = 0
        self.files = []         # pictures: file titles as in the links ("Datei:Berlin.jpg")
        self.file_link = None   # the file a link around a picture points to

    # ---- pictures (also inside what the text leaves out: figures and infoboxes are where they are)
    def _picture(self, tag, attrs):
        if tag == "a":
            classes = (attrs.get("class") or "").split()
            href = attrs.get("href") or ""
            self.file_link = None
            if ("mw-file-description" in classes or "image" in classes) and href.startswith("/wiki/"):
                self.file_link = urllib.parse.unquote(href[len("/wiki/"):]).replace("_", " ")
        elif tag == "img" and self.file_link:
            try:
                width = int(attrs.get("width") or attrs.get("data-file-width") or 0)
            except ValueError:
                width = 0
            src = attrs.get("src") or ""
            if width >= MIN_WIDTH and "/math/" not in src and self.file_link not in self.files:
                self.files.append(self.file_link)
            self.file_link = None

    def _skipped(self, tag, attrs):
        if tag in SKIP_TAGS:
            return True
        if tag == "sup" and "reference" in (attrs.get("class") or ""):
            return True
        classes = set((attrs.get("class") or "").split())
        if classes & SKIP_CLASSES or (attrs.get("id") or "") in SKIP_IDS:
            return True
        style = (attrs.get("style") or "").replace(" ", "").lower()
        return "display:none" in style

    def handle_starttag(self, tag, attr_list):
        attrs = dict(attr_list)
        self._picture(tag, attrs)
        if self.skip:
            if tag not in VOID:
                self.skip += 1
            return
        if self._skipped(tag, attrs):
            if tag not in VOID:
                self.skip = 1
            return
        if tag == "img":
            alt = attrs.get("alt") or ""
            if "mwe-math-fallback-image" in (attrs.get("class") or "") and alt:
                self.current.append(f"`{alt.replace('`', '')}`")
            return
        if tag == "br":
            self.current.append("\n")
            return
        if tag in BLOCKS:
            self.flush()
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = max(1, int(tag[1]) - 1)  # Wikipedia's sections are h2: "# " here
        elif tag in ("ul", "ol"):
            self.lists.append(tag)
        elif tag == "li":
            depth = max(len(self.lists), 1)
            ordered = self.lists and self.lists[-1] == "ol"
            self.item = "  " * (depth - 1) + ("1. " if ordered else "- ")
        elif tag == "blockquote":
            self.quote += 1
        elif tag == "dt":
            self.term = True
        elif tag == "pre":
            self.pre += 1
        elif tag == "hr":
            self.blocks.append(("block", "---"))
        elif tag in INLINE:
            self.marks.append((tag, len(self.current), INLINE[tag]))
        elif tag == "a":
            self.marks.append((tag, len(self.current), self._link(attrs)))

    def _link(self, attrs):
        href = attrs.get("href") or ""
        classes = (attrs.get("class") or "").split()
        if "new" in classes or "mw-selflink" in classes or href.startswith("#"):
            return None
        title = _article_title(href)
        if title is not None:
            return ("wiki", title)
        if href.startswith("//"):
            href = "https:" + href
        if re.match(r"^https?://", href, re.IGNORECASE) and not re.search(r"\s", href):
            return ("web", href)
        return None

    def handle_endtag(self, tag):
        if self.skip:
            if tag not in VOID:
                self.skip -= 1
            return
        if tag in INLINE or tag == "a":
            for n in range(len(self.marks) - 1, -1, -1):
                if self.marks[n][0] == tag:
                    _tag, start, how = self.marks.pop(n)
                    self._wrap(start, how, tag == "a")
                    break
            return
        if tag in BLOCKS:
            self.flush()
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = 0
        elif tag in ("ul", "ol") and self.lists:
            self.lists.pop()
        elif tag == "li":
            self.item = None
        elif tag == "blockquote":
            self.quote = max(0, self.quote - 1)
        elif tag == "dt":
            self.term = False
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)

    def _wrap(self, start, how, link):
        if start > len(self.current):
            return
        inner = "".join(self.current[start:])
        core = inner.strip()
        if not core:
            return
        lead, trail = inner[: len(inner) - len(inner.lstrip())], inner[len(inner.rstrip()):]
        if link:
            if how is None:
                return
            kind, target = how
            label = re.sub(r"[\[\]|\n]", " ", _unescape(re.sub(r"\*\*|\+\+|~~|(?<!\\)\*", "", core))).strip()
            if kind == "wiki":
                text = f"[[{target}]]" if label == target or label == target.split("#")[0] else f"[[{target}|{label}]]"
            else:
                text = f"[{escape(label)}]({target.replace('(', '%28').replace(')', '%29')})"
        else:
            if any(isinstance(m[2], tuple) or m[0] == "a" for m in self.marks):  # inside a link: the label stays plain
                return
            text = f"{how}{core}{how}"
        self.current[start:] = [lead + text + trail]

    def handle_data(self, data):
        if self.skip or not data:
            return
        if self.pre:
            self.current.append(escape(data))
            return
        self.current.append(escape(re.sub(r"\s+", " ", data)))

    def flush(self):
        # Formatting left open by broken HTML is dropped; the text stays.
        self.marks = [m for m in self.marks if m[1] <= len(self.current)]
        text = "".join(self.current)
        self.current = []
        self.marks = []
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
        lines = [re.sub(r"(?<=[^\s(]) ([,;.:!?])(?=\s|$)", r"\1", line) for line in lines]  # where a reference or a sound was
        lines = [line for line in lines if line]
        if not lines:
            return
        lines = [re.sub(r"^(\d+)([.)]) ", r"\1\\\2 ", re.sub(r"^(#|>|[-+*] |---)", r"\\\1", line)) for line in lines]
        if self.heading:
            self.blocks.append(("heading", "#" * self.heading + " " + " ".join(lines)))
            return
        if self.term:
            lines = [f"**{' '.join(lines)}**"]
        prefix = "> " * self.quote
        if self.item is not None:
            indent = " " * len(self.item)
            first = prefix + self.item + lines[0]
            self.blocks.append(("item", "\n".join([first] + [prefix + indent + line for line in lines[1:]])))
            self.item = None
            return
        if self.lists:  # more text of the same item (a paragraph or a nested list's text)
            indent = "  " * len(self.lists)
            self.blocks.append(("item", "\n".join(prefix + indent + line for line in lines)))
            return
        self.blocks.append(("block", "\n".join(prefix + line for line in lines)))

    def markdown(self):
        self.flush()
        blocks = _without_empty_sections(self.blocks)
        out = []
        for n, (kind, text) in enumerate(blocks):
            if n:
                out.append("\n" if kind == "item" and blocks[n - 1][0] == "item" else "\n\n")
            out.append(text)
        return "".join(out).strip() + "\n" if out else ""


def _without_empty_sections(blocks):
    """Headings whose sections lost everything (references, galleries, navigation) are left out."""
    kept = []
    for n, (kind, text) in enumerate(blocks):
        if kind == "heading":
            level = len(text) - len(text.lstrip("#"))
            following = next((b for b in blocks[n + 1:]), None)
            if following is None:
                continue
            if following[0] == "heading" and len(following[1]) - len(following[1].lstrip("#")) <= level:
                continue
        kept.append((kind, text))
    if len(kept) != len(blocks):
        return _without_empty_sections(kept)
    return kept


def to_markdown(markup, lang="de"):
    """(Markdown, [file titles of the pictures]) of an article's HTML."""
    converter = _Converter(lang)
    converter.feed(markup or "")
    converter.close()
    return converter.markdown(), converter.files


# ---------------------------------------------------------------- fetching an article

def wiki_ref(lang, pageid):
    return f"{lang}/{int(pageid)}"


def parse_ref(text):
    match = REF.match((text or "").strip())
    return (match.group(1), int(match.group(2))) if match and match.group(1) in LANGUAGES else None


def article(lang, pageid=None, title=None):
    """Everything an import needs, as the API gave it: {"lang", "parse", "page", "files"}."""
    if not pageid and not title:
        raise WikipediaError(_("Diesen Artikel gibt es in der Wikipedia nicht (mehr)."), missing=True)
    parsed = call(lang, action="parse", pageid=pageid or None, page=None if pageid else title, redirects=1,
                  prop="text|displaytitle|revid", disableeditsection=1, disablelimitreport=1, disabletoc=1).get("parse") or {}
    if not parsed.get("pageid"):
        raise WikipediaError(_("Diesen Artikel gibt es in der Wikipedia nicht (mehr)."), missing=True)
    pages = (call(lang, action="query", pageids=parsed["pageid"], prop="pageimages|description|info", piprop="name", inprop="url")
             .get("query") or {}).get("pages") or [{}]
    page = pages[0] if pages else {}
    _text, shown = to_markdown(parsed.get("text") or "", lang)
    wanted = []
    if page.get("pageimage"):
        wanted.append(f"File:{page['pageimage']}")
    wanted += [title for title in shown if title.split(":", 1)[-1].replace("_", " ") != (page.get("pageimage") or "").replace("_", " ")]
    # More than are kept, so photos can go before drawings, maps and coats of arms (SVG).
    return {"lang": lang, "parse": parsed, "page": page, "files": file_info(lang, wanted[: 3 * MAX_IMAGES + 1])}


def file_info(lang, titles):
    """{file name without namespace: {"url", "page", "mime", "author", "license", "license_url", "credit"}}."""
    found = {}
    if not titles:
        return found
    answer = call(lang, action="query", titles="|".join(titles), prop="imageinfo", iiprop="url|mime|extmetadata", iiurlwidth=THUMB_WIDTH,
                  iiextmetadatafilter="Artist|LicenseShortName|LicenseUrl|Credit|UsageTerms|AttributionRequired|Attribution")
    for page in (answer.get("query") or {}).get("pages") or []:
        info = next(iter(page.get("imageinfo") or []), None)
        if not info:
            continue
        meta = info.get("extmetadata") or {}

        def value(name):
            return str((meta.get(name) or {}).get("value") or "")

        name = str(page.get("title") or "").split(":", 1)[-1].replace("_", " ")
        found[name] = {
            "url": info.get("thumburl") or info.get("url") or "", "page": info.get("descriptionurl") or "", "mime": info.get("mime") or "",
            "author": _plain(value("Attribution") or value("Artist"), 200), "license": _plain(value("LicenseShortName") or value("UsageTerms"), 100),
            "license_url": value("LicenseUrl") if re.match(r"^https?://", value("LicenseUrl")) else "",
        }
    return found


# ---------------------------------------------------------------- what an article fills

def config_of(table):
    return (table.look or {}).get("wikipedia") or {}


def supports(table):
    return bool(config_of(table).get("fields"))


def language_of(record):
    """The language of the Wikipedia a record's article came from, or ""."""
    key = (config_of(record.table).get("fields") or {}).get("wikipedia_id")
    found = parse_ref((record.values or {}).get(key or "", "")) if key else None
    return found[0] if found else ""


def _license_url(lang):
    return LICENSE_URLS.get(lang, LICENSE_URLS[""])


def _md_url(url):
    return url.replace("(", "%28").replace(")", "%29").replace(" ", "%20")


def credits(lang, title, url, pictures, day):
    """The attribution as Markdown: the text's source and licence, then one line per picture."""
    history = f"{SITE.format(lang=lang)}/w/index.php?{urllib.parse.urlencode({'title': title, 'action': 'history'})}"
    lines = [_("Text: Artikel %(article)s der Wikipedia (%(language)s), %(authors)s, Lizenz %(license)s, abgerufen am %(day)s.") % {
        "article": f"[{escape(title)}]({_md_url(url)})", "language": lang, "authors": f"[{_('Autoren')}]({_md_url(history)})",
        "license": f"[CC BY-SA 4.0]({_license_url(lang)})", "day": formats.date_format(day, "SHORT_DATE_FORMAT"),
    }]
    if pictures:
        lines += ["", _("Bilder:")]
        for name, info in pictures:
            parts = [f"**{escape(name)}**"]
            parts.append(escape(info.get("author") or _("Urheber unbekannt")))
            if info.get("license"):
                parts.append(f"[{escape(info['license'])}]({_md_url(info['license_url'])})" if info.get("license_url") else escape(info["license"]))
            if info.get("page", "").startswith("http"):
                parts.append(f"[{_('Dateiseite')}]({_md_url(info['page'])})")
            lines.append("- " + ", ".join(parts))
    return "\n".join(lines) + "\n"


def map_article(data, config, day=None):
    """{"values": {field key: text}, "images": {field key: [(url, name, info)]}} for what article() fetched."""
    fields = config.get("fields") or {}
    lang, parsed, page, files = data["lang"], data["parse"], data.get("page") or {}, data.get("files") or {}
    title = str(parsed.get("title") or page.get("title") or "")
    text, shown = to_markdown(parsed.get("text") or "", lang)
    url = page.get("fullurl") or f"{SITE.format(lang=lang)}/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
    main_name = (page.get("pageimage") or "").replace("_", " ")
    main = files.get(main_name) if main_name else None
    others = []
    for shown_title in shown:
        name = shown_title.split(":", 1)[-1]
        if name != main_name and name in files and name not in {n for n, _i in others}:
            others.append((name, files[name]))
    others = [(n, i) for n, i in others if image_url_allowed(i.get("url"))]
    others = sorted(others, key=lambda item: item[1].get("mime") == "image/svg+xml")[:MAX_IMAGES]  # photos first, in order
    pictures = ([(main_name, main)] if main and image_url_allowed(main.get("url")) else []) + others
    day = day or timezone.localdate()
    text = _shortened(text, url)
    texts = {
        "title": title, "description": _plain(page.get("description"), 300), "text": text, "url": url,
        "wikipedia_id": wiki_ref(lang, parsed.get("pageid") or page.get("pageid") or 0),
        "credits": credits(lang, title, url, pictures, day), "synced": day.isoformat(),
    }
    values = {fields[name]: value for name, value in texts.items() if fields.get(name)}
    base = slugify(title)[:60] or "wikipedia"
    images = {}
    if fields.get("main_image") and pictures and pictures[0][0] == main_name and main:
        images[fields["main_image"]] = [(main["url"], _file_name(main_name, base), main)]
    rest = pictures[1:] if images else pictures
    if fields.get("images") and rest:
        images[fields["images"]] = [(info["url"], _file_name(name, f"{base}-{n + 1}"), info) for n, (name, info) in enumerate(rest)]
    return {"values": values, "images": images}


def _shortened(text, url):
    """An article longer than a formatted field holds ends at a paragraph, with a note where the rest is."""
    from .services import MAX_FORMATTED

    note = "\n\n*" + escape(_("Gekürzt: Der ganze Artikel steht in der Wikipedia.")) + f"* {_md_url(url)}\n"
    if len(text) <= MAX_FORMATTED:
        return text
    cut = text[: MAX_FORMATTED - len(note) - 10]
    return (cut[: cut.rfind("\n\n")] if "\n\n" in cut else cut) + note


def _file_name(name, fallback):
    stem = slugify(re.sub(r"\.[A-Za-z0-9]{2,5}$", "", name))[:80]
    return stem or fallback


# ---------------------------------------------------------------- filling a record

def find_record(table, lang, pageid):
    from .models import Record

    key = (config_of(table).get("fields") or {}).get("wikipedia_id")
    if not key:
        return None
    return Record.objects.filter(table=table, **{f"values__{key}": wiki_ref(lang, pageid)}).first()


def fill(record, data, user=None, pictures=True):
    """Put an article into the record: its values replace those Wikipedia gave before, its pictures those of the
    same fields; the rest of the record stays. Returns the problems with single pictures."""
    from core import fieldrules

    from . import links, services
    from .models import Attachment

    table = record.table
    mapped = map_article(data, config_of(table))
    fields = {f.key: f for f in services.fields_of(table, user=user)}
    fixed = fieldrules.read_only(user, fieldrules.table_entity(table)) if user is not None else set()
    problems = []
    with transaction.atomic():
        for key, raw in mapped["values"].items():
            field = fields.get(key)
            if field is None or key in fixed or not services.holds_value(field):
                continue
            try:
                services._assign(record, field, raw)
            except ValidationError as exc:
                problems.extend(exc.messages)
        services.refresh(record, list(fields.values()))
        record.save()
    if not pictures:
        return problems
    for key, wanted in mapped["images"].items():
        field = fields.get(key)
        if field is None or field.type != "image" or key in fixed:
            continue
        got = []
        for url, name, _info in wanted[: (99 if (field.config or {}).get("multiple") else 1)]:
            try:
                body, extension = fetch_image(url)
            except WikipediaError as exc:
                problems.append(f"{name}: {exc}")
                continue
            upload = ContentFile(body, name=f"{name}.{extension}")
            upload.content_type = "image/jpeg" if extension == "jpg" else "image/png"
            got.append(upload)
        if not got:
            continue
        with transaction.atomic():
            for old in Attachment.objects.filter(record=record, field=key):
                links.remove_file(old)
            for upload in got:
                try:
                    links.add_file(record, field, upload, user)
                except ValidationError as exc:
                    problems.extend(exc.messages)
    return list(dict.fromkeys(problems))


def create(table, lang, pageid, user=None):
    """A new record for this article (or the one that has it already): (record, created, problems)."""
    from .models import Record

    existing = find_record(table, lang, pageid)
    if existing is not None:
        return existing, False, []
    data = article(lang, pageid=pageid)
    existing = find_record(table, lang, data["parse"]["pageid"])  # a redirect to an article that is here
    if existing is not None:
        return existing, False, []
    record = Record(table=table)
    record.values = {}
    return record, True, fill(record, data, user)


def page_context(table, user, record=None):
    """What the list (record None) or a record page shows of Wikipedia; None for other tables."""
    from django.urls import reverse

    from . import services

    if not supports(table):
        return None
    context = {"search": True, "can_edit": services.may_edit(user, table), "import_url": reverse("wikipedia_import", args=[table.key]),
               "search_url": reverse("wikipedia_search", args=[table.key]), "languages": language_choices(), "language": default_language()}
    if record is None:
        return context
    key = (config_of(table).get("fields") or {}).get("wikipedia_id")
    found = parse_ref((record.values or {}).get(key or "", ""))
    if found is not None:
        context["refresh_url"] = reverse("wikipedia_refresh", args=[table.key, record.pk])
        context["language"] = found[0]
        url_key = (config_of(table).get("fields") or {}).get("url")
        url = (record.values or {}).get(url_key or "", "")
        context["page_url"] = url if isinstance(url, str) and url.startswith(SITE.format(lang=found[0])) else \
            f"{SITE.format(lang=found[0])}/?curid={found[1]}"
    else:
        context["match_url"] = reverse("wikipedia_refresh", args=[table.key, record.pk])
    return context

"""Screenshots of DataFluss's own database templates for the catalog (templates.datafluss.de), always from invented data.

    .venv/bin/python scripts/template_screenshots.py            # all templates
    .venv/bin/python scripts/template_screenshots.py wiki       # one

For each template a fresh database without Schulverwaltung in a temporary folder gets the template with its sample
records and a few more invented ones (films get drawn stand-in posters, nothing from TMDB), is served by Django on a
free port and photographed in the installed Google Chrome at 1440 × 900. The pictures land as WebP in
web/katalog/library_pictures/<id>-<n>.webp, where `manage.py import_library` (web/) attaches them to the official
templates.
"""
import base64
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "katalog" / "library_pictures"
PY = sys.executable
WIDTH, HEIGHT = 1440, 900
PASSWORD = secrets.token_urlsafe(16)

# Invented records on top of each template's own sample data: {table key: [{field key: value}]}; links by title.
EXTRA = {
    "buecherei": {
        "bib_buecher": [
            {"f_titel": "Die Rote Zora", "f_autor": "Kurt Held", "f_signatur": "HEL 1", "f_gattung": "Roman"},
            {"f_titel": "Das Sams", "f_autor": "Paul Maar", "f_signatur": "MAA 2", "f_gattung": "Roman"},
            {"f_titel": "Was ist was: Vulkane", "f_autor": "Redaktion", "f_signatur": "SAC 14", "f_gattung": "Sachbuch"},
            {"f_titel": "Gedichte für Wichte", "f_autor": "Josef Guggenmos", "f_signatur": "LYR 3", "f_gattung": "Lyrik"},
            {"f_titel": "Asterix der Gallier", "f_autor": "Goscinny, Uderzo", "f_signatur": "COM 1", "f_gattung": "Comic"},
            {"f_titel": "Duden Grundschulwörterbuch", "f_autor": "Dudenredaktion", "f_signatur": "NAC 1", "f_gattung": "Nachschlagewerk"},
        ],
        "bib_leser": [
            {"f_name": "Jonas Weber", "f_gruppe": "6a", "f_email": "jonas.weber@example.org"},
            {"f_name": "Mia Schulz", "f_gruppe": "4c", "f_email": "mia.schulz@example.org"},
        ],
        "bib_ausleihen": [
            {"f_buch": "Das Sams", "f_leser": "Jonas Weber", "f_ausgabe": "2026-11-10", "f_faellig": "2026-12-08"},
            {"f_buch": "Asterix der Gallier", "f_leser": "Mia Schulz", "f_ausgabe": "2026-10-20", "f_faellig": "2026-11-17"},
            {"f_buch": "Die Rote Zora", "f_leser": "Jonas Weber", "f_ausgabe": "2026-11-24", "f_faellig": "2026-12-22"},
        ],
    },
    "filme": {
        "fs_titel": [
            {"f_titel": "Der Leuchtturm am Ende der Bucht", "f_art": "Film", "f_status": "Gesehen", "f_bewertung": "4.5", "f_jahr": "2019",
             "f_laufzeit": "112", "f_genres": ["Drama"], "f_regie": "Lena Hoffmann", "f_tagline": "Manche Lichter gehen nie aus.",
             "f_handlung": "Eine Leuchtturmwärterin nimmt einen Schiffbrüchigen auf und muss entscheiden, wem sie trauen kann."},
            {"f_titel": "Nachtzug nach Lissabon 2", "f_art": "Film", "f_status": "Gesehen", "f_bewertung": "3.5", "f_jahr": "2022",
             "f_laufzeit": "98", "f_genres": ["Thriller", "Mystery"], "f_regie": "Paul Sander"},
            {"f_titel": "Sternenstaub", "f_art": "Serie", "f_status": "Gesehen", "f_bewertung": "5", "f_jahr": "2024", "f_staffeln": "2",
             "f_episoden": "16", "f_genres": ["Science-Fiction", "Abenteuer"], "f_erschaffen": "Mara Lindqvist"},
            {"f_titel": "Die Bäckerei an der Ecke", "f_art": "Serie", "f_status": "Merkliste", "f_jahr": "2025", "f_staffeln": "1",
             "f_genres": ["Komödie", "Familie"]},
            {"f_titel": "Wolken über Wyoming", "f_art": "Film", "f_status": "Gesehen", "f_bewertung": "4", "f_jahr": "1987",
             "f_laufzeit": "127", "f_genres": ["Western"], "f_regie": "Hank Miller"},
            {"f_titel": "Das Geheimnis der Glasperlen", "f_art": "Film", "f_status": "Merkliste", "f_jahr": "2023", "f_laufzeit": "104",
             "f_genres": ["Fantasy", "Kinder"]},
            {"f_titel": "Unter dem Eis", "f_art": "Film", "f_status": "Gesehen", "f_bewertung": "3", "f_jahr": "2021", "f_laufzeit": "89",
             "f_genres": ["Dokumentarfilm"]},
            {"f_titel": "Kommissarin Brandt", "f_art": "Serie", "f_status": "Abgebrochen", "f_bewertung": "2.5", "f_jahr": "2020",
             "f_staffeln": "3", "f_genres": ["Krimi"]},
        ],
        "fs_sichtungen": [
            {"f_titel": "Der Leuchtturm am Ende der Bucht", "f_datum": "2026-10-03", "f_wie": "Kino", "f_mit": "Sara"},
            {"f_titel": "Der Leuchtturm am Ende der Bucht", "f_datum": "2026-11-21", "f_wie": "Netflix"},
            {"f_titel": "Sternenstaub", "f_datum": "2026-11-12", "f_wie": "Disney+"},
            {"f_titel": "Wolken über Wyoming", "f_datum": "2026-09-14", "f_wie": "Blu-ray/DVD"},
        ],
    },
    "inventar": {
        "inv_raeume": [
            {"f_raum": "Werkraum", "f_gebaeude": "Nebengebäude", "f_etage": "EG"},
            {"f_raum": "Büro 3", "f_gebaeude": "Hauptgebäude", "f_etage": "2"},
        ],
        "inv_objekte": [
            {"f_bezeichnung": "Werkbank", "f_inventarnummer": "INV-010", "f_kategorie": "Möbel", "f_raum": "Werkraum", "f_anzahl": "6",
             "f_preis": "320.00", "f_angeschafft": "2021-08-02", "f_zustand": "Gebraucht"},
            {"f_bezeichnung": "Akkuschrauber", "f_inventarnummer": "INV-011", "f_kategorie": "Technik", "f_raum": "Werkraum",
             "f_anzahl": "4", "f_preis": "89.90", "f_angeschafft": "2025-02-11", "f_zustand": "Gut"},
            {"f_bezeichnung": "Laserdrucker", "f_inventarnummer": "INV-012", "f_kategorie": "Technik", "f_raum": "Büro 3",
             "f_anzahl": "1", "f_preis": "389.00", "f_angeschafft": "2023-05-30", "f_zustand": "Defekt"},
            {"f_bezeichnung": "Schreibtisch", "f_inventarnummer": "INV-013", "f_kategorie": "Möbel", "f_raum": "Büro 3",
             "f_anzahl": "2", "f_preis": "245.00", "f_angeschafft": "2022-01-17", "f_zustand": "Gut"},
            {"f_bezeichnung": "Fußbälle", "f_inventarnummer": "INV-014", "f_kategorie": "Sport", "f_raum": "Werkraum",
             "f_anzahl": "10", "f_preis": "24.95", "f_angeschafft": "2026-04-08", "f_zustand": "Neu"},
        ],
    },
    "termine": {
        "ter_termine": [
            {"f_titel": "Weihnachtsfeier", "f_beginn": "2026-12-18T17:00:00+01:00", "f_ende": "2026-12-18T21:00:00+01:00", "f_ort": "Vereinsheim",
             "f_art": "Fest", "f_verantwortlich": "Petra Lang", "f_teilnehmende": "60",
             "f_beschreibung": "Mit Buffet, Musik und der Tombola. Wer einen Kuchen mitbringt, trägt sich bitte in die Liste ein."},
            {"f_titel": "Vorstandssitzung", "f_beginn": "2027-01-12T19:30:00+01:00", "f_ende": "2027-01-12T21:00:00+01:00", "f_ort": "Raum 2",
             "f_art": "Konferenz", "f_verantwortlich": "Tom Becker", "f_teilnehmende": "7"},
            {"f_titel": "Wanderung zum Kahlen Asten", "f_beginn": "2027-03-21T09:00:00+01:00", "f_ende": "2027-03-21T17:00:00+01:00",
             "f_ort": "Treffpunkt Bahnhof", "f_art": "Ausflug", "f_verantwortlich": "Jana Krüger", "f_teilnehmende": "25"},
            {"f_titel": "Sommerfest", "f_beginn": "2027-06-26T14:00:00+02:00", "f_ende": "2027-06-26T22:00:00+02:00", "f_ort": "Festwiese",
             "f_art": "Fest", "f_verantwortlich": "Petra Lang", "f_teilnehmende": "150"},
        ],
    },
    "wiki": {
        "wiki_artikel": [
            {"f_titel": "Unser Garten", "f_beschreibung": "Beete, Obstbäume und was wann zu tun ist", "f_kategorien": ["Ort", "Thema"],
             "f_text": "Der Garten hinter dem Haus hat **vier Beete** und zwei Apfelbäume.\n\n## Im Frühjahr\n\n- Beete lockern und Kompost "
                       "einarbeiten\n- Kartoffeln ab Mitte April legen\n- Die Apfelbäume schneiden, siehe [[Apfelsorten]]\n\n## Im Herbst\n\n"
                       "Laub unter die Hecke, nicht in die Beete. Die Ernte steht in [[Erntekalender]]."},
            {"f_titel": "Apfelsorten", "f_beschreibung": "Welche Bäume wir haben und wofür sie taugen", "f_kategorien": ["Thema"],
             "f_text": "| Sorte | reif | gut für |\n\n- **Boskoop**: Oktober, Kuchen und Mus\n- **Gravensteiner**: September, frisch essen\n\n"
                       "Beide stehen im [[Unser Garten|Garten]]."},
            {"f_titel": "Familienrezepte", "f_beschreibung": "Omas Apfelkuchen und mehr", "f_kategorien": ["Werk"],
             "f_text": "## Apfelkuchen\n\n250 g Mehl, 125 g Butter, 1 Ei, 4 Äpfel ([[Apfelsorten|Boskoop]]).\n\n> Den Teig über Nacht kühlen."},
        ],
    },
}
# The pictures: (title in the window bar, path, ?offen=<title of a record>, table key of that record, saved view or None).
SHOTS = {
    "buecherei": [("Bibliothek · Ausleihen", "/tabellen/bib_ausleihen/", None, None),
                  ("Bibliothek · Bücher", "/tabellen/bib_buecher/", "bib_buecher", "Momo")],
    "filme": [("Filme & Serien", "/tabellen/fs_titel/", None, None),
              ("Filme & Serien", "/tabellen/fs_titel/", "fs_titel", "Der Leuchtturm am Ende der Bucht")],
    "inventar": [("Inventar · Gegenstände", "/tabellen/inv_objekte/", "inv_objekte", "Laserdrucker"),
                 ("Inventar · Räume", "/tabellen/inv_raeume/", "inv_raeume", "Werkraum")],
    "termine": [("Termine", "/tabellen/ter_termine/", "ter_termine", "Sommerfest")],
    "wiki": [("Persönliches Wiki", "/tabellen/wiki_artikel/", "wiki_artikel", "Unser Garten"),
             ("Persönliches Wiki", "/tabellen/wiki_artikel/", "wiki_artikel", "Willkommen im Wiki")],
}
POSTER_COLORS = [("#1e3a5f", "#f2b950"), ("#3b1f4a", "#e86f68"), ("#0f3d3e", "#9be3c4"), ("#4a2c1d", "#f4d8a8"),
                 ("#2d2d44", "#a3b8ff"), ("#5b1e2d", "#ffd1dc"), ("#1f3b2c", "#d7e8a0"), ("#24324a", "#ffb38a")]

SETUP = """
import json
from core.models import SchoolSettings, User, Role
from core.permissions import ensure_roles
from core.context_user import set_current_user
from tables import blueprints, links, services
from tables.models import Field, Record, Table

SchoolSettings.load()
SchoolSettings.objects.filter(pk=1).update(modules_off=["schulverwaltung"], name={name!r}, short_name={name!r})
ensure_roles()
user = User.objects.create_user("demo", password={password!r}, role=Role.IT, first_name="Alex",
                                 tours_seen=["platform", "checklist"])
set_current_user(user)
template = blueprints.available()[{tid!r}]
blueprints.apply(template, user, demo=True)
extra = json.loads({extra!r})
for key, rows in extra.items():
    table = Table.objects.get(key=key)
    fields = {{f.key: f for f in services.fields_of(table)}}
    named = services.title_field(table, list(fields.values()))
    for row in rows:
        if named is not None and named.key in row and Record.objects.filter(table=table, title=row[named.key]).exists():
            continue  # the template's own sample data has it already
        plain = {{k: v for k, v in row.items() if fields[k].type != "link"}}
        record = services.create_record(table, plain)
        for k, v in row.items():
            if fields[k].type == "link":
                target = links.target_table(fields[k])
                found = Record.objects.filter(table=target, title=v).first()
                links.add_target(record, fields[k], str(found.pk))
"""

POSTERS = """
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
from django.core.files.uploadedfile import SimpleUploadedFile
from core.models import User
from core.context_user import set_current_user
from tables import links
from tables.models import Field, Record, Table

set_current_user(User.objects.get(username="demo"))
table = Table.objects.get(key="fs_titel")
field = Field.objects.get(table=table, key="f_poster")
colors = {colors!r}
font_path = "/System/Library/Fonts/Supplemental/Georgia Bold.ttf"
for index, record in enumerate(Record.objects.filter(table=table).order_by("title")):
    back, front = colors[index % len(colors)]
    image = Image.new("RGB", (500, 750), back)
    draw = ImageDraw.Draw(image)
    for i in range(0, 750, 6):
        draw.line([(0, i), (500, i)], fill=back if i % 12 else front, width=1)
    draw.ellipse([90, 120, 410, 440], outline=front, width=10)
    try:
        font = ImageFont.truetype(font_path, 40)
    except OSError:
        font = ImageFont.load_default()
    words, lines, line = record.title.split(), [], ""
    for word in words:
        if len(line + " " + word) > 16 and line:
            lines.append(line); line = word
        else:
            line = (line + " " + word).strip()
    lines.append(line)
    for n, text in enumerate(lines):
        draw.text((40, 520 + n * 50), text, fill=front, font=font)
    out = BytesIO(); image.save(out, "PNG")
    links.add_file(record, field, SimpleUploadedFile("poster.png", out.getvalue(), content_type="image/png"), None)
"""


def env_for(work):
    return {**os.environ, "DATABASE_URL": "sqlite://", "SQLITE_PATH": str(work / "db.sqlite3"), "MEDIA_ROOT": str(work / "media"),
            "BACKUP_ROOT": str(work / "backups"), "VAULT_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
            "SECRET_KEY": secrets.token_urlsafe(32), "DEBUG": "1", "REQUIRE_2FA": "0", "ALLOW_DEMO_DATA": "",
            "DATAFLUSS_MODULES": "", "TIME_ZONE": "Europe/Berlin", "SERVER_ID": "eu", "TEMPLATE_CATALOG_URL": ""}


def manage(env, *args, code=None):
    command = [PY, "manage.py", *args] if code is None else [PY, "manage.py", "shell", "-v0", "-c", code]
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    if result.returncode:
        sys.exit(result.stderr[-3000:])
    return result.stdout


def serve(env):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = subprocess.Popen([PY, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz/", timeout=1)
            return server, f"http://127.0.0.1:{port}"
        except Exception:
            time.sleep(0.2)
    server.terminate()
    sys.exit("The demo server did not start")


def record_id(env, table, title):
    return manage(env, code=f"from tables.models import Record\nprint(Record.objects.filter(table__key={table!r}, title={title!r}).first().pk)").strip()


def save(raw, target):
    from PIL import Image

    with Image.open(BytesIO(raw)) as image:
        image = image.convert("RGB").resize((1600, round(image.height * 1600 / image.width)), Image.LANCZOS)
        image.save(target, "WEBP", quality=86, method=6)


def shoot(tid, browser):
    work = Path(tempfile.mkdtemp(prefix=f"datafluss-{tid}-"))
    env = env_for(work)
    server = None
    try:
        manage(env, "migrate", "-v0")
        manage(env, "setup_school")
        name = {"buecherei": "Stadtteilbibliothek", "filme": "Unsere Filme", "inventar": "Verein Inventar", "termine": "Turnverein",
                "wiki": "Familienwiki"}[tid]
        manage(env, code=SETUP.format(name=name, password=PASSWORD, tid=tid, extra=json.dumps(EXTRA.get(tid, {}), ensure_ascii=False)))
        if tid == "filme":
            manage(env, code=POSTERS.format(colors=POSTER_COLORS))
        server, url = serve(env)
        context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=2, locale="de-DE", color_scheme="light")
        page = context.new_page()
        page.goto(f"{url}/anmelden/")
        page.fill("#username", "demo")
        page.fill("#password", PASSWORD)
        page.press("#password", "Enter")
        page.wait_for_url(f"{url}/")
        written = []
        for number, (title, path, table, record) in enumerate(SHOTS[tid], start=1):
            address = f"{url}{path}" + (f"?offen={record_id(env, table, record)}" if record else "")
            page.goto(address)
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1200)  # the grid, the panel and the pictures settle
            page.evaluate("document.activeElement && document.activeElement.blur()")  # no focus ring in the picture
            page.mouse.move(0, HEIGHT - 1)
            page.wait_for_timeout(200)
            target = OUT / f"{tid}-{number}.webp"
            save(page.screenshot(), target)
            written.append(target.name)
        context.close()
        return written
    finally:
        if server:
            server.terminate()
        shutil.rmtree(work, ignore_errors=True)


def main():
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    wanted = sys.argv[1:] or list(SHOTS)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        for tid in wanted:
            for old in OUT.glob(f"{tid}-*.webp"):
                old.unlink()
            print(tid, " ".join(shoot(tid, browser)))
        browser.close()


if __name__ == "__main__":
    main()

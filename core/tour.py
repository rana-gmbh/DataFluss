"""The guided tour shown at a user's first sign-in (static/js/tour.js), and again from Hilfe or the "?" button.

Each step points at an element with data-tour="<anchor>" in the page; steps whose element is missing or
hidden (a narrow window, a role without that section) are left out. Modules add their steps through the
hook "tour" (core/modules.py), placed after the step named in "after".
"""
from django.utils.translation import gettext_lazy as _

from . import modules

STEPS = [
    {"anchor": "nav", "title": _("Bereiche"),
     "text": _("Links stehen alle Bereiche, die Ihre Rolle öffnen darf. Was Sie nicht sehen dürfen, erscheint gar nicht erst.")},
    {"anchor": "search", "title": _("Suche"),
     "text": _("Datensätze in allen Bereichen finden: hier klicken oder ⌘K (unter Windows Strg+K) drücken."),
     "touch": _("Datensätze in allen Bereichen finden: hier tippen.")},
    {"anchor": "nav-pupils", "capability": "pupil.view", "title": _("Listen"),
     "text": _("In den Listen ändert ein Doppelklick eine Zelle. Spalten, Filter und Sortierung lassen sich als eigene Ansicht speichern."),
     "touch": _("In den Listen ändert zweimaliges Tippen eine Zelle. Spalten, Filter und Sortierung lassen sich als eigene Ansicht speichern.")},
    {"anchor": "nav-tables", "when": "has_tables", "title": _("Eigene Tabellen"),
     "text": _("Tabellen, die Sie selbst gestalten: mit eigenen Feldern, Verknüpfungen und Berechnungen. Ein Klick öffnet einen Datensatz, ein Doppelklick ändert eine Zelle."),
     "touch": _("Tabellen, die Sie selbst gestalten: mit eigenen Feldern, Verknüpfungen und Berechnungen. Tippen öffnet einen Datensatz, zweimaliges Tippen ändert eine Zelle.")},
    {"anchor": "templates", "capability": "tables.design", "when": "templates_offered", "title": _("Vorlagen"),
     "text": _("Fertige Tabellen samt Datensatzseiten, Druckvorlagen und Ansichten, etwa für Filme, eine Bibliothek, ein Inventar oder ein Wiki. Weitere teilen andere auf templates.datafluss.de; eigene Tabellen lassen sich dort auch teilen.")},
    {"anchor": "nav-reports", "capability": "print.run", "title": _("Drucken"),
     "text": _("Druckvorlagen für Ausweise, Listen und Briefe, mit einem Designer zum Anpassen.")},
    {"anchor": "nav-ai_assistant", "capability": "ai.use", "when": "ai_on", "title": _("KI-Assistent"),
     "text": _("Beschreiben Sie, was Sie brauchen: Der Assistent schlägt Tabellen, Felder oder Datensätze vor, und angewendet wird erst, wenn Sie zustimmen. Jede Änderung lässt sich rückgängig machen.")},
    {"anchor": "nav-settings_home", "capability": "settings.open", "title": _("Einstellungen"),
     "text": _("Tabellen und Felder, Benutzer und Rollen, Sicherung und Synchronisation, Veröffentlichen und KI.")},
    {"anchor": "nav-settings_home", "capability": "publish.manage", "title": _("Veröffentlichen"),
     "text": _("Unter Einstellungen → Veröffentlichen werden ausgewählte Tabellen zu einer Website, die jeder lesen kann: auf einem DataFluss-Server, bei Vercel, GitHub Pages und anderen oder kostenlos auf databases.datafluss.de. Was nicht ausgewählt ist, bleibt hier.")},
    {"anchor": "nav-settings_home", "capability": "ai.use", "when": "ai_off", "title": _("KI, nur wenn Sie wollen"),
     "text": _("Ausgeschaltet, bis Sie sie unter Einstellungen → KI einschalten. Dann hilft ein Assistent beim Gestalten und Füllen, mit Ihrem eigenen Schlüssel oder einem lokalen Modell, und Claude und andere KI-Apps können über MCP mit dieser Datenbank arbeiten.")},
    {"anchor": "database", "title": _("Datenbanken"),
     "text": _("Hier wechseln Sie zwischen den Datenbanken auf diesem Computer.")},
    {"anchor": "sync", "title": _("Abgleich"),
     "text": _("Zeigt, ob der Abgleich mit dem Server läuft. Änderungen ohne Verbindung gehen nicht verloren, sie folgen später.")},
    {"anchor": "account", "title": _("Ihr Konto"),
     "text": _("Sprache, hell oder dunkel, Passwort und Abmelden. Mit dem Fragezeichen startet dieser Rundgang wieder.")},
    {"anchor": "checklist", "title": _("Erste Schritte"),
     "text": _("Diese Liste führt durch die Einrichtung und hakt sich selbst ab.")},
]


def steps_for(user):
    """The steps this user may see, the modules' included, as plain strings for the page."""
    steps = list(STEPS)
    for extra in modules.hooks("tour"):
        for step in extra:
            after = next((i for i, s in enumerate(steps) if s["anchor"] == step.get("after")), len(steps) - 1)
            steps.insert(after + 1, step)
    shown = [s for s in steps if (not s.get("capability") or user.can(s["capability"])) and (not s.get("when") or WHEN[s["when"]](user))]
    # "touch": the text for a touch screen (the iPhone and iPad app), where nobody clicks or presses ⌘K.
    return [{"anchor": s["anchor"], "title": str(s["title"]), "text": str(s["text"]), **({"touch": str(s["touch"])} if s.get("touch") else {})}
            for s in shown]


def _has_tables(user):
    """Own tables in this user's sidebar (tables/services.py nav_items): only then is there something to show."""
    from tables.services import nav_items

    return bool(nav_items(user))


def _templates_offered(user):
    """"Vorlage hinzufügen" is on the page (core/tables_home.html, tables/list.html) only when it offers something."""
    from tables import blueprints

    return blueprints.any_offered()


def _ai_on(user):
    from .models import SchoolSettings

    return SchoolSettings.load().ai_enabled


# Conditions of steps ("when"): a step about something this database does not have would point at nothing.
WHEN = {"has_tables": _has_tables, "templates_offered": _templates_offered, "ai_on": _ai_on, "ai_off": lambda user: not _ai_on(user)}

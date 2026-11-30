# Erste Schritte mit DataFluss

DataFluss ist eine Datenbank für eigene Tabellen – für Sammlungen, Vereine, kleine Firmen und Schulen. Ihre
Daten liegen verschlüsselt auf Ihrem Mac oder PC, funktionieren ohne Internet und lassen sich auf Wunsch mit
einem eigenen Server abgleichen. Diese Seite führt in zehn Minuten von der Installation bis zur ersten
veröffentlichten Tabelle. Ausführlichere Anleitungen (auf Englisch) stehen im Ordner [docs](.).

## 1. Installieren

- **Mac** (macOS 13 oder neuer, Apple silicon): die Datei `DataFluss-<Version>.dmg` von
  [datafluss.de](https://datafluss.de/#download) laden, öffnen und DataFluss in den Ordner *Programme* ziehen.
- **Windows** (10 oder 11, x64): `DataFluss-<Version>-setup.exe` laden und ausführen.

Beide Apps sind signiert und aktualisieren sich selbst. Beim ersten Start erklärt ein kurzer Willkommensgruß
die vier Wege hinein.

## 2. Die erste Datenbank

Klicken Sie links auf **Neue Datenbank** und wählen Sie, womit sie beginnt:

- **Leer** – nur eigene Tabellen, die Sie selbst gestalten.
- **Vorlagen** – fertige Tabellen mit Beispielen, etwa *Filme & Serien*, *Persönliches Wiki*, *Inventar*,
  *Termine* oder *Bibliothek*, dazu die Vorlagen aus dem Katalog auf
  [templates.datafluss.de](https://templates.datafluss.de).
- **Schulverwaltung** – Schüler, Personal, Eltern, Klassen, Geräte und Zugänge.

Geben Sie der Datenbank einen Namen und legen Sie das erste Konto an (Benutzername und Passwort). Die
Datenbank wird verschlüsselt; der Schlüssel liegt im Schlüsselbund des Macs bzw. in der
Windows-Anmeldeinformationsverwaltung, nie im Ordner der Datenbank.

Erst einmal nur umsehen? **Mit erfundenen Daten ausprobieren** legt eine Demo an: eine Vorlage mit ihren
Beispieldaten oder die Schulverwaltung mit erfundenen Personen.

Nach dem ersten Anmelden zeigt ein kurzer **Rundgang**, wo alles ist. Sie finden ihn jederzeit wieder unter
**Hilfe** (das Fragezeichen links unten).

## 3. Eine Vorlage hinzufügen

Auf der Startseite und neben jeder Tabellenliste steht **Vorlage hinzufügen …**. Dort sehen Sie die
mitgelieferten Vorlagen und den Vorlagenkatalog. Jede Vorlage zeigt vorab, welche Tabellen, Felder,
Datensatzseiten, Druckvorlagen und Ansichten sie mitbringt; **Anwenden** legt sie an. Danach gehört alles
Ihnen und lässt sich frei ändern. Erscheint später eine neue Version einer Vorlage, ergänzt DataFluss nur, was
fehlt.

## 4. Eigene Tabellen

- **Tabelle gestalten**: Felder anlegen (Text, Zahl, Datum, Auswahl, Bild, Datei, Verknüpfung zu anderen
  Tabellen, Formel …) und die Datensatzseite in Reitern und Abschnitten anordnen.
- **Neuer Datensatz** legt einen Eintrag an. Ein Klick in der Liste öffnet ihn, ein Doppelklick ändert die
  Zelle direkt.
- Filtern, sortieren, zwischen **Liste** und **Galerie** wechseln und das Ergebnis mit **Ansicht speichern**
  festhalten.
- **Importieren** übernimmt Excel- und CSV-Dateien, **Excel** und **CSV** exportieren.
- **Druckvorlagen** machen aus Datensätzen PDFs, etwa Etiketten oder Listen.

Mehr dazu: [tables.md](tables.md).

## 5. Sichern

Unter **Verwaltung → Sicherung** richten Sie regelmäßige Sicherungen in einen Ordner ein, mit einem eigenen
Passwort, oder sichern mit **Jetzt sichern** sofort. Zurück holen Sie eine Sicherung im Startfenster der App mit
**Sicherung importieren** – auch auf einem anderen Computer.

## 6. Mit mehreren Computern arbeiten

Ein DataFluss-Server macht dieselben Daten für mehrere Personen und Computer verfügbar – im Browser und in den
Apps. Er läuft als Docker-Image, etwa mit Coolify ([server.md](server.md)). In der App verbindet
**Mit Server verbinden** eine Kopie, die auch ohne Internet funktioniert und sich abgleicht, sobald der Server
erreichbar ist. Was jemand sehen und ändern darf, regeln Rollen ([roles.md](roles.md)).

## 7. Als Website veröffentlichen

Unter **Einstellungen → Veröffentlichen → Neue Veröffentlichung** wählen Sie Tabellen und Felder aus. DataFluss
baut daraus eine Website zum Lesen, mit Galerie, einer Seite je Datensatz und Suche. Ziele sind unter anderem
eine ZIP-Datei, dieser Server, das kostenlose DataFluss-Hosting unter
[databases.datafluss.de](https://databases.datafluss.de), WebDAV, FTP, SFTP, S3, Netlify, Vercel und GitHub
Pages. **Vorschau erstellen** zeigt die Website, bevor etwas öffentlich wird. Mehr dazu:
[publish.md](publish.md).

## 8. KI, nur wenn Sie wollen

DataFluss funktioniert vollständig ohne KI, und sie ist aus, bis jemand sie unter **Einstellungen → KI**
einschaltet. Dann hilft der **KI-Assistent** mit Ihrem eigenen Schlüssel (Anthropic, OpenAI) oder einem lokalen
Modell beim Gestalten und Füllen von Tabellen; über den **MCP-Server** arbeiten auch Claude Desktop, Claude Code
oder die Codex CLI mit Ihrer Datenbank. Änderungen der KI lassen sich unter **Einstellungen → KI** zurücknehmen. Mehr dazu: [ai.md](ai.md).

## Fragen und Fehler

Fehler und Wünsche gern als [Issue auf GitHub](https://github.com/rana-gmbh/DataFluss/issues).

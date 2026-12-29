# AI_HANDOFF.md
# Übergabe: Alias-Suche in der Einkaufsliste

Stand: 29.12.2026  
Repository: `misterm2310/einkaufslisten-card`

## Ergebnis

Der von Marco gemeldete Fehler bei der Suche über Produkt-Spitznamen ist mit **2.76.35-beta.4** behoben. Marco hat die Beta installiert und den konkreten Anwendungsfall erfolgreich getestet: **„Butter“ findet „Sonnenblumen-Margarine“ über den gespeicherten Spitznamen „Butter, Margarine“.** Auch die Suche im Bereich **„Erledigt“** funktioniert.

## Fehlerbild

- Produkt im Produktkatalog: `Sonnenblumen-Margarine`
- Gespeicherter Spitzname: `Butter, Margarine`
- Suchbegriff: `Butter`
- Vorher: Der Treffer erschien weder zuverlässig in den Vorschlägen des normalen Eingabefelds noch bei der Suche unter „Erledigt“.

## Umgesetzte Korrektur in Beta 2.76.35-beta.4

- Kommagetrennte Spitznamen werden bei der Suche in einzelne Alias-Begriffe zerlegt.
- Der Alias-Abgleich berücksichtigt Groß-/Kleinschreibung nicht.
- Alias-Treffer erhalten bei den Eingabevorschlägen eine höhere Priorität, damit sie nicht von anderen Treffern verdrängt werden.
- Die Suche unter „Erledigt“ berücksichtigt ebenfalls die Produkt-Spitznamen.
- Ein Regressionstest prüft den konkreten Fall mit „Sonnenblumen-Margarine“, dem Alias „Butter, Margarine“ und konkurrierenden Treffern „Butterkäse“ und „Butterkekse“.

## Veröffentlichung und Prüfungen

- Version: `2.76.35-beta.4`
- Release-Tag: `v2.76.35-beta.4`
- Release: https://github.com/misterm2310/einkaufslisten-card/releases/tag/v2.76.35-beta.4
- ZIP: https://github.com/misterm2310/einkaufslisten-card/releases/download/v2.76.35-beta.4/einkaufsliste.zip
- Branch: ausschließlich `beta`
- Commit: `4c43321c0a725d3f36f46e85a9864853b790e884`
- GitHub Actions Run: https://github.com/misterm2310/einkaufslisten-card/actions/runs/52395494419
- Erfolgreiche Prüfungen: `hacs`, `oberflaeche`, `tests` und `hassfest`.
- Nutzerprüfung: Marco hat am 29.12.2026 bestätigt: **„hat geklappt“**.

## Branch- und Freigabestatus

- Die Korrektur und das Beta-Release liegen auf `beta`.
- `main` wurde für diese Korrektur nicht verändert und nicht mit der Beta zusammengeführt.
- Diese Datei ist ausschließlich eine Arbeitsübergabe und ändert keinen Produktcode.
- Die Bestätigung von Marco bezieht sich auf den beschriebenen Fehlerfall und Beta 2.76.35-beta.4.
- Für weitere Codeänderungen, Builds, Commits, Pushes oder Veröffentlichungen ist eine neue, zum Auftrag passende ausdrückliche Freigabe erforderlich. Diese Übergabe ist keine neue Entwicklungsfreigabe.

## Hinweise für Claude

1. Vor einer Fortsetzung zuerst diese Übergabe, die zentrale `AI_WORKFLOW.md` in `meine_sammlungen` und alle projektspezifischen Regeln lesen.
2. Aktuellen Stand von `main` und `beta` sowie den letzten Commit erneut prüfen.
3. Bereits erledigte Änderungen nicht erneut ausführen oder überschreiben.
4. `main` nicht verändern, nur weil die Beta vom Nutzer bestätigt wurde.
5. Bei einem neuen Fehler zunächst den konkreten Fehler reproduzieren und die betroffenen Suchpfade prüfen. Keine pauschalen Refactorings.

# Appalti – gare e fornitori

Sito riservato (protetto da password) con le gare italiane aperte da TED sui temi:
ristrutturazione/riqualificazione, restauro, efficientamento energetico, BIM.

- `scripts/fetch_ted.py` scarica gli avvisi da TED ed estrae requisiti, esclusioni e documenti dall'XML.
- `scripts/build.py` genera la pagina da `site/template.html`.
- `.github/workflows/aggiorna.yml` gira ogni giorno, cifra la pagina con il segreto `SITE_PASSWORD` e la pubblica su GitHub Pages.

Per aggiornare subito: scheda **Actions** → "Aggiorna gare e pubblica" → **Run workflow**.

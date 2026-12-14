#!/usr/bin/env python3
"""Inserisce data/gare.json nel template e scrive site/index.html (non cifrato)."""
import json
from pathlib import Path

from datetime import date, timedelta

dati = json.loads(Path("data/gare.json").read_text(encoding="utf-8"))
# solo bandi che scadono tra almeno 10 giorni (o senza scadenza indicata)
limite = (date.today() + timedelta(days=10)).isoformat()
dati["gare"] = [g for g in dati["gare"] if not g.get("scadenza") or g["scadenza"] >= limite]
# < evita che un "</script>" nei dati chiuda lo script
blob = json.dumps(dati, ensure_ascii=False).replace("<", "\\u003c")
html = Path("site/template.html").read_text(encoding="utf-8").replace("__DATA__", blob)
Path("dist").mkdir(exist_ok=True)
Path("dist/index.html").write_text(html, encoding="utf-8")
print("dist/index.html scritto,", len(dati["gare"]), "gare")

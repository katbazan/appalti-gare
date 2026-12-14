#!/usr/bin/env python3
"""Scarica da TED le gare italiane aperte sui temi di interesse e ne estrae
requisiti, cause di esclusione e documenti di gara dall'XML eForms.
Scrive data/gare.json. Solo libreria standard."""
import html
import json
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

API = "https://api.ted.europa.eu/v3/notices/search"
GIORNI = int(sys.argv[1]) if len(sys.argv) > 1 else 45

CPV = {
    "Ristrutturazione / riqualificazione": ["45454000", "45453000", "45453100", "45262700"],
    "Restauro": ["45454100", "45212350"],
    "Efficientamento energetico": ["45321000", "71314300", "71314000", "45261215", "45331000"],
    "BIM": ["71220000", "71320000", "71355000"],
}
PAROLE = {
    "Ristrutturazione / riqualificazione": ["ristruttur", "riqualific", "recupero", "adeguamento sismico", "manutenzione straordinaria"],
    "Restauro": ["restauro", "restaur", "consolidamento", "convento", "palazzo storico"],
    "Efficientamento energetico": ["efficientamento", "energetic", "fotovoltaic", "cappotto", "pannelli solari", "isolamento termico"],
    "BIM": ["bim", "building information"],
}
CAMPI = ["publication-number", "notice-title", "buyer-name", "publication-date",
         "deadline-receipt-tender-date-lot", "notice-type", "links"]


def post(body):
    req = urllib.request.Request(API, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def get(url):
    req = urllib.request.Request(url, headers={"Accept": "application/xml"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def cerca():
    codici = " ".join(c for lst in CPV.values() for c in lst)
    da = (date.today() - timedelta(days=GIORNI)).strftime("%Y%m%d")
    query = (f"buyer-country=ITA AND classification-cpv IN ({codici}) "
             f"AND publication-date>={da}")
    # ricerca testuale BIM separata
    query_bim = (f'buyer-country=ITA AND FT~("BIM" OR "building information model*") '
                 f"AND publication-date>={da}")
    visti, out = set(), []
    for q in (query, query_bim):
        pagina = 1
        while True:
            try:
                r = post({"query": q, "fields": CAMPI, "limit": 100, "page": pagina,
                          "scope": "ACTIVE", "checkQuerySyntax": False})
            except Exception as e:  # una ricerca fallita non blocca l'altra
                print("ricerca fallita:", q[:60], e, file=sys.stderr)
                break
            notices = r.get("notices", [])
            for n in notices:
                if n["publication-number"] not in visti:
                    visti.add(n["publication-number"])
                    out.append(n)
            if len(notices) < 100:
                break
            pagina += 1
    return out


def locale(tag):
    return tag.rsplit("}", 1)[-1]


def testo(el):
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def estrai_xml(raw):
    """Requisiti, esclusioni, documenti, importo dall'XML eForms (UBL)."""
    res = {"requisiti": [], "esclusioni": [], "documenti": [], "importo": None, "oggetto": ""}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return res
    for el in root.iter():
        nome = locale(el.tag)
        if nome == "SpecificTendererRequirement":
            codice, desc = "", []
            for f in el.iter():
                if locale(f.tag) == "TendererRequirementTypeCode":
                    codice = (f.text or "").strip()
                    lista = f.get("listName", "")
                    if "exclusion" in lista:
                        codice = "excl:" + codice
                elif locale(f.tag) == "Description":
                    desc.append(testo(f))
            riga = " – ".join(d for d in desc if d)
            if codice.startswith("excl:"):
                res["esclusioni"].append((codice[5:], riga))
            elif riga:
                res["requisiti"].append(riga)
        elif nome == "ExternalReference":
            for f in el:
                if locale(f.tag) == "URI" and (f.text or "").startswith("http"):
                    res["documenti"].append(f.text.strip())
        elif nome == "EstimatedOverallContractAmount" and res["importo"] is None:
            try:
                res["importo"] = float(el.text)
            except (TypeError, ValueError):
                pass
    # requisiti anche da TendererQualificationRequest con descrizione diretta
    for el in root.iter():
        if locale(el.tag) == "TendererQualificationRequest":
            for f in el:
                if locale(f.tag) == "Description":
                    t = testo(f)
                    if t and t not in res["requisiti"]:
                        res["requisiti"].append(t)
    res["documenti"] = list(dict.fromkeys(res["documenti"]))
    return res


def temi(titolo):
    t = titolo.lower()
    trovati = [tema for tema, parole in PAROLE.items() if any(p in t for p in parole)]
    return trovati or ["Altro (da CPV)"]


def tipo(titolo):
    t = titolo.lower()
    if any(k in t for k in ("servizi di architettura", "progettazione", "direzione lavori", "servizi di ingegneria", "verifica")):
        return "Servizi di architettura e ingegneria"
    if "concessione" in t or "partenariato" in t:
        return "Concessioni e PPP"
    if "accordo quadro" in t:
        return "Accordi quadro"
    return "Lavori"


def pulisci(s):
    return html.unescape(s or "").strip()


def main():
    gare = []
    for n in cerca():
        nt = n.get("notice-type", "")
        if not nt.startswith("cn-"):  # solo bandi, non aggiudicazioni/modifiche
            continue
        num = n["publication-number"]
        titolo = pulisci((n.get("notice-title") or {}).get("ita")
                         or next(iter((n.get("notice-title") or {}).values()), ""))
        ente = pulisci(((n.get("buyer-name") or {}).get("ita") or [""])[0])
        dettagli = {"requisiti": [], "esclusioni": [], "documenti": [], "importo": None}
        xml_url = ((n.get("links") or {}).get("xml") or {}).get("MUL")
        if xml_url:
            try:
                dettagli = estrai_xml(get(xml_url))
            except Exception as e:
                print("xml non letto", num, e, file=sys.stderr)
            time.sleep(0.3)
        gare.append({
            "id": num,
            "titolo": titolo,
            "ente": ente,
            "tipo": tipo(titolo),
            "temi": temi(titolo),
            "pubblicazione": (n.get("publication-date") or "")[:10],
            "scadenza": ((n.get("deadline-receipt-tender-date-lot") or [""])[0])[:10],
            "importo": dettagli["importo"],
            "requisiti": dettagli["requisiti"],
            "esclusioni": dettagli["esclusioni"],
            "documenti": dettagli["documenti"],
            "link": f"https://ted.europa.eu/it/notice/-/detail/{num}",
            "pdf": ((n.get("links") or {}).get("pdf") or {}).get("ITA", ""),
        })
    gare.sort(key=lambda g: (g["scadenza"] or "9999", g["id"]))
    Path("data").mkdir(exist_ok=True)
    Path("data/gare.json").write_text(
        json.dumps({"aggiornato": date.today().isoformat(), "gare": gare},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(gare)} gare scritte")


if __name__ == "__main__":
    main()

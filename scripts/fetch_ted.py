#!/usr/bin/env python3
"""Scarica da TED le gare italiane aperte sui temi di interesse e ne estrae
requisiti, cause di esclusione e documenti di gara dall'XML eForms.
Scrive data/gare.json. Solo libreria standard."""
import html
import json
import os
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
    "Progettazione e servizi tecnici": ["71221000", "71222000", "71223000", "71240000", "71241000",
                                        "71242000", "71245000", "71246000", "71247000", "71248000",
                                        "71250000", "71251000", "71321000"],
}
PAROLE = {
    "Ristrutturazione / riqualificazione": ["ristruttur", "riqualific", "recupero", "adeguamento sismico", "manutenzione straordinaria"],
    "Restauro": ["restauro", "restaur", "consolidamento", "convento", "palazzo storico"],
    "Efficientamento energetico": ["efficientamento", "energetic", "fotovoltaic", "cappotto", "pannelli solari", "isolamento termico"],
    "BIM": ["bim", "building information"],
}
CAMPI = ["publication-number", "notice-title", "buyer-name", "publication-date",
         "deadline-receipt-tender-date-lot", "notice-type", "links", "classification-cpv"]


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


ITA = {"languageID": "ITA"}


def figli(el, nome):
    return [f for f in el if locale(f.tag) == nome]


def primo_testo(el, nome):
    for f in el.iter():
        if locale(f.tag) == nome and (f.text or "").strip():
            return testo(f)
    return ""


FONTE = {
    "epo-notice": "nell'avviso",
    "epo-procurement-document": "nei documenti di gara (disciplinare)",
    "epo-sub-espd": "nel DGUE",
}


def estrai_xml(raw):
    """Tutto ciò che l'avviso eForms dice su partecipazione ed esclusione."""
    res = {"requisiti": [], "esclusioni": [], "documenti": [], "importo": None,
           "natura": "", "descrizioni": [], "note": [], "criteri": [],
           "garanzia": "", "fonte_requisiti": "", "fonte_esclusioni": "",
           "procedura": "", "piattaforma": "", "pmi": False, "lotti": 0}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return res
    for el in root.iter():
        nome = locale(el.tag)
        if nome == "SpecificTendererRequirement":
            codice, lista = "", ""
            for f in el:
                if locale(f.tag) == "TendererRequirementTypeCode":
                    codice, lista = (f.text or "").strip(), f.get("listName", "")
            desc = primo_testo(el, "Description")
            if lista == "exclusion-ground" or (not lista and desc):
                if desc and desc not in res["esclusioni"]:
                    res["esclusioni"].append(desc)
            elif lista == "exclusion-grounds-source":
                res["fonte_esclusioni"] = FONTE.get(codice, codice)
            elif lista == "selection-criteria-source":
                res["fonte_requisiti"] = FONTE.get(codice, codice)
        elif nome == "SelectionCriteria":
            codice = primo_testo(el, "TendererRequirementTypeCode")
            desc = primo_testo(el, "Description")
            parte = codice.split("-")[1] if codice.count("-") else ""
            etichetta = {"suit": "Idoneità professionale",
                         "stand": "Capacità economica e finanziaria",
                         "abil": "Capacità tecniche e professionali"}.get(parte, "Requisito")
            riga = desc if desc.lower().startswith(etichetta.lower()) else (f"{etichetta}: {desc}" if desc else etichetta)
            if riga not in res["requisiti"]:
                res["requisiti"].append(riga)
        elif nome == "ProcurementTypeCode" and el.get("listName") == "contract-nature" and not res["natura"]:
            res["natura"] = (el.text or "").strip()
        elif nome == "ProcedureCode" and not res["procedura"]:
            res["procedura"] = (el.text or "").strip()
        elif nome == "ProcurementProject":
            for f in el:
                if locale(f.tag) in ("Description", "Note") and (f.text or "").strip():
                    t = testo(f)
                    dest = res["note"] if locale(f.tag) == "Note" else res["descrizioni"]
                    if t not in dest:
                        dest.append(t)
            for loc in figli(el, "RealizedLocation"):
                for f in figli(loc, "Description"):
                    t = testo(f)
                    if t and not t.lower().startswith("persona di contatto") and t not in res["descrizioni"]:
                        res["descrizioni"].append(t)
        elif nome == "ProcurementProjectLot":
            res["lotti"] += 1
        elif nome == "SubordinateAwardingCriterion":
            n = primo_testo(el, "Name") or primo_testo(el, "AwardingCriterionTypeCode")
            peso = primo_testo(el, "ParameterNumeric")
            riga = f"{n}: {peso} punti" if peso else n
            if riga and riga not in res["criteri"]:
                res["criteri"].append(riga)
        elif nome == "RequiredFinancialGuarantee" and not res["garanzia"]:
            if primo_testo(el, "GuaranteeTypeCode") == "true":
                res["garanzia"] = primo_testo(el, "Description") or "richiesta"
        elif nome == "SMESuitableIndicator" and (el.text or "").strip() == "true":
            res["pmi"] = True
        elif nome == "TenderRecipientParty" and not res["piattaforma"]:
            res["piattaforma"] = primo_testo(el, "EndpointID")
        elif nome == "ExternalReference":
            for f in el:
                if locale(f.tag) == "URI" and (f.text or "").startswith("http"):
                    res["documenti"].append(f.text.strip())
        elif nome == "EstimatedOverallContractAmount" and res["importo"] is None:
            try:
                res["importo"] = float(el.text)
            except (TypeError, ValueError):
                pass
    res["documenti"] = list(dict.fromkeys(res["documenti"]))
    return res


SOA = re.compile(r"\b(OG\s?\d{1,2}|OS\s?\d{1,2}(?:-[AB])?)\b")
ID_OPERE = re.compile(r"\b(E\.\d{2}|S\.\d{2}|IA\.\d{2}|V\.\d{2}|D\.\d{2}|P\.\d{2}|T\.\d{2})\b")


def analisi(g, d):
    """Lettura ragionata per un'architetta libera professionista."""
    testo_tot = " ".join([g["titolo"]] + d["descrizioni"] + d["note"] + d["requisiti"] + d["esclusioni"])
    t = testo_tot.lower()
    servizi = d["natura"] == "services" or g["tipo"] == "Servizi di architettura e ingegneria"
    lavori = d["natura"] == "works" or (not servizi and g["tipo"] in ("Lavori", "Accordi quadro"))
    integrato = lavori and any(k in t for k in ("progettazione esecutiva", "appalto integrato", "progettazione e esecuzione", "progettazione ed esecuzione"))
    imp = d["importo"] or 0
    pro, contro, verifica = [], [], []

    if servizi:
        pro.append("Servizio tecnico di architettura/ingegneria: puoi partecipare come professionista singola, studio associato o in raggruppamento (RTP).")
        pro.append("Requisiti di base: laurea in architettura, abilitazione e iscrizione all'Ordine; regolarità contributiva (Inarcassa).")
        if imp >= 140000:
            verifica.append("Importo sopra 140.000 €: di solito si chiedono servizi analoghi negli ultimi 10 anni per categorie e ID opere (All. II.12 D.Lgs. 36/2023), più fatturato o polizza professionale.")
        if imp >= 500000:
            contro.append(f"Importo elevato ({imp:,.0f} €): da sola è difficile avere servizi analoghi sufficienti. Valuta un RTP con altri professionisti.".replace(",", "."))
        if any(k in t for k in ("direzione lavori", "direzione dei lavori", "coordinamento della sicurezza", "csp", "cse")):
            verifica.append("Include direzione lavori e/o coordinamento sicurezza: per la sicurezza serve l'abilitazione ex D.Lgs. 81/2008 (corso 120 ore + aggiornamenti), altrimenti va un partner che la abbia.")
        if any(k in t for k in ("impianti", "strutture", "strutturale", "antincendio", "adeguamento sismico", "prevenzione incendi")):
            verifica.append("Ci sono prestazioni strutturali/impiantistiche/antincendio: servono professionisti con quelle competenze (ingegnere strutturista, impiantista, tecnico antincendio iscritto negli elenchi del Ministero dell'Interno).")
    elif integrato:
        pro.append("Appalto integrato (progettazione + lavori): puoi entrare come progettista indicato o associato dall'impresa di costruzioni.")
        contro.append("Da sola non puoi presentare offerta: l'offerente dev'essere un'impresa con attestazione SOA.")
    elif lavori:
        contro.append("Appalto di soli lavori: serve un'impresa con attestazione SOA nelle categorie richieste. Una professionista non può partecipare come offerente.")
        pro.append("Puoi proporti all'impresa che vince come direttrice tecnica o consulente, oppure seguire la stazione appaltante per i futuri incarichi di direzione lavori.")
    else:
        verifica.append("Natura del contratto non chiara dall'avviso: controlla il disciplinare.")

    soa = sorted(set(m.replace(" ", "") for m in SOA.findall(testo_tot)))
    if soa:
        (contro if not servizi else verifica).append("Categorie SOA citate: " + ", ".join(soa) + ".")
    ids = sorted(set(ID_OPERE.findall(testo_tot)))
    if ids:
        verifica.append("ID opere citati: " + ", ".join(ids) + ". Servono servizi già svolti in queste categorie (E.22 è il restauro di beni vincolati).")
    if "bim" in t or "building information" in t:
        verifica.append("Richiesto o premiato l'uso del BIM: tieni pronte certificazioni (es. UNI 11337) ed esempi di progetti BIM.")
    if "vincolat" in t or "restauro" in t or "beni culturali" in t:
        verifica.append("Intervento su beni tutelati: di norma il progettista dev'essere architetto (art. 52 R.D. 2537/1925), un punto a tuo favore.")
    if "giovane professionista" in t:
        verifica.append("Richiesto un giovane professionista nel raggruppamento.")
    if d["criteri"]:
        verifica.append("Criteri di aggiudicazione: " + "; ".join(d["criteri"]) + ".")
    if d["garanzia"]:
        verifica.append("Garanzia richiesta: " + d["garanzia"])
    for r in d["requisiti"]:
        verifica.append("Dall'avviso – " + r)
    if d["fonte_requisiti"] and "avviso" not in d["fonte_requisiti"]:
        verifica.append(f"I requisiti speciali sono {d['fonte_requisiti']}: leggi lì soglie di fatturato e servizi analoghi.")

    esclusioni = list(d["esclusioni"])
    esclusioni.append("Cause generali (artt. 94–98 D.Lgs. 36/2023): condanne, irregolarità fiscali/contributive (anche Inarcassa), conflitti di interesse, gravi illeciti professionali.")
    if lavori:
        esclusioni.append("Mancanza di attestazione SOA adeguata (per l'impresa offerente).")
    esclusioni.append("Offerta non firmata digitalmente o non caricata sulla piattaforma telematica entro la scadenza.")
    return {"pro": pro, "contro": contro, "verifica": verifica, "esclusioni": esclusioni}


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


def analisi_make():
    """Analisi dei disciplinari fatte dallo scenario Make (Gemini), lette dal webhook
    privato MAKE_WEBHOOK_URL. Una riga per gara: chiave TAB analisi(base64) TAB pdf(base64) TAB data."""
    url = os.environ.get("MAKE_WEBHOOK_URL", "").strip()
    if not url:
        print("::warning::MAKE_WEBHOOK_URL assente: salto le analisi dei disciplinari", file=sys.stderr)
        return {}, []
    import base64
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=90) as r:
            righe = r.read().decode("utf-8").splitlines()
    except Exception as e:
        print("::warning::Make non raggiungibile:", e, file=sys.stderr)
        return {}, []
    dec = lambda x: base64.b64decode(x).decode("utf-8", "replace") if x else ""
    out, fornitori = {}, []
    for riga in righe:
        p = riga.split("\t")
        if p[0] == "#FORNITORI" and len(p) > 1:
            try:
                fornitori = leggi_fornitori(json.loads(dec(p[1])))
            except ValueError as e:
                print("::warning::foglio fornitori non leggibile:", e, file=sys.stderr)
            continue
        if len(p) < 4 or not p[0]:
            continue
        try:
            testo_ai = re.sub(r"^```(json)?|```$", "", dec(p[1]).strip()).strip()
            a = json.loads(testo_ai)
        except ValueError:
            continue
        if not isinstance(a, dict):
            continue
        for k in ("inclusi", "esclusi", "requisiti", "scadenze", "lotti"):
            v = a.get(k) or []
            a[k] = [str(x) for x in v] if isinstance(v, list) else [str(v)]
        a["disciplinare"] = dec(p[2])
        a["data"] = p[3][:10]
        out[p[0]] = a
    print(f"::notice::{len(out)} analisi di disciplinari da Make, {len(fornitori)} fornitori", file=sys.stderr)
    return out, fornitori


# colonne del foglio "Database fornitori gare" (riga 1 = intestazioni)
COL_FORN = {"data ricezione": "data", "azienda": "azienda", "nome referente": "referente",
            "email": "email", "telefono": "telefono", "tipo di prodotto/servizio": "tipo",
            "località": "localita", "localita": "localita", "descrizione": "descrizione", "sito": "sito"}
# indirizzi dello studio (secret opzionale, separati da virgola): non sono fornitori
MAIL_STUDIO = {m.strip().lower() for m in os.environ.get("MAIL_STUDIO", "").split(",") if m.strip()}


def leggi_fornitori(valori):
    """Righe del foglio -> elenco di fornitori, uniti per email (o nome azienda)."""
    if isinstance(valori, dict):
        valori = valori.get("values") or []
    if not valori:
        return []
    chiavi = [COL_FORN.get(str(h).strip().lower(), "") for h in valori[0]]
    uniti = {}
    for r in valori[1:]:
        f = {}
        for k, v in zip(chiavi, r):
            v = str(v or "").strip()
            if k and v and v not in ("{}", "[]", "null"):
                f[k] = v
        email = f.get("email", "").lower()
        if email in MAIL_STUDIO:
            f.pop("email")
            email = ""
        if not f.get("azienda") and not email:
            continue
        chiave = email or f["azienda"].lower()
        if chiave in uniti:
            g = uniti[chiave]
            for k, v in f.items():
                if k == "tipo" and v.lower() not in g.get("tipo", "").lower():
                    g["tipo"] = (g.get("tipo", "") + ", " + v).strip(", ")
                elif k == "data":
                    g[k] = max(g.get(k, ""), v)
                elif not g.get(k) or (k in ("azienda", "descrizione") and len(v) > len(g[k])):
                    g[k] = v
        else:
            uniti[chiave] = f
    out = sorted(uniti.values(), key=lambda f: (f.get("azienda") or f.get("referente") or "").lower())
    for f in out:
        s = f.get("sito", "")
        if s and not s.startswith("http"):
            f["sito"] = "https://" + s
    return out


ANAC = "https://pubblicitalegale.anticorruzione.it/api/v0/avvisi"
RX_ANAC = re.compile(r"architett|ingegneria|progettazion|restaur|ristruttur|riqualific|efficientamento|"
                     r"energetic|fotovoltaic|\bbim\b|building information|recupero|consolidamento|"
                     r"adeguamento sismico|miglioramento sismico|manutenzione straordinaria", re.I)


def cerca_anac(giorni):
    """Bandi italiani (anche sotto soglia UE) dalla piattaforma ANAC di pubblicità legale."""
    oggi = date.today()
    da = (oggi - timedelta(days=giorni)).strftime("%d/%m/%Y")
    a = oggi.strftime("%d/%m/%Y")
    out, pagina = [], 0
    ponte = os.environ.get("MAKE_WEBHOOK_URL", "").strip()
    while pagina < 60:
        if ponte:  # ANAC rifiuta i server di GitHub: la richiesta passa dallo scenario Make
            url = f"{ponte}?anac=1&da={da}&a={a}&page={pagina}"
        else:
            url = f"{ANAC}?dataPubblicazioneStart={da}&dataPubblicazioneEnd={a}&page={pagina}&size=100&codiceScheda=2,4"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=60) as r:
                dati = json.load(r)
        except Exception as e:
            print("::warning::ANAC non raggiungibile:", e, file=sys.stderr)
            break
        for av in dati.get("content", []):
            if not av.get("attivo", True) or av.get("oscurato"):
                continue
            scad = (av.get("dataScadenza") or "")[:10]
            if scad and scad < oggi.isoformat():
                continue
            tpl = ((av.get("templates") or [{}])[0].get("template") or {})
            meta = tpl.get("metadata") or {}
            if meta.get("link_eform_ted"):
                continue  # gia' su TED
            sez = {x.get("name", "")[:6]: x for x in tpl.get("sections") or []}
            ente = ""
            for sa in ((sez.get("SEZ. A") or {}).get("fields") or {}).get("soggetti_sa") or []:
                ente = sa.get("denominazione_amministrazione") or ente
            gen = (sez.get("SEZ. B") or {}).get("fields") or {}
            lotti = (sez.get("SEZ. C") or {}).get("items") or []
            if not lotti:
                continue
            testo_tot = " ".join([meta.get("descrizione") or ""] + [f"{l.get('cpv','')} {l.get('descrizione','')}" for l in lotti])
            nature = {l.get("natura_principale", "") for l in lotti}
            if nature == {"Forniture"} or not RX_ANAC.search(testo_tot):
                continue
            out.append({"av": av, "meta": meta, "gen": gen, "lotti": lotti, "ente": ente, "scad": scad})
        if dati.get("last", True) or pagina + 1 >= dati.get("totalPages", 0):
            break
        pagina += 1
    print(f"::notice::ANAC: {len(out)} bandi pertinenti", file=sys.stderr)
    return out


def gara_da_anac(x):
    av, lotti = x["av"], x["lotti"]
    titolo = pulisci(x["meta"].get("descrizione") or lotti[0].get("descrizione") or "")
    serv_arch = any("architett" in (l.get("cpv") or "").lower() or "ingegneria" in (l.get("cpv") or "").lower()
                    for l in lotti)
    nature = [l.get("natura_principale", "") for l in lotti]
    natura = "services" if "Servizi" in nature else ("works" if "Lavori" in nature else "")
    importo = sum(float(l.get("valore_complessivo_stimato") or 0) for l in lotti) or None
    doc = x["gen"].get("documenti_di_gara_link") or lotti[0].get("documenti_di_gara_link") or ""
    luogo = lotti[0].get("luogo_istat") or lotti[0].get("luogo_nuts") or ""
    criteri = sorted({l.get("criteri_aggiudicazione") for l in lotti if l.get("criteri_aggiudicazione")})
    d = estrai_xml(b"")
    d.update({"natura": natura, "importo": importo, "documenti": [doc] if doc else [],
              "descrizioni": [pulisci(l.get("descrizione") or "") for l in lotti][:5],
              "criteri": [f"criterio: {c}" for c in criteri], "lotti": len(lotti),
              "procedura": x["gen"].get("tipo_procedura_aggiudicazione", "")})
    g = {
        "id": "ANAC-" + (lotti[0].get("cig") or av.get("idAvviso", "")[:8]),
        "fonte": "ANAC",
        "titolo": titolo,
        "ente": pulisci(x["ente"]),
        "tipo": "Servizi di architettura e ingegneria" if serv_arch else ("Lavori" if natura == "works" else tipo(titolo)),
        "temi": temi(titolo + " " + " ".join(l.get("cpv") or "" for l in lotti)),
        "pubblicazione": (av.get("dataPubblicazione") or "")[:10],
        "scadenza": x["scad"],
        "importo": importo,
        "requisiti": [], "esclusioni": [],
        "documenti": d["documenti"],
        "link": f"https://pubblicitalegale.anticorruzione.it/bandi/{av.get('idAvviso', '')}",
        "pdf": "",
        "descrizione": " ".join(d["descrizioni"])[:1500] + (f" Luogo: {luogo}." if luogo else ""),
        "note": f"Procedura: {d['procedura']}." if d["procedura"] else "",
        "piattaforma": doc,
    }
    g["analisi"] = analisi(g, d)
    return g


def primo_cpv(n):
    c = n.get("classification-cpv") or []
    return c[0] if c else ""


def main():
    gare = []
    ai, fornitori = analisi_make()
    for n in cerca():
        nt = n.get("notice-type", "")
        if not nt.startswith("cn-"):  # solo bandi, non aggiudicazioni/modifiche
            continue
        num = n["publication-number"]
        titolo = pulisci((n.get("notice-title") or {}).get("ita")
                         or next(iter((n.get("notice-title") or {}).values()), ""))
        ente = pulisci(((n.get("buyer-name") or {}).get("ita") or [""])[0])
        dettagli = estrai_xml(b"")
        xml_url = ((n.get("links") or {}).get("xml") or {}).get("MUL")
        if xml_url:
            try:
                dettagli = estrai_xml(get(xml_url))
            except Exception as e:
                print("xml non letto", num, e, file=sys.stderr)
            time.sleep(0.3)
        g = {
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
            "fonte": "TED",
            "link": f"https://ted.europa.eu/it/notice/-/detail/{num}",
            "pdf": ((n.get("links") or {}).get("pdf") or {}).get("ITA", ""),
            "descrizione": " ".join(dettagli["descrizioni"])[:1500],
            "note": " ".join(dettagli["note"])[:1000],
            "piattaforma": dettagli["piattaforma"],
        }
        if dettagli["natura"] == "services" and g["tipo"] == "Lavori":
            g["tipo"] = "Servizi di architettura e ingegneria" if any(
                c.startswith("71") for c in [primo_cpv(n)]) else "Servizi"
        g["analisi"] = analisi(g, dettagli)
        if num in ai:
            g["ai"] = ai[num]
        gare.append(g)
    # stato tra un controllo e l'altro (cache di GitHub Actions, non nel repository)
    stato_f = Path(".cache/stato.json")
    stato = json.loads(stato_f.read_text()) if stato_f.exists() else {}
    anac = {g["id"]: g for g in stato.get("anac", []) if not g.get("scadenza") or g["scadenza"] >= date.today().isoformat()}
    finestra = 7 if anac else 30  # dopo il primo giro bastano gli ultimi giorni
    for x in cerca_anac(finestra):
        try:
            g = gara_da_anac(x)
            anac[g["id"]] = g
        except Exception as e:
            print("avviso ANAC scartato:", e, file=sys.stderr)
    gare.extend(anac.values())
    # nuovi appalti: comparsi in questo controllo (al primo giro: pubblicati negli ultimi 3 giorni)
    oggi = date.today().isoformat()
    visti = stato.get("visti", {})
    recente = (date.today() - timedelta(days=3)).isoformat()
    for g in gare:
        if g["id"] not in visti:
            visti[g["id"]] = oggi if stato else ((g.get("pubblicazione") or "") >= recente and oggi or "prima")
        g["nuovo"] = visti[g["id"]] == oggi
    ids = {g["id"] for g in gare}
    stato = {"anac": list(anac.values()), "visti": {k: v for k, v in visti.items() if k in ids}}
    stato_f.parent.mkdir(exist_ok=True)
    stato_f.write_text(json.dumps(stato, ensure_ascii=False), encoding="utf-8")
    print(f"::notice::nuovi appalti in questo controllo: {sum(g['nuovo'] for g in gare)}", file=sys.stderr)
    gare.sort(key=lambda g: (g["scadenza"] or "9999", g["id"]))
    Path("data").mkdir(exist_ok=True)
    Path("data/gare.json").write_text(
        json.dumps({"aggiornato": date.today().isoformat(), "gare": gare, "fornitori": fornitori},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(gare)} gare scritte")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Herceghalom adatainak letöltése a Központi Információs Közadat-nyilvántartásból (kif.gov.hu).

Négy lekérdezés a KIF nyilvános keresőjének API-ján (api.kif.gov.hu/next/contract):
  szerzodo_fel     – „Szerződő fél megnevezése”: Herceghalom Község Önkormányzata
  adatszolgaltato  – az önkormányzat saját adatszolgáltatásai (adószám szerint)
  targy            – „Szerződés/támogatás tárgya”: Herceghalom (és a „Herceghalmon” alak,
                     mert a KIF szóalapon keres)
  hely             – „Megvalósítás/Teljesítés helye”: Herceghalom

A tételeket azonosító szerint összevonjuk; a 'talalat' mező mondja meg, melyik
szűrő(k) hozták. Magánszemély szerződő félnél a nevet és a pontos címet nem tároljuk.

Eredmény: nyitott/adatok/kif.json. Csak a Python szabványos könyvtárát használja.
A GitHub Actions hetente futtatja (.github/workflows/kif-heti.yml).
"""
import collections
import datetime
import json
import os
import re
import sys
import time
import urllib.request

API = "https://api.kif.gov.hu/next/contract"
NEV = "Herceghalom Község Önkormányzata"
ADOSZAM = "15734745213"
SZUROK = [
    ("szerzodo_fel", "Szerződő fél megnevezése", [{"contractingPartyName": NEV}]),
    ("adatszolgaltato", "Adatszolgáltató adószáma", [{"disclosureObligorTaxNumber": ADOSZAM}]),
    ("targy", "Szerződés/támogatás tárgya", [{"contractSubject": "Herceghalom"}, {"contractSubject": "Herceghalmon"}]),
    ("hely", "Megvalósítás/Teljesítés helye", [{"performanceLocation": "Herceghalom"}]),
]
OLDAL = 50
KI = os.path.join(os.path.dirname(__file__), "..", "adatok", "kif.json")
FEJLEC = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://kif.gov.hu",
    "Referer": "https://kif.gov.hu/",
    "User-Agent": "NyitottHerceghalom/1.0 (+https://herceghalmi-lakosok.github.io/nyitott/)",
}
TAMOGATAS = {"NONE_REFUNDABLE_GRANT": "vissza nem térítendő támogatás", "REFUNDABLE_GRANT": "visszatérítendő támogatás"}


def lekeres(szuro):
    eredmeny, oldal = [], 0
    while True:
        test = json.dumps({"nextContractFilterParam": szuro, "pageIndex": oldal, "pageSize": OLDAL}).encode()
        for probalkozas in range(4):
            try:
                req = urllib.request.Request(API, data=test, headers=FEJLEC, method="POST")
                with urllib.request.urlopen(req, timeout=60) as r:
                    adat = json.load(r)
                break
            except Exception as e:  # hálózati hiba: újrapróbálás
                if probalkozas == 3:
                    raise
                print("Hiba, újrapróbálás:", e, file=sys.stderr)
                time.sleep(10 * (probalkozas + 1))
        eredmeny += adat.get("contracts") or []
        oldal += 1
        if oldal >= (adat.get("totalPages") or 0) or oldal > 200:
            if adat.get("totalElements") is not None and len(eredmeny) != adat["totalElements"]:
                print("Figyelem: %s – %d tétel a jelzett %d helyett" % (szuro, len(eredmeny), adat["totalElements"]), file=sys.stderr)
            return eredmeny


def szoveg(v):
    if v is None:
        return ""
    v = re.sub(r"\s+", " ", str(v)).strip()
    return "" if v in ("-", "Üres", "NOT_FILLED", "null") else v


def datum(v):
    """'2026.01.01.' / '2026-01-01' -> '2026-01-01'; egyébként az eredeti szöveg."""
    v = szoveg(v)
    m = re.match(r"^(\d{4})[.\-/ ]\s*(\d{1,2})[.\-/ ]\s*(\d{1,2})\.?$", v)
    return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3))) if m else v


def egyszerusit(c):
    ertek = c.get("contractValueBigDecimal")
    magan = szoveg(c.get("isContractingPartyNaturalPerson")) == "Igen"
    hely = szoveg(c.get("performanceLocation"))
    if magan:  # magánszemély: név és pontos cím nélkül
        hely = "Herceghalom" if re.search(r"herceghal", hely, re.I) else ("" if re.search(r"\d", hely) else hely)
    tf = szoveg(c.get("supportForm"))
    return {
        "id": c.get("id"),
        "adatszolgaltatas_id": c.get("dataProvisionId"),
        "adatszolgaltato": szoveg(c.get("disclosureObligorName")),
        "adatszolgaltato_adoszam": szoveg(c.get("disclosureObligorTaxNumber")),
        "szerzodo_fel": "magánszemély" if magan else szoveg(c.get("contractingPartyName")),
        "termeszetes_szemely": magan,
        "targy": szoveg(c.get("contractSubject")),
        "tipus": szoveg(c.get("contractType")),
        "ertek": float(ertek) if ertek is not None else None,
        "penznem": szoveg(c.get("contractCurrency")) or "HUF",
        "ertek_szoveg": szoveg(c.get("contractValueAmount")),
        "kelte": datum(c.get("contractSignatureDate")),
        "kezdete": datum(c.get("performanceStartDate")),
        "vege": datum(c.get("performanceEndDate")),
        "hely": hely,
        "bejelentve": datum(c.get("dataReportingDate")),
        "tamogatas_formaja": TAMOGATAS.get(tf, tf),
        "eu_arany": szoveg(c.get("euFundingRatioPercent")),
        "ekr": szoveg(c.get("ekrDetailsUrl")),
    }


def main():
    tetelek, darab = collections.OrderedDict(), {}
    for kulcs, _, szurok in SZUROK:
        latott = set()
        for szuro in szurok:
            for c in lekeres(szuro):
                t = egyszerusit(c)
                if t["id"] in latott:
                    continue
                latott.add(t["id"])
                tetelek.setdefault(t["id"], dict(t, talalat=[]))["talalat"].append(kulcs)
        darab[kulcs] = len(latott)
    if not tetelek:
        sys.exit("Üres válasz – a fájlt nem írom felül.")
    # Az adatszolgáltató nevét adószám szerint egységesítjük (elírások, pl. „Önkományzata”).
    nevek = collections.defaultdict(collections.Counter)
    for t in tetelek.values():
        if t["adatszolgaltato_adoszam"]:
            nevek[t["adatszolgaltato_adoszam"]][t["adatszolgaltato"]] += 1
    for t in tetelek.values():
        a = t["adatszolgaltato_adoszam"]
        t["kozzetevo"] = NEV if a == ADOSZAM else (nevek[a].most_common(1)[0][0] if a in nevek else t["adatszolgaltato"])
    lista = sorted(tetelek.values(), key=lambda x: (x["bejelentve"] or "", x["id"] or 0), reverse=True)
    ma = datetime.date.today().isoformat()
    ki = {
        "frissitve": ma,
        "ellenorizve": ma,
        "forras": "https://kif.gov.hu/adatszolgaltatasok/adat",
        "megjegyzes": "Automatikusan letöltve a Központi Információs Közadat-nyilvántartásból (KIF), hetente. "
                      "A 'talalat' mező mondja meg, melyik szűrő hozta a tételt; 'ertek': a KIF-ben megadott nettó érték; "
                      "'kozzetevo': az adatszolgáltató adószám szerint egységesített neve. "
                      "Magánszemély szerződő félnél a név és a pontos cím nem szerepel.",
        "szurok": [{"kulcs": k, "mezo": m, "ertekek": [list(s.values())[0] for s in sz]} for k, m, sz in SZUROK],
        "darab": darab,
        "tetelek": lista,
    }
    try:
        regi = json.load(open(KI, encoding="utf-8"))
        if regi.get("tetelek") == ki["tetelek"]:
            ki["frissitve"] = regi.get("frissitve", ma)  # nincs változás: az utolsó változás dátuma marad
    except (OSError, ValueError):
        pass
    with open(KI, "w", encoding="utf-8") as f:
        json.dump(ki, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("Összesen %d tétel; szűrőnként: %s" % (len(lista), darab))


if __name__ == "__main__":
    main()

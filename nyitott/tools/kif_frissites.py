#!/usr/bin/env python3
"""Herceghalom adatainak letöltése a Központi Információs Közadat-nyilvántartásból (kif.gov.hu).

Két lekérdezés:
  1. szerzodo_fel: azok az adatszolgáltatások, ahol a „Szerződő fél megnevezése”
     Herceghalom Község Önkormányzata (más szervek tették közzé).
  2. adatszolgaltato: az önkormányzat saját adatszolgáltatásai (adószám szerint).
  3. targy: azok a tételek, amelyek „Szerződés/támogatás tárgya” mezőjében
     szerepel Herceghalom (a KIF szóalapú keresése miatt a „Herceghalmon” alakra is).

Eredmény: nyitott/adatok/kif.json. Csak a Python szabványos könyvtárát használja.
A GitHub Actions hetente futtatja (.github/workflows/kif-heti.yml).
"""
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
TARGY = ["Herceghalom", "Herceghalmon"]
OLDAL = 50
KI = os.path.join(os.path.dirname(__file__), "..", "adatok", "kif.json")
FEJLEC = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://kif.gov.hu",
    "Referer": "https://kif.gov.hu/",
    "User-Agent": "NyitottHerceghalom/1.0 (+https://herceghalmi-lakosok.github.io/nyitott/)",
}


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
        if oldal >= (adat.get("totalPages") or 0) or oldal > 100:
            return eredmeny, adat.get("totalElements")


def szoveg(v):
    if v is None:
        return ""
    v = re.sub(r"\s+", " ", str(v)).strip()
    return "" if v in ("-", "Üres", "NOT_FILLED") else v


def datum(v):
    """'2026.01.01.' / '2026-01-01' / '2026.01.01' -> '2026-01-01'; egyébként az eredeti szöveg."""
    v = szoveg(v)
    m = re.match(r"^(\d{4})[.\-/ ]\s*(\d{1,2})[.\-/ ]\s*(\d{1,2})\.?$", v)
    return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3))) if m else v


def egyszerusit(c):
    ertek = c.get("contractValueBigDecimal")
    return {
        "id": c.get("id"),
        "adatszolgaltatas_id": c.get("dataProvisionId"),
        "adatszolgaltato": szoveg(c.get("disclosureObligorName")),
        "szerzodo_fel": szoveg(c.get("contractingPartyName")),
        "termeszetes_szemely": szoveg(c.get("isContractingPartyNaturalPerson")) == "Igen",
        "targy": szoveg(c.get("contractSubject")),
        "tipus": szoveg(c.get("contractType")),
        "ertek": float(ertek) if ertek is not None else None,
        "penznem": szoveg(c.get("contractCurrency")) or "HUF",
        "ertek_szoveg": szoveg(c.get("contractValueAmount")),
        "kelte": datum(c.get("contractSignatureDate")),
        "kezdete": datum(c.get("performanceStartDate")),
        "vege": datum(c.get("performanceEndDate")),
        "hely": szoveg(c.get("performanceLocation")),
        "bejelentve": datum(c.get("dataReportingDate")),
        "tamogatas_formaja": szoveg(c.get("supportForm")),
        "eu_arany": szoveg(c.get("euFundingRatioPercent")),
        "ekr": szoveg(c.get("ekrDetailsUrl")),
    }


def main():
    sz, sz_db = lekeres({"contractingPartyName": NEV})
    sa, sa_db = lekeres({"disclosureObligorTaxNumber": ADOSZAM})
    tg, latott = [], set()
    for kifejezes in TARGY:
        for c in lekeres({"contractSubject": kifejezes})[0]:
            if c.get("id") not in latott:
                latott.add(c.get("id"))
                tg.append(c)
    for lista, db in ((sz, sz_db), (sa, sa_db)):
        if db is not None and len(lista) != db:
            print("Figyelem: %d tétel jött le a jelzett %d helyett" % (len(lista), db), file=sys.stderr)
    rendez = lambda x: (x["bejelentve"] or "", x["id"] or 0)
    ki = {
        "frissitve": datetime.date.today().isoformat(),
        "forras": "https://kif.gov.hu/adatszolgaltatasok/adat",
        "megjegyzes": "Automatikusan letöltve a Központi Információs Közadat-nyilvántartásból (KIF). "
                      "'szerzodo_fel': tételek, ahol a Szerződő fél megnevezése „%s”; "
                      "'adatszolgaltato': az önkormányzat saját adatszolgáltatásai (adószám: %s). "
                      "'targy': tételek, amelyek tárgyában szerepel: %s. "
                      "Az 'ertek' a KIF-ben megadott nettó érték." % (NEV, ADOSZAM, ", ".join(TARGY)),
        "szerzodo_fel": sorted((egyszerusit(c) for c in sz), key=rendez, reverse=True),
        "adatszolgaltato": sorted((egyszerusit(c) for c in sa), key=rendez, reverse=True),
        "targy": sorted((egyszerusit(c) for c in tg), key=rendez, reverse=True),
    }
    if not ki["szerzodo_fel"] and not ki["adatszolgaltato"]:
        sys.exit("Üres válasz – a fájlt nem írom felül.")
    # Ha az adatok nem változtak, a régi fájlt (és dátumát) megtartjuk.
    try:
        regi = json.load(open(KI, encoding="utf-8"))
        if all(regi.get(k) == ki[k] for k in ("szerzodo_fel", "adatszolgaltato", "targy")):
            regi["ellenorizve"] = ki["frissitve"]
            ki = regi
    except (OSError, ValueError):
        pass
    ki.setdefault("ellenorizve", ki["frissitve"])
    ki["ellenorizve"] = datetime.date.today().isoformat()
    with open(KI, "w", encoding="utf-8") as f:
        json.dump(ki, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("Szerződő félként: %d, adatszolgáltatóként: %d, tárgy szerint: %d tétel."
          % (len(ki["szerzodo_fel"]), len(ki["adatszolgaltato"]), len(ki["targy"])))


if __name__ == "__main__":
    main()

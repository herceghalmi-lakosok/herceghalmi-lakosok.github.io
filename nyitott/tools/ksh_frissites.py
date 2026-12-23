#!/usr/bin/env python3
"""KSH TIMEA (Területi Idősoros Megjelenítő) adatainak letöltése.

Herceghalom, a Budakeszi járás többi települése, a járás és Pest vármegye
idősorai a kiválasztott mutatókra, valamint a járás településeinek határai
(egyszerűsítve, WGS84). Kimenet: nyitott/adatok/ksh-timea.json
"""
import json, sys, time, datetime, urllib.parse, urllib.request
from pathlib import Path

BASE = "https://map.ksh.hu/arcgis/rest/services/ksh_map/MapServer"
OUT = Path(__file__).resolve().parents[1] / "adatok" / "ksh-timea.json"

MUTATOK = [
    "TYWA001", "TYWB001", "TYWB101", "TYWC001",
    "TYWJ001", "TYWJ002", "TYWJ101", "TYWJ104", "TYWJ107",
    "TYWK001", "TYWK002", "TYWK101",
    "TYWL006", "TYWL005",
    "TYWH002", "TYWH003", "TYWH004", "TYWH001", "TYWH201", "TYWH203",
    "TYWG001", "TYWG002", "TYWG004", "TYWG006", "TYWG101", "TYWG007",
    "TYWQ001", "TYWQ002", "TYWN006", "TYWP001", "TYWF001", "TYWR001", "TYWX001",
]


def query(layer, **params):
    params.setdefault("f", "json")
    url = f"{BASE}/{layer}/query?" + urllib.parse.urlencode(params)
    for k in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Nyitott-Herceghalom/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
            if "error" in d:
                raise RuntimeError(d["error"])
            return d
        except Exception as e:  # noqa: BLE001
            print(f"  hiba ({k+1}/5): {e}", file=sys.stderr)
            time.sleep(5 * (k + 1))
    raise SystemExit("A KSH TIMEA szolgáltatás nem érhető el.")


def query_all(layer, where, fields):
    out, off = [], 0
    while True:
        d = query(layer, where=where, outFields=fields, returnGeometry="false",
                  resultOffset=off, resultRecordCount=2000)
        f = [x["attributes"] for x in d.get("features", [])]
        out += f
        if not d.get("exceededTransferLimit") or not f:
            return out
        off += len(f)


def rnd(v):
    if v is None:
        return None
    return round(v, 2)


def main():
    inl = "M_KOD IN (" + ",".join(f"'{m}'" for m in MUTATOK) + ")"
    meta = {}
    for a in query_all(8, inl.replace("M_KOD", "MUTATO_KOD"),
                       "MUTATO_KOD,MUTATO_FOCSOP_MEGNEV,MUTATO_MEGNEV,MERTEKEGYSEG"):
        meta[a["MUTATO_KOD"]] = {"n": a["MUTATO_MEGNEV"], "u": a["MERTEKEGYSEG"], "c": a["MUTATO_FOCSOP_MEGNEV"]}

    telep = {}
    for a in query_all(2, f"JARAS_NEV LIKE 'Budakeszi%' AND {inl}", "TELEP_NEV,ELEM_KOD,VALUE,M_KOD,VON_IDO"):
        t = telep.setdefault(a["TELEP_NEV"], {"kod": a["ELEM_KOD"], "e": {}})
        t["e"].setdefault(a["M_KOD"], {})[a["VON_IDO"]] = rnd(a["VALUE"])

    g = query(2, where="JARAS_NEV LIKE 'Budakeszi%' AND M_KOD='TYWA001'", outFields="TELEP_NEV,VON_IDO",
              returnGeometry="true", outSR=4326, maxAllowableOffset=0.0008, geometryPrecision=5)
    for f in g.get("features", []):
        n = f["attributes"]["TELEP_NEV"]
        if n in telep and "g" not in telep[n]:
            telep[n]["g"] = f["geometry"]["rings"]

    def terulet(layer, field, like):
        o = {}
        for a in query_all(layer, f"{field} LIKE '{like}' AND {inl}", "VALUE,M_KOD,VON_IDO"):
            o.setdefault(a["M_KOD"], {})[a["VON_IDO"]] = rnd(a["VALUE"])
        return o

    data = {
        "frissitve": datetime.date.today().isoformat(),
        "forras": "KSH TIMEA – Területi Idősoros Megjelenítő Alkalmazás, https://map.ksh.hu/timea/",
        "megjegyzes": "Az évszám a KSH TIMEA vonatkozási ideje. Üres érték: a KSH nem közöl adatot (pl. adatvédelem vagy nincs ilyen szolgáltatás).",
        "mutatok": meta,
        "telepulesek": telep,
        "jaras": terulet(3, "JARAS_NEV", "Budakeszi%"),
        "megye": terulet(4, "MEGYE_NEV", "Pest%"),
    }
    if "Herceghalom" not in telep or len(meta) < 20:
        raise SystemExit("Hiányos válasz, a régi fájl megmarad.")
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Kész: {len(telep)} település, {len(meta)} mutató → {OUT}")


if __name__ == "__main__":
    main()

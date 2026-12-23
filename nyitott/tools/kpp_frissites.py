#!/usr/bin/env python3
"""Herceghalmi közintézmények adatai a Magyar Államkincstár Közpénzügyi Portáljáról.

Forrás: https://kpp.tcs.allamkincstar.gov.hu (nyilvános riportok, regisztráció nélkül).
A portál SAP BusinessObjects (Web Intelligence) riportokat mutat; ezeket fej nélküli
böngészővel (Playwright) nyitjuk meg, és a riportok saját REST-felületéről
(/biprws/raylight) CSV-ben, illetve adattáblaként kérjük le a herceghalmi szűrésű adatokat.

Letöltött riportok:
  1. Törzskönyvi nyilvántartás – Önkormányzati alrendszer intézményei, Település = Herceghalom
     (így derül ki, mely szervek tartoznak ide: önkormányzat, hivatal, intézmények).
  2. Önkormányzati alrendszer alanyainak éves költségvetési beszámolói – minden elérhető év,
     minden herceghalmi intézmény, az összes űrlap (01–07, 12, 13).
  3. Költségvetési támogatások adatai – Adószám szerinti keresés, minden intézmény törzsszámára.

Kimenet: nyitott/adatok/kpp.json (törzskönyv, támogatások, összesítők) és
nyitott/adatok/kpp-beszamolo-ÉÉÉÉ.json (évenkénti beszámolók).
Futtatja: .github/workflows/kpp-heti.yml (hetente).
"""
import csv
import datetime
import io
import json
import os
import re
import sys
import time

from playwright.sync_api import sync_playwright

KPP = "https://kpp.tcs.allamkincstar.gov.hu/"
TELEPULES = "Herceghalom"
CUID_TORZSKONYV = "FmWshgAc8gQABC4AAAC3wRkQAFBWlvpI"
CUID_BESZAMOLO = "Fl8mLAN.SgwAhcIBAABHl8P.AFBWlurt"
CUID_TAMOGATAS = "FsyIIgCqOgwAWkkAAMBWv7wAAFBWlurt"
EV_PROMPT = "Kérem, válasszon évet!"
ADOSZAM_PROMPT = "Kérem, adja meg a támogatás igénylőjének törzsszámát (adószám 1-8. karakterét)!"
KI = os.path.join(os.path.dirname(__file__), "..", "adatok")
UTOLSO_EVEK = int(os.environ.get("KPP_EVEK", "5"))


def naplo(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def csv_sorok(szoveg):
    """A WebI-ből jövő pontosvesszős CSV-t sorok listájává alakítja (üres sorok nélkül)."""
    sorok = []
    for sor in csv.reader(io.StringIO(szoveg.lstrip("\ufeff")), delimiter=";", quotechar='"'):
        sor = [re.sub(r"\s+", " ", c).strip() for c in sor]
        while sor and sor[-1] == "":
            sor.pop()
        if any(sor):
            sorok.append(sor)
    return sorok


class Portal:
    def __init__(self, pw):
        self.browser = pw.chromium.launch()
        self.ctx = self.browser.new_context(locale="hu-HU")
        self.page = self.ctx.new_page()
        self.page.goto(KPP, wait_until="networkidle", timeout=120000)
        self.frissites = ""
        m = re.search(r"Utolsó frissítés:\s*([\d. ]+)", self.page.inner_text("body"))
        if m:
            self.frissites = m.group(1).strip().rstrip(".")

    def megnyit(self, cuid, parameterek=None):
        """Megnyitja a riportot; visszaadja a raylight-dokumentum alap URL-jét (…/occurrences/N)."""
        url = self.page.evaluate(
            """async ([cuid, p]) => {
                const r = await fetch(`/api/v1/webi/documents/${encodeURIComponent(cuid)}/open-url`,
                  {method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
                   body: JSON.stringify({cuid: cuid, parameters: p})});
                const j = await r.json(); if (!j.url) throw new Error(j.error || 'nincs URL'); return j.url;
            }""",
            [cuid, parameterek or {}],
        )
        lap = self.ctx.new_page()
        latott = {"utolso": time.time()}

        def valasz(resp):
            m = re.search(r"/biprws/raylight/v1/documents/(\d+)/occurrences/(\d+)/reports", resp.url)
            if m and resp.status == 200:
                latott["d"] = (m.group(1), m.group(2))
            if "/biprws/raylight/" in resp.url:
                latott["utolso"] = time.time()

        lap.on("response", valasz)
        lap.goto(url, timeout=180000)
        hatarido = time.time() + 300
        # Kész, ha már láttunk sikeres riport-lekérést, és 4 másodperce nincs újabb raylight-forgalom.
        while time.time() < hatarido and not ("d" in latott and time.time() - latott["utolso"] > 4):
            lap.wait_for_timeout(1000)
        if "d" not in latott:
            raise RuntimeError("A riport nem nyílt meg: %s" % cuid)
        self.lap = lap
        return "/biprws/raylight/v1/documents/%s/occurrences/%s" % latott["d"]

    def dokumentum(self, cuid, parameterek=None):
        """Megnyitja a riportot csak a munkamenet és a dokumentumazonosító kedvéért
        (a hosszú frissítést nem várjuk meg); visszaadja a dokumentum raylight-útvonalát."""
        url = self.page.evaluate(
            """async ([cuid, p]) => {
                const r = await fetch(`/api/v1/webi/documents/${encodeURIComponent(cuid)}/open-url`,
                  {method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
                   body: JSON.stringify({cuid: cuid, parameters: p})});
                const j = await r.json(); if (!j.url) throw new Error(j.error || 'nincs URL'); return j.url;
            }""",
            [cuid, parameterek or {}],
        )
        lap = self.ctx.new_page()
        latott = {}

        def figyel(req):
            m = re.search(r"/biprws/raylight/v1/documents/(\d+)", req.url)
            if m:
                latott["id"] = m.group(1)

        lap.on("request", figyel)
        lap.goto(url, timeout=180000)
        hatarido = time.time() + 180
        while "id" not in latott and time.time() < hatarido:
            lap.wait_for_timeout(1000)
        if "id" not in latott:
            raise RuntimeError("A dokumentum nem nyílt meg: %s" % cuid)
        self.lap = lap
        return "/biprws/raylight/v1/documents/%s" % latott["id"]

    def frissit(self, d, ev, jelzo_riport):
        """Évválasztás a prompt megválaszolásával. A frissítés percekig tarthat, és az átjáró
        közben 502-vel válaszolhat, ezért utána addig kérdezzük az áttekintőt, amíg az új év meg nem jelenik;
        ha 4 percig nem jelenik meg, újra elküldjük az évválasztást."""
        def kuld():
            try:
                self.lap.evaluate(
                    """async ([u, ev]) => {
                        const pr = await (await fetch(u + '/parameters', {headers: {Accept: 'application/json'}})).json();
                        const p = pr.parameters.parameter; const lista = Array.isArray(p) ? p : [p];
                        const valasz = {parameters: {parameter: lista.map(x => ({id: x.id, answer: {values: {value: [ev]}}}))}};
                        await fetch(u + '/parameters', {method: 'PUT', headers: {Accept: 'application/json', 'Content-Type': 'application/json'}, body: JSON.stringify(valasz)});
                    }""",
                    [d, ev],
                )
            except Exception as e:
                naplo("  (évválasztás válasza: %s)" % str(e)[:120])
        kuld()
        kezdet = utolso_kuldes = time.time()
        while time.time() - kezdet < 1200:
            try:
                for s in self._kerdez_csv(d, jelzo_riport):
                    if s and s[0] == "Év:" and ev in s:
                        return True
            except Exception:
                pass
            if time.time() - utolso_kuldes > 240:
                kuld()
                utolso_kuldes = time.time()
            self.lap.wait_for_timeout(10000)
        raise RuntimeError("A %s. év adatai nem töltődtek be" % ev)

    def _kerdez_csv(self, d, riport):
        return csv_sorok(self._kerdez(d + "/reports/%s" % riport, accept="text/csv"))

    def bezar(self):
        try:
            self.lap.close()
        except Exception:
            pass

    def kerdez(self, utvonal, accept="application/json", modszer="GET", test=None):
        for probalkozas in range(4):
            try:
                return self._kerdez(utvonal, accept, modszer, test)
            except Exception as e:
                if probalkozas == 3 or not re.search(r"\b(502|503|504)\b", str(e)):
                    raise
                self.lap.wait_for_timeout(15000 * (probalkozas + 1))

    def _kerdez(self, utvonal, accept="application/json", modszer="GET", test=None):
        return self.lap.evaluate(
            """async ([u, a, m, t]) => {
                const o = {method: m, headers: {Accept: a}};
                if (t !== null) { o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(t); }
                const r = await fetch(u, o); const x = await r.text();
                if (!r.ok) throw new Error(r.status + ' ' + u + ' ' + x.slice(0, 200));
                return x;
            }""",
            [utvonal, accept, modszer, test],
        )

    def json(self, utvonal):
        return json.loads(self.kerdez(utvonal))

    def riportok(self, d):
        return [(r["id"], r["name"].strip()) for r in self.json(d + "/reports")["reports"]["report"]]

    def szurok(self, d, riport=None):
        """Bemeneti vezérlők (csoportok kibontva): név -> (azonosító, alap útvonal)."""
        alap = d + ("/reports/%s" % riport if riport else "")
        ki = {}
        for ic in self.json(alap + "/inputcontrols")["inputcontrols"]["inputcontrol"] or []:
            for i in (ic.get("group") or {}).get("id") or [ic["id"]]:
                nev = self.json(alap + "/inputcontrols/" + i)["inputcontrol"]["name"].strip()
                ki[nev] = (i, alap)
        return ki

    def beallit(self, szuro, ertekek):
        i, alap = szuro
        self.kerdez(alap + "/inputcontrols/%s/selection" % i, modszer="PUT", test={"selection": {"value": ertekek}})

    def lista(self, szuro):
        i, alap = szuro
        return self.json(alap + "/inputcontrols/%s/lov" % i)["lov"]["values"]["value"]

    def csv(self, d, riport):
        return csv_sorok(self.kerdez(d + "/reports/%s" % riport, accept="text/csv"))

    def evek(self, cuid):
        return self.page.evaluate(
            """async (cuid) => {
                const f = document.querySelector(`.webi-report-form[data-cuid="${cuid}"] select`);
                const r = await fetch(f.dataset.lovUrl); const j = await r.json(); return j.options;
            }""",
            cuid,
        )


def keres(szotar, minta):
    for k, v in szotar.items():
        if re.search(minta, k, re.I):
            return v
    raise KeyError(minta)


def torzskonyv(p):
    d = p.megnyit(CUID_TORZSKONYV)
    rid = next(i for i, n in p.riportok(d) if re.search(r"Önkormányzati alrendszer", n))
    p.beallit(keres(p.szurok(d, rid), r"^Település$"), [TELEPULES])
    sorok = p.csv(d, rid)
    p.bezar()
    fej = next(s for s in sorok if s and s[0] == "PIR szám")
    intezmenyek = []
    for s in sorok:
        if s and re.fullmatch(r"\d{6}", s[0]):
            r = dict(zip(fej, s + [""] * (len(fej) - len(s))))
            ksh = r.get("KSH szám", "")
            intezmenyek.append({
                "pir": r["PIR szám"],
                "nev": r.get("Intézmény neve", ""),
                "ksh": ksh,
                "torzsszam": ksh[:8],
                "iranyito": r.get("Jogszabály szerinti irányító intézmény neve", "").replace("–", ""),
                "megye": r.get("Pénzügyi körzet szerinti megye", ""),
                "penzugyi_korzet": r.get("Pénzügyi körzet", ""),
                "vezeto": r.get("Intézményvezető", ""),
                "alapitas": r.get("Alapítás dátuma", "").rstrip("."),
            })
    if not intezmenyek:
        raise RuntimeError("A törzskönyvben nincs herceghalmi intézmény – a riport szerkezete változhatott.")
    # Az önkormányzat legyen elöl, utána név szerint.
    intezmenyek.sort(key=lambda x: (not x["iranyito"] == "", x["nev"]))
    return intezmenyek


def beszamolo(p, d, ev, intezmenyek):
    riportok = p.riportok(d)
    attekinto = next(r for r, n in riportok if re.match(r"Áttekintő", n))
    p.frissit(d, ev, attekinto)
    sz = p.szurok(d)
    p.beallit(keres(sz, r"^Település$"), [TELEPULES])
    pir_szuro = keres(sz, r"^PIR")
    lehet = p.lista(pir_szuro)
    ki = {}
    for inz in intezmenyek:
        ertek = next((v for v in lehet if str(v).startswith(inz["pir"] + " ")), None)
        if not ertek:
            naplo("  %s: nincs %s. évi beszámoló" % (inz["nev"], ev))
            continue
        urlapok = {}
        for probalkozas in range(5):
            p.beallit(pir_szuro, [ertek])
            urlapok, ures = {}, []
            for rid, nev in riportok:
                m = re.match(r"(\d\d)\.\s*(.+)", nev)
                sorok = p.csv(d, rid)
                if m:
                    urlapok[m.group(1)] = {"cim": m.group(2).strip(), "sorok": sorok}
                    if not van_adat(sorok):
                        ures.append(m.group(1))
                elif rid == attekinto:
                    osz = next((s for s in reversed(sorok) if s and inz["pir"] in s and re.search(r"\d", s[-1])), None)
                    if osz:
                        urlapok["osszesito"] = {"bevetelek_ft": szam(osz[-2]), "kiadasok_ft": szam(osz[-1])}
            # Az első négy űrlapnak és a mérlegnek mindig van adata; ha üres, a szűrés még nem érvényesült.
            if not [u for u in ures if u in ("01", "02", "07", "12", "13")] and "osszesito" in urlapok:
                break
            naplo("  %s %s: üres űrlapok (%s), újra…" % (ev, inz["nev"], ", ".join(ures)))
            p.lap.wait_for_timeout(20000)
        else:
            raise RuntimeError("%s %s: az űrlapok üresek maradtak" % (ev, inz["nev"]))
        ki[inz["pir"]] = urlapok
        naplo("  %s %s: %d űrlap" % (ev, inz["nev"], len(urlapok)))
    return ki


def van_adat(sorok):
    """Van-e a táblában legalább egy számot tartalmazó adatsor (a fejlécen túl)."""
    return any(len(s) > 2 and any(re.fullmatch(r"-?[\d\u00a0 ]+,\d+", c) for c in s[1:]) for s in sorok)


def szam(s):
    s = (s or "").replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def tamogatasok(p, torzsszam):
    d = p.megnyit(CUID_TAMOGATAS, {ADOSZAM_PROMPT: torzsszam})
    ki = {"oszlopok": [], "sorok": []}
    for rid, _ in p.riportok(d):
        elemek = p.json(d + "/reports/%s/elements" % rid)["elements"]["element"]
        for e in elemek:
            if e.get("@type") == "VTable":
                ds = p.json(d + "/reports/%s/elements/%s/dataset" % (rid, e["id"]))["dataset"]
                meta = ds.get("metadata", {}).get("value") or []
                if len(meta) < 5:
                    continue
                ki["oszlopok"] = [m.get("$", "") for m in meta]
                sorok = ds.get("row") or []
                if isinstance(sorok, dict):
                    sorok = [sorok]
                ki["sorok"] = [r["value"] for r in sorok]
                break
        if ki["oszlopok"]:
            break
    p.bezar()
    return ki


# A támogatási tábla oszlopainak barátságos nevei (a sorrend a riportban rögzített).
TAM_NEVEK = ["igenylo", "igenylo_tipus", "megye", "cel", "palyazat", "konstrukcio", "igenyles_datuma",
             "hatalyos_tol", "hatalyos_ig", "tamogato", "donteshozo", "dontes_datuma", "igenyelt_ft",
             "megitelt_ft", "arany", "azonosito", "statusz", "lezaras_oka"]


def tam_atalakit(nyers):
    ki = []
    for s in nyers["sorok"]:
        r = dict(zip(TAM_NEVEK, s))
        for k in ("igenyelt_ft", "megitelt_ft", "arany"):
            try:
                r[k] = float(r.get(k)) if r.get(k) not in (None, "") else None
            except ValueError:
                r[k] = None
        for k in ("igenyles_datuma", "hatalyos_tol", "hatalyos_ig", "dontes_datuma"):
            r[k] = (r.get(k) or "")[:10]
        ki.append(r)
    ki.sort(key=lambda r: (r.get("igenyles_datuma") or "", r.get("azonosito") or ""), reverse=True)
    return ki


def ment(nev, adat):
    ut = os.path.join(KI, nev)
    regi = None
    try:
        regi = json.load(open(ut, encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if regi is not None and {k: v for k, v in regi.items() if k not in ("frissitve", "ellenorizve")} == \
            {k: v for k, v in adat.items() if k not in ("frissitve", "ellenorizve")}:
        adat["frissitve"] = regi.get("frissitve", adat["frissitve"])
    with open(ut, "w", encoding="utf-8") as f:
        json.dump(adat, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")


def main():
    ma = datetime.date.today().isoformat()
    with sync_playwright() as pw:
        p = Portal(pw)
        naplo("Portál elérhető; utolsó frissítés:", p.frissites)
        intezmenyek = torzskonyv(p)
        naplo("Intézmények:", ", ".join(i["nev"] for i in intezmenyek))

        tam = {}
        for inz in intezmenyek:
            if inz["torzsszam"]:
                tam[inz["pir"]] = tam_atalakit(tamogatasok(p, inz["torzsszam"]))
                naplo("  támogatás %s: %d" % (inz["nev"], len(tam[inz["pir"]])))

        evek = sorted(p.evek(CUID_BESZAMOLO), reverse=True)[:UTOLSO_EVEK]
        d = p.dokumentum(CUID_BESZAMOLO, {EV_PROMPT: evek[0]})
        osszesito, hibak = {}, []
        for ev in evek:
            naplo("Beszámolók:", ev)
            adat = None
            for probalkozas in range(2):
                try:
                    adat = beszamolo(p, d, ev, intezmenyek)
                    break
                except Exception as e:
                    naplo("  hiba (%d. próbálkozás): %s" % (probalkozas + 1, e))
            if adat is None:
                hibak.append(ev)
                # a korábban letöltött évet megtartjuk az összesítőben
                try:
                    regi = json.load(open(os.path.join(KI, "kpp-beszamolo-%s.json" % ev), encoding="utf-8"))
                    for pir, u in regi.get("intezmenyek", {}).items():
                        osszesito.setdefault(pir, {})[ev] = u.get("osszesito")
                except (OSError, ValueError):
                    pass
                continue
            if not adat:
                continue
            for pir, u in adat.items():
                osszesito.setdefault(pir, {})[ev] = u.get("osszesito")
            ment("kpp-beszamolo-%s.json" % ev, {"frissitve": ma, "ellenorizve": ma, "ev": ev,
                                                "megjegyzes": "Az űrlapok sorai a Közpénzügyi Portál CSV-exportja szerint; az összegek ezer forintban.",
                                                "intezmenyek": adat})
        p.bezar()
        p.browser.close()

    ment("kpp.json", {
        "frissitve": ma,
        "ellenorizve": ma,
        "forras": KPP,
        "portal_frissites": p.frissites,
        "telepules": TELEPULES,
        "evek": sorted({e for x in osszesito.values() for e, v in x.items() if v}),
        "intezmenyek": intezmenyek,
        "osszesito": osszesito,
        "tamogatasok": tam,
    })
    naplo("Kész." + (" Sikertelen évek: " + ", ".join(hibak) if hibak else ""))
    if hibak and len(hibak) == len(evek):
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        naplo("HIBA:", e)
        sys.exit(1)

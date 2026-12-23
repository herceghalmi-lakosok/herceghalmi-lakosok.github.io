#!/usr/bin/env python3
"""KSH Statinfo – Éves településstatisztikai adatok (TA2025_W) letöltése Herceghalomra.

A Statinfo szerveroldali állapotot tartó űrlapos alkalmazás. A szkript ugyanazt a
lépéssort járja végig, amit egy böngészős felhasználó: témakör → adatkör → mutatók
(mind) → terület (Herceghalom) → mutatók kibontása, levélelemek kijelölése →
táblázat beolvasása. Kimenet: nyitott/adatok/ksh-statinfo.json
"""
import json, re, sys, time, datetime
from pathlib import Path
import requests
from bs4 import BeautifulSoup

BASE = "https://statinfo.ksh.hu/Statinfo/"
HA = "TA2025_W"
OUT = Path(__file__).resolve().parents[1] / "adatok" / "ksh-statinfo.json"
TERULET_UT = ["Közép-Magyarország", "Pest (Pest)", "Pest vármegye", "Budakeszi járás"]
TELEPULES = "Herceghalom"
# Ezeket a nagyon részletes (és Herceghalomra többnyire üres) csoportokat kihagyjuk,
# hogy a táblázat a 40 000 cellás korlát alatt maradjon.
KIHAGY = re.compile(r"^(Regisztrált|Működő vállalkozások vállalkozási demográfia|Működő vállalkozások és társas vállalkozások|"
                    r"Kistermelői|Agrárcenzus|Szakgimnáziumok|2015-ig középiskolák|Felsőoktatás|Technikumok|Gazdasági szervezetek adatai)")

S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (Nyitott Herceghalom data updater; gesztenyestisza@proton.me)"


def follow(r):
    """A Statinfo http:// címre irányít át; a munkamenet-süti csak https-en él, ezért kézzel követjük."""
    for _ in range(10):
        print("  HTTP", r.status_code, r.request.method, r.url[-60:], "->", r.headers.get("Location", "")[-80:], "süti:", ";".join(f"{c.name}@{c.domain}{c.path}{'(s)' if c.secure else ''}" for c in S.cookies))
        if r.status_code not in (301, 302, 303, 307, 308):
            return r
        loc = requests.compat.urljoin(r.url, r.headers.get("Location", ""))
        loc = loc.replace("http://", "https://", 1)
        r = S.get(loc, allow_redirects=False, timeout=180)
    return r


def get(url, **kw):
    return follow(S.get(url, allow_redirects=False, **kw))


def soup(r):
    r = follow(r)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html5lib")


def serialize(form):
    data = []
    for el in form.find_all(["input", "select", "textarea"]):
        n = el.get("name")
        if not n or el.has_attr("disabled"):
            continue
        t = (el.get("type") or "").lower()
        if t in ("submit", "image", "button", "reset", "file"):
            continue
        if t in ("checkbox", "radio") and not el.has_attr("checked"):
            continue
        if el.name == "select":
            opt = el.find("option", selected=True) or el.find("option")
            data.append((n, opt.get("value", "") if opt else ""))
        else:
            data.append((n, el.get("value", "")))
    return data


def submit(doc, button, extra=None):
    form = button.find_parent("form")
    data = serialize(form)
    t = (button.get("type") or "").lower()
    if t == "image":
        data += [(button["name"] + ".x", "5"), (button["name"] + ".y", "5")]
    else:
        data.append((button["name"], button.get("value", "")))
    if extra:
        data += extra
    url = BASE + (form.get("action") or "haViewer.jsp")
    for k in range(4):
        try:
            return soup(S.post(url, data=data, timeout=180, allow_redirects=False))
        except Exception as e:  # noqa: BLE001
            print("  újrapróbálás:", e, file=sys.stderr)
            time.sleep(5 * (k + 1))
    raise SystemExit("A Statinfo nem válaszol.")


def button_by_value(doc, value, nth=0):
    b = [x for x in doc.find_all("input") if (x.get("type") or "").lower() == "submit" and x.get("value", "").strip() == value]
    if len(b) <= nth:
        raise SystemExit(f"Nem található gomb: {value}")
    return b[nth]


def leaf_rows(doc, kind):
    out = []
    for tr in doc.find_all("tr"):
        if tr.find("tr"):
            continue
        inp = tr.find("input", attrs={"type": kind})
        if inp:
            out.append((tr, inp, " ".join(tr.get_text(" ").split())))
    return out


def expand_button(tr):
    for i in tr.find_all("input", attrs={"type": "image"}):
        if i.get("name", "").endswith(".expand"):
            return i
    return None


def main():
    soup(get(BASE + "themeSelector.jsp?lang=hu", timeout=60))
    follow(S.post(BASE + "ThemeRequestServlet", data={"szstId": "CBBA"}, timeout=60, allow_redirects=False))
    soup(get(BASE + "themeSelector.jsp?lang=hu", timeout=60))
    doc = soup(get(BASE + "QueryServlet?ha=" + HA, timeout=120))
    if "Mutatók, dimenziók" not in doc.get_text():
        raise SystemExit("Az adatkör nem nyílt meg.")
    # Előbb a mutatók közül csak az első csoportot jelöljük ki, hogy a táblázat kicsi maradjon,
    # különben a Statinfo a területválasztást a méretkorlát miatt nem fogadja el.
    doc = submit(doc, button_by_value(doc, "Mutatók"))
    cbs = [x for x in doc.find_all("input", attrs={"type": "checkbox"})]
    for i, c in enumerate(cbs):
        if i == 0:
            c["checked"] = "checked"
        elif c.has_attr("checked"):
            del c["checked"]
    doc = submit(doc, button_by_value(doc, "Mutatók"))

    # Terület kiválasztása (lap dimenzió: "Elem kiválasztása")
    doc = submit(doc, button_by_value(doc, "Elem kiválasztása"))
    first = next((expand_button(tr) for tr, _, n in leaf_rows(doc, "radio") if expand_button(tr)), None)
    if first is not None:
        doc = submit(doc, first)
    print("radio sorok:", [n for _, _, n in leaf_rows(doc, "radio")][:12])
    for nev in TERULET_UT:
        row = next((tr for tr, _, n in leaf_rows(doc, "radio") if n == nev), None)
        if row is None:
            raise SystemExit(f"Nem található területi elem: {nev}")
        b = expand_button(row)
        if b is not None:
            doc = submit(doc, b)
    row = next(((tr, inp) for tr, inp, n in leaf_rows(doc, "radio") if n == TELEPULES), None)
    if row is None:
        raise SystemExit("Nem található: Herceghalom")
    for _, inp, _ in leaf_rows(doc, "radio"):
        if inp.has_attr("checked"):
            del inp["checked"]
    row[1]["checked"] = "checked"
    print("Herceghalom rádió:", row[1].get("name"), row[1].get("value"), "sorok:", len(leaf_rows(doc, "radio")))
    ok = next(x for x in doc.find_all("input") if x.get("name", "").endswith("membernav.ok"))
    fd = serialize(ok.find_parent("form"))
    print("OK gomb:", ok.get("name"), "mezők:", len(fd), "rádió benne:", [x for x in fd if x[0] == row[1].get("name")], "űrlap action:", ok.find_parent("form").get("action"), "rádió űrlapja azonos:", row[1].find_parent("form") is ok.find_parent("form"))
    doc = submit(doc, ok)
    tx = " ".join(doc.get_text(" ").split())
    i = tx.find("Lap")
    print("Lap környéke:", tx[i:i+160], "| Herceghalom a szövegben:", "Herceghalom" in tx)
    m = None
    print("Terület a megjelenítésben:", m.group(1) if m else None, "|", " ".join(doc.get_text(" ").split())[:300])

    # Ha a mutató a lapra került (egy elem miatt), tegyük vissza az oszlopba
    def dim_button(doc, dim, value):
        best = None
        for b in doc.find_all("input", attrs={"type": "submit"}):
            if b.get("value", "").strip() != value:
                continue
            p = b
            for _ in range(8):
                p = p.parent
                if p is None:
                    break
                tx = " ".join(p.get_text(" ").split())
                if tx.startswith(dim) and len(tx) < 120:
                    if best is None or len(tx) < best[0]:
                        best = (len(tx), b)
                    break
        return best[1] if best else None
    b = dim_button(doc, "Mutatók", "oszlopba")
    print("Mutatók oszlopba gomb:", b.get("name") if b else None)
    if b is not None:
        doc = submit(doc, b)

    # Mutatók kibontása és a levélelemek kijelölése
    doc = submit(doc, button_by_value(doc, "Elemek kiválasztása"))
    for _ in range(600):
        b = next((expand_button(tr) for tr, _, _ in leaf_rows(doc, "checkbox") if expand_button(tr)), None)
        if b is None:
            break
        doc = submit(doc, b)
    csoport, nevek = "", {}
    for tr, inp, n in leaf_rows(doc, "checkbox"):
        is_group = any(i.get("name", "").endswith((".collapse", ".expand")) for i in tr.find_all("input", attrs={"type": "image"}))
        if is_group:
            csoport = n
            if inp.has_attr("checked"):
                del inp["checked"]
            continue
        nevek[n] = csoport
        if KIHAGY.match(csoport):
            if inp.has_attr("checked"):
                del inp["checked"]
        else:
            inp["checked"] = "checked"
    ok = next(x for x in doc.find_all("input") if x.get("name", "").endswith("membernav.ok"))
    doc = submit(doc, ok)

    doc = soup(get(BASE + "haViewer.jsp", timeout=180))
    tx = " ".join(doc.get_text(" ").split()); i = tx.find("Lap")
    print("Végső lap:", tx[i:i+160])
    t = doc.find("table", id="table01")
    if t is None:
        raise SystemExit("Nincs adattábla.")
    rows = [[" ".join(c.get_text(" ").split()) for c in r.find_all(["td", "th"], recursive=False)] for r in t.find_all("tr") if r.find_parent("table") is t]
    hdr = [re.sub(r"\s*Rendezési mód.*$", "", h) for h in rows[1]]
    data_rows = [r for r in rows[2:] if re.match(r"^\d{4}\. év", r[0] or "")]
    years = [r[0][:4] for r in data_rows]
    mutatok = []
    for j in range(2, len(hdr)):
        vals = []
        for r in data_rows:
            s = (r[j] if j < len(r) else "").replace(" ", "").replace("\u00a0", "")
            try:
                v = float(s.replace(",", "."))
                vals.append(round(v, 2))
            except ValueError:
                vals.append(None)
        if all(v is None for v in vals):
            continue
        mutatok.append({"n": hdr[j], "cs": nevek.get(hdr[j], ""), "v": vals})
    nep = next((m for m in mutatok if m["n"].startswith("Lakónépesség száma az év végén")), None)
    if nep and nep["v"][-1] and nep["v"][-1] > 100000:
        raise SystemExit("A területi szűrés nem érvényesült (országos adatok jöttek).")
    if len(mutatok) < 100:
        raise SystemExit(f"Túl kevés mutató ({len(mutatok)}), a régi fájl megmarad.")
    out = {
        "frissitve": datetime.date.today().isoformat(),
        "forras": "KSH Tájékoztatási adatbázis (Statinfo) – Éves településstatisztikai adatok 2025-ös településszerkezetben (TA2025_W), https://statinfo.ksh.hu/Statinfo/themeSelector.jsp?lang=hu",
        "telepules": TELEPULES,
        "evek": years,
        "mutatok": mutatok,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Kész: {len(mutatok)} mutató, {years[0]}–{years[-1]}")


if __name__ == "__main__":
    main()

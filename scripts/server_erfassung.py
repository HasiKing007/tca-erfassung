"""TrendCrawlAgent – Erfassung ohne offenen Browser (TEST mit Bright Data Browser API).

Läuft in GitHub Actions (.github/workflows/server-erfassung.yml), nicht auf PythonAnywhere:
  1. holt die Kategorie-Liste des Shops aus der Suite   (POST <Suite>/api/kategorien, persönlicher Schlüssel)
  2. öffnet die Kategorie in einem Browser von Bright Data (Playwright über CDP, keine eigene Browser-Installation)
  3. führt dort denselben Erfassungs-Kern aus wie Lesezeichen und Erweiterung (mptracker/static/erfassung_kern.js):
     Kacheln lesen, 4 × „Mehr anzeigen“, Seitendaten des Shops für „davon MP“
  4. schickt das Ergebnis an die Suite                    (POST <Suite>/api/einsenden – wie das Lesezeichen)

Einstellungen über Umgebungsvariablen (in GitHub als Secrets/Variablen):
  BRIGHTDATA_AUTH      Benutzername:Passwort der Browser-API-Zone (Secret)
  TCA_TOKEN            persönlicher Schlüssel aus der Suite (Secret, siehe /mp/bookmarklet.js, Zeile „const TOKEN“)
  TCA_SUITE            Adresse des TrendCrawlAgent, Standard https://xxxlrenamer.eu.pythonanywhere.com/mp
  TCA_SHOP             Shop, Standard www.xxxlutz.at
  TCA_KATEGORIE_URL    statt der Liste genau diese Kategorie erfassen (optional)
  TCA_ANZAHL           so viele Kategorien der Liste erfassen, Standard 1 (Test, spart Datenvolumen)
  TCA_BLOECKE          Blöcke à 60 Artikel, Standard 5
  TCA_BILDER           "ja" = Bilder laden (kostet Datenvolumen), Standard: Bilder/Videos/Schriften weglassen
  TCA_NUR_ANZEIGEN     "ja" = nichts an die Suite senden, nur Ergebnis ausgeben
  TCA_LOKAL            "ja" = lokaler Chromium statt Bright Data (nur zum Entwickeln/Testen)
  TCA_OEFFENTLICH      "ja" = Protokoll ohne Kategorien, Adressen und Zahlen (für ein öffentliches Repo, dessen
                       Protokolle jeder lesen kann). Ergebnisse stehen nur in der Suite.

Der Erfassungs-Kern kommt aus mptracker/static/erfassung_kern.js; fehlt die Datei (Skript allein in einem eigenen
Repo), lädt es ihn von <Suite>/static/erfassung_kern.js – dann gilt immer der Kern, den die Suite gerade ausliefert.

Umgeht nichts selbst: Der Browser liest die Seite wie ein Mensch und klickt „Mehr anzeigen“. Den Zugang zum Shop
(IP-Adresse, Cloudflare) stellt Bright Data.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
KERN = ROOT / "mptracker" / "static" / "erfassung_kern.js"
SHOP_HOST = re.compile(r"^www\.xxxl(utz|esnina)\.[a-z]{2}$")
BLOCK_TYPES = {"image", "media", "font"}
OEFFENTLICH = (os.environ.get("TCA_OEFFENTLICH") or "").strip().lower() in {"1", "ja", "yes", "true", "j", "y"}


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def ja(name: str) -> bool:
    return env(name).lower() in {"1", "ja", "yes", "true", "j", "y"}


def log(msg: str, intern: bool = False) -> None:
    """intern=True: enthält Kategorien/Adressen/Zahlen → im öffentlichen Modus weglassen."""
    if intern and OEFFENTLICH:
        return
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def summary(md: str, intern: bool = False) -> None:
    """Zeile für die Zusammenfassung des GitHub-Laufs (Seite des Laufs, oben)."""
    if intern and OEFFENTLICH:
        return
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(md + "\n")


def summary_pub(md: str) -> None:
    if OEFFENTLICH:
        summary(md)


def kern_version(suite: str = "", token: str = "") -> int:
    """Versionsnummer, die Lesezeichen/Erweiterung mitschicken (mptracker.VERSION) – ohne das Paket zu importieren.
    Läuft das Skript allein (eigenes Repo), fragt es die Suite: /api/erweiterung meldet „<Erweiterung>.<Kern>“."""
    init = ROOT / "mptracker" / "__init__.py"
    if init.is_file():
        m = re.search(r"^VERSION\s*=\s*(\d+)", init.read_text(encoding="utf-8"), re.M)
        return int(m.group(1)) if m else 0
    if suite and token:
        status, j = suite_post(suite, "/api/erweiterung", {"token": token})
        if status == 200 and str(j.get("version", "")).split(".")[-1].isdigit():
            return int(str(j["version"]).split(".")[-1])
    return 0


def suite_post(suite: str, path: str, body: dict, timeout: int = 60) -> tuple[int, dict]:
    # text/plain wie das Lesezeichen; die Suite liest den Body als JSON
    req = urllib.request.Request(suite.rstrip("/") + path, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "text/plain;charset=UTF-8",
                                          "User-Agent": "TrendCrawlAgent-Server-Erfassung"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, json.loads(res.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return e.code, {"error": f"HTTP {e.code}"}


def categories(suite: str, token: str, shop: str) -> list[dict]:
    url = env("TCA_KATEGORIE_URL")
    if url:
        return [{"id": None, "name": "", "url": url}]
    # TCA_VORLAGE = anderer Shop: dessen Liste mit der Adresse dieses Shops nehmen (z. B. AT-Liste für DE/CH)
    vorlage = env("TCA_VORLAGE").lower()
    status, j = suite_post(suite, "/api/kategorien", {"token": token, "shop": vorlage or shop})
    if status != 200:
        raise SystemExit(f"Kategorie-Liste nicht abrufbar ({status}): {j.get('error', j)}"
                         + (" → Secret TCA_TOKEN prüfen." if status == 403 else ""))
    cats = [c for c in j.get("kategorien", []) if c.get("aktiv", 1)]
    if vorlage and vorlage != shop:
        cats = [{**c, "id": None, "url": re.sub(r"^https?://[^/]+", f"https://{shop}", c["url"])} for c in cats]
        log(f"Kategorien aus der Liste von {vorlage}, Adressen auf {shop} umgestellt")
    if not cats:
        raise SystemExit(f"Für {shop} ist in der Suite keine Kategorie hinterlegt (Seite „Kategorien“).")
    anzahl = env("TCA_ANZAHL", "1").lower()
    if anzahl not in {"alle", "all", "0", "*"}:
        cats = cats[:max(1, int(anzahl or 1))]
    # TCA_TEIL = "2/4": nur jede 4. Kategorie ab der 2. (damit mehrere Läufe einen Shop gleichzeitig erfassen)
    m = re.fullmatch(r"(\d+)/(\d+)", env("TCA_TEIL"))
    if m and int(m.group(2)) > 1:
        i, n = int(m.group(1)), int(m.group(2))
        cats = cats[i - 1::n]
    return cats


def plan(suite: str, token: str) -> int:
    """TCA_PLAN=ja: welche Shops haben aktive Kategorien? → GitHub-Ausgabe shops=[…] für die parallelen Läufe."""
    status, j = suite_post(suite, "/api/kategorien", {"token": token})
    if status != 200:
        raise SystemExit(f"Kategorie-Liste nicht abrufbar ({status}): {j.get('error', j)}"
                         + (" → Secret TCA_TOKEN prüfen." if status == 403 else ""))
    count: dict[str, int] = {}
    for c in j.get("kategorien", []):
        if c.get("aktiv", 1) and SHOP_HOST.match(str(c.get("shop") or "")):
            count[c["shop"]] = count.get(c["shop"], 0) + 1
    nur = env("TCA_NUR_SHOP").lower()
    # Shops ohne eigene Liste, die die Liste eines anderen Shops übernehmen (TCA_KOPIE = "www.xxxlutz.de,www.xxxlutz.ch")
    vorlage = env("TCA_VORLAGE", "www.xxxlutz.at").lower()
    vorlage_von: dict[str, str] = {}
    for ziel in [z.strip().lower() for z in env("TCA_KOPIE").split(",") if z.strip()]:
        if SHOP_HOST.match(ziel) and ziel not in count and vorlage in count and (not nur or ziel in nur.split(",")):
            count[ziel] = count[vorlage]
            vorlage_von[ziel] = vorlage
            log(f"{ziel}: Liste von {vorlage}")
    if nur:
        count = {k: v for k, v in count.items() if k in {x.strip() for x in nur.split(",")}}
    anzahl = env("TCA_ANZAHL", "alle").lower()
    if anzahl not in {"alle", "all", "0", "*"}:
        count = {k: min(v, max(1, int(anzahl or 1))) for k, v in count.items()}
    shops = sorted(count)
    if not shops:
        raise SystemExit("In der Suite ist keine aktive Kategorie hinterlegt (Seite „Kategorien“).")
    for sh in shops:
        log(f"{sh}: {count[sh]} Kategorien")
    log(f"zusammen {sum(count.values())} Kategorien in {len(shops)} Shops")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            # je Shop so viele Teile, dass ein Teil höchstens ~8 Kategorien hat (≈ 6 Minuten)
            jobs = [{"shop": sh, "teil": f"{i}/{-(-count[sh] // 8)}", "vorlage": vorlage_von.get(sh, "")} for sh in shops
                    for i in range(1, -(-count[sh] // 8) + 1)]
            f.write("jobs=" + json.dumps(jobs) + "\n")
    summary(f"## Plan\n\n" + "\n".join(f"- {sh}: {count[sh]} Kategorien" for sh in shops))
    return 0


def endpoint() -> str:
    auth = env("BRIGHTDATA_AUTH")
    # erlaubt auch die ganze Adresse aus Bright Data (wss://…@brd.superproxy.io:9222)
    auth = re.sub(r"^(wss?|https?)://", "", auth)
    auth = re.sub(r"@[^@]*$", "", auth) if "@" in auth else auth
    if not auth or ":" not in auth:
        raise SystemExit("Secret BRIGHTDATA_AUTH fehlt oder hat nicht die Form Benutzername:Passwort.")
    user, _, pw = auth.partition(":")
    if getattr(endpoint, "geprueft", False):
        return f"wss://{auth}@brd.superproxy.io:9222"
    endpoint.geprueft = True
    # Prüfhilfe ohne das Passwort zu zeigen (Länge, Sterne, Leerzeichen)
    log(f"Zugang: Zone „{user.split('-zone-')[-1]}“, Passwort {len(pw)} Zeichen"
        + (", enthält * (nur Platzhalter kopiert?)" if "*" in pw else "")
        + (", enthält Leerzeichen" if re.search(r"\s", pw) else "")
        + ("" if user.startswith("brd-customer-") else ", Benutzer beginnt nicht mit brd-customer-"))
    return f"wss://{auth}@brd.superproxy.io:9222"


def kern_source(suite: str) -> str:
    if KERN.is_file() and not env("TCA_KERN_URL"):
        return KERN.read_text(encoding="utf-8")
    url = env("TCA_KERN_URL") or suite + "/static/erfassung_kern.js"
    req = urllib.request.Request(url, headers={"User-Agent": "TrendCrawlAgent-Server-Erfassung"})
    with urllib.request.urlopen(req, timeout=60) as res:
        src = res.read().decode("utf-8")
    if "tcaCapture" not in src:
        raise SystemExit(f"Erfassungs-Kern unter {url} nicht gefunden.")
    log(f"Erfassungs-Kern von der Suite geladen ({len(src) // 1024} KB)")
    return src


class GibtEsNicht(Exception):
    """Übernommene Kategorie fehlt im Shop (z. B. AT-Kategorie in CH) – kein Fehler, nur übersprungen."""


def capture_one(browser, cat: dict, loads: int, bilder: bool, kern: str) -> tuple[dict, dict]:
    """Eine Kategorie erfassen. Rückgabe: (payload, info) – info mit Dauer und Datenmenge."""
    page = browser.new_page()
    info = {"bytes": 0, "status": None, "geblockt": 0}
    try:
        try:
            cdp = page.context.new_cdp_session(page)
            cdp.send("Network.enable")
            cdp.on("Network.loadingFinished", lambda e: info.__setitem__("bytes", info["bytes"] + int(e.get("encodedDataLength") or 0)))
        except Exception as e:  # noqa: BLE001 – nur Statistik
            cdp = None
            log(f"  (Datenmenge nicht messbar: {str(e)[:80]})")
        if not bilder:
            def block(route):
                if route.request.resource_type in BLOCK_TYPES:
                    info["geblockt"] += 1
                    return route.abort()
                return route.continue_()
            try:
                page.route("**/*", block)
            except Exception as e:  # noqa: BLE001
                log(f"  (Bilder lassen sich nicht weglassen: {str(e)[:80]})")
        t0 = time.time()
        log(f"  öffne {cat['url']}", intern=True)
        res = page.goto(cat["url"], timeout=120_000, wait_until="domcontentloaded")
        info["status"] = res.status if res else None
        # Bright Data löst eine Prüfseite (Captcha) selbst; hier nur abwarten, falls eine kommt
        if cdp is not None and not env("TCA_LOKAL"):
            try:
                r = cdp.send("Captcha.waitForSolve", {"detectTimeout": 10_000})
                if r and r.get("status") not in (None, "not_detected"):
                    log(f"  Prüfseite: {r.get('status')}")
            except Exception:  # noqa: BLE001 – nicht jede Sitzung kennt den Befehl
                pass
        host = urlparse(page.url).hostname or ""
        if host != urlparse(cat["url"]).hostname:
            raise RuntimeError(f"Weiterleitung auf {host}")
        # Erst weiter, wenn Produktkacheln da sind (eine Prüfseite lädt die Seite danach neu)
        try:
            page.wait_for_selector('[class*="productTileGrid"] a[href*="/p/"], [data-testid="productTile"] a[href*="/p/"]',
                                   timeout=90_000)
        except Exception as e:  # noqa: BLE001
            title = ""
            try:
                title = page.title()
            except Exception:  # noqa: BLE001
                pass
            if env("TCA_VORLAGE") and (info["status"] == 404 or "nicht gefunden" in title.lower()):
                raise GibtEsNicht("Kategorie gibt es in diesem Shop nicht (Liste von einem anderen Shop übernommen)") from e
            raise RuntimeError(f"Keine Produktkacheln nach 90 s (HTTP {info['status']}, Seitentitel „{title[:60]}“)") from e
        # Ist die Seite im Zwischenspeicher des Shops abgelaufen, kommt beim ersten Aufruf nur ein Grundgerüst
        # (~4 KB) ohne Seitendaten; die Kacheln baut der Browser dann selbst auf, aber Artikel gesamt und
        # „davon MP“ fehlen. Ein Abruf per fetch bekommt weiter das Grundgerüst, ein echtes Neuladen nach ein
        # paar Sekunden die volle Seite (geprüft auf xxxlutz.de, 16.12.). Darum hier bis zu 3× neu laden.
        for versuch in range(1, 4):
            if page.evaluate("() => !!window.__APOLLO_STATE__"):
                break
            log(f"  Seitendaten fehlen (Grundgerüst), lade neu ({versuch}/3) …")
            page.wait_for_timeout(3000 * versuch)
            try:
                page.reload(timeout=120_000, wait_until="domcontentloaded")
                page.wait_for_selector('[class*="productTileGrid"] a[href*="/p/"], [data-testid="productTile"] a[href*="/p/"]',
                                       timeout=90_000)
            except Exception as e:  # noqa: BLE001 – dann eben ohne Seitendaten weiter
                log(f"  Neuladen fehlgeschlagen: {str(e)[:80]}")
                break
        else:
            if not page.evaluate("() => !!window.__APOLLO_STATE__"):
                log("  Seitendaten fehlen weiterhin – „davon MP“ bleibt für diese Kategorie leer")
        page.wait_for_timeout(1500)
        for versuch in (1, 2):
            try:
                page.evaluate(kern)
                payload = page.evaluate("opts => window.tcaCapture(window, opts)", {"loads": loads})
                break
            except Exception as e:  # noqa: BLE001
                if versuch == 2 or "context was destroyed" not in str(e):
                    raise
                log("  Seite wurde neu geladen, nochmal …")
                page.wait_for_selector('[class*="productTileGrid"] a[href*="/p/"]', timeout=60_000)
                page.wait_for_timeout(1500)
        info["sekunden"] = round(time.time() - t0, 1)
        return payload, info
    finally:
        try:
            page.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    suite = env("TCA_SUITE", "https://xxxlrenamer.eu.pythonanywhere.com/mp").rstrip("/")
    token = env("TCA_TOKEN")
    shop = env("TCA_SHOP", "www.xxxlutz.at").lower()
    nur_anzeigen = ja("TCA_NUR_ANZEIGEN")
    loads = max(1, min(10, int(env("TCA_BLOECKE", "5") or 5)))
    if not SHOP_HOST.match(shop):
        raise SystemExit(f"Unbekannter Shop: {shop}")
    if not token:
        raise SystemExit("Secret TCA_TOKEN fehlt (persönlicher Schlüssel aus der Suite).")
    if ja("TCA_PLAN"):
        return plan(suite, token)
    kern = kern_source(suite)
    version = kern_version(suite, token)

    cats = categories(suite, token, shop)
    log(f"{len(cats)} Kategorie(n) für {shop}")
    log("  " + ", ".join(c.get("name") or c["url"] for c in cats), intern=True)
    summary(f"## TCA · Erfassung ohne Browser ({shop})\n\n| Kategorie | Ergebnis | Kacheln | MP Top 120 | davon MP | Dauer | Daten |\n|---|---|---|---|---|---|---|", intern=True)
    if OEFFENTLICH:
        summary(f"## TCA · Erfassung ohne Browser ({shop})\n\nErgebnisse stehen in der Suite unter *Erfassungen*.\n")

    from playwright.sync_api import sync_playwright  # erst hier: Fehlermeldungen oben kommen auch ohne Paket

    fehler = 0
    with sync_playwright() as p:
        def open_browser():
            if ja("TCA_LOKAL"):
                exe = env("TCA_CHROMIUM") or None
                args = [a for a in env("TCA_CHROMIUM_ARGS").split("|") if a]
                return p.chromium.launch(executable_path=exe, args=args)
            return p.chromium.connect_over_cdp(endpoint(), timeout=120_000)

        def capture_retry(cat):
            """Jede Kategorie in einer frischen Browser-Sitzung; bei einem Fehler einmal neu versuchen."""
            for versuch in (1, 2):
                browser = None
                try:
                    browser = open_browser()
                    return capture_one(browser, cat, loads, ja("TCA_BILDER"), kern)
                except Exception as e:  # noqa: BLE001
                    if versuch == 2 or isinstance(e, GibtEsNicht):
                        raise
                    log(f"  Versuch 1 fehlgeschlagen ({str(e).splitlines()[0][:120] if str(e) else type(e).__name__}), neuer Versuch …")
                    time.sleep(5)
                finally:
                    if browser is not None:
                        try:
                            browser.close()
                        except Exception:  # noqa: BLE001
                            pass

        if not ja("TCA_LOKAL"):
            endpoint()          # prüft die Zugangsdaten und zeigt die Prüfhilfe einmal
            log("Browser von Bright Data, je Kategorie eine eigene Sitzung")
        if True:
            for nr, cat in enumerate(cats, 1):
                name = cat.get("name") or cat["url"]
                log(f"Kategorie {nr}/{len(cats)}")
                log(f"  {name}", intern=True)
                try:
                    payload, info = capture_retry(cat)
                except GibtEsNicht as e:
                    log(f"  übersprungen: {e}")
                    summary(f"| {name} | ⏭️ {e} | | | | | |", intern=True)
                    summary_pub(f"- Kategorie {nr}: ⏭️ übersprungen (gibt es in diesem Shop nicht)")
                    continue
                except Exception as e:  # noqa: BLE001 – nächste Kategorie trotzdem versuchen
                    fehler += 1
                    msg = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
                    log(f"  FEHLER: {msg}")
                    summary(f"| {name} | ❌ {msg} | | | | | |", intern=True)
                    summary_pub(f"- Kategorie {nr}: ❌ {msg}")
                    continue
                payload["version"] = version
                payload["quelle"] = "server"
                if cat.get("name"):
                    payload["kategorie"] = cat["name"]
                if cat.get("id") is not None:
                    payload["kategorie_id"] = cat["id"]
                st = payload.get("shop_state") or {}
                mb = round(info["bytes"] / 1_048_576, 1)
                log(f"  {len(payload.get('tiles', []))} Kacheln, {len(payload.get('loads', []))} Blöcke, "
                    f"{info.get('sekunden')} s, ~{mb} MB, Seitendaten: {st.get('error') or 'ok'} ({st.get('source', '-')})", intern=True)
                if OEFFENTLICH:
                    log(f"  erfasst in {info.get('sekunden')} s, ~{mb} MB")
                if nur_anzeigen:
                    out = ROOT / "server_erfassung_ergebnis.json"
                    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
                    log(f"  nur angezeigt, nicht gesendet → {out.name}")
                    summary(f"| {name} | nur angezeigt | {len(payload.get('tiles', []))} | | | {info.get('sekunden')} s | {mb} MB |", intern=True)
                    continue
                status, j = suite_post(suite, "/api/einsenden", {"token": token, "payload": payload}, timeout=120)
                if status != 200:
                    fehler += 1
                    log(f"  Suite lehnt ab ({status}): {j.get('error', j)}")
                    summary(f"| {name} | ❌ Suite: {j.get('error', status)} | {len(payload.get('tiles', []))} | | | {info.get('sekunden')} s | {mb} MB |", intern=True)
                    summary_pub(f"- Kategorie {nr}: ❌ Suite: {j.get('error', status)}")
                    continue
                k = j.get("kpis") or {}
                log(f"  gespeichert: {j.get('href')}  MP organisch Top 120: {k.get('mp_organisch_top120')}  "
                    f"davon MP gesamt: {k.get('summe_mp')}", intern=True)
                if OEFFENTLICH:
                    log("  in der Suite gespeichert")
                summary(f"| [{name}]({j.get('href')}) | ✅ gespeichert | {k.get('kacheln')} | {k.get('mp_organisch_top120')} | "
                        f"{k.get('summe_mp') if k.get('summe_mp') is not None else '– (' + str(st.get('error') or '?') + ')'} | "
                        f"{info.get('sekunden')} s | {mb} MB |", intern=True)
                summary_pub(f"- Kategorie {nr}: ✅ gespeichert ({info.get('sekunden')} s, ~{mb} MB)")
    if fehler:
        log(f"{fehler} von {len(cats)} Kategorien fehlgeschlagen")
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""
LocalKiAgent – vollwertiger lokaler KI-Agent OHNE API.
LLM: llama.cpp (lokal, offline nach Download). Komplett kostenlos.

Agenten-Fähigkeiten:
- ReAct-Loop (Denken -> Aktion -> Beobachtung -> … -> Finale Antwort)
- Tools: Rechner, Dateien (lesen/schreiben/listen), Websuche (DuckDuckGo,
  ohne Key), Webseiten auslesen, Uhrzeit/Datum, persistentes Gedächtnis
- Multi-Step-Aufgaben (bis zu N Schritte automatisch)
- Konversationsgedächtnis innerhalb einer Sitzung + Langzeit-Gedächtnis
"""

import ast
import datetime
import json
import os
import re
import sqlite3
import subprocess
import time
import urllib.parse
import urllib.request

USER_AGENT = ("Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120 Mobile Safari/537.36")


# ============================================================
# Persistenter Speicher (SQLite – Fakten/Wissen/Einstellungen)
# ============================================================
class MemoryStore:
    def __init__(self, db_path):
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db = sqlite3.connect(db_path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS mem ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "key TEXT UNIQUE, value TEXT, ts TEXT)")
        self.db.commit()

    def remember(self, key, value):
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        self.db.execute(
            "INSERT INTO mem(key,value,ts) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=?, ts=?",
            (key, value, ts, value, ts))
        self.db.commit()

    def recall(self, key):
        row = self.db.execute(
            "SELECT value FROM mem WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def search(self, needle):
        rows = self.db.execute(
            "SELECT key,value,ts FROM mem WHERE key LIKE ? OR value LIKE ? "
            "ORDER BY id DESC LIMIT 20",
            ("%"+needle+"%", "%"+needle+"%")).fetchall()
        return rows

    def forget(self, key):
        self.db.execute("DELETE FROM mem WHERE key=?", (key,))
        self.db.commit()

    # ---------- Erfahrungsdatenbank (Selbstverbesserung) ----------
    def init_erfahrungen(self):
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS erfahrungen ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "aufgabe TEXT, art TEXT, plan TEXT, ergebnis TEXT,"
            "quali INTEGER DEFAULT 0, ts TEXT)")
        self.db.commit()

    def erfahrung_speichern(self, aufgabe, art, plan, ergebnis):
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        cur = self.db.execute(
            "INSERT INTO erfahrungen(aufgabe,art,plan,ergebnis,ts)"
            " VALUES(?,?,?,?,?)",
            (aufgabe[:300], art, plan or "", ergebnis[:600], ts))
        self.db.commit()
        return cur.lastrowid

    def erfahrung_bewerten(self, eid, quali):
        self.db.execute("UPDATE erfahrungen SET quali=? WHERE id=?",
                        (quali, eid))
        self.db.commit()

    def erfahrungen_aehnliche(self, art, limit=3):
        return self.db.execute(
            "SELECT art, plan, ergebnis, quali FROM erfahrungen "
            "WHERE art=? ORDER BY id DESC LIMIT ?", (art, limit)).fetchall()

    def erfahrungen_statistik(self):
        return self.db.execute(
            "SELECT art, COUNT(*), AVG(quali) FROM erfahrungen "
            "GROUP BY art ORDER BY COUNT(*) DESC LIMIT 15").fetchall()

    def erfahrung_holen(self, eid):
        return self.db.execute(
            "SELECT aufgabe, art, plan, ergebnis, quali FROM erfahrungen "
            "WHERE id=?", (eid,)).fetchone()

    # ---------- Lektionsdatei ----------
    @staticmethod
    def lektionen_laden(pfad):
        try:
            with open(pfad, "r", encoding="utf-8") as f:
                return f.read().strip()
        except FileNotFoundError:
            return ""

    @staticmethod
    def lektion_hinzufuegen(pfad, text):
        os.makedirs(os.path.dirname(pfad), exist_ok=True)
        stamp = datetime.datetime.now().strftime("%d.%m.%Y")
        with open(pfad, "a", encoding="utf-8") as f:
            f.write("- (%s) %s\n" % (stamp, text))

    @staticmethod
    def erfolgsrezept_finden(erfahrungen):
        """Bestes bewährtes Vorgehen zu dieser Aufgabe extrahieren."""
        gute = [e for e in erfahrungen if e[3] >= 1 and e[1]]
        if not gute:
            return ""
        return gute[0][1]


# ============================================================
# Werkzeuge (Tools) – hier 'lebt' die Agenten-Power
# ============================================================
SAFE_NODES = {}
try:
    SAFE_OPS = (
        ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
        ast.FloorDiv, ast.USub, ast.UAdd, ast.Load, ast.Constant,
        ast.Expression, ast.BinOp, ast.UnaryOp,
    )

    def safe_eval(expr):
        """Rechnet ohne exec/eval-Risiken (AST-Whitelist)."""
        tree = ast.parse(str(expr), mode="eval")
        for node in ast.walk(tree):
            if type(node) not in SAFE_OPS:
                raise ValueError("Unzulässig: " + type(node).__name__)
        return eval(compile(tree, "<math>", "eval"), {}, {})
except SyntaxError as _se:  # pragma: no cover
    def safe_eval(expr):
        raise ValueError(str(_se))


def tool_rechner(args_str):
    val = safe_eval(args_str.strip())
    return str(val)


def tool_datei_lesen(pfad):
    pfad = os.path.expanduser(pfad.strip())
    with open(pfad, "r", encoding="utf-8", errors="replace") as f:
        data = f.read()
    if len(data) > 4000:
        data = data[:4000] + "\n…(gekürzt)"
    return data or "(leere Datei)"


def tool_datei_schreiben(arg):
    """Format: PFAD ||| INHALT"""
    if "|||" not in arg:
        raise ValueError("Erwartet: PFAD ||| INHALT")
    pfad, inhalt = arg.split("|||", 1)
    pfad = os.path.expanduser(pfad.strip())
    os.makedirs(os.path.dirname(pfad) or ".", exist_ok=True)
    with open(pfad, "w", encoding="utf-8") as f:
        f.write(inhalt.lstrip("\n"))
    return "Gespeichert: %s (%d Zeichen)" % (pfad, len(inhalt))


def tool_datei_liste(pfad):
    pfad = os.path.expanduser(pfad.strip() or "~")
    eintraege = sorted(os.listdir(pfad))[:200]
    if not eintraege:
        return "(leer)"
    out = []
    for e in eintraege:
        voll = os.path.join(pfad, e)
        tag = "/" if os.path.isdir(voll) else ""
        out.append(e + tag)
    return "\n".join(out)


def _html_zu_text(html):
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html,
                  flags=re.S | re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    html = re.sub(r"\s+", " ", html)
    import html as _h
    return _h.unescape(html)


def tool_web_seite(url):
    url = url.strip()
    if not url.startswith("http"):
        url = "https://" + url
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as r:
        text = _html_zu_text(r.read().decode("utf-8", "replace"))
    if len(text) > 3500:
        text = text[:3500] + " …"
    return text


def tool_web_suche(anfrage):
    """DuckDuckGo HTML-Edition – kostenlos, ohne API-Key."""
    q = urllib.parse.quote_plus(anfrage.strip())
    url = "https://html.duckduckgo.com/html/?q=" + q
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=25) as r:
        html = r.read().decode("utf-8", "replace")
    ergebnisse = re.findall(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        html, flags=re.S)
    if not ergebnisse:
        return "Keine Treffer gefunden."
    out = []
    for i, (link, titel) in enumerate(ergebnisse[:5], 1):
        titel = _html_zu_text(titel)[:120]
        if link.startswith("//duckduckgo.com/l/?uddg="):
            link = urllib.parse.unquote(link.split("uddg=")[-1].split("&")[0])
        out.append("%d. %s\n   %s" % (i, titel, link))
    return "\n".join(out)


def tool_uhrzeit(_args=""):
    jetzt = datetime.datetime.now()
    return jetzt.strftime("%A, %d.%m.%Y %H:%M:%S")


def tool_gedaechtnis_speichern(arg):
    """Format: SCHLUESSEL ||| WERT"""
    if "|||" not in arg:
        raise ValueError("Erwartet: SCHLÜSSEL ||| WERT")
    k, v = arg.split("|||", 1)
    k, v = k.strip(), v.strip()
    global MEMSTORE
    MEMSTORE.remember(k, v)
    return "Merke mir '%s' dauerhaft." % k


def tool_gedaechtnis_suchen(begriff):
    rows = MEMSTORE.search(begriff.strip())
    if not rows:
        return "Nichts gefunden."
    return "\n".join("%s = %s (%s)" % (k, v, t) for k, v, t in rows)


TOOLS = {
    "Rechner": {
        "fn": tool_rechner,
        "sig": "Rechner[Ausdruck]",
        "desc": "Mathematik: +,-,*,/,**,%,//: z.B. Rechner[(23+7)*4/2]",
    },
    "Web_Suche": {
        "fn": tool_web_suche,
        "sig": "Web_Suche[Anfrage]",
        "desc": "Im Internet suchen (aktuelle Infos), z.B. Web_Suche[wetter berlin heute]",
    },
    "Web_Seite_Lesen": {
        "fn": tool_web_seite,
        "sig": "Web_Seite_Lesen[url]",
        "desc": "Textinhalt einer Webseite auslesen",
    },
    "Datei_Lesen": {
        "fn": tool_datei_lesen,
        "sig": "Datei_Lesen[pfad]",
        "desc": "Textdatei lesen (z.B. ~/notes.txt)",
    },
    "Datei_Schreiben": {
        "fn": tool_datei_schreiben,
        "sig": "Datei_Schreiben[pfad ||| text]",
        "desc": "Datei erstellen/überschreiben (mit ||| als Trenner)",
    },
    "Datei_Liste": {
        "fn": tool_datei_liste,
        "sig": "Datei_Liste[pfad]",
        "desc": "Ordnerinhalt auflisten",
    },
    "Merken": {
        "fn": tool_gedaechtnis_speichern,
        "sig": "Merken[schlüssel ||| wert]",
        "desc": "Information dauerhaft im Langzeitgedächtnis speichern",
    },
    "Erinnern": {
        "fn": tool_gedaechtnis_suchen,
        "sig": "Erinnern[begriff]",
        "desc": "Aus dem Langzeitgedächtnis suchen",
    },
    "Zeit": {
        "fn": tool_uhrzeit,
        "sig": "Zeit[]",
        "desc": "Aktuelles Datum/Uhrzeit",
    },
}


AKTION_RE = re.compile(r"Aktion\s*:\s*(\w+)\s*\[", re.I)


def parse_aktion(text):
    """Extrahiert letzte 'Aktion: Name[args]' (Args bis zur letzten ']')."""
    treffer = None
    for m in re.finditer(r"Aktion\s*:\s*(\w+)\s*\[(.*)\]", text, re.S | re.I):
        treffer = (m.group(1), m.group(2))
    if not treffer:
        return None
    name, args = treffer
    name = name.strip()
    if name not in TOOLS:
        return None
    return name, args


def parse_finale(text):
    m = re.search(r"Finale[_ ]?Antwort\s*:\s*(.+)", text, re.S | re.I)
    if m:
        return m.group(1).strip()
    return None


# ============================================================
# Systemprompt – lehrt dem Modell den ReAct-Zyklus
# ============================================================
SYSTEMPROMPT = """Du bist ein kluger KI-Agent mit Werkzeugen.

Antworte IMMER genau in diesem Format (ein Schritt pro Antwort):

Gedanke: kurz überlegen, was zu tun ist
Aktion: WerkzeugName[Eingabe]

ODER, wenn du fertig bist:

Gedanke: kurz begründen
Finale_Antwort: deine ausführliche Antwort für den Nutzer

Verfügbare Werkzeuge:
%(tools)s

Regeln:
- Für einfache Fragen (Smalltalk, Wissen): sofort Finale_Antwort geben.
- Für Rechnungen, aktuelle Infos, Dateien, Suchen: Werkzeug nutzen.
- Erst denken, dann handeln. Erfinde nie Daten, sondern benutze Werkzeuge.
"""


def baue_systemprompt():
    zeilen = [
        "- %s : %s" % (t["sig"], t["desc"])
        for t in TOOLS.values()
    ]
    return SYSTEMPROMPT % {"tools": "\n".join(zeilen)}


# ============================================================
# LLM-Backend (llama.cpp, lokal)
# ============================================================
class LocalLLM:
    def __init__(self, model_pfad, ctx=4096):
        # Termux meldet sys.platform='android'; llama_cpp braucht 'linux'
        import sys as _sys
        if _sys.platform == "android":
            _sys.platform = "linux"
        from llama_cpp import Llama
        self.llm = Llama(
            model_path=model_pfad,
            n_ctx=ctx,
            n_threads=os.cpu_count() or 4,
            verbose=False,
        )

    def chat(self, messages, max_tokens=400, temperature=0.25):
        out = self.llm.create_chat_completion(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            stop=["Beobachtung:"],
        )
        return out["choices"][0]["message"]["content"].strip()


# ============================================================
# Denken: Klassifikation, Planung (Deep-Think), Selbstkritik
# ============================================================
ART_MUSTER = [
    ("mathe", re.compile(r"berechne|rechne|\d\s*[\+\-\*/\^%]|\bwurzel\b|%")),
    ("recherche", re.compile(r"suche|finde heraus|aktuell|news|wetter|preis|kurs|wer ist|was ist")),
    ("datei", re.compile(r"datei|ordner|speichere|schreib|erstelle.*\.|lies\b")),
    ("gedaechtnis", re.compile(r"merk dir|merke|erinner|vergiss")),
    ("code", re.compile(r"skript|programmier|code|funktion|bug|fehler in")),
]


def erkenne_art(text):
    t = text.lower()
    for name, rx in ART_MUSTER:
        if rx.search(t):
            return name
    return "allgemein"


IST_KOMPLEX = re.compile(
    r"und dann|anschließend|danach|erst.*dann|schritt|mehrere|liste aller|"
    r"vergleiche|analysiere|zu\sentwerfe|entwickle|schreibe.*programm", re.I)

PLANPROMPT = (
    "Du bist die Denkzentrale eines KI-Agenten. Denke AUSGIEBIG nach "
    "(Thought-Prozess, Schritt für Schritt) und erstelle dann einen kurzen "
    "Arbeitsplan für die Nutzer-Aufgabe. Maximal 5 nummerierte Punkte, "
    "keine Ausführung der Schritte! Antworte NUR mit dem Plan.")

KRITIKPROMPT = (
    "Überprüfe deine letzte Antwort streng und selbstkritisch:\n"
    "1) Stimmen Zahlen/Fakten mit den Beobachtungen der Werkzeuge überein?\n"
    "2) Ist die Frage komplett beantwortet (auch Nebenfragen)?\n"
    "3) Ist die Antwort klar formuliert?\n"
    "Wenn etwas besser geht: Gib die VERBESSERTE Antwort.\n"
    "Wenn alles passt: gib sie unverändert erneut.\n"
    "Beginne mit 'Finale_Antwort:'.")


LEKTIONEN_PFAD = os.path.expanduser("~/.local_agent/lektionen.md")


def baue_plan_nachricht(nutzer_text):
    return [
        {"role": "system", "content": PLANPROMPT},
        {"role": "user", "content": nutzer_text},
    ]


# ============================================================
# Der Agent selbst
# ============================================================
class KiAgent:
    MAX_SCHRITTE = 8

    def __init__(self, model_pfad):
        self.memory = MemoryStore(
            os.path.expanduser("~/.local_agent/gedaechtnis.db"))
        global MEMSTORE
        MEMSTORE = self.memory
        self.memory.init_erfahrungen()
        self.model = LocalLLM(model_pfad)
        # Schalter
        self.reflexion_an = True    # Selbstkritik nach jeder Antwort
        self.deep_think = True      # Arbeitsplan bei komplexen Aufgaben
        self.letzte_erfahrung = None
        self._nutzer_hinweis = ""
        self.basis_system = baue_systemprompt()
        self.messages = [{"role": "system", "content": self.basis_system}]
        erinner = self.memory.recall("persoenlichkeit")
        if erinner:
            self.messages.append({"role": "system",
                                  "content": "Über den Nutzer: " + erinner})
        self._refresh_lektionen()

    # ---------- Selbstverbesserung ----------
    def _refresh_lektionen(self):
        lek = self.memory.lektionen_laden(LEKTIONEN_PFAD)
        basis = self.basis_system
        if lek:
            basis += ("\n\nGelernte Lektionen aus eigener Erfahrung "
                      "(immer beachten):\n" + lek)
        if self._nutzer_hinweis:
            basis += "\n\nHinweis des Nutzers: " + self._nutzer_hinweis
        if self.messages:
            self.messages[0] = {"role": "system", "content": basis}

    def lernen_hinweis(self, text):
        """Nutzer gibt dem Agenten eine bleibende Verhaltensregel."""
        self._nutzer_hinweis = text.strip()
        self.memory.lektion_hinzufuegen(LEKTIONEN_PFAD,
                                        "Nutzer-Regel: " + self._nutzer_hinweis)
        self._refresh_lektionen()
        self.memory.remember("persoenlichkeit", self._nutzer_hinweis)

    def feedback(self, gut):
        """!gut / !schlecht – Bewertung + gezogene Lektion."""
        eid = self.letzte_erfahrung
        if not eid:
            return "Keine vorherige Aufgabe zum Bewerten."
        row = self.memory.erfahrung_holen(eid)
        if not row:
            return "Erfahrung nicht gefunden."
        aufgabe, art, plan, ergebnis, _quali = row
        self.memory.erfahrung_bewerten(eid, 1 if gut else -1)
        if gut:
            lektion = ("Bewährt bei '%s': %s" %
                       (art, (plan or aufgabe)[:160]))
        else:
            lektion = ("Schlechter Weg bei '%s': %s – beim nächsten Mal "
                       "anderes Vorgehen wählen." %
                       (art, (plan or aufgabe)[:160]))
        self.memory.lektion_hinzufuegen(LEKTIONEN_PFAD, lektion)
        self._refresh_lektionen()
        return "Gelernt: " + lektion

    # ---------- Frage-Zyklus ----------
    def frage(self, nutzer_text):
        art = erkenne_art(nutzer_text)
        plan = ""
        kontext = []
        erf = self.memory.erfahrungen_aehnliche(art)
        rezept = self.memory.erfolgsrezept_finden(erf)
        if rezept:
            kontext.append({
                "role": "system",
                "content": "Bewährtes Vorgehen aus ähnlichen früheren "
                           "Aufgaben (nutze es):\n" + rezept})
        # ----- Deep-Think: erst nachdenken, dann handeln -----
        if self.deep_think and (len(nutzer_text) > 60
                                or IST_KOMPLEX.search(nutzer_text)):
            plan = self.model.chat(baue_plan_nachricht(nutzer_text),
                                   max_tokens=280, temperature=0.3)
            plan = plan[:1200]
            kontext.append({"role": "system",
                            "content": "Dein Arbeitsplan:\n" + plan})
        if kontext:
            self.messages.extend(kontext)
        self.messages.append({"role": "user", "content": nutzer_text})
        antwort = self._loop()
        # ----- Reflexion: eigene Antwort kritisieren & verbessern -----
        if self.reflexion_an:
            kritik_runde = self.messages[:] + [
                {"role": "assistant", "content": antwort},
                {"role": "user", "content": KRITIKPROMPT},
            ]
            verbessert = self.model.chat(kritik_runde,
                                         max_tokens=420, temperature=0.2)
            besser = parse_finale(verbessert)
            if besser and besser.strip():
                antwort = besser.strip()
        self.messages.append({"role": "assistant", "content": antwort})
        if len(self.messages) > 24:
            self.messages = ([self.messages[0]] + self.messages[-24:])
        self.letzte_erfahrung = self.memory.erfahrung_speichern(
            nutzer_text, art, plan, antwort)
        return antwort

    def _loop(self):
        for schritt in range(self.MAX_SCHRITTE):
            tekst = self.model.chat(self.messages)
            if "Beobachtung:" in tekst:
                tekst = tekst.rsplit("Beobachtung:", 1)[0].strip()
            finale = parse_finale(tekst)
            aktion = parse_aktion(tekst)
            if finale and not aktion:
                return finale
            if aktion:
                name, args = aktion
                self.messages.append({"role": "assistant",
                                      "content": tekst.strip()})
                try:
                    beobachtung = TOOLS[name]["fn"](args)
                except Exception as e:
                    beobachtung = "FEHLER: %s" % e
                if len(beobachtung) > 3500:
                    beobachtung = beobachtung[:3500] + " …"
                self.messages.append({
                    "role": "user",
                    "content": "Beobachtung:\n%s\n\nWeiter! "
                               "(Gedanke+Aktion oder Finale_Antwort)"
                               % beobachtung})
                continue
            # Format falsch – freundlich nachjustieren
            self.messages.append({"role": "assistant", "content": tekst})
            self.messages.append({
                "role": "user",
                "content": "Nutze GENAU das Format "
                           "'Gedanke:\\nAktion: Name[Wert]' oder "
                           "'Gedanke:\\nFinale_Antwort: …'!"})
        return "Ich habe zu viele Schritte gebraucht – bitte Vereinfachen."


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Lokaler KI-Agent (ohne API)")
    ap.add_argument("--modell", default=os.path.expanduser(
        "~/models/qwen2.5-1.5b-instruct-q4_k_m.gguf"))
    args = ap.parse_args()
    if not os.path.exists(args.modell):
        print("Modell fehlt: %s" % args.modell)
        print("Einmal laden mit: python lade_modell.py")
        raise SystemExit(1)
    agent = KiAgent(args.modell)
    print("=== Lokaler KI-Agent bereit (offline, Tools + Denken + Lernen) ===")
    print("Befehle: !merken key=Wert  !suchen B  !reset  !gut  !schlecht")
    print("         !lernen <Regel>  !reflexion an/aus  !denken an/aus")
    print("         !statistik  !lektionen  !ende")
    while True:
        try:
            t = input("Du: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not t:
            continue
        if t == "!ende":
            break
        if t.startswith("!merken"):
            _, kv = t.split(" ", 1)
            k, v = kv.split("=", 1)
            agent.memory.remember(k.strip(), v.strip())
            print("OK, gemerkt.")
            continue
        if t.startswith("!suchen"):
            _, b = t.split(" ", 1)
            for row in agent.memory.search(b.strip()):
                print(row)
            continue
        if t == "!reset":
            agent.messages = agent.messages[:1]
            agent._refresh_lektionen()
            print("(Konversation zurückgesetzt)")
            continue
        if t == "!gut":
            print(agent.feedback(True))
            continue
        if t == "!schlecht":
            print(agent.feedback(False))
            continue
        if t.startswith("!lernen "):
            agent.lernen_hinweis(t[len("!lernen "):])
            print("Regel gespeichert – gilt ab jetzt dauerhaft.")
            continue
        if t.startswith("!reflexion"):
            arg = t.split(" ")[-1]
            agent.reflexion_an = arg != "aus"
            print("Selbstkritik:", "AN" if agent.reflexion_an else "AUS")
            continue
        if t.startswith("!denken"):
            arg = t.split(" ")[-1]
            agent.deep_think = arg != "aus"
            print("Deep-Think-Pläne:", "AN" if agent.deep_think else "AUS")
            continue
        if t == "!statistik":
            rows = agent.memory.erfahrungen_statistik()
            if not rows:
                print("Noch keine Erfahrungen.")
            else:
                print("Art | Aufgaben | Ø-Qualität (-1..1)")
                for art, n, q in rows:
                    print(" %-12s | %3d | %.2f" % (art, n, q or 0))
            continue
        if t == "!lektionen":
            lek = agent.memory.lektionen_laden(LEKTIONEN_PFAD)
            print(lek or "(noch keine Lektionen)")
            continue
        t0 = time.time()
        print("Agent:")
        print(agent.frage(t))
        print("(%.1fs)" % (time.time() - t0))

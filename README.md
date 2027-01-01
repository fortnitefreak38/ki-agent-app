# KI-Agent App (Kivy/Buildozer)

Kostenloser KI-Chatbot als Android-App.

## Kostenlose Anbieter (Key einmal eintragen)
1. **Groq** – Key gratis auf console.groq.com/keys (empfohlen, sehr schnell)
2. **OpenRouter** – Key gratis auf openrouter.ai/keys, Free-Modelle mit `:free`
3. **Google Gemini** – Key gratis auf aistudio.google.com/apikey

Signup ist überall kostenlos, keine Kreditkarte nötig.

## Auf dem PC/Termux testen
```
pip install kivy
cd ~/ki-agent-app
python main.py
```

## Als APK bauen
```
pip install buildozer cython
cd ~/ki-agent-app
buildozer android debug
# APK liegt dann in bin/
adb install bin/kiagent-*.apk   # oder APK aufs Handy kopieren
```

## Bedienung
- ⚙ oben rechts: Anbieter wählen, API-Key einfügen, Modell & Agent-Rolle ändern
- Einstellungen werden dauerhaft gespeichert (App-Datenordner)

# -*- coding: utf-8 -*-
"""
KI-Agent App (Kivy) – kostenloser KI-Chatbot
Unterstützt Gratis-Anbieter: Groq, OpenRouter (Free-Models), Google Gemini.
API-Keys sind kostenlos (Anmeldung je Anbieter nötig).
"""

import json
import os
import ssl
import threading
import urllib.request

from kivy.app import App
from kivy.clock import mainthread
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput

Window.soft_input_mode = "below_target"

PROVIDERS = {
    "Groq (gratis)": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "model": "llama-3.3-70b-versatile",
        "hint": "Gratis-Key: console.groq.com/keys",
    },
    "OpenRouter (gratis)": {
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
        "hint": "Gratis-Key: openrouter.ai/keys",
    },
    "Gemini (gratis)": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "model": "gemini-2.0-flash",
        "hint": "Gratis-Key: aistudio.google.com/apikey",
    },
}

CTX_SSL = ssl.create_default_context()


class Bubble(Label):
    """Eine Chat-Nachricht."""

    def __init__(self, text, is_user, **kwargs):
        super().__init__(**kwargs)
        self.markup = True
        self.size_hint_y = None
        self.halign = "left"
        self.valign = "top"
        self.padding = (dp(12), dp(8))
        prefix = "[b]Du:[/b]\n" if is_user else "[b]KI:[/b]\n"
        self.prefix = prefix
        self.set_text(text)
        self.bind(width=self._wrap)
        # Hintergrundfarbe via canvas
        from kivy.graphics import Color, RoundedRectangle

        with self.canvas.before:
            self._col = Color(*((0.13, 0.35, 0.85, 1) if is_user else (0.18, 0.19, 0.25, 1)))
            self._rect = RoundedRectangle(radius=[dp(14)])
        self.bind(pos=self._upd, size=self._upd)

    def _upd(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size

    def set_text(self, text):
        self.text = self.prefix + text.replace("&", "&amp;").replace("<", "&lt;")
        self._wrap()

    def _wrap(self, *_):
        w = self.width - self.padding[0] * 2
        if w <= 0:
            return
        # grobe Zeilenschätzung
        import textwrap

        plain = self.text
        lines = []
        for seg in plain.split("\n"):
            seg = seg.replace("[b]", "").replace("[/b]", "")
            lines.extend(textwrap.wrap(seg, width=max(20, int(w / dp(7)))) or [""])
        self.height = max(dp(44), dp(22) * len(lines) + self.padding[1] * 2)


class SettingsPopup(Popup):
    def __init__(self, app, **kwargs):
        super().__init__(**kwargs)
        self.title = "Einstellungen"
        self.size_hint = (0.9, 0.75)
        self.app = app

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))

        self.provider_spinner = Spinner(
            text=app.current_provider,
            values=list(PROVIDERS.keys()),
            size_hint_y=None,
            height=dp(44),
        )
        box.add_widget(Label(text="Anbieter:", size_hint_y=None, height=dp(24)))
        box.add_widget(self.provider_spinner)

        self.key_input = TextInput(
            text=app.api_key,
            multiline=False,
            password=True,
            hint_text="API-Key einfügen (gratis)",
            size_hint_y=None,
            height=dp(44),
        )
        box.add_widget(Label(text="API-Key:", size_hint_y=None, height=dp(24)))
        box.add_widget(self.key_input)

        self.model_input = TextInput(
            text=app.model_override,
            multiline=False,
            hint_text=PROVIDERS[app.current_provider]["model"],
            size_hint_y=None,
            height=dp(44),
        )
        box.add_widget(Label(text="Modell (leer = Standard):", size_hint_y=None, height=dp(24)))
        box.add_widget(self.model_input)

        self.sys_input = TextInput(
            text=app.system_prompt,
            hint_text="Systemprompt (Persönlichkeit des Agents)",
            size_hint=(1, 1.2),
        )
        box.add_widget(Label(text="Agent-Rolle:", size_hint_y=None, height=dp(24)))
        box.add_widget(self.sys_input)

        btns = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        ok = Button(text="Speichern")
        ok.bind(on_release=lambda *_: self.save())
        cancel = Button(text="Abbrechen")
        cancel.bind(on_release=self.dismiss)
        btns.add_widget(ok)
        btns.add_widget(cancel)
        box.add_widget(btns)
        self.content = box

    def save(self):
        self.app.current_provider = self.provider_spinner.text
        self.app.api_key = self.key_input.text.strip()
        self.app.model_override = self.model_input.text.strip()
        self.app.system_prompt = self.sys_input.text
        self.app.save_settings()
        self.dismiss()


class ChatRoot(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.orientation = "vertical"
        self.spacing = dp(6)
        self.padding = dp(8)
        app = App.get_running_app()
        self.app = app

        # Kopfzeile
        head = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        title = Label(
            text="[b]KI-Agent[/b]",
            markup=True,
            color=(1, 1, 1, 1),
        )
        head.add_widget(title)
        settings_btn = Button(text="\u2699", size_hint_x=None, width=dp(48))
        settings_btn.bind(on_release=lambda *_: SettingsPopup(app).open())
        head.add_widget(settings_btn)
        self.add_widget(head)

        # Chat-Verlauf
        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(4))
        self.chat_grid = GridLayout(
            cols=1, size_hint_y=None, spacing=dp(8), padding=[0, dp(4)]
        )
        self.chat_grid.bind(minimum_height=self.chat_grid.setter("height"))
        self.scroll.add_widget(self.chat_grid)
        self.add_widget(self.scroll)

        # Eingabezeile
        row = BoxLayout(size_hint_y=None, height=dp(52), spacing=dp(8))
        self.input = TextInput(multiline=False, hint_text="Nachricht…")
        self.input.bind(on_text_validate=lambda *_: self.send())
        send_btn = Button(text="Senden", size_hint_x=None, width=dp(90))
        send_btn.bind(on_release=lambda *_: self.send())
        row.add_widget(self.input)
        row.add_widget(send_btn)
        self.add_widget(row)

        self.history = []  # [{"role","content"}]
        self.busy = False

    def send(self):
        text = self.input.text.strip()
        if not text or self.busy:
            return
        if not self.app.api_key:
            self.add_bubble("Bitte zuerst API-Key unter \u2699 eintragen "
                           "(alle drei Anbieter haben gratis Keys).", is_user=False)
            return
        self.input.text = ""
        self.add_bubble(text, is_user=True)
        self.history.append({"role": "user", "content": text})
        self.add_bubble("denkt nach\u2026", is_user=False, thinking=True)
        self.busy = True
        threading.Thread(target=self._request, daemon=True).start()

    def _request(self):
        cfg = PROVIDERS[self.app.current_provider]
        url = cfg["url"]
        model = self.app.model_override or cfg["model"]
        payload = {
            "model": model,
            "messages": ([{"role": "system", "content": self.app.system_prompt}]
                         if self.app.system_prompt else []) + self.history,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.app.api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60, context=CTX_SSL) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            answer = data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            answer = "Fehler: %s" % e
        self._finish(answer)

    @mainthread
    def _finish(self, answer):
        # "denkt nach…" entfernen
        if getattr(self, "_thinking_bubble", None):
            self.chat_grid.remove_widget(self._thinking_bubble)
            self._thinking_bubble = None
        self.history.append({"role": "assistant", "content": answer})
        self.add_bubble(answer, is_user=False)
        self.busy = False

    def add_bubble(self, text, is_user, thinking=False):
        b = Bubble(text, is_user)
        b.width = Window.width - dp(80)
        if thinking:
            self._thinking_bubble = b
        self.chat_grid.add_widget(b)
        # scrollen ans Ende
        from kivy.clock import Clock

        Clock.schedule_once(lambda *_: setattr(self.scroll, "scroll_y", 0), 0.05)


class KiAgentApp(App):
    title = "KI-Agent"

    def build(self):
        self.load_settings()
        root = ChatRoot()
        root.add_bubble(
            "Willkommen! Trag unter \u2699 deinen Gratis-API-Key ein "
            "(Groq, OpenRouter oder Gemini – Signup kostet nichts, "
            "der Key ist kostenlos).\nDanach einfach tippen und chatten!",
            is_user=False,
        )
        return root

    @property
    def conf_path(self):
        return os.path.join(self.user_data_dir, "settings.json")

    def load_settings(self):
        defaults = {
            "provider": "Groq (gratis)",
            "key": "",
            "model": "",
            "sysprompt": "Du bist ein hilfreicher KI-Assistent. Antworte kurz und präzise auf Deutsch.",
        }
        try:
            with open(self.conf_path, "r", encoding="utf-8") as f:
                defaults.update(json.load(f))
        except Exception:
            pass
        self.current_provider = defaults["provider"]
        self.api_key = defaults["key"]
        self.model_override = defaults["model"]
        self.system_prompt = defaults["sysprompt"]

    def save_settings(self):
        try:
            with open(self.conf_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "provider": self.current_provider,
                        "key": self.api_key,
                        "model": self.model_override,
                        "sysprompt": self.system_prompt,
                    },
                    f,
                )
        except Exception:
            pass


if __name__ == "__main__":
    KiAgentApp().run()

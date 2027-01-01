# -*- coding: utf-8 -*-
"""Lädt das Gratis-Modell (Qwen2.5-1.5B Instruct, Q4, ca. 1 GB) herunter.
Einmal nötig, danach läuft der Agent komplett offline."""
import os
import urllib.request

MODELLE = [
    # (url, ziel_name)
    ("https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/"
     "qwen2.5-1.5b-instruct-q4_k_m.gguf", "qwen2.5-1.5b-instruct-q4_k_m.gguf"),
]

ZIEL_ORDNER = os.path.expanduser("~/models")
os.makedirs(ZIEL_ORDNER, exist_ok=True)


def lade(url, name):
    ziel = os.path.join(ZIEL_ORDNER, name)
    if os.path.exists(ziel):
        print("Schon vorhanden:", ziel)
        return ziel
    tmp = ziel + ".part"
    print("Lade herunter:", name)
    urllib.request.urlretrieve(url, tmp)
    os.rename(tmp, ziel)
    print("Fertig:", ziel, "%.1f MB" % (os.path.getsize(ziel) / 1e6))
    return ziel


if __name__ == "__main__":
    for u, n in MODELLE:
        lade(u, n)
    print("\nStart danach:  python agent.py --modell " +
          os.path.join(ZIEL_ORDNER, MODELLE[0][1]))

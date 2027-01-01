# -*- coding: utf-8 -*-
"""Buildozer-Runner für Termux: meldet sys.platform='linux',
damit Buildozers SDK-/Tool-Erkennung korrekt durchläuft."""
import sys

sys.platform = "linux"

from buildozer.scripts.client import main  # noqa: E402

main()

[app]
title = KI-Agent
package.name = kiagent
package.domain = de.kiagent
source.dir = .
source.include_exts = py,png,jpg,kv,atlas
version = 1.0
requirements = python3,kivy==2.3.0,openssl,urllib3
orientation = portrait
fullscreen = 0
android.allow_backup = True
android.archs = arm64-v8a
android.minapi = 24
android.api = 34
android.ndk = 25b
android.accept_sdk_license = True
android.skip_update = True
p4a.branch = v2024.01.21
p4a.commit = 957a3e5f8c270f7aa648ba185e5a68c1077a798d
# Weniger parallel wegen Handy-RAM
p4a.setup_env = MAKEFLAGS=-j2

[buildozer]
log_level = 2
warn_on_root = 1

[app]
title = Meteo Planner
package.name = meteoplanner
package.domain = org.herman
source.dir = .
version = 0.1

requirements = python3,kivy,requests

android.permissions = INTERNET,WRITE_EXTERNAL_STORAGE,READ_EXTERNAL_STORAGE
android.api = 33
android.minapi = 24
android.ndk = 25c

[buildozer]
log_level = 2
use_docker = True

[android]
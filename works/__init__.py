"""Which series does a typed name mean, and under which other names is it known?

A site knows only its own names for a series; a title database knows them all. This package
asks the databases (sources/, in order), picks the series the typed name belongs to
(resolve.py), and keeps the answers (store.py) and the databases' request limits (rate.py).

A leaf: it imports neither `sites` nor `novels` (sites/__init__.py imports novels, so code
both need cannot live in either) and nothing here is imported until someone looks a name up.
What makes two names equal is the caller's (resolve.py Resolver `keys`).
Readers: aio_core/resumable.py (cache folder), aio_core/downloads.py (pruning),
sites/external_metadata.py (the AniList transport), aio_search_cli.py (_look_up starts the look-up of
a novel search), novels/search.py (join.py). The comic search does not use it yet.
Packaged by UI-source/scripts/prepare-src.js and android/app/build.gradle.kts.
"""

# Offline Wikipedia

All of English Wikipedia on your computer, readable with no internet.

1. **Download it once.** Pick *Full articles, no pictures* (about 50 GB) or *Short
   articles, no pictures* (about 14 GB: each article's first part and info box). The app
   checks there's room on the drive first, and you can save it to another folder or drive.
   The download carries on where it stopped if the internet drops or you close the app, and
   it's checked for damage when it finishes.
2. **Read.** Type in the search box: titles show up as you type (any capitals), Enter opens
   the article or a list of results, including articles that only *mention* your words.
   Links work, Back/Forward, Front page, Random article, Ctrl+F to find on a page, Ctrl +/−
   to zoom. Links to other websites open in your normal browser; nothing inside the reader
   uses the internet.
3. **Stay up to date.** Kiwix makes a new copy every few months. When one is out, a bar
   offers the update; you keep reading the old copy while it downloads, and the old one is
   deleted once the new one is ready.

The files come from [Kiwix](https://kiwix.org)'s library (`wikipedia_en_all_nopic` /
`_mini`), packed with zstd. Any other `.zim` file from Kiwix opens too (**Open file…**, or
double-click it). Saved to `~/.local/share/offline-wiki/` unless you pick another folder;
settings in `~/.config/offline-wiki/settings.json`.

Search inside articles needs Python's `xapian` module (installed with the app where the
system has it); without it, titles can still be searched.

Article text is from Wikipedia, under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

## Install

**Windows:** run `offline-wiki-VERSION-windows-setup.exe` from [Releases](../../releases).
On a PC with an ARM processor (Snapdragon), take `offline-wiki-VERSION-windows-arm64-setup.exe`.

**Mac (not tested):** `offline-wiki-VERSION-mac-apple-silicon-untested.dmg`, or `mac-intel` for an Intel Mac, from
[Releases](../../releases). Nobody has tried it on a real Mac, so parts of it may not work. macOS 14 or newer; the first
time, allow it in System Settings > Privacy & Security.

**Linux:** Get the `.rpm`, `.deb` or Arch package from [Releases](../../releases), or from the MCOS
Store.

## Building

Every merge to `main` builds all three packages, installs each on its system to open the
window once, and publishes them as a new release (`.github/workflows/build.yml`).
`mcos-build.json` lets the MCOS Store build it from source. Tests: `pip install libzim`,
then `python3 -m unittest discover -s tests`.

## On a phone

The Android app is in `phone/`: install it with MCOS Updater, or take `offline-wiki-VERSION.apk` from
the releases. Pick a Wikipedia that fits the phone (Simple English, the most read articles, every article
in short, or every article in full), download it once, and read without internet. A memory card works too.
It uses the same `zim.py` and `catalog.py`, wrapped by
[the MCOS phone kit](https://github.com/Kinggregv2/MCOS-store/tree/main/phone-kit). Searching inside
articles only works on a computer; the phone searches titles.

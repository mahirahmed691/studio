# extras/

Add-on packs live here: film looks, brand kits, sound effects, music and LUTs. Install one with:

    ./studio extras install ~/Downloads/some-pack.zip
    ./studio extras              # what's installed
    ./studio extras remove some-pack

Packs are plain data (JSON, .env, audio, .cube, fonts). studio never installs code from a pack. This folder is
git-ignored, so updates never touch your packs.

Making a pack: copy `examples/extras/starter-pack/` and follow its layout (the format is documented at the top of
`vstudio/extras.py`). Zip the folder and it's ready to share or sell.

#!/bin/sh
# Sync a clean snapshot of this repo into a clone of the PUBLIC repo, then commit there.
#   make public DEST=~/studio-public            (DEST = a local clone of your public GitHub repo)
# What's copied: the current commit (git archive, so nothing untracked or ignored), minus .publicignore.
# Your private history and your brand files never leave this repo. You review, then push yourself.
set -eu
DEST="${1:?usage: make public DEST=<path to a clone of the public repo>}"
DEST=$(cd "$DEST" && pwd)
[ -d "$DEST/.git" ] || { echo "✖ $DEST isn't a git clone (git clone <public repo url> $DEST first)"; exit 1; }
[ "$DEST" != "$(pwd)" ] || { echo "✖ DEST is this repo — it must be a separate clone"; exit 1; }
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "✖ commit your changes first: the snapshot is taken from the last commit"; exit 1
fi
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git archive HEAD | tar -x -C "$tmp"
while IFS= read -r p || [ -n "$p" ]; do
  case "$p" in ''|\#*) continue;; esac
  rm -rf "${tmp:?}/$p"
done < .publicignore
# belt and braces: nothing private or secret, whatever .publicignore says
for f in studio.toml config.toml .env; do rm -f "$tmp/$f"; done
if grep -rIl --exclude-dir=.git -E "ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|BEGIN (RSA|OPENSSH) PRIVATE KEY" "$tmp" >/dev/null 2>&1; then
  echo "✖ something that looks like a secret is in the snapshot — not publishing"; exit 1
fi
find "$DEST" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +   # mirror: deleted files go too
cp -R "$tmp/." "$DEST/"
V=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' vstudio/__init__.py)
cd "$DEST"
git add -A
if git diff --cached --quiet; then echo "public repo already up to date (v$V)"; exit 0; fi
git commit -q -m "studio v$V"
echo "✓ committed studio v$V in $DEST — check it, then: cd $DEST && git push"

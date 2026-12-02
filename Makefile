.PHONY: install test test-fast lint fix check release public sample-pack packs
PY ?= .venv/bin/python

install:            ## set up / refresh this machine
	./install.sh

test:               ## everything, including the end-to-end render (~1 min)
	$(PY) -W ignore -m unittest discover -s tests

test-fast:          ## unit tests only
	$(PY) -W ignore -m unittest tests.test_v13 tests.test_studio.ConfigTests tests.test_studio.CaptionTests \
	  tests.test_cleanup tests.test_streamline tests.test_placement tests.test_obs tests.test_security tests.test_deploy tests.test_reliability tests.test_productcut.Pieces tests.test_subject.Planning \
	  tests.test_subject.Windows tests.test_scenes.Prompts tests.test_scenes.Runner tests.test_gemini tests.test_editor

lint:
	ruff check .

fix:
	ruff check --fix .

check: lint test    ## what CI runs

release:            ## make release V=1.4.0 — bump, tag, push (CI publishes the release)
	@test -n "$(V)" || (echo "usage: make release V=1.4.0"; exit 1)
	@grep -q "^## $(V)" CHANGELOG.md || (echo "add a '## $(V)' section to CHANGELOG.md first"; exit 1)
	sed -i.bak 's/^__version__ = .*/__version__ = "$(V)"/' vstudio/__init__.py && rm -f vstudio/__init__.py.bak
	$(MAKE) check
	git commit -am "release v$(V)" && git tag -a "v$(V)" -m "v$(V)" && git push --follow-tags

public:             ## make public DEST=~/studio-public — clean snapshot (no private brands, no history) into the public repo clone
	@./scripts/publish.sh "$(DEST)"

sample-pack:        ## build dist/starter-pack.zip from examples/extras/starter-pack (the extras format, for sellers)
	@mkdir -p dist && rm -f dist/starter-pack.zip && cd examples/extras && zip -qr ../../dist/starter-pack.zip starter-pack && echo "dist/starter-pack.zip"

packs:              ## build the paid extras packs in packs/ (private) into dist/
	@$(PY) packs/build.py

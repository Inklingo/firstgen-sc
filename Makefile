PY     ?= python
GAME   ?= game/content
PATCH  ?= patch
FONTS  ?= fonts
OUT    ?= dist
ASSETS ?= assets/manifest.json
VERSION_FILE ?= version.json
CHANNEL ?= auto

.PHONY: all build verify clean assets check-assets package

all: build

# Download the font/game binaries from OSS (verified by SHA-256).
# Requires ASSETS_BASE_URL (or pass `make assets ASSETS_BASE_URL=...`).
assets:
	$(PY) tools/fetch_assets.py --manifest "$(ASSETS)" --dest .

check-assets:
	$(PY) tools/fetch_assets.py --manifest "$(ASSETS)" --dest . --check

build:
	$(PY) tools/patch_tool.py apply --game "$(GAME)" --patch "$(PATCH)" --fonts "$(FONTS)" --out "$(OUT)" \
		--version-file "$(VERSION_FILE)" --channel "$(CHANNEL)"

verify:
	$(PY) tools/patch_tool.py verify --out "$(OUT)"

# Zip the built output. Run `make build` first.
package:
	@test -d "$(OUT)" || { echo "no $(OUT)/ yet; run 'make build' first" >&2; exit 1; }
	$(PY) -c "import shutil; shutil.make_archive('splatoon1-zh-patch', 'zip', '$(OUT)')"

clean:
	rm -rf "$(OUT)" splatoon1-zh-patch.zip

# Developer shortcuts. GNU Make 3.81+ (the macOS one is fine). Recipes are indented with tabs.
PYTHON ?= python3
DEV_OUT := build/dev-content
DEV_PORT := 8000

.PHONY: test dev-content serve-dev

test:
	$(PYTHON) -m unittest discover -s tests -t .

# Real posts of the test account (token: instagram.token in ../crossbee-pass/local.properties) + fixtures/curated.json.
# Needs IG_USER_ID in the environment or on the command line: make dev-content IG_USER_ID=1784…
dev-content:
	$(PYTHON) -m pipeline.build dev --out $(DEV_OUT) $(if $(IG_USER_ID),--ig-user-id $(IG_USER_ID))

# Loopback only: the Android emulator reaches it as 10.0.2.2, the iOS simulator as localhost. Ctrl-C stops it.
serve-dev:
	@test -f $(DEV_OUT)/v1/snapshot.json || { echo "run make dev-content first"; exit 1; }
	$(PYTHON) -m http.server $(DEV_PORT) --bind 127.0.0.1 --directory $(DEV_OUT)

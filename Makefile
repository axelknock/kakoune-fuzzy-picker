PREFIX ?= /usr/local
PLUGIN_DIR = $(DESTDIR)$(PREFIX)/share/kak/autoload/plugins/kakoune-fuzzy-picker
MATCHER ?= matcher/target/release/nucleo-helper-util
CARGO ?= cargo
PYTHON ?= python3
KAK ?= kak

.PHONY: all install test try
all: $(MATCHER)

matcher/target/release/nucleo-helper-util: matcher/Cargo.toml matcher/Cargo.lock matcher/src/main.rs
	$(CARGO) build --locked --release --manifest-path matcher/Cargo.toml --target-dir matcher/target

install: $(MATCHER)
	install -d "$(PLUGIN_DIR)/libexec/providers" "$(PLUGIN_DIR)/libexec/sources" "$(DESTDIR)$(PREFIX)/share/doc/kakoune-fuzzy-picker"
	install -m 644 rc/native-picker.kak "$(PLUGIN_DIR)/"
	install -m 644 libexec/*.py "$(PLUGIN_DIR)/libexec/"
	install -m 644 libexec/sources/*.py "$(PLUGIN_DIR)/libexec/sources/"
	install -m 644 libexec/providers/*.json "$(PLUGIN_DIR)/libexec/providers/"
	install -m 755 libexec/picker "$(MATCHER)" "$(PLUGIN_DIR)/libexec/"
	install -m 644 README.md LICENSE THIRD-PARTY.md "$(DESTDIR)$(PREFIX)/share/doc/kakoune-fuzzy-picker/"
	cp -R licenses "$(DESTDIR)$(PREFIX)/share/doc/kakoune-fuzzy-picker/"

test: all
	$(CARGO) test --locked --manifest-path matcher/Cargo.toml --target-dir matcher/target
	@set -eu; stage=$$(mktemp -d); trap 'rm -rf "$$stage"' EXIT; \
	  $(MAKE) --no-print-directory install PREFIX="$$stage/prefix"; \
	  $(PYTHON) -B tests/run.py "$(KAK)" "$$stage/prefix/share/kak/autoload/plugins/kakoune-fuzzy-picker/native-picker.kak"


try: all
	@set -eu; stage=$$(mktemp -d); trap 'rm -rf "$$stage"' EXIT; \
	  $(MAKE) --no-print-directory install PREFIX="$$stage/prefix"; \
	  mkdir -m 700 "$$stage/runtime"; \
	  cd "$${PROJECT_DIR:-$$PWD}"; \
	  XDG_RUNTIME_DIR="$$stage/runtime" $(KAK) -n -s native-picker-test \
	    -e "source '$$stage/prefix/share/kak/autoload/plugins/kakoune-fuzzy-picker/native-picker.kak'; native-picker-files"

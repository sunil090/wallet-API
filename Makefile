VENV := .venv
PY := $(VENV)/bin/python

.PHONY: run test clean

# Creates the virtualenv and installs dependencies (only re-runs when requirements.txt changes).
$(VENV)/.installed: requirements.txt
	python3 -m venv $(VENV)
	$(PY) -m pip install -q --disable-pip-version-check -r requirements.txt
	touch $@

# Start the API on http://127.0.0.1:8000 (interactive docs at /docs).
run: $(VENV)/.installed
	$(PY) -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000

# Run the test suite.
test: $(VENV)/.installed
	$(PY) -m pytest -v

clean:
	rm -rf $(VENV) .pytest_cache wallet.db wallet.db-wal wallet.db-shm

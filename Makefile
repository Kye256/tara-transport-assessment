# Staged build: `make verify STAGE=n` proves stage n is finished. See docs/build/README.md.

PY ?= venv/bin/python

# Do not hand STAGE down to any make started by the tests; each run names its own stage.
MAKEOVERRIDES =
unexport STAGE

.PHONY: verify
verify:
ifndef STAGE
	$(error STAGE is required, e.g. make verify STAGE=0)
endif
	$(PY) tools/verify.py --stage $(STAGE)

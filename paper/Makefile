PYTHON ?= python3
.PHONY: pdf figures rebuild
pdf:
	tectonic main.tex
figures:
	MPLCONFIGDIR=/tmp/replicascope-mpl $(PYTHON) make_figures.py
rebuild: figures
	tectonic main.tex

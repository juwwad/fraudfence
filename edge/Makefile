SHELL := /bin/bash
.DEFAULT_GOAL := help

VENV := .venv
PY ?= $(VENV)/bin/python

.PHONY: help setup seed audio train eval smoke all clean

help:
	@echo "Fraud Fence offline edge"
	@echo ""
	@echo "  make setup   create .venv and install requirements"
	@echo "  make seed    extract seed material from the web app"
	@echo "  make audio   synthesise clean + 8 kHz audio for all 100 scripts"
	@echo "  make train   train the TF-IDF baseline (tiny + base ASR views)"
	@echo "  make eval    write BENCHMARKS.md"
	@echo "  make smoke   fast end-to-end subset"
	@echo "  make all     setup + seed + audio + train + eval"
	@echo "  make clean   remove generated audio/models/reports"

$(VENV)/bin/python:
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip
	$(VENV)/bin/pip install -r requirements.txt

setup: $(VENV)/bin/python

seed: setup
	$(PY) extract_seed.py

audio: setup
	$(PY) simulate_audio.py

train: setup
	$(PY) train_classifier.py --whisper-model tiny,base

eval: setup
	$(PY) eval.py

smoke: setup
	bash automation/smoke.sh

all: setup seed audio train eval

clean:
	rm -rf audio/clean audio/degraded8k audio/manifest.json
	rm -rf models/whisper models/asr_cache
	rm -f models/scam_classifier.joblib models/scam_classifier_meta.json
	rm -f models/scam_classifier_int8.onnx models/scam_classifier_int8.tokenizer.json
	rm -f reports/smoke_benchmarks.md

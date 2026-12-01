#!/bin/bash
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
[ -f .venv/.deps_ok ] || { pip install -r requirements.txt && touch .venv/.deps_ok; }
python run.py

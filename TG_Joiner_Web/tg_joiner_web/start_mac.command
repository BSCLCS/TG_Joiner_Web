#!/bin/bash
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
cmp -s requirements.txt .venv/.deps_ok || { pip install -r requirements.txt && cp requirements.txt .venv/.deps_ok; }
python run.py

# =============================================================================
# AI Calling CRM - developer shortcuts (Phase 1I).
#
# Requires GNU make + a POSIX shell (macOS/Linux out of the box; on Windows run
# from Git Bash with GNU make installed - not cmd.exe/PowerShell).
# CI does NOT use this file: .github/workflows/ci.yml runs the raw commands.
#
#   make setup          one-time bootstrap: backend venv + pip deps, .env, frontend npm deps
#   make migrate        apply Django migrations
#   make test           full backend test suite (Django runner, whole-project discovery)
#   make lint           Django system checks + migration-drift check + frontend typecheck
#   make run-backend    Django API           -> http://localhost:8000
#   make run-relay      FastAPI voice relay  -> http://localhost:8001
#   make run-frontend   Vite dev server      -> http://localhost:5173
#
# run-backend / run-relay / run-frontend are long-running services: run each in
# its own terminal. A live call additionally needs the ngrok tunnels and carrier
# config - see RUNBOOK.md.
# =============================================================================

# Backend venv interpreter. Paths are relative to backend/ because every backend
# target cd's there first. Windows venvs use Scripts/, POSIX venvs use bin/.
# SYS_PY is only used by `make setup` to create the venv when it is missing
# (override, e.g.: make setup SYS_PY=py).
ifeq ($(OS),Windows_NT)
PY     := venv/Scripts/python.exe
SYS_PY ?= python
else
PY     := venv/bin/python
SYS_PY ?= python3
endif

.DEFAULT_GOAL := help
.PHONY: help setup migrate test lint run-backend run-relay run-frontend

help:
	@echo "make setup | migrate | test | lint | run-backend | run-relay | run-frontend"
	@echo "(the header of this Makefile documents each target)"

# One-time bootstrap. Safe to re-run: the venv and backend/.env are only created
# when missing (an existing backend/.env is never overwritten), and the pip/npm
# installs are idempotent.
setup:
	@test -e backend/$(PY) || (echo "Creating backend/venv ..." && cd backend && $(SYS_PY) -m venv venv)
	cd backend && $(PY) -m pip install -r requirements.txt
	@test -f backend/.env || (cp backend/.env.example backend/.env && echo "Created backend/.env from .env.example - fill in your keys.")
	cd frontend && npm install

migrate:
	cd backend && $(PY) manage.py migrate

# Plain Django runner; passing no app labels keeps whole-project discovery
# (voice/ included). CI runs the same suite under coverage with --shuffle and
# the 68% gate - see .github/workflows/ci.yml.
test:
	cd backend && $(PY) manage.py test

# No Python linter is configured in this repo yet, so mirror CI's static gates:
# Django system checks, migration drift, and the frontend TypeScript check
# (`tsc -b` is exactly the type-check half of `npm run build`).
lint:
	cd backend && $(PY) manage.py check
	cd backend && $(PY) manage.py makemigrations --check --dry-run
	cd frontend && npx tsc -b

run-backend:
	cd backend && $(PY) manage.py runserver 0.0.0.0:8000

# FastAPI relay (ConversationRelay websocket bridge). `python -m uvicorn` pins
# the venv's uvicorn regardless of PATH; equivalent to
# `uvicorn voice.relay_server:app --port 8001` from inside backend/.
run-relay:
	cd backend && $(PY) -m uvicorn voice.relay_server:app --port 8001

run-frontend:
	cd frontend && npm run dev

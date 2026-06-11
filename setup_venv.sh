#!/bin/bash
# Setup virtual environment on Linux
set -e

VENV_DIR="${1:-.venv}"

echo "Creating virtual environment at $VENV_DIR ..."
python3 -m venv "$VENV_DIR"

echo "Activating virtual environment ..."
source "$VENV_DIR/bin/activate"

echo "Upgrading pip ..."
python -m pip install --upgrade pip --quiet

echo "Installing dependencies ..."
pip install -r requirements.txt --quiet

echo "Setup complete."
echo "To activate later: source $VENV_DIR/bin/activate"

#!/bin/bash
# Universal Python Skill Wrapper

# The first argument must be the absolute path to the python script
SCRIPT_PATH="$1"

# Shift the arguments so any remaining arguments are passed directly to the Python script
shift

# Execute the script using the central virtual environment
/data/otto-openclaw/.venv/bin/python "$SCRIPT_PATH" "$@"

#!/bin/sh
# Linux: necesita python3 y python3-tk (Debian/Ubuntu: sudo apt install python3-tk)
exec python3 "$(dirname "$0")/nsp2nup.py" "$@"

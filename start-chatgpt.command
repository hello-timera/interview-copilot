#!/bin/zsh
cd -- "${0:A:h}" || exit 1
export TERM=xterm-256color
exec .venv/bin/interview-copilot --provider chatgpt

#!/usr/bin/env bash
# Kept for old instructions: FastMetal now installs into the shared Mac AI environment. Same as ./studio setup gen[5b]
case "${1:-1.3b}" in 5b) exec "$(dirname "$0")/setup-ml.sh" gen5b ;; *) exec "$(dirname "$0")/setup-ml.sh" gen ;; esac

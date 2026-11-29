#!/usr/bin/env bash
# Docker puts this task's hostname/IP in /etc/hosts before starting the process.
# Advertise that endpoint: discovery packets originate from the task, not its VIP.
set -euo pipefail
[[ "${1-}" != lighthouse ]] || shift
exec lighthouse "$@" --enr-address="${HOSTNAME:?Missing Docker task hostname}"

#!/usr/bin/env python3
"""Render shared Swarm templates for a network, offline; mappings merge, lists replace."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'deploy/swarm/common'))
from stack_config import load,merge
ROOT=Path(__file__).resolve().parents[1]/'deploy/swarm'
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('network',choices=('localnet','lark'))
parser.add_argument('components',nargs='+')
args=parser.parse_args()
try:
    result={}
    for component in args.components:result=merge(result,load(ROOT/args.network/'network.yml',component))
    print(json.dumps(result,indent=2))
except (OSError,ValueError,KeyError,TypeError):
    parser.exit(1,'invalid or unreadable network profile/template\n')

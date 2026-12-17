"""Shared builder policy; callers supply only target identity, credentials and bid budget."""
from pathlib import Path
import re


def render(values):
    text = Path(__file__).with_name('builder.template.toml').read_text()
    fields = set(re.findall(r'__([A-Z_]+)__', text))
    if set(values) != fields:
        raise ValueError('builder profile fields do not match the shared template')
    # Values occupy TOML string literals. Never allow quotes, escapes or newlines.
    if any(not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9._:-]+', value)
           for value in values.values()):
        raise ValueError('invalid builder profile value')
    return re.sub(r'__([A-Z_]+)__', lambda match: values[match[1]], text)


if __name__ == '__main__':
    import argparse
    import json
    import tomllib
    parser = argparse.ArgumentParser(description='Render a public local builder profile or check its materialized fixture.')
    parser.add_argument('profile', type=Path)
    parser.add_argument('--check', type=Path)
    args = parser.parse_args()
    values = json.loads(args.profile.read_text())
    values['RELAY_PUBLIC_KEY'] = '__RELAY_PUBLIC_KEY__'
    output = render(values)
    if args.check:
        if tomllib.loads(output) != tomllib.loads(args.check.read_text()):
            parser.error('local builder fixture differs from the shared policy; regenerate and version its Swarm config')
    else:
        print(output, end='')

#!/usr/bin/env python3
"""Compare metrics-server container memory with declared limits."""
import json
import re
import sys


def quantity(value):
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([EPTGMK]i?|m)?', value)
    if not match:
        raise ValueError(value)
    number, suffix = match.groups()
    powers = {'K': 1, 'M': 2, 'G': 3, 'T': 4, 'P': 5, 'E': 6}
    if suffix == 'm':
        return float(number) / 1000
    base = 1024 if suffix and suffix.endswith('i') else 1000
    return float(number) * base ** (powers.get(suffix[0], 0) if suffix else 0)


with open(sys.argv[1], encoding='utf-8') as f:
    pods = json.load(f)
with open(sys.argv[2], encoding='utf-8') as f:
    metrics = [line.split() for line in f if line.strip()]
usage = {(row[0], row[1]): row[3] for row in metrics}
failed = False
for pod in pods['items']:
    for container in pod['spec']['containers']:
        limit = container.get('resources', {}).get('limits', {}).get('memory')
        if not limit:
            continue
        key = (pod['metadata']['name'], container['name'])
        value = usage.get(key)
        ok = value is not None and quantity(value) <= quantity(limit)
        print(f'{key[0]}/{key[1]}: {value or "missing"} / {limit}: {"PASS" if ok else "FAIL"}')
        failed |= not ok
sys.exit(failed)

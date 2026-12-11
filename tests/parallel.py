#!/usr/bin/env python3
"""Run a unittest directory in several processes: tests/parallel.py [--jobs N] [--list] [DIR].

The tests spend their time starting other programs (git, helm, shells), each in its own
temporary directory, so they can run side by side. Discovery finds the same tests as
`python3 -m unittest discover -s DIR`; every test goes to exactly one process, which
runs it as unittest would, class fixtures included. --list prints each process's share.
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest


def test_ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_ids(item)
        else:
            yield item.id()


def shares(ids, jobs):
    """Deal the sorted tests out like cards, so a slow class is spread across the processes."""
    ordered = sorted(ids)
    return [share for share in (ordered[job::jobs] for job in range(jobs)) if share]


def default_jobs(cpus):
    return min(8, cpus or 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--jobs', type=int, default=default_jobs(os.cpu_count()))
    parser.add_argument('--list', action='store_true')
    parser.add_argument('directory', nargs='?', default=str(pathlib.Path(__file__).resolve().parent))
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('--jobs must be at least 1')
    ids = list(test_ids(unittest.defaultTestLoader.discover(args.directory)))
    serial = [sys.executable, '-m', 'unittest', 'discover', '-s', args.directory, '-v']
    if any(name.startswith('unittest.loader.') for name in ids):
        # A file that cannot be imported has no tests to hand out; let unittest report it.
        return subprocess.run(serial).returncode
    work = shares(ids, args.jobs)
    if args.list:
        for share in work:
            print(' '.join(share))
        return 0
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [args.directory, os.environ.get('PYTHONPATH')])))
    started = time.monotonic()
    # Each process writes to its own file, so none waits for this one to read a full pipe.
    running = []
    for share in work:
        log = tempfile.TemporaryFile(mode='w+')
        running.append((subprocess.Popen([sys.executable, '-m', 'unittest', '-v', *share], env=env, stdout=log, stderr=subprocess.STDOUT), log))
    ran, failed = 0, False
    for process, log in running:
        process.wait()
        log.seek(0)
        output = log.read()
        log.close()
        sys.stdout.write(output)
        counted = re.findall(r'^Ran (\d+) tests? in ', output, re.MULTILINE)
        ran += sum(map(int, counted))
        failed = failed or process.returncode != 0
    print(f'Ran {ran} of {len(ids)} tests in {time.monotonic() - started:.1f}s, in {len(running)} processes')
    if failed or ran != len(ids):
        print('FAILED')
        return 1
    print('OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())

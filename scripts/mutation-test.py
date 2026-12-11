#!/usr/bin/env python3
"""Mutation-test the bash and Python that the offline tests cover.

    mutation-test.py [--file PATH]...            print the plan, change nothing
    mutation-test.py --execute [--file PATH]...  run it; exit 1 if a mutant survives

One operator is changed at a time, in a throwaway copy of the working tree
(never in the tree itself), and the target's oracle tests are run there. A
mutant is killed when a test fails or times out, and survives when they all
pass. The report lands in .run/mutation/.

A mutant that no honest test could tell from the original is listed, with the
reason, in scripts/lib/mutation-equivalents.tsv. It stays in the score as
"equivalent". The plan prints each mutant's ID.
"""
import argparse
import concurrent.futures
import hashlib
import os
import pathlib
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
EQUIVALENTS = 'scripts/lib/mutation-equivalents.tsv'
UNITTEST = ('python3', '-m', 'unittest', '-f')
# Target file -> (directory to run in, oracle command).
TARGETS = {
    'scripts/release.sh': ('tests', (*UNITTEST, 'test_release.ReleaseTests')),
    'scripts/release_tag.sh': ('tests', (*UNITTEST, 'test_release.ReleaseTests')),
    'scripts/lib/version_of_record.py': ('tests', (*UNITTEST, 'test_release.VersionOfRecordTests')),
    'bin/pin.sh': ('tests', (*UNITTEST, 'test_release.PinTests')),
    'scripts/check-versions.sh': ('tests', (*UNITTEST, 'test_release.VersionCheckTests')),
    'scripts/lib/check_versions.py': ('tests', (*UNITTEST, 'test_release.VersionCheckTests')),
    'scripts/build-release-assets.sh': ('tests', (*UNITTEST, 'test_release.AssetTests')),
    'scripts/build-helm-index.sh': ('tests', (*UNITTEST, 'test_release.AssetTests')),
    'scripts/rebuild-helm-index.sh': ('tests', (*UNITTEST, 'test_release.IndexRebuildTests')),
    'scripts/common.sh': ('tests', (*UNITTEST, 'test_scripts.KindGuardTests')),
    'scripts/up.sh': ('tests', (*UNITTEST, 'test_scripts.ClusterScriptTests')),
    'scripts/down.sh': ('tests', (*UNITTEST, 'test_scripts.ClusterScriptTests')),
    'scripts/create-secret.sh': ('tests', (*UNITTEST, 'test_scripts.InstallScriptTests')),
    'scripts/install.sh': ('tests', (*UNITTEST, 'test_scripts.InstallScriptTests')),
    'scripts/lib/write_summary.py': ('tests', (*UNITTEST, 'test_scripts.HelperTests')),
    'scripts/lib/check_login.py': ('tests', (*UNITTEST, 'test_scripts.HelperTests')),
    'scripts/check-memory.py': ('tests', (*UNITTEST, 'test_scripts.HelperTests')),
    'scripts/prereqs.sh': ('tests', (*UNITTEST, 'test_tooling.PrereqsTests')),
    'tests/parallel.py': ('tests', (*UNITTEST, 'test_tooling.ParallelRunnerTests')),
    # The demo's own virtual environment; pytest puts the copy's package first on the path.
    'apps/otel-demo/otel_demo/main.py': ('apps/otel-demo', (str(ROOT / 'apps/otel-demo/.venv/bin/python'), '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider')),
}

# (operator, pattern, replacement). Each match is one mutant.
BASH = [
    ('AND_OR', r'&&', '||'), ('AND_OR', r'\|\|', '&&'),
    ('NUM_CMP', r'(?<= )-eq(?= )', '-ne'), ('NUM_CMP', r'(?<= )-ne(?= )', '-eq'),
    ('BOUNDARY', r'(?<= )-lt(?= )', '-le'), ('BOUNDARY', r'(?<= )-le(?= )', '-lt'),
    ('BOUNDARY', r'(?<= )-gt(?= )', '-ge'), ('BOUNDARY', r'(?<= )-ge(?= )', '-gt'),
    ('BOUNDARY', r'(?<=[\w )]) < (?=[\w(])', ' <= '),
    ('STR_CMP', r'(?<= )==?(?= )', '!='), ('STR_CMP', r'(?<= )!=(?= )', '='),
    ('EMPTY', r'(?<=\[ )-z(?= )', '-n'), ('EMPTY', r'(?<=\[ )-n(?= )', '-z'),
    ('NEGATION', r'(?<![\w$"])! (?=\S)', ''),
    ('EXIT_CODE', r'\b(exit|return) 0\b', r'\1 1'), ('EXIT_CODE', r'\b(exit|return) [12]\b', r'\1 0'),
    ('BOOLEAN', r'(?<![\w=-])true(?![\w-])', 'false'), ('BOOLEAN', r'(?<![\w=-])false(?![\w-])', 'true'),
    ('FLAG', r'(?<=\w=)1\b', '0'), ('FLAG', r'(?<=[a-z]=)0\b', '1'),
]
PYTHON = [
    ('EQUALITY', r'(?<= )==(?= )', '!='), ('EQUALITY', r'(?<= )!=(?= )', '=='),
    ('BOUNDARY', r'(?<= )<=(?= )', '<'), ('BOUNDARY', r'(?<= )>=(?= )', '>'),
    ('BOUNDARY', r'(?<= )<(?= )', '<='), ('BOUNDARY', r'(?<= )>(?= )', '>='),
    ('AND_OR', r'(?<= )and(?= )', 'or'), ('AND_OR', r'(?<= )or(?= )', 'and'),
    ('NEGATION', r'\bnot (?!in\b)', ''), ('MEMBERSHIP', r'(?<= )not in(?= )', 'in'),
    ('IDENTITY', r'\bis not\b', 'is'), ('IDENTITY', r'\bis(?= None)', 'is not'),
    ('BOOLEAN', r'\bTrue\b', 'False'), ('BOOLEAN', r'\bFalse\b', 'True'),
    ('EXIT_CODE', r'\b(return|sys\.exit\() ?0\b', lambda m: m.group(0)[:-1] + '1'),
    ('EXIT_CODE', r'\b(return|sys\.exit\() ?[12]\b', lambda m: m.group(0)[:-1] + '0'),
    ('NUMBER', r'(?<=[=(, ])1(?=[,):\]]|$)', '2'),
    ('CONDITIONAL_OR', r'\|=', '='),
]


def mask(line, language):
    """Blank out comments and string contents, so only code is mutated."""
    out, quote, i = [], None, 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == '\\' and (language == 'python' or quote == '"'):
                out.append('__')
                i += 2
                continue
            if ch == quote:
                quote = None
                out.append(ch)
            else:
                # Bash still runs && and friends inside "$(...)"; keep double-quoted text there.
                out.append(ch if language == 'bash' and quote == '"' else '_')
        elif ch in ('"', "'"):
            quote = ch
            out.append(ch)
        elif ch == '#' and (i == 0 or line[i - 1] in ' \t') and not (language == 'bash' and line[i - 1:i] == '$'):
            break
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


def mutants(relative, text):
    """Yield (id, operator, line number, original line, mutated line) for one file."""
    language = 'python' if relative.endswith('.py') else 'bash'
    heredoc = None
    seen, texts = {}, set()
    for number, line in enumerate(text.splitlines(), 1):
        if heredoc:
            if line.strip() == heredoc:
                heredoc = None
                continue
            current = 'python' if heredoc == 'PY' else None
        else:
            current = language
            start = re.search(r"<<-?\s*'?([A-Z]+)'?", line) if language == 'bash' else None
            if start:
                heredoc = start.group(1)
        if current is None or line.lstrip().startswith('#') or 'mutation:skip' in line:
            continue
        masked = mask(line, current)
        if current == 'python' and re.match(r'\s*("""|\'\'\')', line):
            continue
        for operator, pattern, replacement in (PYTHON if current == 'python' else BASH):
            for match in re.finditer(pattern, masked):
                changed = line[:match.start()] + match.expand(replacement) if isinstance(replacement, str) else line[:match.start()] + replacement(match)
                changed += line[match.end():]
                if changed == line or (number, changed) in texts:
                    continue
                texts.add((number, changed))
                key = (operator, hashlib.sha1(line.strip().encode()).hexdigest()[:8])
                seen[key] = seen.get(key, 0) + 1
                yield f'{relative}:{operator}:{key[1]}:{seen[key]}', operator, number, line, changed


def equivalents():
    known = {}
    path = ROOT / EQUIVALENTS
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.strip() and not line.startswith('#'):
            ident, reason = line.split('\t', 1)
            known[ident] = reason
    return known


def clean_env(work):
    """The environment for the oracle: no inherited git state, and git may not climb out of the copy."""
    local = subprocess.run(['git', 'rev-parse', '--local-env-vars'], text=True, capture_output=True).stdout.split()
    env = {k: v for k, v in os.environ.items() if k not in local and k not in ('MAKEFLAGS', 'MFLAGS', 'MAKELEVEL')}
    env.update(GIT_CEILING_DIRECTORIES=str(work.parent), TMPDIR=str(work.parent / 'tmp'), PYTHONDONTWRITEBYTECODE='1',
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
    return env


def copy_tree(work):
    files = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-co', '--exclude-standard', '-z'], text=True, capture_output=True, check=True).stdout.split('\0')
    for name in filter(None, files):
        source = ROOT / name
        if source.is_file():
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, work / name)


def oracle(work, relative, env, timeout):
    cwd, command = TARGETS[relative]
    try:
        result = subprocess.run(command, cwd=work / cwd, env=env, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, 'timeout'
    return result.returncode == 0, (result.stdout + result.stderr)[-2000:]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--file', action='append', choices=sorted(TARGETS), metavar='PATH', help='restrict to one target; repeatable')
    parser.add_argument('--execute', action='store_true', help='run the mutation cycle (the default prints the plan)')
    parser.add_argument('--no-fail', action='store_true', help='exit 0 even when mutants survive')
    parser.add_argument('--timeout', type=int, default=180, help='seconds per oracle run; a timeout counts as killed')
    parser.add_argument('--jobs', type=int, default=4, help='copies of the tree to mutate at once (default 4)')
    args = parser.parse_args()
    targets = args.file or list(TARGETS)
    known = equivalents()
    plan = {t: list(mutants(t, (ROOT / t).read_text())) for t in targets}
    planned = {m[0] for found in plan.values() for m in found}
    stale = [i for i in known if i.split(':', 1)[0] in targets and i not in planned]
    if stale:
        sys.exit('Equivalents that match no mutant (remove them from ' + EQUIVALENTS + '):\n  ' + '\n  '.join(stale))
    if not args.execute:
        for target, found in plan.items():
            print(f'{target}: {len(found)} mutants, oracle: (cd {TARGETS[target][0]} && {" ".join(TARGETS[target][1])})')
            for ident, _, number, _, changed in found:
                print(f'  {ident}  line {number}{"  [equivalent]" if ident in known else ""}\n      {changed.strip()[:150]}')
        print(f'Plan: {len(planned)} mutants in {len(plan)} files. Nothing was run; use --execute (make mutation-execute).')
        return 0

    report = ROOT / '.run/mutation'
    report.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that the copies are removed
    base = pathlib.Path(tempfile.mkdtemp(prefix='langfuse-mutation-'))
    (base / 'tmp').mkdir()
    trees = queue.Queue()
    survivors, rows = [], []

    def attempt(target, mutant):
        """Apply one mutant in a free copy, run the oracle, restore the copy."""
        _, _, number, _, changed = mutant
        work = trees.get()
        try:
            original = (work / target).read_text()
            lines = original.splitlines(keepends=True)
            lines[number - 1] = changed + ('\n' if lines[number - 1].endswith('\n') else '')
            (work / target).write_text(''.join(lines))
            try:
                return oracle(work, target, env, args.timeout)[0]
            finally:
                (work / target).write_text(original)
        finally:
            trees.put(work)

    try:
        for job in range(args.jobs):
            copy_tree(base / f'tree{job}')
            trees.put(base / f'tree{job}')
        env = clean_env(base / 'tree0')
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            for target, found in plan.items():
                started = time.time()
                ok, output = oracle(base / 'tree0', target, env, args.timeout)
                if not ok:
                    sys.exit(f'{target}: the oracle fails before any mutation:\n{output}')
                todo = [m for m in found if m[0] not in known]
                counts = {'killed': 0, 'survived': 0, 'equivalent': len(found) - len(todo)}
                for (ident, _, number, line, changed), passed in zip(todo, pool.map(lambda m, target=target: attempt(target, m), todo), strict=True):
                    counts['survived' if passed else 'killed'] += 1
                    if passed:
                        survivors.append((ident, number, line.strip(), changed.strip()))
                        print(f'SURVIVED {ident} line {number}\n  - {line.strip()}\n  + {changed.strip()}', flush=True)
                rows.append((target, len(found), counts))
                print(f'{target}: {len(found)} mutants, {counts["killed"]} killed, {counts["survived"]} survived, {counts["equivalent"]} equivalent ({time.time() - started:.0f}s)', flush=True)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    total = {k: sum(r[2][k] for r in rows) for k in ('killed', 'survived', 'equivalent')}
    count = sum(r[1] for r in rows)
    summary = f'Total: {count} mutants, {total["killed"]} killed, {total["survived"]} survived, {total["equivalent"]} equivalent'
    print(summary)
    with open(report / 'report.md', 'w') as out:
        out.write('| File | Mutants | Killed | Survived | Equivalent |\n|---|---|---|---|---|\n')
        for target, number, counts in rows:
            out.write(f'| {target} | {number} | {counts["killed"]} | {counts["survived"]} | {counts["equivalent"]} |\n')
        out.write(f'\n{summary}\n')
        for ident, number, line, changed in survivors:
            out.write(f'\nSURVIVED {ident} (line {number})\n- {line}\n+ {changed}\n')
        for ident, reason in sorted(known.items()):
            if ident in planned:
                out.write(f'\nEQUIVALENT {ident}\n  {reason}\n')
    return 1 if survivors and not args.no_fail else 0


if __name__ == '__main__':
    sys.exit(main())

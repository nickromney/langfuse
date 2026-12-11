#!/usr/bin/env python3
"""The version of record: the files that carry the chart's version, and the rule that they agree.

    version_of_record.py read          print the version; fails if the files disagree
    version_of_record.py write X.Y.Z   move every file to a new version
    version_of_record.py files         list the files that write changes

Run from the repository root. Git stays with the release scripts.
"""
import datetime
import pathlib
import re
import sys

VERSION = pathlib.Path('VERSION')
CHART = pathlib.Path('chart/langfuse-stack/Chart.yaml')
CHANGELOG = pathlib.Path('CHANGELOG.md')
FILES = (VERSION, CHART, CHANGELOG)
SEMVER = r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
UNRELEASED = '## [Unreleased]'


def read():
    """The version VERSION and Chart.yaml agree on."""
    version = VERSION.read_text().strip()
    chart = re.findall(r'^version: (\S+)$', CHART.read_text(), re.MULTILINE)
    if chart != [version] or not re.fullmatch(SEMVER, version):
        raise ValueError('VERSION does not match Chart.yaml version')
    return version


def write(version, today):
    """Set VERSION and the chart version, and give the changelog's unreleased notes a heading."""
    if not re.fullmatch(SEMVER, version):
        raise ValueError('Not a version: ' + version)
    chart, count = re.subn(r'^version: .*$', 'version: ' + version, CHART.read_text(), flags=re.MULTILINE)
    if count != 1:
        raise ValueError('Chart version missing or repeated')
    changelog = CHANGELOG.read_text()
    if changelog.count(UNRELEASED) != 1 or re.search(r'^## \[' + re.escape(version) + r'\]', changelog, re.MULTILINE):
        raise ValueError('Invalid changelog headings')
    # Nothing is written until every file is known to be good.
    VERSION.write_text(version + '\n')
    CHART.write_text(chart)
    CHANGELOG.write_text(changelog.replace(UNRELEASED, f'{UNRELEASED}\n\n## [{version}] - {today.isoformat()}'))


def main(args):
    try:
        if args == ['read']:
            print(read())
        elif args == ['files']:
            print('\n'.join(map(str, FILES)))
        elif len(args) == 2 and args[0] == 'write':
            write(args[1], datetime.date.today())
        else:
            raise ValueError('usage: version_of_record.py read | write X.Y.Z | files')
    except (ValueError, OSError) as error:
        sys.exit(str(error))


if __name__ == '__main__':
    main(sys.argv[1:])

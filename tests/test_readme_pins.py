"""Fail when README.md drifts from the image pins in the repository.

Every pinned image must appear in the README with the same repository and the
exact tag. Where the pin carries a digest, the README must show at least the
first 12 hex characters of it.
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIGEST_PREFIX = 12


def split_reference(reference):
    """Return (repository, tag or None, digest hex or None) for an image reference."""
    name, _, digest = reference.partition('@')
    last_segment = name.rsplit('/', 1)[-1]
    if ':' in last_segment:
        repository, tag = name.rsplit(':', 1)
    else:
        repository, tag = name, None
    return repository, tag, digest.removeprefix('sha256:') or None


def chart_images():
    lines = (ROOT / 'chart/langfuse-stack/values.yaml').read_text().splitlines()
    start = lines.index('images:') + 1
    images = []
    for line in lines[start:]:
        if not line.strip() or not line.startswith(' '):
            break
        match = re.fullmatch(r'  (\w+): (\S+)\s*', line)
        if match:
            images.append((f'values.yaml images.{match.group(1)}', match.group(2)))
    return images


def manifest_images(relative):
    text = (ROOT / relative).read_text()
    return [(relative, ref) for ref in re.findall(r'^\s*(?:- )?image: (\S+)', text, re.MULTILINE)]


def dockerfile_images(relative):
    text = (ROOT / relative).read_text()
    aliases = set(re.findall(r'^FROM\s+.*?\s+AS\s+(\S+)', text, re.MULTILINE | re.IGNORECASE))
    refs = re.findall(r'^FROM\s+(?:--\S+\s+)*(\S+)', text, re.MULTILINE)
    return [(relative, ref) for ref in refs if ref not in aliases]


def all_pins():
    return (chart_images()
            + manifest_images('deploy/kind/otel-collector.yaml')
            + manifest_images('kind/cluster.yaml')
            + dockerfile_images('apps/otel-demo/Dockerfile'))


def readme_mentions(readme, reference):
    repository, tag, digest = split_reference(reference)
    if tag is None and digest is None:
        return False
    # The repository must start here: example/app must not match docker.io/example/app.
    pattern = r'(?<![A-Za-z0-9./_-])' + re.escape(repository)
    if tag is not None:
        # The tag must end here: 4.89.0 must not match 4.89.01 or 4.89.0.1.
        pattern += ':' + re.escape(tag) + r'(?![0-9A-Za-z_-])(?!\.[0-9])'
    if digest is not None:
        pattern += '@sha256:' + re.escape(digest[:DIGEST_PREFIX])
    return re.search(pattern, readme) is not None


class ReadmePinTests(unittest.TestCase):
    def test_pin_sources_were_found(self):
        # Guard against a parser that silently finds nothing and so always passes.
        sources = {source for source, _ in all_pins()}
        self.assertGreaterEqual(len([s for s in sources if s.startswith('values.yaml')]), 10)
        for relative in ('deploy/kind/otel-collector.yaml', 'kind/cluster.yaml', 'apps/otel-demo/Dockerfile'):
            self.assertIn(relative, sources)

    def test_every_pin_is_in_the_readme(self):
        readme = (ROOT / 'README.md').read_text()
        for source, reference in all_pins():
            with self.subTest(source=source, image=reference):
                repository, tag, digest = split_reference(reference)
                self.assertTrue(tag or digest, f'{reference} has neither a tag nor a digest')
                self.assertTrue(
                    readme_mentions(readme, reference),
                    f'README.md does not show {repository}:{tag} '
                    f'(digest prefix {digest[:DIGEST_PREFIX] if digest else "none"}) pinned in {source}')

    def test_matcher_rejects_a_changed_tag(self):
        readme = '`docker.io/example/app:1.2.3`'
        self.assertTrue(readme_mentions(readme, 'docker.io/example/app:1.2.3'))
        self.assertFalse(readme_mentions(readme, 'docker.io/example/app:1.2.4'))
        self.assertFalse(readme_mentions(readme, 'docker.io/example/app:1.2'))
        self.assertFalse(readme_mentions(readme, 'example/app:1.2.3'))
        digest = '@sha256:' + 'ab' * 32
        shown = '`docker.io/example/app:1.2.3@sha256:' + 'ab' * 6 + '...`'
        self.assertTrue(readme_mentions(shown, 'docker.io/example/app:1.2.3' + digest))
        self.assertFalse(readme_mentions(shown, 'docker.io/example/app:1.2.3@sha256:' + 'cd' * 32))


class InstallVersionTests(unittest.TestCase):
    def test_install_version_has_the_features_described(self):
        number = lambda version: tuple(map(int, version.split('.')))
        readme = (ROOT / 'README.md').read_text()
        shown = re.findall(r'--version (\d+\.\d+\.\d+)', readme + (ROOT / 'docs/consuming.md').read_text())
        self.assertGreaterEqual(len(shown), 3)
        self.assertEqual(len(set(shown)), 1, shown)
        needed = re.findall(r'^This needs (?:chart|a release later than) (\d+\.\d+\.\d+)', readme, re.MULTILINE)
        self.assertEqual(len(needed), 2)
        for version in needed:
            self.assertGreaterEqual(number(shown[0]), number(version))


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""Resolve the version string shown on the game's title screen.

The base version, language marker and display templates live in version.json
so a release can be made without touching code. Four channels are supported:

  release    explicit release build          e.g. 1.0.0-S-R
  snapshot   clean git checkout (main CI)    e.g. g1a2b3c-S
  modified   working tree has local changes  e.g. g1a2b3c-S-M
  auto       pick snapshot/modified by itself

`{{BUILD_VERSION}}` in patch translations is replaced with the result, and
`{{BUILD_YEAR}}` with the build year (so copyright lines roll over).
"""
import datetime
import json
import os
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(REPO_ROOT, 'version.json')

DEFAULT_TEMPLATES = {
    'release': '{version}-{language}-R',
    'snapshot': '{hash}-{language}',
    'modified': '{version}-{language}-M',
    'modified_snapshot': '{hash}-{language}-M',
}


class BuildVersion:
    def __init__(self, label, channel, version, language, commit, year):
        self.label = label
        self.channel = channel
        self.version = version
        self.language = language
        self.commit = commit
        self.year = year

    def substitute(self, text):
        if not isinstance(text, str):
            return text
        return (text
                .replace('{{BUILD_VERSION}}', self.label)
                .replace('{{BUILD_YEAR}}', str(self.year)))


def _git(repo, *args):
    """Return stripped stdout, or None when git/the repo is unavailable."""
    try:
        r = subprocess.run(['git', '-C', repo] + list(args),
                           capture_output=True, text=True)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip()


def _format(template, version, language, commit, prefix):
    return (template
            .replace('{version}', version)
            .replace('{language}', language)
            .replace('{hash}', (prefix + commit) if commit else ''))


def load(config_path=DEFAULT_CONFIG, channel='auto', label=None,
         version=None, language=None, year=None):
    config_path = os.path.abspath(config_path)
    if not os.path.exists(config_path):
        raise SystemExit(f'version config not found: {config_path}')
    with open(config_path, encoding='utf-8') as f:
        cfg = json.load(f)

    version = str(version if version is not None else cfg['version'])
    language = str(language if language is not None else cfg.get('language', 'S'))
    year = int(year if year is not None else datetime.date.today().year)
    prefix = str(cfg.get('hash_prefix', 'g'))
    length = int(cfg.get('hash_length', 7))
    templates = dict(DEFAULT_TEMPLATES)
    templates.update(cfg.get('templates', {}))

    if channel not in ('auto', 'release', 'snapshot', 'modified'):
        raise SystemExit(f'unknown channel: {channel}')

    repo = os.path.dirname(config_path)
    commit = _git(repo, 'rev-parse', '--short=%d' % length, 'HEAD')
    status = _git(repo, 'status', '--porcelain')
    dirty = bool(status)  # None (no git) and '' (clean) are both falsy

    if channel == 'auto':
        if commit is None:
            channel = 'modified'          # cannot identify a commit
        elif dirty:
            channel = 'modified'
        else:
            channel = 'snapshot'

    if label:
        resolved = label
    elif channel == 'release':
        resolved = _format(templates['release'], version, language, commit, prefix)
    elif channel == 'snapshot':
        if not commit:
            raise SystemExit(
                'snapshot channel needs a git commit; '
                'run inside the repository or pass --build-label')
        resolved = _format(templates['snapshot'], version, language, commit, prefix)
    else:  # modified
        template = templates['modified_snapshot' if commit else 'modified']
        resolved = _format(template, version, language, commit, prefix)

    return BuildVersion(resolved, channel, version, language, commit, year)

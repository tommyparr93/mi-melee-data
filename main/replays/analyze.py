"""Run the bundled slippi-js analyser (main/replays/node/analyze.cjs) from Python.

Why a Node subprocess: slippi-js is the reference implementation of the stats
Slippi Launcher shows (openings per kill, neutral wins, conversions ...). Porting
them to Python would drift; calling the bundle keeps the numbers identical.

One `node` process handles a batch of games (paths go in on stdin, one JSON
object per game comes back per line), because starting Node and loading the
bundle costs more than reading a short game. REPLAY_ANALYZE_TIMEOUT is per batch.
"""
import json
import os
import subprocess

from django.conf import settings

BUNDLE = os.path.join(os.path.dirname(__file__), 'node', 'analyze.cjs')
BATCH_SIZE = 10


class AnalyzerError(Exception):
    """Node is missing, crashed, or timed out for a whole batch."""


class NodeNotFound(AnalyzerError):
    """No node binary: every game would fail, so stop instead of storing errors."""


def _run(paths, timeout):
    cmd = [getattr(settings, 'REPLAY_NODE_BIN', 'node') or 'node', BUNDLE]
    try:
        proc = subprocess.run(cmd, input='\n'.join(paths) + '\n', capture_output=True, text=True,
                              timeout=timeout, encoding='utf-8')
    except FileNotFoundError:
        raise NodeNotFound(f'Node.js not found ({cmd[0]}). Set REPLAY_NODE_BIN.')
    except subprocess.TimeoutExpired:
        raise AnalyzerError(f'Analyser timed out after {timeout}s on {len(paths)} game(s).')
    if proc.returncode != 0:
        raise AnalyzerError(f'Analyser exited with {proc.returncode}: {proc.stderr.strip()[-500:]}')
    out = {}
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        out[d.get('path')] = d
    return out


def analyze_paths(paths, batch_size=BATCH_SIZE, timeout=None):
    """{path: result dict} for every path. A game the analyser couldn't read, or
    whose batch failed, gets {'ok': False, 'error': ...} instead of raising, except
    when Node itself is missing (AnalyzerError), which would fail every game."""
    timeout = timeout or getattr(settings, 'REPLAY_ANALYZE_TIMEOUT', 120)
    results = {}
    paths = list(paths)
    for i in range(0, len(paths), batch_size):
        batch = paths[i:i + batch_size]
        try:
            results.update(_run(batch, timeout))
        except NodeNotFound:
            raise
        except AnalyzerError as e:
            # Retry one by one so a single bad file doesn't cost the whole batch.
            if len(batch) > 1:
                for p in batch:
                    try:
                        results.update(_run([p], timeout))
                    except NodeNotFound:
                        raise
                    except AnalyzerError as e2:
                        results[p] = {'path': p, 'ok': False, 'error': str(e2)}
            else:
                results[batch[0]] = {'path': batch[0], 'ok': False, 'error': str(e)}
        for p in batch:
            results.setdefault(p, {'path': p, 'ok': False, 'error': 'no output from analyser'})
    return results


def bundle_stats_version():
    """STATS_VERSION compiled into the bundle."""
    cmd = [getattr(settings, 'REPLAY_NODE_BIN', 'node') or 'node', BUNDLE, '--version']
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
        return int(json.loads(out)['stats_version'])
    except FileNotFoundError:
        raise NodeNotFound(f'Node.js not found ({cmd[0]}). Set REPLAY_NODE_BIN.')
    except (ValueError, KeyError, subprocess.TimeoutExpired) as e:
        raise AnalyzerError(f'Could not read the analyser version: {e}')

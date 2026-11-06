"""Small factual receipts, not an automatic judge of an agent's conclusions."""
import hashlib

from .files import safe_path


def fingerprints(root, paths):
    result = {}
    for name in dict.fromkeys(paths):
        try:
            path = safe_path(root, name)
            before = path.stat()
            with path.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            after = path.stat()
            def identity(s):
                # Container mount relabelling changes ctime without changing code.
                return (s.st_ino, s.st_size, s.st_mtime_ns)
            result[name] = ({'sha256': digest, 'identity': list(identity(after))}
                            if identity(before) == identity(after) else {'error': 'File changed during hashing'})
        except (OSError, ValueError) as exc:
            result[name] = {'error': str(exc)}
    return result


def check_state(job, current=None):
    check = job.get('check')
    if not check:
        return 'undeclared'
    if job['status'] in {'running', 'starting'}:
        return 'running'
    if job['status'] != 'completed' or job.get('exit_code') != 0:
        return 'failed'
    before, after = check.get('before', {}), check.get('after', {})
    if not before or not after or any('error' in item for item in [*before.values(), *after.values()]):
        return 'untracked'
    if before != after:
        return 'changed_during_check'
    if current is not None and current != after:
        return 'stale'
    return 'passed'

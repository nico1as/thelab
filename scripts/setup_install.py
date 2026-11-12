"""Bootstrap container configuration without touching an existing installation."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import docker
from docker.errors import DockerException

from the_lab.config import Settings

ROOT = Path(__file__).resolve().parents[1]


def candidates(engine):
    if os.environ.get('LAB_DOCKER_HOST'):
        yield os.environ['LAB_DOCKER_HOST']
        return
    if engine != 'podman':
        if os.environ.get('DOCKER_HOST'):
            yield os.environ['DOCKER_HOST']
        if shutil.which('docker'):
            result = subprocess.run(['docker', 'context', 'inspect'], capture_output=True, text=True)
            if result.returncode == 0:
                yield json.loads(result.stdout)[0]['Endpoints']['docker']['Host']
        yield 'unix:///var/run/docker.sock'
        yield f'unix:///run/user/{os.getuid()}/docker.sock'
    if engine != 'docker':
        runtime = os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')
        yield f'unix://{runtime}/podman/podman.sock'


def initialize(engine):
    if (ROOT / '.env').exists():
        print('Keeping existing .env unchanged.', flush=True)
        return
    selected = None
    for endpoint in dict.fromkeys(candidates(engine)):
        # The supervisor uses host-visible Unix sockets, so remote engines are unsupported.
        if not endpoint.startswith('unix://'):
            continue
        try:
            with closing(docker.DockerClient(base_url=endpoint, timeout=5)) as client:
                client.ping()
                info = client.info()
                version = client.version()
                selected = endpoint, info, version
                break
        except DockerException:
            continue
    if selected is None:
        raise RuntimeError('No accessible local container socket. Start Docker, or run '
                           '`systemctl --user enable --now podman.socket`, then retry. '
                           'For a custom socket, copy .env.example to .env and set LAB_DOCKER_HOST.')
    endpoint, info, version = selected
    podman = 'podman' in json.dumps(version).lower()
    rootless = 'rootless' in json.dumps(info.get('SecurityOptions', [])).lower()
    config = (ROOT / '.env.example').read_text()
    config = config.replace('LAB_DOCKER_HOST=unix:///var/run/docker.sock', f'LAB_DOCKER_HOST={endpoint}')
    if podman and rootless:
        config = config.replace('LAB_USERNS=\n', 'LAB_USERNS=keep-id\n')
    if Path('/sys/fs/selinux/enforce').exists():
        config = config.replace('LAB_SELINUX=false', 'LAB_SELINUX=true')
    # Exclusive creation and restrictive permissions; never overwrite credentials/settings.
    fd = os.open(ROOT / '.env', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(config)
    print(f'Created .env for {"Podman" if podman else "Docker"} at {endpoint}.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=['auto', 'docker', 'podman'], default='auto')
    args = parser.parse_args()
    os.chdir(ROOT)
    initialize(args.engine)
    settings = Settings()
    if not settings.docker_host.startswith('unix://'):
        raise RuntimeError('Use a local Unix container socket in LAB_DOCKER_HOST; remote engines are unsupported.')
    print(f'Building {settings.sandbox_image} (first run downloads the base image and packages)…', flush=True)
    with closing(docker.DockerClient(base_url=settings.docker_host, timeout=600)) as client:
        # .dockerignore excludes everything except the Dockerfile, including .env and data/.
        for event in client.api.build(path=str(ROOT), dockerfile='Dockerfile.sandbox',
                                      tag=settings.sandbox_image, rm=True, decode=True):
            if event.get('stream'):
                print(event['stream'], end='', flush=True)
            if event.get('error'):
                raise RuntimeError(event['error'])
        client.images.get(settings.sandbox_image)
    print('\nInstallation ready. Next:\n'
          '  1. Edit .env: cloud project/region/model and credentials, or local inference.\n'
          '  2. .venv/bin/python scripts/doctor.py --sandbox\n'
          '  3. ./scripts/start.sh\n'
          'Open http://127.0.0.1:8001. No model call has been made.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, DockerException) as exc:
        print(f'Installation failed: {exc}', file=sys.stderr)
        sys.exit(1)

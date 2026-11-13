"""Check this installation; no model requests, tokens, or credentials are printed."""

import argparse
import asyncio
import os
import shlex
import sys
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path

import docker
import google.auth
import httpx

from the_lab.credentials import configured
from the_lab.execution import Sandbox
from the_lab.inference_catalog import LocalServer
from the_lab.inference_settings import load_configuration

ROOT = Path(__file__).resolve().parents[1]


async def sandbox_check(settings, network):
    # Isolated scratch data and a unique container; never open the real project database.
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.install-check-', dir=settings.data_dir.resolve()) as tmp:
        isolated = settings.reconfigured({'data_dir': Path(tmp)})
        sandbox = Sandbox(isolated)
        pid, jid = 'install-' + uuid.uuid4().hex, uuid.uuid4().hex
        workspace = Path(tmp) / 'workspace'
        workspace.mkdir()
        program = (
            "import os, pathlib, subprocess, tempfile; "
            "pathlib.Path('check.txt').write_text('host mount works'); "
            "assert os.access('/project', os.W_OK); "
            "f=tempfile.TemporaryFile(); f.write(b'tmp works'); f.close(); "
            "subprocess.run(['python','-m','pip','--version'],check=True); "
        )
        if network:
            program += (
                "import urllib.request; "
                "r=urllib.request.urlopen('https://pypi.org/simple/pip/',timeout=20); "
                "assert r.status==200; r.close(); "
            )
        program += "print('THELAB_SANDBOX_OK')"
        try:
            await sandbox.start(pid, workspace, jid, 'python -c ' + shlex.quote(program), timeout=45)
            deadline = time.monotonic() + 55
            while time.monotonic() < deadline:
                state = await sandbox.inspect(pid, jid)
                if state['status'] != 'running':
                    output = sandbox.output(pid, jid)['text']
                    if state.get('exit_code') != 0 or 'THELAB_SANDBOX_OK' not in output:
                        raise RuntimeError('Sandbox command failed: ' + output[-3000:])
                    if (workspace / 'check.txt').read_text() != 'host mount works':
                        raise RuntimeError('Container writes are not visible on the host')
                    return
                await asyncio.sleep(.2)
            raise RuntimeError('Timed out waiting for the sandbox command')
        finally:
            try:
                await sandbox.remove(pid)
            finally:
                if sandbox._client is not None:
                    sandbox._client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sandbox', action='store_true', help='Run and remove a real test container')
    parser.add_argument('--network', action='store_true', help='Also check sandbox HTTPS access to PyPI')
    args = parser.parse_args()
    if args.network and not args.sandbox:
        parser.error('--network requires --sandbox')
    os.chdir(ROOT)
    failures = []

    def check(label, operation):
        try:
            operation()
            print(f'OK    {label}', flush=True)
            return True
        except Exception as exc:
            failures.append(label)
            print(f'FAIL  {label}: {exc}', flush=True)
            return False

    if sys.platform != 'linux':
        print('FAIL  Run the controller on Linux; Windows/macOS use the Docker Compose installation.')
        return 1
    settings = load_configuration()
    if (settings.data_dir / 'inference.json').exists():
        print('INFO  Using saved UI model defaults (overrides model values in .env).')

    def storage():
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=settings.data_dir) as stream:
            stream.write(b'write check')

    check('Writable data directory', storage)

    def container():
        if not settings.docker_host.startswith('unix://'):
            raise RuntimeError('Set LAB_DOCKER_HOST to a local Unix socket')
        with closing(docker.DockerClient(base_url=settings.docker_host, timeout=5)) as client:
            client.ping()
            client.images.get(settings.sandbox_image)

    available = check('Container socket and sandbox image', container)
    if args.sandbox and available:
        check('Sandbox: supervisor, host mount, temporary files, Python and pip'
              + (' + HTTPS to PyPI' if args.network else ''),
              lambda: asyncio.run(sandbox_check(settings, args.network)))

    if not configured(settings):
        print('INFO  Model setup pending. Start THELAB and open Models & connections; no .env editing required.')
    elif settings.provider in {'gemini', 'anthropic_vertex'}:
        def cloud():
            if not settings.google_project.strip():
                raise RuntimeError('Set the target Vertex AI project in Models & connections')
            scopes = ['https://www.googleapis.com/auth/cloud-platform']
            try:
                if settings.credentials_file:
                    google.auth.load_credentials_from_file(str(settings.credentials_file), scopes=scopes)
                else:
                    google.auth.default(scopes=scopes)
            except Exception as exc:
                raise RuntimeError('ADC could not be loaded. Run gcloud auth application-default login '
                                   'or set GOOGLE_APPLICATION_CREDENTIALS to an accessible ADC file.') from exc
        check('Vertex project and ADC configuration (no inference)', cloud)
        print('INFO  Model access, region policy and quotas require Test connection in the UI; '
              'that check makes a small billed request.')
        if not settings.input_usd_per_million or not settings.output_usd_per_million:
            print('WARN  Model pricing is incomplete. Configure prices before relying on the USD budget.')
    elif settings.provider != 'local':
        print('OK    Provider key configured. Use Test connection in the UI to verify model access.')
    else:
        server = LocalServer(settings.data_dir, settings.local_server_port)
        if (settings.local_base_url.rstrip('/') == server.base_url
                and settings.local_model in server.installed()):
            print('OK    Local model registered; the controller will load it on startup. '
                  'GPU capacity and generation are not tested here.')
        else:
            def local():
                with httpx.Client(timeout=5) as client:
                    response = client.get(settings.local_base_url.rstrip('/') + '/models')
                    response.raise_for_status()
                    if not any(m.get('id') == settings.local_model for m in response.json().get('data', [])):
                        raise RuntimeError('Selected model is not listed by the local server')
            check('Local inference server and selected model (no generation)', local)
    print(f'\n{len(failures)} failed check(s). No model call was made.')
    return 1 if failures else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print(f'Invalid installation configuration: {exc}', file=sys.stderr)
        sys.exit(1)

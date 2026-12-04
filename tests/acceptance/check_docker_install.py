"""Real containerized controller + sibling sandbox + volume/restart/preview check.

Run on a developer host with the Docker SDK and an already built controller image.
No credentials, model responses or command execution are mocked. No model calls.
All test containers and the unique named volume are removed afterwards.
"""

import argparse
import asyncio
import json
import socket
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import docker
import httpx
from playwright.async_api import async_playwright, expect

from the_lab.config import Settings

PREPARE = '''
import asyncio,json
from pathlib import Path
from the_lab.config import Settings
from the_lab.execution import Sandbox
async def main():
 s=Settings(data_dir=Path('/data/acceptance'))
 b=Sandbox(s)
 p='install-TEST_ID'; w=s.data_dir/'projects'/p; w.mkdir(parents=True)
 (s.data_dir/'controller-only.txt').write_text('not exposed to agent')
 await b.start(p,w,'jTEST_ID',"python -u -c \\\"from pathlib import Path; import time; Path('hello.txt').write_text('persisted'); print('running',flush=True); time.sleep(120)\\\"",timeout=180)
 for _ in range(100):
  if (w/'hello.txt').exists():break
  await asyncio.sleep(.1)
 assert (w/'hello.txt').read_text()=='persisted'
 print(json.dumps({'pid':p,'mount_root':b.mount_source(b.root)}))
asyncio.run(main())
'''
FINISH = '''
import asyncio,json
from pathlib import Path
from the_lab.config import Settings
from the_lab.execution import Sandbox
async def main():
 b=Sandbox(Settings(data_dir=Path('/data/acceptance')))
 p='install-TEST_ID'
 assert (await b.inspect(p,'jTEST_ID'))['status']=='running'
 assert 'running' in b.output(p,'jTEST_ID')['text']
 await b.action(p,'jTEST_ID','stop')
 for _ in range(100):
  state=await b.inspect(p,'jTEST_ID')
  if state['status']!='running':break
  await asyncio.sleep(.1)
 assert state['status']=='stopped',state
 assert (b.root/'projects'/p/'hello.txt').read_text()=='persisted'
 await b.remove(p)
 print(json.dumps({'restart_reconnect':True,'stop':True,'files_preserved':True}))
asyncio.run(main())
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


async def check_browser(origin, preview, artifact):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
        try:
            page = await browser.new_page()
            await page.goto(origin)
            await expect(page.locator('#project-name')).to_have_text('Docker installation check')
            await page.goto(preview)
            await expect(page.locator('h1')).to_have_text('Docker preview works')
            assert '.localhost:' in page.url
            await page.screenshot(path=str(artifact / 'docker-preview.png'))
        finally:
            await browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', default='thelab-controller:local')
    args = parser.parse_args()
    settings = Settings()
    if not settings.docker_host.startswith('unix://'):
        raise ValueError('This developer check expects a local Unix engine socket')
    client = docker.DockerClient(base_url=settings.docker_host, timeout=120)
    nonce = uuid.uuid4().hex[:16]
    artifact = Path('artifacts/docker-install')
    artifact.mkdir(parents=True, exist_ok=True)
    volume = client.volumes.create(name='thelab-install-' + nonce)
    controller = None
    port, preview_port = free_port(), free_port()
    while preview_port == port:
        preview_port = free_port()
    origin = f'http://127.0.0.1:{port}'
    engine_socket = urlsplit(settings.docker_host).path
    try:
        controller = client.containers.run(args.image, detach=True,
            volumes={volume.name: {'bind': '/data', 'mode': 'rw,z' if settings.selinux else 'rw'},
                     engine_socket: {'bind': '/var/run/docker.sock', 'mode': 'rw'}},
            ports={'8001/tcp': ('127.0.0.1', port), f'{preview_port}/tcp': ('127.0.0.1', preview_port)},
            environment={'LAB_CONTAINERIZED': 'true', 'LAB_DATA_DIR': '/data',
                         'LAB_SELINUX': str(settings.selinux).lower(),
                         'LAB_SANDBOX_IMAGE': settings.sandbox_image,
                         'LAB_PREVIEW_PORT': str(preview_port), 'LAB_PREVIEW_BIND_HOST': '0.0.0.0'},
            security_opt=['label=disable'] if settings.selinux else [],
            labels={'thelab.acceptance': nonce})

        def ready():
            for _ in range(150):
                try:
                    response = httpx.get(origin + '/api/health', timeout=1, trust_env=False)
                    response.raise_for_status()
                    return response.json()
                except httpx.HTTPError:
                    time.sleep(.1)
            raise RuntimeError(controller.logs(tail=30).decode())

        def execute(code):
            result = controller.exec_run(['python', '-c', code.replace('TEST_ID', nonce)])
            if result.exit_code:
                raise RuntimeError(result.output.decode())
            return json.loads(result.output)

        assert ready()['status'] == 'ok'
        with httpx.Client(base_url=origin, trust_env=False) as api:
            response = api.post('/api/projects', json={'name': 'Docker installation check', 'objective': ''})
            response.raise_for_status()
            project = response.json()
            api.post(f'/api/projects/{project["id"]}/pause').raise_for_status()
            prepared = execute(PREPARE)
            worker = client.containers.get('labio-' + prepared['pid'])
            mounts = worker.attrs['Mounts']
            assert all(m['Source'].startswith(volume.attrs['Mountpoint'] + '/acceptance/') for m in mounts)
            assert not any(m['Destination'] in {'/data', '/secrets', '/var/run/docker.sock'} for m in mounts)
            controller.restart(timeout=10)
            ready()
            assert api.get('/api/projects').json()[0]['id'] == project['id']
            finished = execute(FINISH)
            result = api.post(f'/api/projects/{project["id"]}/assets', params={'filename': 'preview.html'},
                content=b'<h1>Loading</h1><script>document.querySelector("h1").textContent="Docker preview works"</script>')
            result.raise_for_status()
            preview = api.post(f'/api/projects/{project["id"]}/assets/{result.json()["id"]}/preview')
            preview.raise_for_status()
            asyncio.run(check_browser(origin, preview.json()['url'], artifact))
            report = {'health': 'ok', 'isolated_project_mounts': True,
                      **finished, 'sqlite_preserved': True, 'browser_preview': True, 'model_calls': 0}
            (artifact / 'result.json').write_text(json.dumps(report, indent=2))
            print(json.dumps(report))
    finally:
        if controller:
            (artifact / 'controller.log').write_bytes(controller.logs())
            controller.remove(force=True)
        try:
            client.containers.get('labio-install-' + nonce).remove(force=True)
        except docker.errors.NotFound:
            pass
        volume.remove()
        client.close()


if __name__ == '__main__':
    main()

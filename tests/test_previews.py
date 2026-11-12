"""Actual HTTP listeners, including Docker's shared published preview port."""

import socket

import httpx

from the_lab.local_model import local_url
from the_lab.previews import Preview


def test_shared_preview_port_preserves_distinct_origins_routes_and_lifecycle():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    seen = []

    def first(method, path, headers, body):
        seen.append((method, path))
        return 200, [('Content-Type', 'text/plain')], b'first'

    a = Preview(first, port=port)
    b = Preview(lambda *args: (200, [], b'second'), port=port)
    try:
        assert a.host != b.host and '.localhost:' in a.host
        with httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False) as client:
            response = client.get('/assets/main.js?revision=1', headers={'Host': a.host})
            assert response.text == 'first'
            assert seen == [('GET', '/assets/main.js?revision=1')]
            assert a.host in response.headers['content-security-policy']
            assert b.host not in response.headers['content-security-policy']
            assert 'allow-same-origin' not in response.headers['content-security-policy']
            assert client.get('/', headers={'Host': b.host}).text == 'second'
            assert client.get('/', headers={'Host': 'evil.example'}).status_code == 403
            assert client.options('/', headers={'Host': 'evil.example'}).status_code == 403
            a.close()
            assert client.get('/', headers={'Host': a.host}).status_code == 403
            assert client.get('/', headers={'Host': b.host}).text == 'second'
    finally:
        a.close()
        b.close()
    # Closing the last preview releases the port for another controller lifecycle.
    c = Preview(first, port=port)
    c.close()


def test_docker_host_inference_url_is_explicit_not_a_hostname_wildcard():
    import pytest
    assert local_url('http://host.docker.internal:18080/v1') == 'http://host.docker.internal:18080/v1'
    for address in ('http://host.docker.internal.evil.example/v1', 'http://evil.example/v1'):
        with pytest.raises(ValueError):
            local_url(address)

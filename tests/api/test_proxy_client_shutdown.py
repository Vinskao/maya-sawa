"""The LeetCode proxy's shared httpx client must be closed when the app shuts down.

The app uses a lifespan context, so router-level ``on_event("shutdown")`` handlers
never run; the proxy exposes ``close_http_client`` and the app shutdown calls it.
"""

import asyncio

import maya_sawa.api.proxy as proxy
import maya_sawa.main as main


def test_close_http_client_closes_the_shared_client(monkeypatch):
    closed = []

    class FakeClient:
        async def aclose(self):
            closed.append(True)

    monkeypatch.setattr(proxy, "http_client", FakeClient())
    asyncio.run(proxy.close_http_client())
    assert closed == [True]


def test_proxy_router_registers_no_ignored_shutdown_handler():
    assert not proxy.router.on_shutdown


def test_app_shutdown_closes_the_proxy_client(monkeypatch):
    calls = []

    async def fake_close():
        calls.append(True)

    monkeypatch.setattr(main, "close_proxy_http_client", fake_close)
    asyncio.run(main._shutdown_event())
    assert calls == [True]

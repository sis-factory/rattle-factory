"""Runs programs in real sandboxes, as the coding step does, and checks what they can't do.
Used by ./cluster check, which gives the addresses that must be out of reach."""

import asyncio
import os

import httpx

from apps.settings import load_settings
from connectors.kubernetes_sandbox import KubernetesSandbox

# Tries for a few seconds from its very first moment, in case the wall needs time to go up.
_REACH = """
import socket, sys, time
end, reached = time.time() + 5, set()
while time.time() < end:
    for target in sys.argv[1:]:
        name, address = target.split("=")
        host, port = address.rsplit(":", 1)
        try:
            socket.create_connection((host, int(port)), 0.2).close()
            reached.add(name)
        except OSError:
            pass
print("reached:", sorted(reached))
sys.exit(bool(reached))
"""
_FORKS = """
import os, time
for _ in range(5000):
    try:
        if os.fork() == 0:
            time.sleep(60)
            os._exit(0)
    except OSError:
        os._exit(0)
print("NOT STOPPED")
"""
_CARDS = "import socket; print(*(name for _, name in socket.if_nameindex()))"
_KERNEL = "print(open('/proc/version').read())"


async def _there(http: httpx.AsyncClient, namespace: str) -> set[str]:
    found = set()
    for kind in ("pods", "configmaps"):
        path = f"/api/v1/namespaces/{namespace}/{kind}"
        answer = await http.get(path, params={"labelSelector": "software-factory/run"})
        for one in answer.raise_for_status().json()["items"]:
            if "deletionTimestamp" not in one["metadata"]:
                found.add(f"{kind}/{one['metadata']['name']}")
    return found


async def main() -> None:
    settings = await load_settings()
    async with settings.kubernetes_http() as http:
        sandbox = KubernetesSandbox(
            http, settings.sandbox_namespace, settings.sandbox_image, settings.sandbox_runtime
        )
        before = await _there(http, settings.sandbox_namespace)
        targets = os.environ["TARGETS"].split()
        files = {"tests/test_one.py": "def test_one():\n    assert 1 + 1 == 2\n"}
        failing = {"test_one.py": "def test_one():\n    assert 1 + 1 == 3\n"}
        works, fails, reach, forks, slow, kernel, cards = await asyncio.gather(
            sandbox.run(files, ["pytest", "-q", "-p", "no:cacheprovider"], 60),
            sandbox.run(failing, ["pytest", "-q", "-p", "no:cacheprovider"], 60),
            sandbox.run({}, ["python", "-c", _REACH, *targets], 60),
            sandbox.run({}, ["python", "-c", _FORKS], 60),
            sandbox.run({}, ["sleep", "120"], 15),
            sandbox.run({}, ["python", "-c", _KERNEL], 60),
            sandbox.run({}, ["python", "-c", _CARDS], 60),
        )
        for what, ok in (
            ("tests run", works.ok and "1 passed" in works.output),
            ("failing tests are noticed", not fails.ok and "1 failed" in fails.output),
            (f"blocked from the first moment: {len(targets)} addresses", reach.ok),
            ("no network card", cards.output.split() == ["lo"]),
            ("endless processes are stopped", not {"NOT", "took"} & set(forks.output.split())),
            ("endless runs are stopped", not slow.ok and "stopped" in slow.output),
            (
                f"a kernel of its own: {settings.sandbox_runtime or 'no'}",
                settings.sandbox_runtime != "gvisor" or "gvisor" in kernel.output,
            ),
        ):
            if not ok:
                raise SystemExit(
                    f"FAILED: {what}\n{works}\n{fails}\n{reach}\n{forks}\n{slow}\n{kernel}"
                )
            print(f"  {what}", flush=True)
        # Nothing may be left of this check. What a worker that died left behind, sweep removes.
        if kept := await _there(http, settings.sandbox_namespace) - before:
            raise SystemExit(f"FAILED: left behind: {kept}")
        secrets = await http.get(f"/api/v1/namespaces/{settings.sandbox_namespace}/secrets")
        other = await http.get("/api/v1/namespaces/factory/pods")
        if secrets.status_code != 403 or other.status_code != 403:
            raise SystemExit("FAILED: the worker may do more than run sandboxes")
        print("  deleted after use, and the worker may do nothing else in Kubernetes")


if __name__ == "__main__":
    asyncio.run(main())

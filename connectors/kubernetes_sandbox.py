"""Runs commands in a throwaway container that can reach nothing.

Files go in when it is created. Only the exit code and the last lines of output come back, so
nothing that runs inside can hand over files. There is no way in while it runs.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from contracts.models import Ran
from contracts.ports import AgentFailed

log = logging.getLogger(__name__)

MOST_BYTES = 900_000  # Kubernetes takes at most 1 MiB in one piece
_OUTPUT = 20_000
_LABEL = "software-factory/run"
_START_WITHIN = 120  # seconds
_HAS_NETWORK = 97
# Runs nothing if there is a network: a network policy starts to work only some time after the
# sandbox does, so the runtime has to leave the network out. Then it unpacks the files and limits
# the number of processes, and becomes the command.
_BEGIN = """
import json, os, pathlib, resource, socket, sys
if [name for _, name in socket.if_nameindex() if name != "lo"]:
    sys.exit(97)
for path, text in json.loads(pathlib.Path("/input/files.json").read_text()).items():
    file = pathlib.Path("/work", path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)
resource.setrlimit(resource.RLIMIT_NPROC, (256, 256))
os.chdir("/work")
os.execvp(sys.argv[1], sys.argv[1:])
"""


class KubernetesSandbox:
    def __init__(
        self, http: httpx.AsyncClient, namespace: str, image: str, runtime: str = ""
    ) -> None:
        self._http, self._image, self._runtime = http, image, runtime
        self._api = f"/api/v1/namespaces/{namespace}"

    async def _call(self, method: str, path: str, **more: Any) -> httpx.Response:
        answer = await self._http.request(method, self._api + path, **more)
        answer.raise_for_status()
        return answer

    async def run(self, files: Mapping[str, str], command: Sequence[str], seconds: int) -> Ran:
        packed = json.dumps(files)
        if len(packed.encode()) > MOST_BYTES:
            return Ran(ok=False, output="The project is too large for the sandbox.")
        name = f"run-{uuid.uuid4().hex[:20]}"
        about = {"name": name, "labels": {_LABEL: "yes"}}
        try:
            data = {"metadata": about, "immutable": True, "data": {"files.json": packed}}
            await self._call("POST", "/configmaps", json=data)
            pod = {"metadata": about, "spec": self._pod(name, command, seconds)}
            await self._call("POST", "/pods", json=pod)
            return await self._result(name, seconds)
        finally:
            # Also when the work is stopped or fails; what is missed here, sweep finds later.
            await asyncio.shield(self._delete(name))

    async def _delete(self, name: str) -> None:
        for kind in ("pods", "configmaps"):
            with contextlib.suppress(httpx.HTTPError):
                params = {"gracePeriodSeconds": 0}
                await self._http.request("DELETE", f"{self._api}/{kind}/{name}", params=params)

    async def sweep(self, older: timedelta = timedelta(minutes=20)) -> None:
        """Deletes what a worker that died has left behind."""
        for kind in ("pods", "configmaps"):
            found = (await self._call("GET", f"/{kind}", params={"labelSelector": _LABEL})).json()
            for one in found["items"]:
                born = datetime.fromisoformat(one["metadata"]["creationTimestamp"])
                if datetime.now(UTC) - born > older:
                    await self._delete(one["metadata"]["name"])

    async def _result(self, name: str, seconds: int) -> Ran:
        # The time for starting isn't counted, as a busy computer may need long for it.
        started, since = False, asyncio.get_running_loop().time()
        too_long = Ran(ok=False, output=f"It was stopped because it took over {seconds} seconds.")
        while True:
            status = (await self._call("GET", f"/pods/{name}")).json()["status"]
            phase = status.get("phase")
            if phase in {"Succeeded", "Failed"}:
                break
            now = asyncio.get_running_loop().time()
            if phase == "Running" and not started:
                started, since = True, now
            if now - since > (seconds if started else _START_WITHIN):
                if started:
                    return too_long  # and run deletes it
                raise RuntimeError(f"the sandbox {name} didn't start")
            await asyncio.sleep(0.3)
        if status.get("reason") == "DeadlineExceeded" and started:
            return too_long
        ends = [c.get("state", {}).get("terminated") for c in status.get("containerStatuses", [])]
        if not ends or not ends[0]:
            raise RuntimeError(f"the sandbox {name} ended early: {status.get('reason')}")
        if ends[0].get("reason") in {"StartError", "ContainerCannotRun"}:
            raise RuntimeError(f"the sandbox {name} couldn't start: {ends[0].get('message')}")
        if ends[0]["exitCode"] == _HAS_NETWORK:
            raise AgentFailed(
                "The sandbox has a network, so I ran nothing in it. An admin has to set"
                " sandboxRuntime to a runtime without one."
            )
        wanted = {"tailLines": 200, "limitBytes": 200_000}
        output = (await self._call("GET", f"/pods/{name}/log", params=wanted)).text[-_OUTPUT:]
        if ends[0].get("reason") == "OOMKilled":
            output += "\nIt was stopped because it used too much memory."
        return Ran(ok=ends[0]["exitCode"] == 0, output=output)

    def _pod(self, name: str, command: Sequence[str], seconds: int) -> dict[str, Any]:
        runtime = {"runtimeClassName": self._runtime} if self._runtime else {}
        return runtime | {
            "restartPolicy": "Never",
            # Only in case the worker dies. Normally _result ends it.
            "activeDeadlineSeconds": _START_WITHIN + seconds + 30,
            "terminationGracePeriodSeconds": 0,
            "automountServiceAccountToken": False,
            "enableServiceLinks": False,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 20001,  # used by nothing else, as its processes are counted together
                "runAsGroup": 20001,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "run",
                    "image": self._image,
                    "imagePullPolicy": "IfNotPresent",
                    "command": ["python", "-I", "-c", _BEGIN, *command],
                    "env": [{"name": "HOME", "value": "/tmp"}],  # noqa: S108
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "resources": {
                        "requests": {"cpu": "100m", "memory": "128Mi"},
                        "limits": {"cpu": "2", "memory": "1Gi", "ephemeral-storage": "512Mi"},
                    },
                    "volumeMounts": [
                        {"name": "input", "mountPath": "/input", "readOnly": True},
                        {"name": "work", "mountPath": "/work"},
                        {"name": "tmp", "mountPath": "/tmp"},  # noqa: S108
                    ],
                }
            ],
            "volumes": [
                {"name": "input", "configMap": {"name": name}},
                {"name": "work", "emptyDir": {"sizeLimit": "256Mi"}},
                {"name": "tmp", "emptyDir": {"sizeLimit": "128Mi"}},
            ],
        }

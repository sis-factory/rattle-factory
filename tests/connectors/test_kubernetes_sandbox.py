import asyncio
import json

import httpx
import pytest

from connectors.kubernetes_sandbox import KubernetesSandbox


class Cluster:
    """Answers as Kubernetes does; the pod goes through the given states."""

    def __init__(self, *states):
        self.states, self.made, self.deleted = list(states), {}, []

    def __call__(self, request):
        kind = request.url.path.split("/")[5]
        if request.method == "POST":
            self.made[kind] = json.loads(request.content)
            return httpx.Response(201, json={})
        if request.method == "DELETE":
            self.deleted.append(kind)
            return httpx.Response(200, json={})
        if request.url.path.endswith("/log"):
            return httpx.Response(200, text="the output")
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return httpx.Response(200, json={"status": state})


def ended(code, **more):
    state = {"terminated": {"exitCode": code, **more}}
    return {"phase": "Failed" if code else "Succeeded", "containerStatuses": [{"state": state}]}


def sandbox(cluster):
    http = httpx.AsyncClient(transport=httpx.MockTransport(cluster), base_url="https://k")
    return KubernetesSandbox(http, "boxes", "image")


async def test_a_run_is_locked_down_and_cleaned_up():
    cluster = Cluster({"phase": "Pending"}, {"phase": "Running"}, ended(0))
    ran = await sandbox(cluster).run({"a.py": "x"}, ["pytest"], 60)
    assert ran.ok and ran.output == "the output"
    assert json.loads(cluster.made["configmaps"]["data"]["files.json"]) == {"a.py": "x"}
    spec = cluster.made["pods"]["spec"]
    assert spec["automountServiceAccountToken"] is False and spec["activeDeadlineSeconds"] == 60
    assert spec["containers"][0]["securityContext"]["readOnlyRootFilesystem"]
    assert "env" in spec["containers"][0] and len(spec["containers"][0]["env"]) == 1
    assert cluster.deleted == ["pods", "configmaps"]


@pytest.mark.parametrize(
    ("state", "said"),
    [
        (ended(1), "the output"),
        (ended(137, reason="OOMKilled"), "too much memory"),
        ({"phase": "Failed", "reason": "DeadlineExceeded"}, "took over 60 seconds"),
    ],
)
async def test_bad_endings(state, said):
    cluster = Cluster(state)
    ran = await sandbox(cluster).run({}, ["pytest"], 60)
    assert not ran.ok and said in ran.output and cluster.deleted


async def test_a_pod_that_was_thrown_out_is_not_a_test_result():
    cluster = Cluster({"phase": "Failed", "reason": "Evicted"})
    with pytest.raises(RuntimeError, match="Evicted"):
        await sandbox(cluster).run({}, ["pytest"], 60)
    assert cluster.deleted


async def test_stopping_deletes_the_sandbox():
    cluster = Cluster({"phase": "Running"})
    running = asyncio.create_task(sandbox(cluster).run({}, ["pytest"], 60))
    while "pods" not in cluster.made:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert cluster.deleted == ["pods", "configmaps"]


async def test_too_much_for_one_sandbox_never_starts():
    cluster = Cluster({})
    assert not (await sandbox(cluster).run({"a": "x" * 900_000}, ["pytest"], 60)).ok
    assert not cluster.made

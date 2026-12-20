import json

import httpx
import pytest

from contracts.models import JiraGrant
from security.openbao import OpenBao, OpenBaoPeople, read_settings


class Server:
    """As much of OpenBao as we use. A login lasts for three calls."""

    def __init__(self):
        self.data, self.left, self.logins = {}, 0, 0

    def __call__(self, request):
        path, body = request.url.path, json.loads(request.content or "null")
        if path == "/v1/auth/kubernetes/login":
            assert body == {"role": "worker", "jwt": "pod-token"}
            self.left, self.logins = 3, self.logins + 1
            return httpx.Response(200, json={"auth": {"client_token": f"t{self.logins}"}})
        if request.headers["x-vault-token"] != f"t{self.logins}" or self.left == 0:
            return httpx.Response(403, json={"errors": ["permission denied"]})
        self.left -= 1
        name = path.split("/", 4)[4]
        if request.method == "DELETE":
            self.data.pop(name, None)
            return httpx.Response(204)
        version = len(self.data.get(name, []))
        if request.method == "POST":
            if body.get("options", {}).get("cas", version) != version:
                errors = ["check-and-set parameter did not match the current version"]
                return httpx.Response(400, json={"errors": errors})
            self.data.setdefault(name, []).append(body["data"])
            return httpx.Response(200, json={})
        if not version:
            return httpx.Response(404, json={"errors": []})
        held = {"data": self.data[name][-1], "metadata": {"version": version}}
        return httpx.Response(200, json={"data": held})


@pytest.fixture
async def server():
    server = Server()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(server), base_url="http://bao"
    ) as http:
        server.bao = OpenBao(http, "worker", lambda: "pod-token")
        yield server


async def test_settings(server):
    assert await read_settings(server.bao) == {}
    server.data["factory"] = [{"ANTHROPIC_API_KEY": "k"}]
    for _ in range(5):  # longer than one login lasts
        assert await read_settings(server.bao) == {"ANTHROPIC_API_KEY": "k"}
    assert server.logins == 2


async def test_sign_ins(server):
    people = OpenBaoPeople(server.bao)
    grant = JiraGrant(account_id="712020:a/../b", display_name="Ann", refresh_token="one")
    assert "one" not in repr(grant)
    assert await people.load(grant.account_id) is None
    assert await people.save(grant)
    held, version = await people.load(grant.account_id)
    assert held == grant
    newer = grant.model_copy(update={"refresh_token": "two"})
    assert await people.save(newer, replaces=version)
    assert not await people.save(grant, replaces=version)  # a stale one never wins
    assert (await people.load(grant.account_id))[0] == newer
    await people.forget(grant.account_id)
    assert await people.load(grant.account_id) is None

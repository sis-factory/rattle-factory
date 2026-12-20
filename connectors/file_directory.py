"""A local stand-in for Entra: people and roles from a JSON file. Never for production."""

from pathlib import Path

from pydantic import TypeAdapter

from contracts.models import Model, PersonFacts, Role, UserRef


class Person(Model):
    user: UserRef
    enabled: bool = True
    roles: dict[str, frozenset[Role]] = {}  # by team
    read: frozenset[str] = frozenset()  # repositories
    write: frozenset[str] = frozenset()


class FileDirectory:
    def __init__(self, people: list[Person]) -> None:
        self._people = people

    @classmethod
    def load(cls, path: Path) -> "FileDirectory":
        return cls(TypeAdapter(list[Person]).validate_json(path.read_bytes()))

    async def find_by_jira(self, account_id: str) -> UserRef | None:
        return next((p.user for p in self._people if p.user.jira_account_id == account_id), None)

    async def facts(self, user: UserRef, team: str, repo: str) -> PersonFacts:
        person = next(p for p in self._people if p.user.entra_id == user.entra_id)
        return PersonFacts(
            enabled=person.enabled,
            roles=person.roles.get(team, frozenset()),
            can_read_repo=repo in person.read,
            can_write_repo=repo in person.write,
        )

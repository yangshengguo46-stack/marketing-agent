"""Prepare bootstrap writes privately; only the ledger commits the complete batch."""

from __future__ import annotations


class BootstrapWrites:
    def __init__(self, repository):
        self.repository = repository
        self.projects = {}
        self.accounts = {}
        self.artifacts = {}

    async def get_project(self, project):
        return self.projects.get(project) or await self.repository.get_project(project)

    async def get_logical_account(self, account):
        return self.accounts.get(account) or await self.repository.get_logical_account(account)

    async def create_project(self, project, *, display_name):
        self.projects[project] = display_name
        return display_name

    async def create_logical_account(self, account, *, display_name):
        self.accounts[account] = display_name
        return display_name

    async def put_artifact(self, artifact):
        self.artifacts.setdefault(artifact.artifact_id, artifact)
        return self.artifacts[artifact.artifact_id]

    async def list_artifacts(self, project, **filters):
        rows = {a.artifact_id: a for a in await self.repository.list_artifacts(project, **filters)}
        rows.update({a.artifact_id: a for a in self.artifacts.values() if a.project == project and all(value is None or getattr(a, key) == value for key, value in filters.items())})
        return list(rows.values())

    async def commit(self):
        await self.repository.commit_bootstrap(projects=self.projects, accounts=self.accounts, artifacts=tuple(self.artifacts.values()))

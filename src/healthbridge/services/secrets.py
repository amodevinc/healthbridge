from __future__ import annotations

import asyncio
import base64
import os
from typing import Protocol

import boto3


class SecretProvider(Protocol):
    """An async boundary for configuration secrets across local and cloud runtimes."""

    async def get(self, name: str) -> str: ...


class EnvironmentSecretProvider:
    """The local-development provider: values never leave process environment."""

    async def get(self, name: str) -> str:
        value = os.environ.get(name)
        if value is None:
            raise KeyError(f"Environment secret '{name}' is not configured")
        return value


class AwsSecretsManagerProvider:
    """AWS Secrets Manager adapter, isolated so synchronous SDK I/O cannot block FastAPI."""

    def __init__(self, region_name: str, client: object | None = None) -> None:
        self._client = client or boto3.client("secretsmanager", region_name=region_name)

    def _get_sync(self, name: str) -> str:
        response = self._client.get_secret_value(SecretId=name)
        if value := response.get("SecretString"):
            return str(value)
        binary = response.get("SecretBinary")
        if binary is None:
            raise KeyError(f"AWS secret '{name}' has no value")
        return base64.b64decode(binary).decode()

    async def get(self, name: str) -> str:
        return await asyncio.to_thread(self._get_sync, name)

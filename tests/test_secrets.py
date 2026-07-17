import boto3
import pytest
from moto import mock_aws

from healthbridge.services.secrets import AwsSecretsManagerProvider


@pytest.mark.asyncio
async def test_reads_an_aws_secret_through_the_provider_adapter() -> None:
    with mock_aws():
        client = boto3.client("secretsmanager", region_name="us-east-1")
        client.create_secret(Name="healthbridge/demo", SecretString="synthetic-secret")
        provider = AwsSecretsManagerProvider(region_name="us-east-1", client=client)
        assert await provider.get("healthbridge/demo") == "synthetic-secret"

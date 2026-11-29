import base64
import hashlib
from collections.abc import Iterator
from typing import TYPE_CHECKING

import boto3
import pytest
from botocore.stub import Stubber
from moto import mock_aws

from mcp_server.memory.body_store import S3BodyStore

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client

BUCKET = "memory-bodies"
BODY = "Long notes — “quoted” 名前\n".encode() * 2000
SHA256 = hashlib.sha256(BODY).hexdigest()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[S3Client]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        yield s3


@pytest.fixture
def store(client: S3Client) -> S3BodyStore:
    return S3BodyStore(client, BUCKET)


def test_stores_a_body_under_its_owner_and_hash(store: S3BodyStore, client: S3Client) -> None:
    store.put("user-a", SHA256, BODY)

    keys = [item["Key"] for item in client.list_objects_v2(Bucket=BUCKET)["Contents"]]
    assert keys == [f"user-a/{SHA256}"]
    assert store.get("user-a", SHA256) == BODY


def test_returns_nothing_for_a_body_that_is_not_stored(store: S3BodyStore) -> None:
    assert store.get("user-a", SHA256) is None


def test_one_user_cannot_read_another_users_body(store: S3BodyStore) -> None:
    store.put("user-a", SHA256, BODY)

    assert store.get("user-b", SHA256) is None


def test_sends_the_hash_so_s3_refuses_a_corrupted_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    client = boto3.client("s3", region_name="us-east-1")
    with Stubber(client) as stubber:
        stubber.add_response(
            "put_object",
            {},
            {
                "Bucket": BUCKET,
                "Key": f"user-a/{SHA256}",
                "Body": BODY,
                "ContentType": "text/plain; charset=utf-8",
                "ChecksumSHA256": base64.b64encode(bytes.fromhex(SHA256)).decode(),
            },
        )

        S3BodyStore(client, BUCKET).put("user-a", SHA256, BODY)

        stubber.assert_no_pending_responses()

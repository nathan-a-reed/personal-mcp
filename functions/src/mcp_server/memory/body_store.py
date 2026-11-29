import base64
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client


def body_key(user_id: str, sha256: str) -> str:
    """Bodies are named by owner and content, so identical bodies share one object."""
    return f"{user_id}/{sha256}"


class S3BodyStore:
    """Keeps record bodies too large for the table in S3 (ADR 0010)."""

    def __init__(self, client: S3Client, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    def put(self, user_id: str, sha256: str, body: bytes) -> None:
        # S3 checks the upload against this checksum and refuses it if they differ.
        self._client.put_object(
            Bucket=self._bucket,
            Key=body_key(user_id, sha256),
            Body=body,
            ContentType="text/plain; charset=utf-8",
            ChecksumSHA256=base64.b64encode(bytes.fromhex(sha256)).decode(),
        )

    def get(self, user_id: str, sha256: str) -> bytes | None:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=body_key(user_id, sha256))
        except self._client.exceptions.NoSuchKey:
            return None
        return response["Body"].read()

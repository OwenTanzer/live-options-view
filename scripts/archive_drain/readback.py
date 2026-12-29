"""Read-only R2 adapter. CLI supplies a directory-backed S3 transport only."""
from contextlib import closing
from io import BytesIO

from market_data.news.archive import R2ObjectStore
from .core import require


class DirectoryClient:
    def __init__(self, local):
        self.local = local

    def get_object(self, *, Bucket, Key):
        require(Bucket == "fixture-private", "wrong bucket")
        item = self.local.get_versioned(Key)
        require(item is not None, "missing committed object")
        body, etag = item
        return dict(Body=BytesIO(body), ContentLength=len(body), ETag=etag)


class ExactReads:
    """Bound each body before R2ObjectStore.get_versioned consumes it."""
    def __init__(self, client, bucket, profile):
        self.client = client
        self.bucket = bucket
        self.remaining = {k: len(v) for k, v in profile.files.items()}
        self.limit = profile.max_chunk

    def get_object(self, *, Bucket, Key):
        require(Bucket == self.bucket and Key in self.remaining, "outside read plan")
        size = self.remaining.pop(Key)
        response = self.client.get_object(Bucket=Bucket, Key=Key)
        with closing(response["Body"]) as stream:
            require(response["ContentLength"] == size <= self.limit, "unexpected length")
            body = stream.read(size + 1)
            require(len(body) == size, "short or oversized body")
        return dict(Body=BytesIO(body), ETag=response["ETag"])

    def get_versioned(self, key):
        return R2ObjectStore(self, self.bucket).get_versioned(key)

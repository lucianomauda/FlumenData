"""Object storage (RustFS) through the S3 API with the workload identity.

Every key lives under fdsmoke/<run id>/s3/, removed at the end of the module.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import threading

import boto3
import pytest
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import ClientError
from conftest import delete_prefix


@pytest.fixture(scope="module")
def prefix(s3, bucket, run_id):
    p = f"fdsmoke/{run_id}/s3/"
    yield p
    delete_prefix(s3, bucket, p)


def test_put_get_list_delete(s3, bucket, prefix):
    key = prefix + "hello.txt"
    body = b"flumendata smoke test\n" * 100
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="text/plain")

    got = s3.get_object(Bucket=bucket, Key=key)
    assert got["Body"].read() == body
    assert got["ContentLength"] == len(body)

    head = s3.head_object(Bucket=bucket, Key=key)
    assert head["ContentLength"] == len(body)

    listed = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
    assert [o["Key"] for o in listed.get("Contents", [])] == [key]

    s3.delete_object(Bucket=bucket, Key=key)
    assert s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("KeyCount", 0) == 0
    with pytest.raises(ClientError) as err:
        s3.get_object(Bucket=bucket, Key=key)
    assert err.value.response["Error"]["Code"] in ("NoSuchKey", "404")


def test_range_read_and_overwrite(s3, bucket, prefix):
    key = prefix + "range.bin"
    s3.put_object(Bucket=bucket, Key=key, Body=bytes(range(256)))
    part = s3.get_object(Bucket=bucket, Key=key, Range="bytes=10-19")["Body"].read()
    assert part == bytes(range(10, 20))
    s3.put_object(Bucket=bucket, Key=key, Body=b"new")
    assert s3.get_object(Bucket=bucket, Key=key)["Body"].read() == b"new"


def test_listing_with_delimiter_and_pagination(s3, bucket, prefix):
    base = prefix + "listing/"
    for i in range(25):
        s3.put_object(Bucket=bucket, Key=f"{base}dir{i % 3}/f{i:02d}", Body=b"x")
    by_dir = s3.list_objects_v2(Bucket=bucket, Prefix=base, Delimiter="/")
    assert sorted(p["Prefix"] for p in by_dir["CommonPrefixes"]) == [f"{base}dir{n}/" for n in range(3)]
    paginator = s3.get_paginator("list_objects_v2")
    pages = list(paginator.paginate(Bucket=bucket, Prefix=base, PaginationConfig={"PageSize": 7}))
    assert len(pages) >= 4
    assert sum(len(p.get("Contents", [])) for p in pages) == 25


def test_multipart_upload(s3, bucket, prefix, tmp_path):
    """12 MiB through s3transfer with 5 MiB parts: 3 parts, content intact."""
    key = prefix + "multipart.bin"
    data = os.urandom(12 * 1024 * 1024)
    src = tmp_path / "src.bin"
    src.write_bytes(data)
    cfg = TransferConfig(multipart_threshold=5 * 1024 * 1024, multipart_chunksize=5 * 1024 * 1024, max_concurrency=2)
    s3.upload_file(str(src), bucket, key, Config=cfg)

    head = s3.head_object(Bucket=bucket, Key=key)
    assert head["ContentLength"] == len(data)
    assert "-" in head["ETag"].strip('"'), f"not a multipart ETag: {head['ETag']}"
    assert head["ETag"].strip('"').endswith("-3")

    dst = tmp_path / "dst.bin"
    s3.download_file(bucket, key, str(dst), Config=cfg)
    assert hashlib.sha256(dst.read_bytes()).digest() == hashlib.sha256(data).digest()


def test_multipart_abort_leaves_no_object(s3, bucket, prefix):
    key = prefix + "aborted.bin"
    upload = s3.create_multipart_upload(Bucket=bucket, Key=key)
    s3.upload_part(Bucket=bucket, Key=key, UploadId=upload["UploadId"], PartNumber=1, Body=b"x" * (5 * 1024 * 1024))
    s3.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=upload["UploadId"])
    assert s3.list_objects_v2(Bucket=bucket, Prefix=key).get("KeyCount", 0) == 0


def test_copy_object(s3, bucket, prefix):
    src, dst = prefix + "copy-src", prefix + "copy-dst"
    s3.put_object(Bucket=bucket, Key=src, Body=b"copy me")
    s3.copy_object(Bucket=bucket, Key=dst, CopySource={"Bucket": bucket, "Key": src})
    assert s3.get_object(Bucket=bucket, Key=dst)["Body"].read() == b"copy me"


def test_workload_identity_is_least_privilege(s3, run_id):
    """The key every workload gets cannot create or delete buckets (see compose/storage.yaml).

    Non-destructive: both calls name a bucket that does not exist (`fdsmoke-absent-<run id>`), never
    a bucket of the stack. Only AccessDenied passes: NoSuchBucket on the delete would mean the
    policy was not evaluated first, and a successful create would mean the key is too powerful
    (that bucket is then removed again).
    """
    absent = f"fdsmoke-absent-{run_id}"
    try:
        with pytest.raises(ClientError) as err:
            s3.create_bucket(Bucket=absent)
        assert err.value.response["Error"]["Code"] in ("AccessDenied", "403")
    finally:
        with contextlib.suppress(ClientError):
            s3.delete_bucket(Bucket=absent)  # only does something if the create above succeeded
    with pytest.raises(ClientError) as err:
        s3.delete_bucket(Bucket=absent)
    assert err.value.response["Error"]["Code"] in ("AccessDenied", "403")
    with pytest.raises(ClientError) as err:
        s3.list_objects_v2(Bucket="not-a-workload-bucket")
    assert err.value.response["Error"]["Code"] in ("AccessDenied", "403", "NoSuchBucket")


def _conditional_client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL"],
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
        config=Config(
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            retries={"total_max_attempts": 1},
            read_timeout=60,
        ),
    )


def _http_status(call) -> int:
    try:
        call()
        return 200
    except ClientError as err:
        return err.response["ResponseMetadata"]["HTTPStatusCode"]


def test_conditional_put_on_an_existing_key_is_refused(s3, bucket, prefix):
    """Delta 4.5 commits with `If-None-Match: *` (io.delta.storage.S3LogStore, see
    conf/spark/spark-defaults.conf): the store must refuse the second create with 412 and keep the
    first object, for a plain PUT and for CompleteMultipartUpload. If it accepted the header and
    ignored it, two drivers could overwrite each other's commit without an error."""
    key = prefix + "conditional/single.json"
    s3.put_object(Bucket=bucket, Key=key, Body=b"first", IfNoneMatch="*")
    assert _http_status(lambda: s3.put_object(Bucket=bucket, Key=key, Body=b"second", IfNoneMatch="*")) == 412
    assert s3.get_object(Bucket=bucket, Key=key)["Body"].read() == b"first"

    upload = s3.create_multipart_upload(Bucket=bucket, Key=key)["UploadId"]
    etag = s3.upload_part(Bucket=bucket, Key=key, UploadId=upload, PartNumber=1, Body=b"m" * (5 * 1024 * 1024))["ETag"]
    parts = {"Parts": [{"PartNumber": 1, "ETag": etag}]}
    complete = {"Bucket": bucket, "Key": key, "UploadId": upload, "MultipartUpload": parts, "IfNoneMatch": "*"}
    status = _http_status(lambda: s3.complete_multipart_upload(**complete))
    if status != 200:  # a refused completion leaves the upload open
        s3.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=upload)
    assert status == 412
    assert s3.get_object(Bucket=bucket, Key=key)["Body"].read() == b"first"


def test_conditional_create_race_has_exactly_one_winner(bucket, prefix):
    """Several clients create the same new key at the same moment, round after round: exactly one
    succeeds, the others are refused (412, or 409 for a concurrent conditional write: Delta treats both
    alike), and the stored content is the winner's (the same race that two Spark drivers run when they
    commit the same Delta version). Small on purpose so that `just test` stays fast: 8 writers and 25
    rounds. For a heavier run set RACE_WRITERS and RACE_ROUNDS in the tests container; with `just test`
    set TEST_RACE_WRITERS and TEST_RACE_ROUNDS in the shell (compose/tests.yaml passes them through),
    e.g. `TEST_RACE_WRITERS=32 TEST_RACE_ROUNDS=400 just test -k race`."""
    writers, rounds = int(os.environ.get("RACE_WRITERS", "8")), int(os.environ.get("RACE_ROUNDS", "25"))
    clients = [_conditional_client() for _ in range(writers)]
    barrier = threading.Barrier(writers)
    for r in range(rounds):
        key = f"{prefix}conditional/race/{r:04d}.json"
        results: list[int] = [0] * writers

        def attempt(i, key=key, results=results):
            body = f"writer={i};".encode() + b"x" * 2000
            barrier.wait(timeout=30)
            results[i] = _http_status(lambda: clients[i].put_object(Bucket=bucket, Key=key, Body=body, IfNoneMatch="*"))

        threads = [threading.Thread(target=attempt, args=(i,)) for i in range(writers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        winners = [i for i, status in enumerate(results) if status == 200]
        assert len(winners) == 1, f"round {r}: {len(winners)} writers succeeded: {results}"
        assert set(results) <= {200, 409, 412}, f"round {r}: unexpected statuses {results}"
        stored = clients[0].get_object(Bucket=bucket, Key=key)["Body"].read()
        assert stored.startswith(f"writer={winners[0]};".encode()), f"round {r}: the stored object is not the winner's"


def test_buckets_of_the_stack_are_there(s3):
    """storage-init created the buckets; the workload key can list each of them."""
    for name in ("lakehouse", "spark-events"):
        s3.list_objects_v2(Bucket=name, MaxKeys=1)

import boto3
import pytest
from moto import mock_aws

from apc.storage import ImmutableObjectError, ObjectStore, raw_pdf_key


@pytest.fixture
def store():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        s = ObjectStore(client, "test-bucket")
        s.ensure_bucket()
        s.ensure_bucket()  # idempotent
        yield s


def test_raw_key_is_content_addressed():
    assert raw_pdf_key("PIOC", 2026, "ab" * 32) == f"raw/PIOC/2026/{'ab' * 32}.pdf"


def test_put_is_idempotent_for_identical_bytes(store):
    first = store.put_immutable("raw/x.pdf", b"%PDF-1", content_type="application/pdf")
    again = store.put_immutable("raw/x.pdf", b"%PDF-1", content_type="application/pdf")
    assert first.created and not again.created
    assert store.get_bytes("raw/x.pdf") == b"%PDF-1"


def test_put_refuses_to_overwrite_with_different_bytes(store):
    store.put_immutable("raw/x.pdf", b"%PDF-1", content_type="application/pdf")
    with pytest.raises(ImmutableObjectError):
        store.put_immutable("raw/x.pdf", b"%PDF-2", content_type="application/pdf")
    assert store.get_bytes("raw/x.pdf") == b"%PDF-1"


def test_exists_and_head(store):
    assert not store.exists("raw/missing.pdf")
    store.put_immutable("raw/y.pdf", b"%PDF-1", content_type="application/pdf")
    assert store.exists("raw/y.pdf")

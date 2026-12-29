from io import BytesIO
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from app.core import exceptions as errors
from app.integrations import github


@pytest.fixture
def fetch(monkeypatch):
    request = Mock()
    monkeypatch.setattr(github.github, "open", request)
    return request


@pytest.mark.parametrize(
    "status,expected", [(404, errors.NotFound), (429, errors.Unavailable), (500, errors.UpstreamFailure)]
)
@pytest.mark.parametrize("method", ["json", "contents", "raw"])
def test_github_errors(fetch, status, expected, method):
    fetch.side_effect = HTTPError("https://example.invalid", status, "error", {}, BytesIO())
    if method == "raw" and status == 429:
        expected = errors.UpstreamFailure
    with pytest.raises(expected):
        if method == "json":
            github.github_json("/search")
        elif method == "raw":
            github.raw_file("owner/name", "file.png", "HEAD", 100)
        else:
            github.github_raw("owner/name", "file.png", "a" * 40, 100)


def test_github_json_rejects_bad_data(fetch):
    fetch.side_effect = [BytesIO(b'{"items":[]}'), BytesIO(b"[]"), BytesIO(b'{"error":1}')]
    assert github.github_json("/search", {"q": "a b"}) == {"items": []}
    assert fetch.call_args.args[0].full_url.endswith("/search?q=a+b")
    with pytest.raises(errors.UpstreamFailure):
        github.github_json("/search")
    with pytest.raises(errors.UpstreamFailure):
        github.github_json("/search", limit=5)


@pytest.mark.parametrize("download", [github.raw_file, github.github_raw])
def test_github_file_size_and_path_encoding(fetch, download):
    fetch.side_effect = [BytesIO(b"123"), BytesIO(b"1234"), TimeoutError()]
    args = ("owner/name", "dir/a b.png", "b" * 40, 3)
    assert download(*args) == b"123"
    assert "dir/a%20b.png" in fetch.call_args.args[0].full_url
    with pytest.raises(errors.InvalidContent):
        download(*args)
    with pytest.raises(errors.UpstreamFailure):
        download(*args)

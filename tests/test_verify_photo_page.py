"""The diagnostic consumes only synthetic JSON; no X requests."""

from __future__ import annotations

from pathlib import Path

from test_timeline import _photo, _photo_page, _post

from scripts.verify_photo_page import inspect
from twitstractormf.downloader import DownloadOutcome, DownloadStatus


def test_verified_owner_produces_photo_candidate_without_downloading():
    payload = _photo_page(_post("post", [_photo("media", "image.jpg")]))
    user = payload["data"]["user_result_by_screen_name"]["result"]
    user.update(rest_id="42", core={"screen_name": "demo"})
    assert inspect(payload, "demo") == {
        "ownerValidated": True,
        "downloadStatus": "not_attempted",
        "parsedPosts": 1,
        "imageCandidates": 1,
        "unresolvedCount": 0,
        "coverage": "partial_first_page",
    }


def test_missing_or_wrong_profile_identity_prevents_download():
    payload = _photo_page(_post("post", [_photo("media", "image.jpg")]))
    user = payload["data"]["user_result_by_screen_name"]["result"]
    user.update(rest_id="42", core={"screen_name": "different"})
    assert inspect(payload, "demo", download_one=True) == {
        "ownerValidated": False, "downloadStatus": "not_attempted",
    }


def test_embedded_author_validates_when_profile_id_is_not_present():
    payload = _photo_page(_post("post", [_photo("media", "image.jpg")]))
    assert inspect(payload, "demo")["imageCandidates"] == 1
    assert inspect(payload, "different", download_one=True)["downloadStatus"] == "not_attempted"
    payload = _photo_page(
        _post("post", [_photo("media", "image.jpg")]),
        _post("conflict", [_photo("media2", "image2.jpg")], owner="77"),
    )
    assert inspect(payload, "demo", download_one=True) == {
        "ownerValidated": False, "downloadStatus": "not_attempted",
    }


def test_explicit_destination_preserves_one_valid_image(monkeypatch, tmp_path: Path):
    payload = _photo_page(_post("post", [_photo("media", "image.jpg")]))
    calls: list[str] = []

    def fake_download(media, directory, **kwargs):
        calls.append(media.id)
        assert directory == tmp_path
        assert kwargs["stop_on_restriction"] is True
        assert kwargs["max_bytes"] == 20 * 1024 * 1024
        path = directory / media.filename()
        path.write_bytes(b"\xff\xd8fake jpeg")
        return DownloadOutcome(path, DownloadStatus.DOWNLOADED)

    monkeypatch.setattr("scripts.verify_photo_page.download_media", fake_download)
    result = inspect(payload, "demo", download_one=True, dest=tmp_path)
    assert calls == ["post"]
    assert result["downloadStatus"] == "downloaded"
    assert result["signatureMatches"] is True
    assert result["saved"] is True
    assert len(list(tmp_path.iterdir())) == 1


def test_invalid_image_signature_is_deleted(monkeypatch, tmp_path: Path):
    payload = _photo_page(_post("post", [_photo("media", "image.jpg")]))

    def fake_download(media, directory, **kwargs):
        path = directory / media.filename()
        path.write_bytes(b"invalid")
        return DownloadOutcome(path, DownloadStatus.DOWNLOADED)

    monkeypatch.setattr("scripts.verify_photo_page.download_media", fake_download)
    result = inspect(payload, "demo", download_one=True, dest=tmp_path)
    assert result["downloadStatus"] == "failed"
    assert list(tmp_path.iterdir()) == []


def test_graphql_error_fails_closed_even_with_matching_author(tmp_path: Path):
    payload = _photo_page(_post("post", [_photo("media", "image.jpg")]))
    payload["errors"] = [{"message": "synthetic private text"}]
    result = inspect(payload, "demo", download_one=True, dest=tmp_path)
    assert result == {
        "ownerValidated": False, "downloadStatus": "not_attempted", "restricted": True,
    }
    assert list(tmp_path.iterdir()) == []

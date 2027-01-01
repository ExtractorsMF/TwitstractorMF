import pytest

from twitstractormf.template import render_directory, render_filename


def test_render_directory_sanitizes_values() -> None:
    rendered = render_directory(
        "{category}/{subcategory}/{username}",
        username="User Name",
        category="twitter",
        subcategory="posts",
    )
    assert rendered == "twitter/posts/User Name"


def test_render_directory_sanitizes_unsafe_values() -> None:
    # Path separators / traversal-shaped values are neutralized into safe components.
    assert render_directory("{subcategory}", username="u", subcategory="../evil") == "_evil"
    assert render_directory("{category}", username="u", category="a/b") == "a_b"
    assert render_directory("{subcategory}", username="u", subcategory=".") == "_"
    assert render_directory("{subcategory}", username="u", subcategory="..") == "_"


def test_render_filename_rejects_path_separators() -> None:
    with pytest.raises(ValueError):
        render_filename("../{post_id}.{ext}", post_id="p1", media_id="m1", username="u")

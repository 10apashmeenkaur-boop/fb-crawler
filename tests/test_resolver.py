import pytest

from fbcrawl.resolver import (
    base_url,
    owner_from_meta,
    parse_url,
    profile_id_from_html,
    tab_url,
    video_owner_from_payloads,
)


@pytest.mark.parametrize("url,kind,username,pid,vid,browser", [
    ("https://www.facebook.com/TinyTrouble3/reels/", "profile", "TinyTrouble3", None, None, False),
    ("https://www.facebook.com/digitalsophiaaa", "profile", "digitalsophiaaa", None, None, False),
    ("facebook.com/alexnazarovfilm/videos", "profile", "alexnazarovfilm", None, None, False),
    ("https://m.facebook.com/Alexander.Blake5p/about", "profile", "Alexander.Blake5p", None, None, False),
    ("https://www.facebook.com/profile.php?id=61596767847159&sk=reels_tab", "profile", None, "61596767847159", None, False),
    ("https://web.facebook.com/profile.php?id=100046911284829", "profile", None, "100046911284829", None, False),
    ("https://www.facebook.com/people/Some-Name/61595419017309/", "profile", None, "61595419017309", None, False),
    ("https://www.facebook.com/reel/1234567890123456", "video", None, None, "1234567890123456", True),
    ("https://www.facebook.com/watch/?v=987654321", "video", None, None, "987654321", True),
    ("https://www.facebook.com/alexnazarovfilm/videos/555666777/", "video", "alexnazarovfilm", None, "555666777", True),
    ("https://www.facebook.com/alexnazarovfilm/videos/some-title/555666777/", "video", "alexnazarovfilm", None, "555666777", True),
    ("https://www.facebook.com/videos/444333222", "video", None, None, "444333222", True),
    ("https://fb.watch/abcDEF123/", "video", None, None, None, True),
    ("https://www.facebook.com/share/r/1AbCdEf/", "video", None, None, None, True),
    ("https://www.facebook.com/share/v/1XyZ/", "video", None, None, None, True),
])
def test_parse_url(url, kind, username, pid, vid, browser):
    p = parse_url(url)
    assert (p.kind, p.username, p.profile_id, p.video_id, p.needs_browser) == (kind, username, pid, vid, browser)


@pytest.mark.parametrize("url", ["https://example.com/foo", "https://www.facebook.com/", "https://www.facebook.com/profile.php"])
def test_parse_url_rejects(url):
    with pytest.raises(ValueError):
        parse_url(url)


def test_profile_key_prefers_numeric():
    assert parse_url("https://www.facebook.com/profile.php?id=42").profile_key == "42"
    assert parse_url("https://www.facebook.com/TinyTrouble3").profile_key == "tinytrouble3"


def test_tab_urls():
    b = base_url(None, "TinyTrouble3")
    assert tab_url(b, "timeline") == "https://www.facebook.com/TinyTrouble3"
    assert tab_url(b, "reels") == "https://www.facebook.com/TinyTrouble3/reels/"
    assert tab_url(b, "about_details") == "https://www.facebook.com/TinyTrouble3/about_details"
    b2 = base_url("61596767847159", None)
    assert tab_url(b2, "reels") == "https://www.facebook.com/profile.php?id=61596767847159&sk=reels_tab"
    assert tab_url(b2, "videos") == "https://www.facebook.com/profile.php?id=61596767847159&sk=videos"


def test_profile_id_from_html():
    assert profile_id_from_html('..."userVanity":"TinyTrouble3","userID":"100089999"...') == "100089999"
    assert profile_id_from_html('<meta property="al:android:url" content="fb://profile/1234" />') == "1234"
    assert profile_id_from_html("nothing here") is None


def test_video_owner_from_payloads_prefers_matching_video():
    payloads = [{"data": {"a": {"__typename": "Video", "id": "1", "owner": {"id": "9", "name": "Other"}},
                          "b": {"__typename": "Video", "id": "2", "owner": {"id": "7", "name": "Owner"}}}}]
    assert video_owner_from_payloads(payloads, "2")["id"] == "7"
    assert video_owner_from_payloads(payloads, None)["id"] in {"7", "9"}


def test_owner_from_meta_fallback():
    html = '<meta property="og:url" content="https://www.facebook.com/alexnazarovfilm/videos/123/" />'
    assert owner_from_meta(html)["username"] == "alexnazarovfilm"
    html2 = '<link rel="canonical" href="https://www.facebook.com/profile.php?id=55" />'
    assert owner_from_meta(html2)["id"] == "55"

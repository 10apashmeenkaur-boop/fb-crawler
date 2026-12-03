from fbcrawl.extract.parse import Record, build, parse_count

STORY = {
    "__typename": "Story", "id": "UzpfSTQy", "post_id": "1001",
    "url": "https://www.facebook.com/TinyTrouble3/posts/pfbid0abc",
    "comet_sections": {
        "content": {"story": {"__typename": "Story", "id": "UzpfSTQy",
                              "message": {"text": "Hello #world with @Bob", "ranges": [
                                  {"offset": 17, "length": 4, "entity": {"__typename": "User", "id": "77", "name": "Bob"}}]},
                              "attachments": [{"styles": {"attachment": {"all_subattachments": {"nodes": [
                                  {"media": {"__typename": "Photo", "id": "p1", "accessibility_caption": "a cat",
                                             "image": {"uri": "https://scontent/x.jpg", "width": 720, "height": 960},
                                             "viewer_image": {"uri": "https://scontent/x_big.jpg", "width": 1440, "height": 1920}}}]}}}}]}},
        "context_layout": {"story": {"__typename": "Story", "id": "UzpfSTQy",
                                     "comet_sections": {"metadata": [{"story": {"creation_time": 1700000000}}]}}},
        "feedback": {"story": {"story_ufi_container": {"story": {"feedback_context": {"feedback_target_with_context": {
            "comet_ufi_summary_and_actions_renderer": {"feedback": {
                "reaction_count": {"count": 1234},
                "top_reactions": {"edges": [{"reaction_count": 1000, "i18n_reaction_count": "1K", "node": {"localized_name": "Like"}},
                                            {"reaction_count": 234, "node": {"localized_name": "Love"}}]},
                "share_count": {"count": 5},
                "comment_rendering_instance": {"comments": {"total_count": 42}},
                "comments": {"edges": [{"node": {"__typename": "Comment", "id": "c1", "created_time": 1, "reaction_count": {"count": 9}}}]},
            }}}}}}}},
    },
}

REEL = {"__typename": "Video", "id": "v9", "owner": {"__typename": "User", "id": "42", "name": "Tiny"},
        "playable_url_quality_hd": "https://video/hd.mp4", "playable_url": "https://video/sd.mp4",
        "length_in_second": 12.5, "publish_time": 1700000500, "play_count": 9876,
        "preferred_thumbnail": {"image": {"uri": "https://scontent/thumb.jpg"}},
        "permalink_url": "https://www.facebook.com/reel/v9"}
FOREIGN = {"__typename": "Video", "id": "x1", "owner": {"id": "999"}, "permalink_url": "https://www.facebook.com/reel/x1"}

PROFILE = {"__typename": "User", "id": "42", "name": "Tiny Trouble",
           "profilePicLarge": {"uri": "https://scontent/pp.jpg"},
           "cover_photo": {"photo": {"image": {"uri": "https://scontent/cover.jpg", "width": 1200, "height": 400}}},
           "profile_social_context": {"content": [{"text": {"text": "12K followers"}}, {"text": {"text": "180 following"}}]}}


def test_parse_count():
    assert parse_count("1.2K") == 1200
    assert parse_count("3M") == 3_000_000
    assert parse_count("12,345") == 12345
    assert parse_count(17) == 17
    assert parse_count("n/a") is None


def test_build_from_records():
    records = [
        Record("raw/timeline/0001_document.html", "timeline", "SSR", [{"data": {"user": PROFILE}}]),
        Record("raw/timeline/0002_Q.json", "timeline", "ProfileCometTimelineFeedRefetchQuery", [{"data": {"node": {"timeline_list_feed_units": {"edges": [{"node": STORY}]}}}}]),
        Record("raw/reels/0003_R.json", "reels", "ReelsQ", [{"data": {"edges": [{"node": REEL}, {"node": FOREIGN}]}}]),
    ]
    out = build(records, "42", "TinyTrouble3")

    prof = out["profile"]
    assert prof["name"] == "Tiny Trouble" and prof["followers"] == 12000 and prof["followers_text"] == "12K followers"
    assert prof["following"] == 180 and prof["profile_photo"]["url"].endswith("pp.jpg")
    assert prof["cover_photo"]["url"].endswith("cover.jpg")

    [post] = out["posts"]
    assert post["id"] == "1001" and post["created_unix"] == 1700000000
    assert post["text"].startswith("Hello") and post["hashtags"] == ["world"]
    assert post["mentions"][0]["id"] == "77"
    assert post["reaction_count"] == 1234 and post["comment_count"] == 42 and post["share_count"] == 5
    assert post["reactions_breakdown"] == [{"type": "Like", "count": 1000, "text": "1K"},
                                           {"type": "Love", "count": 234, "text": None}]
    # the Like edge's "1K" must not be reported as the total's display text
    assert post["reaction_count_text"] is None
    assert post["photos"][0]["url"].endswith("x_big.jpg") and post["photos"][0]["alt_text"] == "a cat"
    assert post["type"] == "photo" and post["raw_ref"] == "raw/timeline/0002_Q.json"

    assert [r["id"] for r in out["reels"]] == ["v9"]          # foreign-owned reel dropped
    r = out["reels"][0]
    assert r["playable_url_hd"] == "https://video/hd.mp4" and r["duration_s"] == 12.5 and r["view_count"] == 9876
    assert r["thumbnail"]["url"].endswith("thumb.jpg")

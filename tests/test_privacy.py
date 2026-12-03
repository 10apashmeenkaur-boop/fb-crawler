from fbcrawl.privacy import REDACTED, Scrubber, is_profile_query, profile_ssr_results, viewer_from_html

VID = "100012345678901"


def test_allowlist():
    for keep in ["ProfileCometTimelineFeedRefetchQuery", "ProfileCometAppCollectionReelsRendererPaginationQuery",
                 "PagesCometChannelTabAllVideosCardImplPaginationQuery", "CometHovercardQueryRendererQuery",
                 "ProfileCometHeaderQueryRelayPreloader", "ProfileCometAboutAppSectionQueryRelayPreloader",
                 "CometProfilePlusVideosRootQueryRelayPreloader"]:
        assert is_profile_query(keep), keep
    for drop in ["fetchMWChatVideoAutoplaySettingQuery", "useMWEncryptedBackupsFetchBackupIdsV2Query",
                 "CometSearchBootstrapKeywordsDataSourceQuery", "FBYRPTimeLimitsEnforcementQuery",
                 "RTWebCallBlockSettingHooksQuery", "FBMessengerMailboxQueryRelayPreloader",
                 "CometSearchRecentDataSourceQueryRelayPreloader", "useCometAppNavigationProfilePictureUrlQueryRelayPreloader",
                 "CometNotificationsBadgeCountQueryRelayPreloader", None, ""]:
        assert not is_profile_query(drop), drop


def test_viewer_from_html():
    html = '["CurrentUserInitialData",[],{"ACCOUNT_ID":"' + VID + '","USER_ID":"' + VID + '","NAME":"Test Person","SHORT_NAME":"Test"}'
    v = viewer_from_html(html)
    assert v["id"] == VID and "Test Person" in v["names"]


def test_scrubber_removes_tokens_viewer_objects_and_identity():
    s = Scrubber(VID, ["Test Person"])
    obj = {
        "token": "AQ-secret", "fb_dtsg": "x", "lsd": "y",
        "feedback": {"reaction_count": {"count": 5}, "viewer_actor": {"id": VID, "name": "Test Person"},
                     "viewer_feedback_reaction_info": {"id": "1"}, "actor_provider": {"current_actor": {"id": VID}}},
        "photo": {"viewer_image": {"uri": "https://scontent/x.jpg"}},
        "commenter": {"__typename": "User", "id": VID, "name": "Test Person"},
        "text": f"Hello from Test Person {VID}, not 9{VID}9",
        "profile": {"id": "61596937344919", "name": "Tiny Trouble"},
    }
    out = s(obj)
    assert "token" not in out and "fb_dtsg" not in out and "lsd" not in out
    assert out["feedback"]["viewer_actor"] is None and out["feedback"]["actor_provider"] is None
    assert out["feedback"]["reaction_count"] == {"count": 5}
    assert out["photo"]["viewer_image"]["uri"] == "https://scontent/x.jpg"   # photo URLs survive
    assert out["commenter"] == {"id": REDACTED, "__typename": "User"}
    assert out["text"] == f"Hello from {REDACTED} {REDACTED}, not 9{VID}9"
    assert out["profile"] == {"id": "61596937344919", "name": "Tiny Trouble"}
    blob = str(out)
    assert VID not in blob.replace(f"9{VID}9", "") and "Test Person" not in blob


def test_profile_ssr_results_keeps_only_named_profile_preloaders():
    block = {"require": [["RelayPrefetchedStreamCache", "next", [], [
        "adp_ProfileCometHeaderQueryRelayPreloader_abc", {"__bbox": {"result": {"data": {"user": {"id": "1"}}}}}]],
        ["RelayPrefetchedStreamCache", "next", [], [
            "adp_FBMessengerMailboxQueryRelayPreloader_def", {"__bbox": {"result": {"data": {"inbox": 1}}}}]]]}
    out = profile_ssr_results([block])
    assert out == [{"query": "ProfileCometHeaderQueryRelayPreloader", "result": {"data": {"user": {"id": "1"}}}}]

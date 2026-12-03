"""ALL Facebook field-name knowledge lives here.

When Facebook renames a field, fix it in this file and run `fbcrawl reparse`.
Extractors find objects by __typename and then look these keys up anywhere in
the object's own subtree (breadth-first, so the shallowest match wins). No
fixed paths.
"""

# __typename values
STORY_TYPES = {"Story"}
VIDEO_TYPES = {"Video"}
PHOTO_TYPES = {"Photo"}
PROFILE_TYPES = {"User", "Page"}
COMMENT_TYPES = {"Comment"}               # we never descend into comments for post fields
MENTION_ENTITY_TYPES = {"User", "Page", "Group"}

# Story
STORY_NUMERIC_ID = ("post_id",)
CREATION_TIME = ("creation_time", "publish_time", "created_time")
MESSAGE = ("message",)                    # {"text": "...", "ranges": [...]}
MESSAGE_TEXT = "text"
MESSAGE_RANGES = "ranges"                 # [{"entity": {...}, "offset", "length"}]
PERMALINK = ("permalink_url", "wwwURL", "url", "shareable_url")
ATTACHED_STORY = "attached_story"         # shared post
LOCATION = ("place", "implicit_place", "location")
EXTERNAL_URL = ("external_url", "web_link")

# Feedback / engagement
REACTION_COUNT = ("reaction_count", "reactors")   # {"count": n}
I18N_REACTION_COUNT = "i18n_reaction_count"       # "1.2K"
TOP_REACTIONS = ("top_reactions",)                # {"edges":[{"reaction_count": n, "node": {"localized_name": "Like"}}]}
REACTION_NAME = ("localized_name", "reaction_type", "name")
COMMENT_TOTAL = ("total_comment_count",)
COMMENT_CONTAINERS = ("comment_rendering_instance", "comments", "comment_count")  # .total_count / .comments.total_count
COMMENT_TOTAL_INNER = ("total_count", "count")
SHARE_COUNT = ("share_count", "share_count_reduced")   # {"count": n} or "12"
I18N_SHARE_COUNT = "i18n_share_count"
VIEW_COUNT = ("video_view_count", "play_count", "post_view_count", "view_count")
VIEW_COUNT_TEXT = ("video_view_count_renderer", "play_count_reduced", "i18n_play_count")

# Video
VIDEO_HD = ("browser_native_hd_url", "playable_url_quality_hd", "hd_src")
VIDEO_SD = ("browser_native_sd_url", "playable_url", "sd_src")
VIDEO_DELIVERY = ("videoDeliveryLegacyFields",)
DURATION_S = ("length_in_second", "duration_in_seconds")
DURATION_MS = ("playable_duration_in_ms",)
THUMBNAIL = ("preferred_thumbnail", "thumbnailImage", "previewImage", "first_frame_thumbnail", "thumbnail")
VIDEO_CAPTION = ("message", "description", "savable_description", "title")
OWNER = ("owner", "video_owner", "actors")
MUSIC = ("music_attribution", "soundtrack_info", "music_info", "track_title")
REEL_HINTS = ("short_form_video_context", "is_reel", "unified_reel")

# Photo
PHOTO_IMAGE = ("image", "photo_image", "viewer_image", "full_image", "large_share_image")
IMAGE_URI = ("uri", "url")
ALT_TEXT = ("accessibility_caption", "alt_text")

# Profile
PROFILE_PIC = ("profilePhoto", "profilePicLarge", "profilePicture", "profile_picture", "profilePic320", "profilePic160", "profilePicSmall")
COVER = ("cover_photo", "coverPhoto", "cover")
BIO = ("bio", "profile_intro_card_bio", "intro")
CATEGORY = ("category_name", "page_category", "category")
VERIFIED = ("is_verified", "show_verified_badge_on_profile", "is_verified_page")
USERNAME = ("username", "vanity")
PAGE_MARKERS = ("delegate_page", "is_additional_profile_plus", "is_business_page", "page_id")
INTRO_FIELD = "profile_field_type"      # header/intro items: {"profile_field_type": "category", "short_title": {"text": "Digital creator"}}
INTRO_TITLE = ("short_title", "title", "text")
ABOUT_FIELD = "field_type"              # about sections: {"field_type": "...", "title": {"text": ...}}
ABOUT_TITLE = ("title", "text_content", "renderer")

# Counts shown in the header, matched in any text string: "1.2K followers"
COUNT_WORDS = {
    "followers": "followers",
    "follower": "followers",
    "following": "following",
    "friends": "friends",
    "friend": "friends",
    "likes": "likes",
    "like": "likes",
}

# Pagination
PAGE_INFO = "page_info"
END_CURSOR = "end_cursor"
HAS_NEXT = "has_next_page"
CURSOR_VARIABLE = "cursor"               # name of the cursor in GraphQL `variables`

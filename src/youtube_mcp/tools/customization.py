"""Channel customization tools — branding, banner, watermark, sections.

All endpoints used here are covered by the existing ``youtube`` and
``youtube.force-ssl`` scopes in auth.SCOPES, so no scope change (and no
reconnect of already-connected channels) is needed.

Note: profile picture, channel name and handle cannot be changed through
the YouTube Data API at all; those remain YouTube Studio tasks.
youtube_set_profile_picture exists only to say so honestly and give the
Studio steps — it never writes anything.
"""

import base64
import binascii
import copy
import re

from googleapiclient.http import MediaInMemoryUpload

from youtube_mcp.server import auth, mcp, quota

_IMAGE_MAGIC = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/gif": (b"GIF87a", b"GIF89a"),
}
_BANNER_MAX_BYTES = 6 * 1024 * 1024
_WATERMARK_MAX_BYTES = 1 * 1024 * 1024

_SECTION_TYPES = {
    "allPlaylists",
    "completedEvents",
    "likedPlaylists",
    "liveEvents",
    "multipleChannels",
    "multiplePlaylists",
    "popularUploads",
    "postedPlaylists",
    "postedVideos",
    "recentActivity",
    "recentPosts",
    "recentUploads",
    "singlePlaylist",
    "subscriptions",
    "upcomingEvents",
}
_SECTION_STYLES = {"horizontalRow", "verticalList"}
# Section types whose contentDetails must name playlists / channels.
_PLAYLIST_SECTION_TYPES = {"singlePlaylist", "multiplePlaylists"}
# Types for which the API requires a section title.
_TITLED_SECTION_TYPES = {"multipleChannels", "multiplePlaylists"}


def _decode_image(image_base64: str, mime_type: str, max_bytes: int, allowed: set):
    """Decode/validate a base64 image like youtube_set_thumbnail_data.

    Returns (image_bytes, mime_type) or an error dict.
    """
    mime_type = (mime_type or "").strip().lower()
    if mime_type == "image/jpg":
        mime_type = "image/jpeg"

    data = (image_base64 or "").strip()
    data_uri = re.match(r"data:([^;,]+);base64,(.*)", data, re.IGNORECASE | re.DOTALL)
    if data_uri:
        declared = data_uri.group(1).strip().lower()
        if declared == "image/jpg":
            declared = "image/jpeg"
        if mime_type == "image/jpeg" and declared != mime_type:
            mime_type = declared
        elif declared != mime_type:
            return {"error": "mime_type does not match the data URI mime type"}
        data = data_uri.group(2)

    if mime_type not in allowed:
        return {"error": f"mime_type must be one of {', '.join(sorted(allowed))}"}

    compact = re.sub(r"\s+", "", data)
    if not compact:
        return {"error": "image_base64 must not be empty"}
    if len(compact) > ((max_bytes + 2) // 3) * 4:
        return {"error": f"image exceeds the {max_bytes // (1024 * 1024)}MB limit"}
    try:
        image = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "image_base64 is not valid base64"}
    if not image:
        return {"error": "image is empty"}
    if len(image) > max_bytes:
        return {"error": f"image exceeds the {max_bytes // (1024 * 1024)}MB limit"}
    if not any(image.startswith(magic) for magic in _IMAGE_MAGIC[mime_type]):
        return {"error": f"image data does not look like {mime_type}"}
    return image, mime_type


def _api_error(exc: Exception) -> dict:
    """Error dict that never surfaces credentials."""
    detail = str(exc)[:500]
    return {"error": f"YouTube API request failed ({type(exc).__name__})", "detail": detail}


def _get_channel(youtube, channel_id: str | None):
    """Fetch the channel (own channel when channel_id is None).

    Returns (channel_id, brandingSettings) or an error dict.
    """
    quota.consume("list")
    params = {"part": "brandingSettings"}
    if channel_id:
        params["id"] = channel_id
    else:
        params["mine"] = True
    try:
        response = youtube.channels().list(**params).execute()
    except Exception as exc:
        return _api_error(exc)
    items = response.get("items", [])
    if not items:
        return {"error": "Channel not found"}
    channel = items[0]
    return channel["id"], copy.deepcopy(channel.get("brandingSettings") or {})


def _update_branding(youtube, channel_id: str, branding: dict) -> dict:
    quota.consume("update")
    try:
        response = (
            youtube.channels()
            .update(part="brandingSettings", body={"id": channel_id, "brandingSettings": branding})
            .execute()
        )
    except Exception as exc:
        return _api_error(exc)
    return {
        "channel_id": response.get("id", channel_id),
        "branding_settings": response.get("brandingSettings", branding),
        "updated": True,
    }


@mcp.tool()
def youtube_update_channel_branding(
    description: str | None = None,
    keywords: str | list[str] | None = None,
    country: str | None = None,
    default_language: str | None = None,
    unsubscribed_trailer: str | None = None,
    featured_channels_title: str | None = None,
    featured_channels_urls: list[str] | None = None,
    channel_id: str | None = None,
) -> dict:
    """Update channel branding (About description, keywords, country, ...).

    Only provided fields change; existing branding is fetched first and
    merged, so untouched fields (including the banner) are preserved.
    Acts on the connected channel; channel_id may be omitted.
    Costs 1 quota unit to read + 50 to update.

    Args:
        description: Channel About text (max 1,000 characters)
        keywords: Channel keywords, as one space-separated string (quote
            multi-word phrases) or a list of keywords/phrases
        country: Two-letter country code, e.g. "US"
        default_language: Language code, e.g. "en" or "en-US"
        unsubscribed_trailer: Video ID shown to unsubscribed visitors
        featured_channels_title: Title of the featured-channels shelf
        featured_channels_urls: Channel IDs/URLs to feature
        channel_id: Channel ID (defaults to the connected channel)
    """
    updates = {}
    if description is not None:
        updates["description"] = description[:1000]
    if keywords is not None:
        if isinstance(keywords, list):
            keywords = " ".join(
                f'"{k}"' if " " in k.strip() else k.strip()
                for k in keywords
                if k and k.strip()
            )
        updates["keywords"] = keywords[:500]
    if country is not None:
        country = country.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            return {"error": "country must be a two-letter code, e.g. 'US'"}
        updates["country"] = country
    if default_language is not None:
        default_language = default_language.strip()
        if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]+)*", default_language):
            return {"error": "default_language must be a language code, e.g. 'en'"}
        updates["defaultLanguage"] = default_language
    if unsubscribed_trailer is not None:
        updates["unsubscribedTrailer"] = unsubscribed_trailer.strip()
    if featured_channels_title is not None:
        updates["featuredChannelsTitle"] = featured_channels_title
    if featured_channels_urls is not None:
        updates["featuredChannelsUrls"] = featured_channels_urls
    if not updates:
        return {"error": "Provide at least one branding field to update"}

    youtube = auth.build_youtube_service()
    found = _get_channel(youtube, channel_id)
    if isinstance(found, dict):
        return found
    resolved_id, branding = found
    branding.setdefault("channel", {}).update(updates)
    return _update_branding(youtube, resolved_id, branding)


@mcp.tool()
def youtube_set_channel_banner_data(
    image_base64: str,
    mime_type: str = "image/jpeg",
    channel_id: str | None = None,
) -> dict:
    """Set the channel banner from base64 image data (hosted-safe).

    Uploads via channelBanners.insert, then points
    brandingSettings.image.bannerExternalUrl at the returned URL,
    preserving all other branding. JPEG or PNG, max 6MB; YouTube
    recommends 2560x1440 (minimum 2048x1152). Costs 50 + 50 quota units
    plus 1 to read current branding.

    Args:
        image_base64: Base64-encoded banner image bytes
        mime_type: image/jpeg or image/png
        channel_id: Channel ID (defaults to the connected channel)
    """
    decoded = _decode_image(
        image_base64, mime_type, _BANNER_MAX_BYTES, {"image/jpeg", "image/png"}
    )
    if isinstance(decoded, dict):
        return decoded
    image, mime_type = decoded

    youtube = auth.build_youtube_service()
    found = _get_channel(youtube, channel_id)
    if isinstance(found, dict):
        return found
    resolved_id, branding = found

    quota.consume("insert")
    try:
        banner = (
            youtube.channelBanners()
            .insert(media_body=MediaInMemoryUpload(image, mimetype=mime_type))
            .execute()
        )
    except Exception as exc:
        return _api_error(exc)
    banner_url = banner.get("url")
    if not banner_url:
        return {"error": "YouTube did not return a banner URL"}

    branding.setdefault("image", {})["bannerExternalUrl"] = banner_url
    result = _update_branding(youtube, resolved_id, branding)
    if "error" not in result:
        result["banner_url"] = banner_url
    return result


@mcp.tool()
def youtube_set_watermark_data(
    image_base64: str,
    mime_type: str = "image/png",
    timing_type: str = "offsetFromStart",
    offset_ms: int = 0,
    duration_ms: int | None = None,
    channel_id: str | None = None,
) -> dict:
    """Set the channel watermark (branding overlay on videos) from base64.

    PNG (or GIF), max 1MB; YouTube recommends 150x150. The watermark is
    the subscribe-button overlay shown during playback. Costs 50 quota
    units plus 1 to resolve the channel when channel_id is omitted.

    Args:
        image_base64: Base64-encoded watermark image bytes
        mime_type: image/png or image/gif
        timing_type: "offsetFromStart" or "offsetFromEnd"
        offset_ms: When the watermark appears, in milliseconds
        duration_ms: How long it stays; omit to show for the whole video
        channel_id: Channel ID (defaults to the connected channel)
    """
    if timing_type not in ("offsetFromStart", "offsetFromEnd"):
        return {"error": "timing_type must be 'offsetFromStart' or 'offsetFromEnd'"}
    if offset_ms < 0 or (duration_ms is not None and duration_ms <= 0):
        return {"error": "offset_ms must be >= 0 and duration_ms must be > 0"}

    decoded = _decode_image(
        image_base64, mime_type, _WATERMARK_MAX_BYTES, {"image/png", "image/gif"}
    )
    if isinstance(decoded, dict):
        return decoded
    image, mime_type = decoded

    youtube = auth.build_youtube_service()
    if not channel_id:
        found = _get_channel(youtube, None)
        if isinstance(found, dict):
            return found
        channel_id = found[0]

    timing = {"type": timing_type, "offsetMs": offset_ms}
    if duration_ms is not None:
        timing["durationMs"] = duration_ms

    quota.consume("insert")
    try:
        youtube.watermarks().set(
            channelId=channel_id,
            body={"timing": timing},
            media_body=MediaInMemoryUpload(image, mimetype=mime_type),
        ).execute()
    except Exception as exc:
        return _api_error(exc)
    return {"channel_id": channel_id, "timing": timing, "updated": True}


def _section_summary(section: dict) -> dict:
    snippet = section.get("snippet", {})
    content = section.get("contentDetails", {})
    return {
        "id": section.get("id"),
        "type": snippet.get("type"),
        "style": snippet.get("style"),
        "title": snippet.get("title"),
        "position": snippet.get("position"),
        "channel_id": snippet.get("channelId"),
        "playlists": content.get("playlists", []),
        "channels": content.get("channels", []),
    }


def _validate_section(section_type, style, title, playlist_ids, channel_ids):
    if section_type is not None and section_type not in _SECTION_TYPES:
        return {"error": f"type must be one of {', '.join(sorted(_SECTION_TYPES))}"}
    if style is not None and style not in _SECTION_STYLES:
        return {"error": "style must be 'horizontalRow' or 'verticalList'"}
    if section_type in _PLAYLIST_SECTION_TYPES and not playlist_ids:
        return {"error": f"playlist_ids is required for type '{section_type}'"}
    if section_type == "singlePlaylist" and playlist_ids and len(playlist_ids) != 1:
        return {"error": "singlePlaylist takes exactly one playlist ID"}
    if section_type == "multipleChannels" and not channel_ids:
        return {"error": "channel_ids is required for type 'multipleChannels'"}
    if section_type in _TITLED_SECTION_TYPES and not (title or "").strip():
        return {"error": f"title is required for type '{section_type}'"}
    return None


@mcp.tool()
def youtube_list_channel_sections(channel_id: str | None = None) -> dict:
    """List the channel's home-page sections, in display order.

    Args:
        channel_id: Channel ID (defaults to the connected channel)
    """
    quota.consume("list")
    youtube = auth.build_youtube_service()
    params = {"part": "snippet,contentDetails"}
    if channel_id:
        params["channelId"] = channel_id
    else:
        params["mine"] = True
    try:
        response = youtube.channelSections().list(**params).execute()
    except Exception as exc:
        return _api_error(exc)
    sections = [_section_summary(s) for s in response.get("items", [])]
    sections.sort(key=lambda s: s["position"] if s["position"] is not None else 999)
    return {"sections": sections, "total": len(sections)}


@mcp.tool()
def youtube_create_channel_section(
    section_type: str,
    style: str = "horizontalRow",
    title: str | None = None,
    playlist_ids: list[str] | None = None,
    channel_ids: list[str] | None = None,
    channel_id: str | None = None,
) -> dict:
    """Add a section (shelf) to the channel home page. Costs 50 quota units.

    Args:
        section_type: e.g. "singlePlaylist", "multiplePlaylists",
            "multipleChannels", "recentUploads", "popularUploads",
            "liveEvents", "upcomingEvents", "subscriptions"
        style: "horizontalRow" or "verticalList"
        title: Section title (required for multiplePlaylists/multipleChannels)
        playlist_ids: Playlist IDs for singlePlaylist/multiplePlaylists
        channel_ids: Channel IDs for multipleChannels
        channel_id: Channel ID (defaults to the connected channel)
    """
    invalid = _validate_section(section_type, style, title, playlist_ids, channel_ids)
    if invalid:
        return invalid

    youtube = auth.build_youtube_service()
    if not channel_id:
        found = _get_channel(youtube, None)
        if isinstance(found, dict):
            return found
        channel_id = found[0]

    snippet = {"type": section_type, "style": style, "channelId": channel_id}
    if title:
        snippet["title"] = title
    content = {}
    if playlist_ids:
        content["playlists"] = playlist_ids
    if channel_ids:
        content["channels"] = channel_ids

    quota.consume("insert")
    try:
        response = (
            youtube.channelSections()
            .insert(
                part="snippet,contentDetails",
                body={"snippet": snippet, "contentDetails": content},
            )
            .execute()
        )
    except Exception as exc:
        return _api_error(exc)
    return {**_section_summary(response), "created": True}


@mcp.tool()
def youtube_update_channel_section(
    section_id: str,
    style: str | None = None,
    title: str | None = None,
    playlist_ids: list[str] | None = None,
    channel_ids: list[str] | None = None,
) -> dict:
    """Update an existing channel section; unprovided fields are preserved.

    The section type cannot be changed through the API — delete and
    recreate the section in YouTube Studio to change it. Costs 1 quota
    unit to read + 50 to update.

    Args:
        section_id: Channel section ID (from youtube_list_channel_sections)
        style: "horizontalRow" or "verticalList"
        title: New section title
        playlist_ids: Replacement playlist IDs
        channel_ids: Replacement channel IDs (multipleChannels sections)
    """
    if not (section_id or "").strip():
        return {"error": "section_id must not be empty"}
    if style is None and title is None and playlist_ids is None and channel_ids is None:
        return {"error": "Provide at least one field to update"}
    invalid = _validate_section(None, style, title, playlist_ids, channel_ids)
    if invalid:
        return invalid

    quota.consume("list")
    youtube = auth.build_youtube_service()
    try:
        current = (
            youtube.channelSections()
            .list(part="snippet,contentDetails", id=section_id)
            .execute()
        )
    except Exception as exc:
        return _api_error(exc)
    items = current.get("items", [])
    if not items:
        return {"error": f"Channel section not found: {section_id}"}

    section = copy.deepcopy(items[0])
    snippet = section.setdefault("snippet", {})
    content = section.setdefault("contentDetails", {})
    # Re-validate against the section's actual type now that it is known.
    invalid = _validate_section(
        snippet.get("type"),
        style,
        title if title is not None else snippet.get("title"),
        playlist_ids if playlist_ids is not None else content.get("playlists"),
        channel_ids if channel_ids is not None else content.get("channels"),
    )
    if invalid:
        return invalid
    if style is not None:
        snippet["style"] = style
    if title is not None:
        snippet["title"] = title
    if playlist_ids is not None:
        content["playlists"] = playlist_ids
    if channel_ids is not None:
        content["channels"] = channel_ids

    quota.consume("update")
    try:
        response = (
            youtube.channelSections()
            .update(
                part="snippet,contentDetails",
                body={
                    "id": section_id,
                    "snippet": snippet,
                    "contentDetails": content,
                },
            )
            .execute()
        )
    except Exception as exc:
        return _api_error(exc)
    return {**_section_summary(response), "updated": True}


_PROFILE_PICTURE_MAX_BYTES = 2 * 1024 * 1024


@mcp.tool()
def youtube_set_profile_picture(
    image_base64: str | None = None,
    mime_type: str = "image/jpeg",
    channel_id: str | None = None,
) -> dict:
    """Profile picture (DP) guidance — the API CANNOT change it.

    IMPORTANT: The YouTube Data API has no profile-picture endpoint.
    channels.update only writes brandingSettings.channel.*,
    localizations, and status.selfDeclaredMadeForKids;
    brandingSettings.image is not writable for the avatar. This tool
    therefore NEVER changes the profile picture and must not be
    reported as having done so. It validates an optional image and
    returns the exact YouTube Studio steps for the channel owner.
    Costs no quota; makes no API call.

    Args:
        image_base64: Optional base64 image to validate (JPEG/PNG, max 2MB)
        mime_type: image/jpeg or image/png
        channel_id: Channel ID the picture is intended for (optional)
    """
    result = {
        "supported": False,
        "updated": False,
        "reason": (
            "YouTube Data API has no profile picture endpoint; "
            "channels.update cannot write the channel avatar. "
            "The profile picture must be changed in YouTube Studio."
        ),
        "studio_url": "https://studio.youtube.com/",
        "steps": [
            "Open YouTube Studio (studio.youtube.com) signed in as the channel owner",
            "Go to Customization in the left menu",
            "Open the Branding tab",
            "Under Picture, click Upload (or Change) and choose the image",
            "Adjust the crop and click Done",
            "Click Publish to apply the new profile picture",
        ],
        "image_requirements": (
            "800x800 or larger, square, JPG/PNG/GIF, max 4MB"
        ),
    }
    if channel_id:
        result["channel_id"] = channel_id
    if image_base64 is not None:
        decoded = _decode_image(
            image_base64,
            mime_type,
            _PROFILE_PICTURE_MAX_BYTES,
            {"image/jpeg", "image/png"},
        )
        if isinstance(decoded, dict):
            return {**result, "image_valid": False, **decoded}
        image, resolved_mime = decoded
        result["image_valid"] = True
        result["image_size_bytes"] = len(image)
        result["image_mime_type"] = resolved_mime
    return result


@mcp.tool()
def youtube_set_made_for_kids(
    made_for_kids: bool,
    channel_id: str | None = None,
) -> dict:
    """Set the channel's self-declared made-for-kids status.

    Writes status.selfDeclaredMadeForKids via channels.update
    (part=status). Pass False for "Not made for kids". Costs 50 quota
    units, plus 1 to resolve the channel when channel_id is omitted.

    Args:
        made_for_kids: True if the channel is made for kids, else False
        channel_id: Channel ID (defaults to the connected channel)
    """
    if not isinstance(made_for_kids, bool):
        return {"error": "made_for_kids must be true or false"}

    youtube = auth.build_youtube_service()
    if not channel_id:
        found = _get_channel(youtube, None)
        if isinstance(found, dict):
            return found
        channel_id = found[0]

    quota.consume("update")
    try:
        response = (
            youtube.channels()
            .update(
                part="status",
                body={
                    "id": channel_id,
                    "status": {"selfDeclaredMadeForKids": made_for_kids},
                },
            )
            .execute()
        )
    except Exception as exc:
        return _api_error(exc)
    status = response.get("status") or {}
    return {
        "channel_id": response.get("id", channel_id),
        "made_for_kids": status.get("selfDeclaredMadeForKids", made_for_kids),
        "updated": True,
    }

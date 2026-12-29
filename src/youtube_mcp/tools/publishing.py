"""Video publishing tools — upload, update metadata, thumbnails, delete."""

import base64
import binascii
import os
import re

from google.auth.transport.requests import AuthorizedSession
from googleapiclient.http import MediaFileUpload

from youtube_mcp.server import auth, mcp, quota


@mcp.tool()
def youtube_upload_video(
    file_path: str,
    title: str,
    description: str = "",
    tags: list[str] | None = None,
    category_id: str = "22",
    privacy_status: str = "private",
    publish_at: str | None = None,
) -> dict:
    """Upload a video to YouTube.

    Costs 1 call from the separate videos.insert bucket (100 calls/day by
    default); it does not consume the shared 10,000-unit pool. Video is
    uploaded as private by default.

    Args:
        file_path: Absolute path to the video file
        title: Video title (max 100 characters)
        description: Video description (max 5,000 characters)
        tags: List of tags
        category_id: YouTube category ID (default "22" = People & Blogs)
        privacy_status: "private", "public", or "unlisted"
        publish_at: ISO 8601 datetime to schedule publishing (requires privacy_status="private")
    """
    if not os.path.exists(file_path):
        return {"error": f"File not found: {file_path}"}

    quota.consume("video_insert")
    youtube = auth.build_youtube_service()

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags or [],
            "categoryId": category_id,
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        },
    }

    if publish_at and privacy_status == "private":
        body["status"]["publishAt"] = publish_at

    media = MediaFileUpload(file_path, resumable=True)

    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = request.execute()

    return {
        "id": response["id"],
        "title": response["snippet"]["title"],
        "privacy": response["status"]["privacyStatus"],
        "publish_at": response["status"].get("publishAt"),
        "url": f"https://www.youtube.com/watch?v={response['id']}",
        "quota_cost": 1,
        "quota_bucket": "videos.insert (100 calls/day)",
    }


@mcp.tool()
def youtube_create_upload_session(
    title: str,
    file_size: int,
    description: str = "",
    tags: list[str] | None = None,
    category_id: str = "22",
    mime_type: str = "video/mp4",
) -> dict:
    """Start a video upload and return a URL to send the file to.

    Use this when the video is not on the server's disk. Send the whole file
    with one HTTP PUT to upload_url, using the same Content-Type; no other
    credentials are needed, so treat the URL as a secret. The response to the
    PUT holds the new video's ID. Nothing appears on the channel until the file
    has been sent. Costs 1 call from the separate videos.insert bucket
    (100 calls/day by default), not the shared 10,000-unit pool.

    The video is always private. YouTube may keep videos uploaded through an
    unaudited API project locked as private.

    Args:
        title: Video title (max 100 characters)
        file_size: Exact size of the video file in bytes
        description: Video description (max 5,000 characters)
        tags: List of tags
        category_id: YouTube category ID (default "22" = People & Blogs)
        mime_type: Video MIME type, e.g. "video/mp4"
    """
    if file_size <= 0:
        return {"error": "file_size must be the size of the video in bytes"}
    if not mime_type.startswith("video/"):
        return {"error": "mime_type must be a video type"}

    quota.consume("video_insert")
    response = AuthorizedSession(auth.credentials).post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "X-Upload-Content-Type": mime_type,
            "X-Upload-Content-Length": str(file_size),
        },
        json={
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags or [],
                "categoryId": category_id,
            },
            "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
        },
        timeout=30,
    )
    upload_url = response.headers.get("Location")
    if response.status_code != 200 or not upload_url:
        return {
            "error": f"YouTube refused the upload ({response.status_code})",
            "detail": response.text[:500],
        }
    return {"upload_url": upload_url, "method": "PUT", "content_type": mime_type}


@mcp.tool()
def youtube_update_video(
    video_id: str,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    category_id: str | None = None,
    privacy_status: str | None = None,
    publish_at: str | None = None,
    made_for_kids: bool | None = None,
) -> dict:
    """Update metadata for an existing video.

    Only provided fields are updated; others remain unchanged.

    Args:
        video_id: YouTube video ID
        title: New title (max 100 characters)
        description: New description (max 5,000 characters)
        tags: New tags (replaces existing tags)
        category_id: New category ID
        privacy_status: "private", "public", or "unlisted"
        publish_at: ISO 8601 datetime to schedule publishing (requires privacy_status="private" — either passed explicitly here or already set on the video).
        made_for_kids: COPPA self-declaration. Pass True/False to set selfDeclaredMadeForKids. Videos that were uploaded without this declaration cannot be published until it is set.
    """
    quota.consume("list")
    youtube = auth.build_youtube_service()

    # Fetch current video data first
    current = youtube.videos().list(part="snippet,status", id=video_id).execute()
    items = current.get("items", [])
    if not items:
        return {"error": f"Video not found: {video_id}"}

    video = items[0]
    snippet = video["snippet"]
    status = video["status"]

    # Update only provided fields
    if title is not None:
        snippet["title"] = title[:100]
    if description is not None:
        snippet["description"] = description[:5000]
    if tags is not None:
        snippet["tags"] = tags
    if category_id is not None:
        snippet["categoryId"] = category_id

    body = {"id": video_id, "snippet": snippet}

    if privacy_status is not None or publish_at is not None or made_for_kids is not None:
        effective_privacy = privacy_status or status.get("privacyStatus", "private")
        new_status = {"privacyStatus": effective_privacy}
        if publish_at:
            if effective_privacy != "private":
                return {"error": "publish_at requires privacy_status='private'"}
            new_status["publishAt"] = publish_at
        if made_for_kids is not None:
            new_status["selfDeclaredMadeForKids"] = made_for_kids
        body["status"] = new_status
        parts = "snippet,status"
    else:
        parts = "snippet"

    quota.consume("update")
    response = youtube.videos().update(part=parts, body=body).execute()

    # part='snippet' responses omit the 'status' block entirely, so access it
    # defensively. Only surface these fields when the server actually
    # returned them.
    response_status = response.get("status") or {}
    return {
        "id": response["id"],
        "title": response["snippet"]["title"],
        "privacy": response_status.get("privacyStatus"),
        "publish_at": response_status.get("publishAt"),
        "updated": True,
    }


@mcp.tool()
def youtube_set_thumbnail(video_id: str, file_path: str) -> dict:
    """Upload a custom thumbnail for a video.

    Args:
        video_id: YouTube video ID
        file_path: Absolute path to the thumbnail image (JPEG, PNG, GIF, BMP; max 2MB)
    """
    if not os.path.exists(file_path):
        return {"error": f"File not found: {file_path}"}

    quota.consume("thumbnail_set")
    youtube = auth.build_youtube_service()

    media = MediaFileUpload(file_path)
    response = youtube.thumbnails().set(videoId=video_id, media_body=media).execute()

    items = response.get("items", [])
    if items:
        return {
            "video_id": video_id,
            "thumbnail_url": items[0].get("default", {}).get("url"),
            "updated": True,
        }

    return {"video_id": video_id, "updated": True}


_THUMBNAIL_MAX_BYTES = 2 * 1024 * 1024
_THUMBNAIL_MAGIC = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/bmp": (b"BM",),
}


@mcp.tool()
def youtube_set_thumbnail_data(
    video_id: str,
    image_base64: str,
    mime_type: str = "image/jpeg",
) -> dict:
    """Set a custom thumbnail from base64 image data (hosted-safe).

    Use this on the hosted (Vercel) server, where local file paths are not
    available. The image must be JPEG, PNG, GIF or BMP and at most 2MB
    after decoding. A ``data:<mime>;base64,`` prefix is accepted.

    Args:
        video_id: YouTube video ID
        image_base64: Base64-encoded thumbnail image bytes
        mime_type: image/jpeg, image/png, image/gif or image/bmp
    """
    video_id = (video_id or "").strip()
    if not video_id:
        return {"error": "video_id must not be empty"}

    mime_type = (mime_type or "").strip().lower()
    if mime_type == "image/jpg":
        mime_type = "image/jpeg"

    data = (image_base64 or "").strip()
    data_uri = re.match(r"data:([^;,]+);base64,(.*)", data, re.IGNORECASE | re.DOTALL)
    if data_uri:
        declared = data_uri.group(1).strip().lower()
        if declared == "image/jpg":
            declared = "image/jpeg"
        # A data URI is self-describing; trust it over the argument when the
        # caller left the default in place, otherwise require agreement.
        if mime_type == "image/jpeg" and declared != mime_type:
            mime_type = declared
        elif declared != mime_type:
            return {"error": "mime_type does not match the data URI mime type"}
        data = data_uri.group(2)

    if mime_type not in _THUMBNAIL_MAGIC:
        return {
            "error": "mime_type must be one of image/jpeg, image/png, "
            "image/gif, image/bmp"
        }

    compact = re.sub(r"\s+", "", data)
    if not compact:
        return {"error": "image_base64 must not be empty"}
    # Reject oversize payloads before decoding them.
    if len(compact) > ((_THUMBNAIL_MAX_BYTES + 2) // 3) * 4:
        return {"error": "thumbnail image exceeds the 2MB limit"}
    try:
        image = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        return {"error": "image_base64 is not valid base64"}
    if not image:
        return {"error": "thumbnail image is empty"}
    if len(image) > _THUMBNAIL_MAX_BYTES:
        return {"error": "thumbnail image exceeds the 2MB limit"}
    if not any(image.startswith(magic) for magic in _THUMBNAIL_MAGIC[mime_type]):
        return {"error": f"image data does not look like {mime_type}"}

    quota.consume("thumbnail_set")
    try:
        response = AuthorizedSession(auth.credentials).post(
            "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
            params={"videoId": video_id, "uploadType": "media"},
            headers={
                "Content-Type": mime_type,
                "Content-Length": str(len(image)),
            },
            data=image,
            timeout=30,
        )
    except Exception as exc:  # never surface credentials in the error
        return {"error": f"thumbnail upload failed ({type(exc).__name__})"}

    if response.status_code != 200:
        return {
            "error": f"YouTube refused the thumbnail ({response.status_code})",
            "detail": response.text[:500],
        }

    thumbnail_url = None
    try:
        items = response.json().get("items", [])
    except ValueError:
        items = []
    if items:
        for size in ("maxres", "standard", "high", "medium", "default"):
            thumbnail_url = (items[0].get(size) or {}).get("url")
            if thumbnail_url:
                break
    return {"video_id": video_id, "thumbnail_url": thumbnail_url, "updated": True}


@mcp.tool()
def youtube_delete_video(video_id: str) -> dict:
    """Delete a video. This action is irreversible.

    Args:
        video_id: YouTube video ID to delete
    """
    quota.consume("delete")
    youtube = auth.build_youtube_service()

    youtube.videos().delete(id=video_id).execute()

    return {"video_id": video_id, "deleted": True}

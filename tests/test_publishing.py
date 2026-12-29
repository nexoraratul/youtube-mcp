"""Tests for publishing tools with mocked YouTube API."""

from unittest.mock import MagicMock, patch

import pytest


class TestUploadVideo:
    @patch("youtube_mcp.tools.publishing.MediaFileUpload")
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    @patch("os.path.exists", return_value=True)
    def test_upload_success(self, mock_exists, mock_quota, mock_auth, mock_media):
        from youtube_mcp.tools.publishing import youtube_upload_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.videos().insert().execute.return_value = {
            "id": "new123",
            "snippet": {"title": "My Video"},
            "status": {"privacyStatus": "private"},
        }

        result = youtube_upload_video(
            file_path="/tmp/video.mp4",
            title="My Video",
            description="A test",
        )
        assert result["id"] == "new123"
        assert result["url"] == "https://www.youtube.com/watch?v=new123"
        assert result["quota_cost"] == 1600
        mock_quota.consume.assert_called_once_with("video_insert")

    @patch("youtube_mcp.tools.publishing.quota")
    def test_upload_file_not_found(self, mock_quota):
        from youtube_mcp.tools.publishing import youtube_upload_video

        result = youtube_upload_video(
            file_path="/nonexistent/video.mp4",
            title="Test",
        )
        assert "error" in result
        mock_quota.consume.assert_not_called()


class TestUpdateVideo:
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    def test_update_title(self, mock_quota, mock_auth):
        from youtube_mcp.tools.publishing import youtube_update_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt

        # Mock the initial fetch
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {
                    "title": "Old Title",
                    "description": "Desc",
                    "tags": ["tag1"],
                    "categoryId": "22",
                },
                "status": {"privacyStatus": "public"},
            }]
        }

        # Mock the update
        mock_yt.videos().update().execute.return_value = {
            "id": "vid1",
            "snippet": {"title": "New Title"},
            "status": {"privacyStatus": "public"},
        }

        result = youtube_update_video(video_id="vid1", title="New Title")
        assert result["title"] == "New Title"
        assert result["updated"] is True

    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    def test_update_not_found(self, mock_quota, mock_auth):
        from youtube_mcp.tools.publishing import youtube_update_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.videos().list().execute.return_value = {"items": []}

        result = youtube_update_video(video_id="nope", title="X")
        assert "error" in result

    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")

    def test_update_schedule_on_private_video(self, mock_quota, mock_auth):
        from youtube_mcp.tools.publishing import youtube_update_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {"title": "T", "description": "D", "tags": [], "categoryId": "22"},
                "status": {"privacyStatus": "private"},
            }]
        }
        mock_yt.videos().update().execute.return_value = {
            "id": "vid1",
            "snippet": {"title": "T"},
            "status": {"privacyStatus": "private", "publishAt": "2026-05-01T16:00:00Z"},
        }

        result = youtube_update_video(video_id="vid1", publish_at="2026-05-01T16:00:00Z")
        assert result["publish_at"] == "2026-05-01T16:00:00Z"
        assert result["privacy"] == "private"

        # Verify the body sent to update() included status.publishAt
        call_kwargs = mock_yt.videos().update.call_args.kwargs
        assert call_kwargs["part"] == "snippet,status"
        assert call_kwargs["body"]["status"]["publishAt"] == "2026-05-01T16:00:00Z"
        assert call_kwargs["body"]["status"]["privacyStatus"] == "private"

    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    def test_update_made_for_kids(self, mock_quota, mock_auth):
        from youtube_mcp.tools.publishing import youtube_update_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {"title": "T", "description": "D", "tags": [], "categoryId": "22"},
                "status": {"privacyStatus": "private"},
            }]
        }
        mock_yt.videos().update().execute.return_value = {
            "id": "vid1",
            "snippet": {"title": "T"},
            "status": {"privacyStatus": "private"},
        }

        result = youtube_update_video(video_id="vid1", made_for_kids=False)
        assert result["updated"] is True

        call_kwargs = mock_yt.videos().update.call_args.kwargs
        assert call_kwargs["part"] == "snippet,status"
        assert call_kwargs["body"]["status"]["selfDeclaredMadeForKids"] is False
        assert call_kwargs["body"]["status"]["privacyStatus"] == "private"

    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    def test_update_schedule_rejects_public(self, mock_quota, mock_auth):
        from youtube_mcp.tools.publishing import youtube_update_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {"title": "T", "description": "D", "tags": [], "categoryId": "22"},
                "status": {"privacyStatus": "public"},
            }]
        }

        result = youtube_update_video(video_id="vid1", publish_at="2026-05-01T16:00:00Z")
        assert "error" in result
        mock_yt.videos().update.assert_not_called()

    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    def test_update_without_privacy_status_does_not_raise_keyerror(
        self, mock_quota, mock_auth
    ):
        """Regression: when privacy_status/publish_at/made_for_kids are all
        omitted, only part='snippet' is sent and the YouTube API response
        omits the 'status' field. The function must not raise KeyError.
        """
        from youtube_mcp.tools.publishing import youtube_update_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt

        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {
                    "title": "Old Title",
                    "description": "Desc",
                    "tags": ["tag1"],
                    "categoryId": "22",
                },
                "status": {"privacyStatus": "public"},
            }]
        }

        mock_yt.videos().update().execute.return_value = {
            "kind": "youtube#video",
            "etag": "abc",
            "id": "vid1",
            "snippet": {"title": "New Title"},
        }

        result = youtube_update_video(video_id="vid1", title="New Title")
        assert result["id"] == "vid1"
        assert result["title"] == "New Title"
        assert result["updated"] is True
        assert result.get("privacy") is None
        assert result.get("publish_at") is None


class TestSetThumbnail:
    @patch("youtube_mcp.tools.publishing.MediaFileUpload")
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    @patch("os.path.exists", return_value=True)
    def test_set_thumbnail(self, mock_exists, mock_quota, mock_auth, mock_media):
        from youtube_mcp.tools.publishing import youtube_set_thumbnail

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.thumbnails().set().execute.return_value = {
            "items": [{"default": {"url": "https://i.ytimg.com/thumb.jpg"}}]
        }

        result = youtube_set_thumbnail("vid1", "/tmp/thumb.jpg")
        assert result["updated"] is True
        mock_quota.consume.assert_called_once_with("thumbnail_set")


class TestDeleteVideo:
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.quota")
    def test_delete(self, mock_quota, mock_auth):
        from youtube_mcp.tools.publishing import youtube_delete_video

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt

        result = youtube_delete_video("vid1")
        assert result["deleted"] is True
        mock_quota.consume.assert_called_once_with("delete")


class TestCreateUploadSession:
    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_returns_upload_url_for_private_video(self, session, mock_auth, mock_quota):
        from youtube_mcp.tools.publishing import youtube_create_upload_session

        post = session.return_value.post
        post.return_value = MagicMock(status_code=200, headers={"Location": "https://up.test/x"})
        result = youtube_create_upload_session("Title", 123)
        assert result["upload_url"] == "https://up.test/x"
        sent = post.call_args.kwargs
        assert sent["json"]["status"]["privacyStatus"] == "private"
        assert sent["headers"]["X-Upload-Content-Length"] == "123"

    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_reports_refusal(self, session, mock_auth, mock_quota):
        from youtube_mcp.tools.publishing import youtube_create_upload_session

        session.return_value.post.return_value = MagicMock(
            status_code=403, headers={}, text="quotaExceeded"
        )
        assert "quotaExceeded" in youtube_create_upload_session("Title", 123)["detail"]


class TestSetThumbnailData:
    JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32

    def _b64(self, raw):
        import base64

        return base64.b64encode(raw).decode()

    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_success_posts_raw_bytes(self, session, mock_auth, mock_quota):
        from youtube_mcp.tools.publishing import youtube_set_thumbnail_data

        post = session.return_value.post
        post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "items": [
                    {
                        "default": {"url": "https://i.ytimg.com/default.jpg"},
                        "high": {"url": "https://i.ytimg.com/high.jpg"},
                    }
                ]
            },
        )
        result = youtube_set_thumbnail_data(
            "vid1", self._b64(self.JPEG), "image/jpeg"
        )
        assert result == {
            "video_id": "vid1",
            "thumbnail_url": "https://i.ytimg.com/high.jpg",
            "updated": True,
        }
        mock_quota.consume.assert_called_once_with("thumbnail_set")
        session.assert_called_once_with(mock_auth.credentials)
        args, kwargs = post.call_args
        assert args == (
            "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
        )
        assert kwargs["params"] == {"videoId": "vid1", "uploadType": "media"}
        assert kwargs["headers"] == {
            "Content-Type": "image/jpeg",
            "Content-Length": str(len(self.JPEG)),
        }
        assert kwargs["data"] == self.JPEG
        assert kwargs["timeout"] == 30

    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_invalid_base64_rejected_without_quota_or_api(self, session, mock_quota):
        from youtube_mcp.tools.publishing import youtube_set_thumbnail_data

        result = youtube_set_thumbnail_data("vid1", "not!!base64", "image/jpeg")
        assert "error" in result
        mock_quota.consume.assert_not_called()
        session.assert_not_called()

    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_wrong_mime_rejected_without_quota_or_api(self, session, mock_quota):
        from youtube_mcp.tools.publishing import youtube_set_thumbnail_data

        result = youtube_set_thumbnail_data(
            "vid1", self._b64(self.JPEG), "image/webp"
        )
        assert "error" in result
        mock_quota.consume.assert_not_called()
        session.assert_not_called()

    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_mismatched_magic_rejected_without_quota_or_api(
        self, session, mock_quota
    ):
        from youtube_mcp.tools.publishing import youtube_set_thumbnail_data

        result = youtube_set_thumbnail_data(
            "vid1", self._b64(b"plain text, not an image"), "image/png"
        )
        assert "error" in result
        mock_quota.consume.assert_not_called()
        session.assert_not_called()

    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_oversize_rejected_without_quota_or_api(self, session, mock_quota):
        from youtube_mcp.tools.publishing import youtube_set_thumbnail_data

        big = b"\xff\xd8\xff" + b"\x00" * (2 * 1024 * 1024)
        result = youtube_set_thumbnail_data("vid1", self._b64(big), "image/jpeg")
        assert "2MB" in result["error"]
        mock_quota.consume.assert_not_called()
        session.assert_not_called()

    @patch("youtube_mcp.tools.publishing.quota")
    @patch("youtube_mcp.tools.publishing.auth")
    @patch("youtube_mcp.tools.publishing.AuthorizedSession")
    def test_data_uri_prefix_accepted(self, session, mock_auth, mock_quota):
        from youtube_mcp.tools.publishing import youtube_set_thumbnail_data

        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        session.return_value.post.return_value = MagicMock(
            status_code=200, json=lambda: {"items": []}
        )
        result = youtube_set_thumbnail_data(
            "vid1", f"data:image/png;base64,{self._b64(png)}"
        )
        assert result["updated"] is True
        sent = session.return_value.post.call_args.kwargs
        assert sent["headers"]["Content-Type"] == "image/png"
        assert sent["data"] == png

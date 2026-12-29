"""Tests for channel customization tools with mocked YouTube API."""

import base64
from unittest.mock import MagicMock, call, patch

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _mock_channel(mock_yt, branding=None, channel_id="UCmine"):
    mock_yt.channels().list().execute.return_value = {
        "items": [{"id": channel_id, "brandingSettings": branding or {}}]
    }


class TestUpdateChannelBranding:
    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_merges_and_preserves_existing(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_update_channel_branding

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        _mock_channel(
            mock_yt,
            branding={
                "channel": {"title": "News", "keywords": "old", "country": "BD"},
                "image": {"bannerExternalUrl": "https://example.com/banner"},
            },
        )
        mock_yt.channels().update().execute.return_value = {
            "id": "UCmine",
            "brandingSettings": {"channel": {"description": "About us"}},
        }

        result = youtube_update_channel_branding(
            description="About us",
            keywords=["breaking news", "cuba"],
            country="us",
            default_language="en",
        )

        assert result["updated"] is True
        assert result["channel_id"] == "UCmine"
        body = mock_yt.channels().update.call_args.kwargs["body"]
        assert body["id"] == "UCmine"
        channel = body["brandingSettings"]["channel"]
        assert channel["description"] == "About us"
        assert channel["keywords"] == '"breaking news" cuba'
        assert channel["country"] == "US"
        assert channel["defaultLanguage"] == "en"
        # Untouched fields survive the merge.
        assert channel["title"] == "News"
        assert body["brandingSettings"]["image"]["bannerExternalUrl"].endswith("/banner")
        # Own channel resolved via mine=True.
        assert mock_yt.channels().list.call_args.kwargs["mine"] is True
        assert mock_quota.consume.call_args_list == [call("list"), call("update")]

    @patch("youtube_mcp.tools.customization.quota")
    def test_no_fields_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_update_channel_branding

        assert "error" in youtube_update_channel_branding()
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.quota")
    def test_bad_country_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_update_channel_branding

        assert "error" in youtube_update_channel_branding(country="USA")
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_channel_not_found(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_update_channel_branding

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.channels().list().execute.return_value = {"items": []}

        result = youtube_update_channel_branding(description="x", channel_id="UCnope")
        assert "error" in result
        mock_yt.channels().update.assert_not_called()


class TestSetChannelBannerData:
    @patch("youtube_mcp.tools.customization.MediaInMemoryUpload")
    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_uploads_then_updates_branding(self, mock_quota, mock_auth, mock_media):
        from youtube_mcp.tools.customization import youtube_set_channel_banner_data

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        _mock_channel(mock_yt, branding={"channel": {"description": "keep me"}})
        mock_yt.channelBanners().insert().execute.return_value = {
            "url": "https://example.com/new-banner"
        }
        mock_yt.channels().update().execute.return_value = {
            "id": "UCmine",
            "brandingSettings": {},
        }

        result = youtube_set_channel_banner_data(_b64(JPEG), "image/jpeg")

        assert result["updated"] is True
        assert result["banner_url"] == "https://example.com/new-banner"
        mock_media.assert_called_once_with(JPEG, mimetype="image/jpeg")
        body = mock_yt.channels().update.call_args.kwargs["body"]
        assert body["brandingSettings"]["image"]["bannerExternalUrl"].endswith("new-banner")
        assert body["brandingSettings"]["channel"]["description"] == "keep me"

    @patch("youtube_mcp.tools.customization.quota")
    def test_wrong_mime_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_channel_banner_data

        assert "error" in youtube_set_channel_banner_data(_b64(PNG), "image/gif")
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.quota")
    def test_mismatched_magic_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_channel_banner_data

        assert "error" in youtube_set_channel_banner_data(_b64(PNG), "image/jpeg")
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.quota")
    def test_oversize_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_channel_banner_data

        big = b"\xff\xd8\xff" + b"\x00" * (6 * 1024 * 1024)
        assert "error" in youtube_set_channel_banner_data(_b64(big), "image/jpeg")
        mock_quota.consume.assert_not_called()


class TestSetWatermarkData:
    @patch("youtube_mcp.tools.customization.MediaInMemoryUpload")
    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_sets_watermark_with_timing(self, mock_quota, mock_auth, mock_media):
        from youtube_mcp.tools.customization import youtube_set_watermark_data

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        _mock_channel(mock_yt)

        result = youtube_set_watermark_data(
            _b64(PNG), "image/png", offset_ms=5000, duration_ms=15000
        )

        assert result["updated"] is True
        assert result["channel_id"] == "UCmine"
        kwargs = mock_yt.watermarks().set.call_args.kwargs
        assert kwargs["channelId"] == "UCmine"
        assert kwargs["body"] == {
            "timing": {"type": "offsetFromStart", "offsetMs": 5000, "durationMs": 15000}
        }
        mock_media.assert_called_once_with(PNG, mimetype="image/png")

    @patch("youtube_mcp.tools.customization.quota")
    def test_bad_timing_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_watermark_data

        assert "error" in youtube_set_watermark_data(_b64(PNG), timing_type="middle")
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.quota")
    def test_jpeg_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_watermark_data

        assert "error" in youtube_set_watermark_data(_b64(JPEG), "image/jpeg")
        mock_quota.consume.assert_not_called()


class TestChannelSections:
    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_list_sections_sorted_by_position(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_list_channel_sections

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.channelSections().list().execute.return_value = {
            "items": [
                {
                    "id": "sec2",
                    "snippet": {"type": "recentUploads", "position": 1},
                    "contentDetails": {},
                },
                {
                    "id": "sec1",
                    "snippet": {
                        "type": "singlePlaylist",
                        "style": "horizontalRow",
                        "title": "Top stories",
                        "position": 0,
                    },
                    "contentDetails": {"playlists": ["PL1"]},
                },
            ]
        }

        result = youtube_list_channel_sections()

        assert result["total"] == 2
        assert [s["id"] for s in result["sections"]] == ["sec1", "sec2"]
        assert result["sections"][0]["playlists"] == ["PL1"]
        assert mock_yt.channelSections().list.call_args.kwargs["mine"] is True

    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_create_single_playlist_section(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_create_channel_section

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        _mock_channel(mock_yt)
        mock_yt.channelSections().insert().execute.return_value = {
            "id": "sec9",
            "snippet": {"type": "singlePlaylist", "channelId": "UCmine"},
            "contentDetails": {"playlists": ["PL1"]},
        }

        result = youtube_create_channel_section(
            "singlePlaylist", title="Top stories", playlist_ids=["PL1"]
        )

        assert result["created"] is True
        body = mock_yt.channelSections().insert.call_args.kwargs["body"]
        assert body["snippet"]["channelId"] == "UCmine"
        assert body["contentDetails"] == {"playlists": ["PL1"]}

    @patch("youtube_mcp.tools.customization.quota")
    def test_create_validation_errors_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_create_channel_section

        assert "error" in youtube_create_channel_section("bogusType")
        assert "error" in youtube_create_channel_section("singlePlaylist")
        assert "error" in youtube_create_channel_section(
            "singlePlaylist", playlist_ids=["PL1", "PL2"]
        )
        assert "error" in youtube_create_channel_section(
            "multiplePlaylists", playlist_ids=["PL1"]
        )  # title required
        assert "error" in youtube_create_channel_section("multipleChannels", title="x")
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_update_section_preserves_fields(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_update_channel_section

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.channelSections().list().execute.return_value = {
            "items": [
                {
                    "id": "sec1",
                    "snippet": {
                        "type": "multiplePlaylists",
                        "style": "horizontalRow",
                        "title": "Old",
                        "channelId": "UCmine",
                    },
                    "contentDetails": {"playlists": ["PL1"]},
                }
            ]
        }
        mock_yt.channelSections().update().execute.return_value = {
            "id": "sec1",
            "snippet": {"type": "multiplePlaylists", "title": "New"},
            "contentDetails": {"playlists": ["PL1", "PL2"]},
        }

        result = youtube_update_channel_section(
            "sec1", title="New", playlist_ids=["PL1", "PL2"]
        )

        assert result["updated"] is True
        body = mock_yt.channelSections().update.call_args.kwargs["body"]
        assert body["snippet"]["style"] == "horizontalRow"  # preserved
        assert body["snippet"]["title"] == "New"
        assert body["contentDetails"]["playlists"] == ["PL1", "PL2"]

    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_update_section_not_found(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_update_channel_section

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.channelSections().list().execute.return_value = {"items": []}

        assert "error" in youtube_update_channel_section("nope", title="x")
        mock_yt.channelSections().update.assert_not_called()


class TestSetProfilePicture:
    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_never_writes_and_returns_studio_steps(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_set_profile_picture

        result = youtube_set_profile_picture(_b64(PNG), "image/png", channel_id="UCmine")

        assert result["supported"] is False
        assert result["updated"] is False
        assert "no profile picture endpoint" in result["reason"]
        assert result["studio_url"] == "https://studio.youtube.com/"
        assert any("Customization" in s for s in result["steps"])
        assert any("Branding" in s for s in result["steps"])
        assert any("Publish" in s for s in result["steps"])
        assert "800x800" in result["image_requirements"]
        assert result["image_valid"] is True
        assert result["image_size_bytes"] == len(PNG)
        assert result["channel_id"] == "UCmine"
        # No API service built, no quota spent: nothing was written.
        mock_auth.build_youtube_service.assert_not_called()
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.quota")
    def test_without_image_still_guidance(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_profile_picture

        result = youtube_set_profile_picture()
        assert result["supported"] is False
        assert "image_valid" not in result
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.quota")
    def test_invalid_image_rejected(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_profile_picture

        result = youtube_set_profile_picture(_b64(PNG), "image/jpeg")
        assert result["supported"] is False
        assert result["image_valid"] is False
        assert "error" in result
        mock_quota.consume.assert_not_called()

    @patch("youtube_mcp.tools.customization.quota")
    def test_oversize_image_rejected(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_profile_picture

        big = b"\xff\xd8\xff" + b"\x00" * (2 * 1024 * 1024)
        result = youtube_set_profile_picture(_b64(big), "image/jpeg")
        assert result["image_valid"] is False
        assert "error" in result
        mock_quota.consume.assert_not_called()


class TestSetMadeForKids:
    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_sets_not_for_kids_on_own_channel(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_set_made_for_kids

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        _mock_channel(mock_yt)
        mock_yt.channels().update().execute.return_value = {
            "id": "UCmine",
            "status": {"selfDeclaredMadeForKids": False},
        }

        result = youtube_set_made_for_kids(False)

        assert result == {
            "channel_id": "UCmine",
            "made_for_kids": False,
            "updated": True,
        }
        kwargs = mock_yt.channels().update.call_args.kwargs
        assert kwargs["part"] == "status"
        assert kwargs["body"] == {
            "id": "UCmine",
            "status": {"selfDeclaredMadeForKids": False},
        }
        assert mock_quota.consume.call_args_list == [call("list"), call("update")]

    @patch("youtube_mcp.tools.customization.auth")
    @patch("youtube_mcp.tools.customization.quota")
    def test_explicit_channel_skips_lookup(self, mock_quota, mock_auth):
        from youtube_mcp.tools.customization import youtube_set_made_for_kids

        mock_yt = MagicMock()
        mock_auth.build_youtube_service.return_value = mock_yt
        mock_yt.channels().update().execute.return_value = {
            "id": "UCother",
            "status": {"selfDeclaredMadeForKids": True},
        }

        result = youtube_set_made_for_kids(True, channel_id="UCother")

        assert result["made_for_kids"] is True
        mock_yt.channels().list.assert_not_called()
        assert mock_quota.consume.call_args_list == [call("update")]

    @patch("youtube_mcp.tools.customization.quota")
    def test_non_bool_rejected_without_quota(self, mock_quota):
        from youtube_mcp.tools.customization import youtube_set_made_for_kids

        assert "error" in youtube_set_made_for_kids("false")
        mock_quota.consume.assert_not_called()

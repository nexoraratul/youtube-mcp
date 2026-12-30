<div align="center">

# ▶️ YouTube MCP

### Give any AI agent full control of your YouTube channels

**Upload videos, set thumbnails, read analytics, manage playlists and comments, customize your channel — straight from your AI agent.**

One deployment. Multiple channels (including Brand Accounts). Works with **any AI agent or client that supports the [Model Context Protocol](https://modelcontextprotocol.io/)**.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/Model%20Context%20Protocol-compatible-8A2BE2.svg)](https://modelcontextprotocol.io/)
[![Deploy on Vercel](https://img.shields.io/badge/Deploy-Vercel-black.svg?logo=vercel)](https://vercel.com/new/clone?repository-url=https://github.com/nexoraratul/youtube-mcp)
[![Open Source](https://img.shields.io/badge/Open%20Source-100%25-brightgreen.svg)](#license)
[![Product Hunt](https://img.shields.io/badge/Product%20Hunt-YouTube%20MCP-da552f.svg?logo=producthunt&logoColor=white)](https://www.producthunt.com/posts/youtube-mcp-2)

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https://github.com/nexoraratul/youtube-mcp)

</div>

---

## ✨ Why YouTube MCP?

Most YouTube MCP servers only scrape transcripts or run a basic search. **YouTube MCP** is a complete, self-hostable control plane for your channels:

| | |
|---|---|
| 🚀 **Deploy in minutes** | One click to Vercel. No servers to manage, no Docker, no database to run. |
| 👥 **Multi-channel** | Connect **multiple channels** to one deployment — personal channels and **Brand Accounts** alike. |
| 🔑 **One-step sign-in** | Users sign in with Google, pick their channel/Brand Account in the same flow, and create an API key. No tokens to share, ever. |
| 🤖 **Any MCP client** | Claude, Cursor, Windsurf, or any agent framework that speaks MCP over HTTP or stdio. |
| 📤 **Real publishing** | Resumable upload sessions, thumbnails from raw image data, metadata edits, deletes. |
| 📊 **Deep analytics** | Watch time, retention, traffic sources, demographics, geography, revenue — the full Analytics API. |
| 🎨 **Channel customization** | Branding, banner, watermark, and channel sections via API. |
| ♾️ **No artificial limits** | This server adds **no rate limiting of its own**. (YouTube's own API quota still applies — see [FAQ](#faq).) |
| 🔓 **Fully open source** | MIT licensed. Fork it, self-host it, build on it. |

## 🧰 What can your agent do?

- **Publish**: *"Upload this video as unlisted, set this thumbnail, then add it to my Shorts playlist."*
- **Analyze**: *"Which videos drove the most watch time last month? Where does traffic come from?"*
- **Manage**: *"Reply to the top comment, update the description, and create a new playlist section."*
- **Research**: *"What are people searching for around 'AI video tools'? What's trending in Tech?"*
- **Report**: *"Schedule a daily channel report and download yesterday's CSV."*

## ✅ Deployment requirements

Before you deploy, make sure you have everything below — nothing else is needed:

- [ ] A **Vercel account** (the free tier works).
- [ ] A **private Blob store** attached to the Vercel project (Storage → Create → Blob, private access). Attaching it sets `BLOB_READ_WRITE_TOKEN` automatically.
- [ ] Environment variables set in Vercel (details in Quick Start step 2): `CONNECT_SECRET` (random, **32+ characters**), `MCP_ACCESS_TOKEN` (random, **24+ characters**, owner only — never share it), `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` (obtained from the `/setup` page after first deploy). Optional: `YOUTUBE_API_KEY`, `PUBLIC_HOSTS`. Redeploy after changing any variable.
- [ ] A **Google Cloud project** with **YouTube Data API v3**, **YouTube Analytics API**, and **YouTube Reporting API** enabled.
- [ ] An **OAuth consent screen** set to **External**. While it stays in *Testing* mode, add every channel owner's Google account as a **test user**, or sign-in will be refused.
- [ ] An OAuth client of type **Web application** with this authorized redirect URI: `https://<your-domain>/oauth/callback`
- [ ] For a **Brand Account** channel: the Google account signing in must be an **Owner or Manager** in [Brand Account settings](https://myaccount.google.com/brandaccounts) — a YouTube Studio Permissions invite alone will not appear in Google's chooser.
- [ ] **Quota** (per Google project, reset at midnight Pacific Time): 100 video uploads/day and 100 searches/day in their own buckets, plus 10,000 units/day for all other endpoints.

## 🚀 Quick Start (Vercel)

### 1. Deploy

Click **Deploy with Vercel** above (or fork this repo and import it into Vercel). Then, in your Vercel project:

- Add a **private Blob store** (Storage → Create → Blob, private access). It stores each user's encrypted channel connections and API-key hashes.

### 2. Set environment variables

| Variable | Required | Description |
|---|:---:|---|
| `CONNECT_SECRET` | ✅ | Encryption key for stored connections. Any random string, **32+ characters**. Rotating it disconnects everyone. |
| `MCP_ACCESS_TOKEN` | ✅ | Owner-only master token (**24+ characters**). Never share it with users — they get their own API keys. |
| `GOOGLE_CLIENT_ID` | ✅ | OAuth client ID from Google Cloud (Web application type). |
| `GOOGLE_CLIENT_SECRET` | ✅ | OAuth client secret from Google Cloud. |
| `GOOGLE_REFRESH_TOKEN` | ✅ | Owner channel refresh token, obtained from the `/setup` page after first deploy (step 4). |
| `BLOB_READ_WRITE_TOKEN` | ✅ | Set automatically when you attach the Blob store. |
| `YOUTUBE_API_KEY` | — | Optional. Enables API-key-only public reads (search, trending). |
| `PUBLIC_HOSTS` | — | Optional. Comma-separated extra hostnames if you serve from multiple domains (primary first). |

> Redeploy after changing any environment variable.

### 3. Google Cloud setup

1. Create a project in [Google Cloud Console](https://console.cloud.google.com/).
2. Enable **YouTube Data API v3**, **YouTube Analytics API**, and **YouTube Reporting API**.
3. Configure the **OAuth consent screen** (External). While it is in *Testing* mode, add each channel owner's Google account as a **test user**.
4. Create an **OAuth client ID** of type **Web application** and add this authorized redirect URI:

   ```
   https://<your-project>.vercel.app/oauth/callback
   ```

5. Copy the client ID/secret into the Vercel environment variables above.

### 4. Owner setup (one time)

Open `https://<your-project>.vercel.app/setup`, enter your `MCP_ACCESS_TOKEN`, and sign in with the owner's Google account (pick the channel/Brand Account in Google's chooser). Copy the resulting refresh token into `GOOGLE_REFRESH_TOKEN` in Vercel and redeploy.

That's it — your MCP endpoint is live at:

```
https://<your-project>.vercel.app/mcp
```

## 👤 How users connect (no tokens to share)

Anyone you invite connects **their own** channel in under a minute — they never see your `MCP_ACCESS_TOKEN`:

1. Open your deployment's home page: `https://<your-project>.vercel.app/`
2. Click **Sign in with Google + connect channel**.
3. In Google's account chooser, select the **channel / Brand Account** (not the personal account) and approve all permission boxes.
4. The channel is connected instantly. Click **Create API key** and copy it (shown once; only its hash is stored).
5. Give your AI agent the **MCP link + API key** — it can now access that channel.

Each API key reaches **only the channels connected under the account that created it**, and any key can be revoked instantly from the home page. Connect as many channels as you like — one deployment can serve your whole team, your clients, or all 4–5 of your own channels.

## 🤖 Connect your agent

### Remote (HTTP) — any MCP client

Point your client at your deployment and send the API key as a Bearer token:

```json
{
  "mcpServers": {
    "youtube": {
      "url": "https://<your-project>.vercel.app/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_API_KEY>"
      }
    }
  }
}
```

Clients with built-in OAuth connector support (for example Claude's custom connectors) can instead just use the `/mcp` URL and sign in through the browser flow — no API key needed.

### Local (stdio)

```bash
git clone https://github.com/nexoraratul/youtube-mcp.git
cd youtube-mcp
uv sync
uv run youtube-mcp
```

Then register it in your MCP client as a stdio server running `uv run youtube-mcp`, and call `youtube_auth` once to sign in locally.

## 🛠️ Tools (55)

### Channel & videos
| Tool | Description |
|---|---|
| `youtube_get_channel` | Channel info (yours or by ID/handle) |
| `youtube_list_videos` | List a channel's videos |
| `youtube_get_video` | Full details for one video |

### Publishing
| Tool | Description |
|---|---|
| `youtube_create_upload_session` | Start a resumable upload (hosted-friendly: returns a one-time upload URL) |
| `youtube_upload_video` | Upload a local file (local/stdio mode) |
| `youtube_update_video` | Edit title, description, tags, privacy, category |
| `youtube_set_thumbnail_data` | Set thumbnail from base64 image data (JPEG/PNG/GIF/BMP, ≤ 2 MB) |
| `youtube_set_thumbnail` | Set thumbnail from a local file (local/stdio mode) |
| `youtube_delete_video` | Delete a video |

### Channel customization
| Tool | Description |
|---|---|
| `youtube_update_channel_branding` | About/description, keywords, country, language, trailer, featured channels |
| `youtube_set_channel_banner_data` | Upload a channel banner from image data |
| `youtube_set_watermark_data` | Set the video watermark from image data |
| `youtube_list_channel_sections` | List homepage sections |
| `youtube_create_channel_section` | Create a homepage section |
| `youtube_update_channel_section` | Update a homepage section |
| `youtube_set_made_for_kids` | Set channel made-for-kids declaration (e.g. Not for Kids) |
| `youtube_set_profile_picture` | Profile-picture guidance — the API has no DP endpoint, returns exact Studio steps |

### Playlists
| Tool | Description |
|---|---|
| `youtube_list_playlists` · `youtube_create_playlist` · `youtube_update_playlist` · `youtube_delete_playlist` | Playlist management |
| `youtube_add_to_playlist` · `youtube_remove_from_playlist` | Playlist items |

### Comments
| Tool | Description |
|---|---|
| `youtube_list_comments` · `youtube_post_comment` · `youtube_reply_to_comment` · `youtube_delete_comment` | Read, post, reply, delete |

### Analytics (13 tools)
`youtube_analytics_overview` · `youtube_analytics_top_videos` · `youtube_analytics_top_shorts` · `youtube_analytics_video_detail` · `youtube_analytics_traffic_sources` · `youtube_analytics_demographics` · `youtube_analytics_geography` · `youtube_analytics_daily` · `youtube_analytics_day_of_week` · `youtube_analytics_content_type_breakdown` · `youtube_analytics_revenue` · `youtube_analytics_revenue_by_video` · `youtube_analytics_retention`

### Search, SEO & transcripts
| Tool | Description |
|---|---|
| `youtube_search` · `youtube_search_suggestions` · `youtube_trending` · `youtube_get_categories` | Discovery and keyword research |
| `youtube_list_captions` · `youtube_get_transcript` | Captions and transcripts |

### Reporting (bulk CSV)
`youtube_reporting_list_types` · `youtube_reporting_create_job` · `youtube_reporting_list_jobs` · `youtube_reporting_list_reports` · `youtube_reporting_download`

### Auth & quota
`youtube_auth` (local sign-in) · `youtube_auth_status` (auth + quota usage)

> In hosted (Vercel) mode, the three local-only tools (`youtube_auth`, `youtube_upload_video`, `youtube_set_thumbnail`) are replaced by the web sign-in flow, `youtube_create_upload_session`, and `youtube_set_thumbnail_data`.

## 🏗️ Architecture

```
AI agent / MCP client
        │  MCP over HTTP (Bearer API key or OAuth)  ·  or stdio locally
        ▼
┌─────────────────────────────────────────────────────────┐
│  YouTube MCP  (FastMCP + Starlette, Python 3.11+)       │
│                                                         │
│  /            sign-in + channel connect + API keys      │
│  /mcp         MCP endpoint (55 tools)                   │
│  /setup       owner-only refresh-token setup            │
│  /oauth/...   Google OAuth callbacks                    │
│                                                         │
│  Connections & key hashes: encrypted in Vercel Blob     │
└─────────────────────────────────────────────────────────┘
        │
        ▼
YouTube Data API v3 · Analytics API · Reporting API
```

- **Per-user isolation**: every user's channels and API keys live in their own encrypted document; a key can only reach its owner's channels.
- **Security**: API keys are stored as SHA-256 hashes, shown once, revocable instantly. Channel refresh tokens are stored encrypted. The owner master token is never exposed to users.
- **No artificial rate limits**: the server does not throttle you. The only ceiling is your Google project's YouTube API quota.

## 💻 Local development

```bash
git clone https://github.com/nexoraratul/youtube-mcp.git
cd youtube-mcp
uv sync --extra dev
uv run pytest        # full test suite
uv run ruff check .  # lint
```

## ❓ FAQ

**Is it really free / open source?**
Yes — MIT licensed, self-hosted on your own Vercel + Google Cloud accounts. No paid tiers, no telemetry, no lock-in.

**Are there rate limits?**
This server adds no rate limiting of its own. YouTube's granular API quota still applies per Google project (default: 100 `videos.insert` upload calls/day and 100 `search.list` calls/day in their own buckets, plus 10,000 units/day for all other endpoints combined; resets at midnight Pacific Time). Request a quota increase from Google if you outgrow it.

**Why does access expire after ~7 days?**
If your Google OAuth app is in *Testing* mode, Google expires refresh tokens after about 7 days. Reconnect from the home page, or publish/verify your OAuth app for long-lived tokens.

**My Brand Account doesn't appear in Google's chooser.**
The Google account you sign in with must be an **Owner or Manager** of the Brand Account at [myaccount.google.com/brandaccounts](https://myaccount.google.com/brandaccounts). A YouTube Studio *Permissions* invite alone does not appear in OAuth — this is a Google limitation, not a server one.

**Can one deployment serve multiple people/channels?**
Yes. Every user signs in with their own Google account, connects their own channel(s), and creates their own API key. Keys are isolated per user.

**Can it change my profile picture, channel name, or handle?**
No — the YouTube Data API has no profile-picture endpoint, and channel name/handle aren't writable either. `youtube_set_profile_picture` validates your image and returns the exact YouTube Studio steps (Customization → Branding → Picture → Upload → Done → Publish); it never fakes a change. Everything else (banner, watermark, about, keywords, sections, made-for-kids…) is covered via API.

**Which AI agents work with it?**
Any client that supports MCP — over HTTP with a Bearer API key, via OAuth connectors, or locally over stdio.

## 🔍 Listed on

- **[Product Hunt](https://www.producthunt.com/posts/youtube-mcp-2)** — launched 30 December 2026; feedback welcome.
- **[Official MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.nexoraratul/youtube-mcp)** — `io.github.nexoraratul/youtube-mcp`.
- **[Glama MCP directory](https://glama.ai/mcp/servers/nexoraratul/youtube-mcp)** — browse its tools, check its quality score, and test the server online using the [MCP Inspector](https://glama.ai/mcp/inspector).

## 🤝 Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). For security reports, see [SECURITY.md](SECURITY.md).

## 📄 License

[MIT](LICENSE) — free to use, modify, and distribute.

## 🙏 Credits

Built by **Ratul Ahamed ([Nexodev](https://github.com/nexoraratul))**, based on the open-source [youtube-mcp-server](https://github.com/insafuddin54/youtube-mcp-server) (MIT), with multi-channel hosting, one-step Brand Account sign-in, per-user API keys, hosted thumbnails, and channel-customization tools added on top.

<div align="center">

**If this saved you time, drop a ⭐ — it helps other creators find it.**

</div>


[![nexoraratul/youtube-mcp MCP server](https://glama.ai/mcp/servers/nexoraratul/youtube-mcp/badges/score.svg)](https://glama.ai/mcp/servers/nexoraratul/youtube-mcp)

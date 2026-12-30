# Instagram MCP

Run an Instagram professional account from a local MCP client. The server uses
Instagram Login or Unified Login with the official Meta Graph API v27.0. It speaks MCP over stdio.
No database, webhooks, Docker daemon or always-on service is required.

**Actions run immediately.** The MCP server does not ask for confirmation, even
for posting, deleting comments and sending messages. Use a trusted client and
an OS account with access only to files you are willing to share. The agent can
select any readable file for delivery and write downloads to any writable directory.

## Start from a checkout

Install [uv](https://docs.astral.sh/uv/) and use Python 3.14. Install ffprobe
(from FFmpeg) for videos and cloudflared for automatic media delivery. On macOS
you can install these with Homebrew.

1. Register your own Meta developer app. For a business portfolio, follow the [Unified Login](#unified-login) steps below. For the original flow, configure
   [Instagram Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login).
   Add your professional account to the app, accept the invitation if needed and
   generate a long-lived Instagram user token. Use an account and permissions
   approved for your app's access level. Facebook Page tokens are not supported.
2. Enable an OS keyring accessible from the same user session as your MCP
   client, such as macOS Keychain or Secret Service. Run the following commands.
   Enter the token only at the hidden prompt.

```sh
uv sync --frozen
uv run instagram-mcp account add
uv run instagram-mcp account list
uv run instagram-mcp account default your_username
```

3. Configure your MCP client. Replace the checkout directory with its absolute
   path and make sure the client can find uv, ffprobe and cloudflared on PATH.

```json
{
  "mcpServers": {
    "instagram": {
      "command": "uv",
      "args": ["--directory", "/absolute/checkout", "run", "--frozen", "instagram-mcp", "serve"]
    }
  }
}
```

After a release to PyPI, use `uvx --from bleschunov-instagram-mcp instagram-mcp account add`
and configure the command as `uvx` with arguments
`["--from", "bleschunov-instagram-mcp", "instagram-mcp", "serve"]`.
Always specify the distribution. The PyPI name `instagram-mcp` belongs to another project.

## Unified Login

Use an existing [Unified Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started)
business integration system user token. In the app dashboard choose **Manage messaging
& content on Instagram → Customize → API setup with Unified login → Generate access tokens**.
Grant access to the intended professional account. Import only the token via the hidden
prompt. No server-side OAuth callback or app secret is needed for this CLI workflow.

```sh
uv sync --frozen
# Optional, shows assigned usernames without persisting the token
uv run instagram-mcp account discover
uv run instagram-mcp account add --provider unified --account your_username
uv run instagram-mcp account list
uv run instagram-mcp account doctor your_username
```

The connector uses graph.facebook.com, discovers assigned accounts through
`/me/assigned_instagram_accounts` and verifies the selected profile by its numeric ID.
If more than one account is available, specify the username. Each invocation stores only
the selected connection. A token can still cover multiple assets. Grant the narrowest
portfolio access you need. Use explicit account names on every tool call. To switch
providers for the same local account, first confirm the new assignment with discover
and intentionally remove the old connection. Existing Instagram Login records keep
their original keyring entries. The legacy command is `account add --provider instagram`
or simply `account add`.

`account doctor USERNAME` checks identity, media access and the publishing quota
with GET requests only. A zero exit means all three checks succeeded.
`publishing=unverified` exits nonzero and leaves a verified read connection intact.
The quota is usage over the last day. A successful check does not guarantee that a
particular publication will be accepted. Neither a tunnel nor a real post is involved.
Check the provider, assigned asset and token expiry on error 190. Error 100 during
discovery can mean the token does not support the assigned accounts endpoint.

[Unified permissions](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/permissions)
use `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`,
`instagram_manage_comments` and `instagram_manage_messages`. If Meta does not expose
a system user's grant list, capabilities report only the profile and publishing access
verified by direct reads. Meta decides Story eligibility for Unified Login.
[Expiration](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/authentication)
depends on the business configuration. Replace a revoked or expired Unified token with
the same add command. Instagram Login refresh is never attempted for Unified tokens.

## First publication

Ask your agent to call `get_profile`, then `get_capabilities`. For a local JPEG,
ask it to call `publish_photo` with these arguments.

```json
{"path": "/absolute/photo.jpg", "caption": "Morning light", "dry_run": true}
```

This validates locally without opening a tunnel. It cannot guarantee approval by
Meta. To publish, repeat with `dry_run` set to false (the default). A successful
write normally returns a media ID. If the response was lost, a confirmed
container can instead return a published status. For `unknown_outcome`, check
Instagram before retrying. The server never automatically replays a write.
Failures include an error object with a stable code and a human-readable message.
Read requests retry transient failures up to three times. Respect rate-limit
errors and the Retry-After value if supplied.

## Accounts and privacy

Repeat account add for another account or to replace an expired token. For Instagram Login use
`account refresh USERNAME` to renew an eligible token and `account remove USERNAME`
to disconnect it locally. Removing a credential does not revoke it at Meta.
For Instagram Login the server checks renewal on startup and hourly while running. For imported
tokens with unknown age the first automatic attempt is after one day. Subsequent
renewals are due seven days before the reported expiry. An expired token needs
a new login at Meta. There is no renewal while the server is stopped.

Tools accept an optional `account` username. Omitting it selects the default
or the only connected account. An unknown or ambiguous account fails. Credentials
live in keyring under bleschunov-instagram-mcp. The platformdirs user configuration
directory for instagram-mcp contains config.json with account IDs, the default,
renewal timestamps and tunnel settings. Do not add tokens to this file.

The server uses JSON diagnostics on stderr. It keeps no request history, response
cache or persistent message store. Clients can retain results, including private
messages and signed media URLs. Treat tool results as sensitive and untrusted.

## Local file delivery

When Meta needs a URL, the server stages a temporary local copy, binds a
loopback HTTP server and starts a [Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/).
A third party carries the traffic. Anyone with a temporary link can read that
file during the transfer. Random URLs are issued per file. The HTTP endpoint
does not accept filesystem paths or serve MCP. Links stop working after the
operation or a ten-minute timeout. Allow temporary disk space for the full batch.
Quick Tunnels are intended for development.

Alternatively, set `public_url` to your HTTPS origin and `port` to its loopback
upstream port (default 8765) in the existing JSON configuration. Forward paths
unchanged to 127.0.0.1, disable caching and avoid logging URLs. The tunnel or
proxy must be reachable by Meta. A configured fixed port serves one transfer
at a time.

## Operations and permissions

The following scope names are for Instagram Login. For Unified Login see the mapping above.
Instagram Login requires instagram_business_basic. Additional scopes depend on
the operation. Meta can still reject individual objects, recipients and formats.
List tools take limit (default 20) and cursor. Request the next page explicitly.

| Tools | Scope and limits |
| --- | --- |
| get_profile, get_capabilities | Current account and current grants |
| list_media, get_media, list_stories | Accessible posts, Reels, carousel children and active Stories |
| download_media | Supply media_id, optional zero-based index and output_path directory. Default is ~/Downloads/instagram-mcp. Returns an absolute path. Some media URLs are withheld by Meta. |
| get_account_insights, get_media_insights | instagram_business_manage_insights. Supply metrics, and where supported a period and Unix since/until timestamps. Empty data is distinct from zero. |
| publish_photo, publish_reel, publish_carousel, publish_story | instagram_business_content_publish. Stories require a business account here. |
| list_comments, list_replies, reply_to_comment, hide_comment, delete_comment, set_comments_enabled | instagram_business_manage_comments. Use hide=false to restore visibility. |
| get_contact_profile, list_conversations, list_messages, send_message, send_attachment, mark_seen | instagram_business_manage_messages. Use the participant's Instagram-scoped recipient_id for replies, not the conversation ID. Respect Meta's messaging window. Message details are limited to the most recent 20. |

[Publishing](https://developers.facebook.com/documentation/instagram-platform/content-publishing)
accepts local files only. Use JPEG for photos and covers, H.264 or HEVC in
MP4/MOV for video. No automatic conversion. Provide a local path for single
items or paths for an ordered carousel of 2–20 files. Feed options include
caption, hashtags in the caption, collaborators, location_id and is_ai_generated
where available. Use alt_text for images or item_alt_text with one-based
string keys for carousel images. Reels support cover or thumb_offset,
share_to_feed, audio_name and trial_params. Read the live tool schemas for details.

### Boundaries

- This integration does not expose [Business Discovery](https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/business_discovery),
  arbitrary profile or hashtag search, or private profiles visible only in the app.
  You can look up eligible [Direct participants](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/messaging-api/user-profile) by Instagram-scoped ID.
  The selected login does not provide general tagging or ads features.
- [Media deletion](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media)
  and [restricted likes](https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/user-likes)
  require a different login or permissions. There are no tools for editing captions
  after publication, pinning, archiving, restoring, following or commenting on
  arbitrary third-party posts.
- No native scheduled posting operation is exposed. Scheduling arguments are
  rejected before sending anything. There is no local queue or fallback to posting now.
- [Direct](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/messaging-api)
  is on demand for eligible conversations. No polling or unsolicited outreach.

## Development and releases

Run `make check` for Ruff, strict mypy and pytest with branch coverage
(minimum 80%). Tests launch the installed CLI, use isolated doubles for keyring,
Meta and cloudflared, and serve files on loopback. Video tests need ffmpeg and
ffprobe. Run `uv build` to build the source distribution and wheel.

Configure a PyPI Trusted Publisher for bleschunov/instagram-mcp, workflow ci.yml,
GitHub environment pypi. Bump the package version and update the lock before a
release. Only a published GitHub release triggers publishing after checks pass.

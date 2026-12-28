# Declutter iPhone Shortcut

Pick photos, keep a cut-out cover in a Photos album, get Vinted and Facebook Marketplace text on the
clipboard and open Vinted. The cover is made on the iPhone; nothing is downloaded from the website.

## One-time setup

1. Generate a token with `openssl rand -hex 32` and save it as the `DECLUTTER_SHORTCUT_TOKEN` GitHub Actions
   secret. Run the Command Centre deploy workflow. Ask Jarvis' Cloudflare or OpenAI secrets must also be set.
2. In Photos, create an album called `Declutter`.
3. In Shortcuts, create a shortcut called `Declutter` with the actions below.

## Actions

| # | Action | Settings |
|---|--------|----------|
| 1 | Select Photos | Select Multiple on. Pick the cover photo first. |
| 2 | Get Item from List | First Item of Photos |
| 3 | Remove Background | Image: the item from step 2 |
| 4 | Convert Image | Result of step 3 to JPEG, Preserve Metadata off |
| 5 | Save to Photo Album | Result of step 4 to `Declutter` |
| 6 | Resize Image | Item from step 2 (the original, not the cut-out), width 1200, height Auto |
| 7 | Convert Image | Result of step 6 to JPEG, Preserve Metadata off |
| 8 | Ask for Input | Text: `Brand, size, condition, flaws?` |
| 9 | Get Contents of URL | See below |
| 10 | Get Dictionary Value | Value for `text` in the result of step 9 |
| 11 | If | Result of step 10 has any value |
| 12 | Copy to Clipboard | Result of step 10 (inside If) |
| 13 | Open App | Vinted (inside If) |
| 14 | Otherwise: Show Result | Result of step 9, then End If |

Step 9:

- URL: `https://iramkhan.com/command-centre/api/v1/declutter/shortcut`
- Method: `POST`
- Headers: `Authorization` = `Bearer <your token>`
- Request Body: `Form`
  - `photo`, type File: the result of step 7
  - `note`, type Text: the answer from step 8

## Use

Run the shortcut, then in Vinted add the cover from the `Declutter` album and any other photos (flaws, labels)
straight from your library. Paste, keep the Vinted block and check the details and price. For Facebook
Marketplace, paste the same clipboard and keep the Facebook block (collection only).

On the first run, check the saved cover has a plain white background and the item is cut out cleanly.
Do not restyle listing photos with Image Playground or another generator: it can redraw the item and hide flaws.

## What the endpoint does

One downscaled photo and your note go to the configured vision model for one short reply. The server does not
store the photo, note or listing text, so these items do not appear in the Command Centre Declutter list. It
keeps operational metadata: an audit row (outcome, client address, time), rate-limit counters and any token
usage the provider reports. The provider's own retention rules apply to what it receives. The price is the
model's estimate, not a live comparison. Limit: 20 requests an hour for the token; 10 bad-token attempts per
address every 10 minutes, counted separately.

To withdraw the token, change or delete the Actions secret and deploy again. The withdrawal only counts if the run
log shows `"status": "deployed"`: a failed deploy restores the previous settings, old token included, and a stale
one (`Stale release skipped` or `skipped_stale`) can finish green without changing them. Run it again, or stop the
app in cPanel meanwhile. A rollback restores the earlier server settings, including an old token, so follow the
[rollback steps](deployment.md#failure-recovery-and-rollback).

| Response | Meaning |
|----------|---------|
| `200 {"text", "price"}` | Clipboard text; `price` is empty if the model could not suggest one |
| `401 authentication_required` | Token missing or wrong |
| `429 rate_limited` | Try again later |
| `503 not_configured` | No `DECLUTTER_SHORTCUT_TOKEN` on the server |
| `503 vision_not_configured` / `vision_unavailable` | No vision provider, or it gave no usable draft |

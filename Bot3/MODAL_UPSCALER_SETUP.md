# Modal upscaler setup

The Discord bot remains on PebbleHost. Modal runs only the video-processing worker.

## 1. Install and connect the Modal CLI

```bash
python3 -m pip install modal
modal setup
```

## 2. Deploy the worker

Run this command from the repository root:

```bash
modal deploy Bot3/modal_upscaler.py
```

The command prints the `web_app` URL. Add `/upscale` to the end of that URL.

## 3. Create a proxy token

In Modal, open **Settings → Proxy Tokens**, create a token, and copy both values when they are shown:

- Token ID beginning with `wk-`
- Token secret beginning with `ws-`

The secret is only displayed once. Do not put either value in GitHub.

## 4. Configure Bot3 on PebbleHost

Add these environment variables in Bot3's PebbleHost settings:

```text
MODAL_UPSCALE_URL=https://YOUR-MODAL-URL.modal.run/upscale
MODAL_PROXY_TOKEN_ID=wk-YOUR-TOKEN-ID
MODAL_PROXY_TOKEN_SECRET=ws-YOUR-TOKEN-SECRET
```

Restart Bot3 after saving the variables. Then test `/upscale` with a short MP4 using the `smaller file` quality option.

The Modal endpoint is proxy-authenticated, limited to one processing container, and scales down after it becomes idle.

`/upscale` costs 15 star points. Bot3 reads the same `star_points.json` file at the repository root that Bot2 uses. The points are deducted when processing starts and automatically refunded if processing or the Discord upload fails.

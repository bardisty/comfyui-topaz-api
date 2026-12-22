# Security Policy

## Reporting a vulnerability

If you find a security issue in Topaz API, please report it privately through GitHub's [private vulnerability reporting](https://github.com/bardisty/comfyui-topaz-api/security/advisories/new) rather than opening a public issue.

## API keys

Upscale and retrieval nodes read your Topaz API key from the `TOPAZ_API_KEY` environment variable or `<ComfyUI user dir>/topaz_api_key.txt`. The key stays out of node widgets, saved workflows and output metadata.

**Extract Metadata** runs locally without credentials. The `metadata` output can contain job IDs, settings, costs and a video filename. It omits prompts, API keys, storage URLs and directory paths. Downstream nodes may save or transmit this data. Check it before sharing.

- The key goes only to `api.topazlabs.com`, in the `X-API-Key` header. The node doesn't follow redirects on those requests, so a redirect can't send the key to another host.
- **Check API key & balance** reads the configured key on the host and requests the Topaz credit balance. The ComfyUI route returns a status, the key source and credit counts. It omits the key, local path and raw Topaz response. The dialog requests a fresh check each time you open it or click Refresh. It saves no account data to workflows or browser storage.
- Anyone with access to the ComfyUI server can request a check. To withhold credit amounts on a shared server, set `TOPAZ_API_HIDE_BALANCE=1` and restart ComfyUI. This leaves key status, key source and low-balance warnings visible. Users with queue access can still spend credits.
- The live image estimate and Image Upscale's **estimate_only** mode run locally. The latter uses the actual batch dimensions and settings. It skips API key access, PNG preparation, job matching, history and all Topaz requests. Other nodes in the workflow can still run and send data.
- With **estimate_only** off, Image Upscale uploads a PNG for each new job and sends your selected model's settings and any supported prompt to Topaz. Bloom 2, Bloom 1 Creative and Redefine accept prompts. The node downloads results over HTTPS using a separate session without your API key.
- When you connect a mask or supply RGBA, the alpha channel stays on the host. Before upload, the node replaces RGB under fully transparent pixels with nearby visible colors, or black for an entirely transparent image. Even partially visible pixels send their full color. A mask is not a redaction tool. If you connect only the RGB output of Load Image, the node receives no transparency information and uploads all colors.
- Image Upscale and Video Upscale check for matching jobs before submitting media. Matching uses the ComfyUI profile, configured key, prepared upload bytes, effective processing settings, `render_version` and image batch position. A match uses the original ID to check status and download the result. Job IDs appear in reports and logs.
- **Retrieve Image** checks existing jobs and downloads their results with the configured account. Anyone who can queue workflows and knows a valid process ID may be able to retrieve that image, even with history disabled. The `process_id` input is saved in the workflow and can appear in image metadata. Clear the IDs before sharing a workflow and check saved files before sharing them.
- **Video info** automatically sends the selected filename and relevant output settings to the ComfyUI host. It indicates whether an Astra prompt is present and omits the prompt text. This local route reads metadata for supported video files directly in the input folder. Older PyAV versions may decode the first frame locally to check rotation. It returns video properties and warnings without paths, video bytes or embedded tags. It uses no API key and makes no Topaz request. On shared servers, anyone with ComfyUI access can check a supported input file by name.
- On Video Upscale, **Estimate credits** and **estimate_only** send video dimensions, timing, file size, output settings, filters and any Astra prompt to Topaz. They create an unaccepted request and check the available credit balance for warnings. Neither sends video bytes. The button uses a ComfyUI route limited to MP4 files directly in the input folder. On shared servers, users can request estimates and see low-balance warnings.
- **Test clip** encodes the selected range in a temporary MP4 on the ComfyUI host and checks its duration before requesting a quote. A paid test uploads that file after any audio removal. If preparation or verification fails, the node stops. The selected start and duration appear in the workflow, report and metadata.
- For paid video jobs, the node checks the current request's estimate before accepting it when a limit is set. Video uploads and downloads use the presigned HTTPS URLs Topaz provides, without your API key.
- **Copy** and **Convert** send the prepared MP4 with its audio tracks to Topaz. **Remove** writes a temporary video-only MP4 on the ComfyUI host and checks for audio tracks before upload. If preparation fails, the job stops. The original input and any local conversion made by ComfyUI can still contain audio.
- The node checks every upload URL before sending video and refuses redirects. It streams parts from the prepared MP4 without making separate part files. It keeps the storage receipts (ETags) in memory and sends them to Topaz to confirm the upload.
- Video Upscale logs the request ID and sends it to the browser that queued the prompt. That browser keeps up to 20 IDs with times and output dimensions in local storage for the ComfyUI user. Entries older than seven days are removed when the list is read. Clear the list from Retrieve Video on a shared browser. It contains no videos, prompts, keys or signed URLs.
- While a job runs, the four upscale and retrieval nodes send the current step, a percentage and the position in a batch or list to the browser that queued the prompt. These updates contain no job IDs, filenames, prompts or URLs, and other browsers don't receive them.
- **Retrieve Video** uses the configured account to check an existing request and download its output. Anyone with queue access and a valid ID may be able to retrieve that account's video. The chosen `request_id` is a normal workflow input. Clear it before sharing a workflow. Clearing recent requests leaves the selected input and ComfyUI logs intact.
- **Review cancellation** shows the status and estimated charges for one video request. Anyone with access to this ComfyUI host and a valid request ID can review and cancel a job on the configured account. Set `TOPAZ_API_DISABLE_VIDEO_CANCEL=1` and restart ComfyUI to disable both routes. Hiding the account balance leaves individual job estimates visible.
- Cancellation requires a separate confirmation. The host keeps up to 128 reviews in memory, each with a single-use confirmation valid for five minutes, a request ID, a fingerprint of the configured key and the estimated credit amounts. The host checks the amounts with Topaz again before canceling. The dialog saves no confirmation to the workflow or browser storage. Running a video workflow or clicking Stop never sends a cancellation.
- Error messages leave out the presigned URLs, which work as short-lived credentials.

Please don't paste API keys into bug reports or exported workflows.

## Personal presets

**My Presets** uses ComfyUI's user data storage on the host. Each profile has separate `topaz-api/image-presets.json` and `topaz-api/video-presets.json` files. Presets belong to the profile and remain available when the Topaz key changes. Anyone with access to that profile can read, edit and export them.

When you save, the guide sends the original and edited preset lists to the ComfyUI host. The host checks that the original list is still current before replacing the file. This protects edits made through **My Presets** on the same ComfyUI server. Direct file edits and other server processes do not share that lock.

Presets contain names, models and model controls, including seeds. Prompt text requires opting in when saving, importing or exporting. Check names and prompts before sharing. Applying a preset copies its values to ordinary node inputs, which can be saved in a workflow. Managing presets never contacts Topaz.

The guide accepts one preset per JSON file, up to 64 KB. It checks the media type, format version, model, control names, types and ranges against the installed pack. Importing a preset cannot change spending limits or queue a job.

## Job history

The host stores job metadata in `<ComfyUI user dir>/__topaz_api/history.sqlite3`. A fingerprint of the ComfyUI profile and configured Topaz key separates histories. Records contain job IDs, media type, model names, timestamps, last known status, output dimensions, the model settings chosen on the node, estimates, reported image credits and, when available, the last saved video filename and download expiry. Settings cover controls such as sliders, seeds, scale, encoder and test range, and whether a prompt was used. The pack omits API keys, prompt text, media, local directory paths, raw API responses and signed URLs. Use a filename prefix that is safe to share with other users of your profile.

New entries include a local HMAC-SHA256 fingerprint of the request and media, keyed with the configured Topaz key. The fingerprint accounts for prompts without saving the text. It stays out of history responses, workflow files, reports and output metadata. Entries created before duplicate protection have no fingerprint.

The running ComfyUI process also keeps up to 4,096 recent matches for six days, including when history is disabled. These contain fingerprints, job IDs, timestamps and optional credit estimates. Restarting clears the in-memory matches. Without a saved history entry, the next run can submit a new paid job.

While processing an image batch, the node keeps a temporary copy of the current profile and key's image matches from history and memory. This protects later images if earlier submissions fill either store. Removing history during a run leaves this copy available to that batch. Reusing a job does not restore a removed history entry.

Anyone who can use the same ComfyUI profile and key can view and remove its entries, check status and retrieve results. ComfyUI profiles are a convenience on trusted servers. Restrict access to the server and its user directory. Hiding the account balance leaves job costs visible.

Opening the panel, filtering and removing entries are local operations. Refreshing status sends one stored job ID to Topaz. Download PNG requests a download link on the host, fetches the PNG without the API key and returns the file to the browser. Opening a retrieval workflow copies the selected image or video IDs into it. Remove the IDs before sharing that workflow.

Credit usage uses the same history and access settings. The host remembers confirmed completion even after a download expires. The browser calculates totals locally. CSV exports include submission dates, media types, model names, job counts and credit totals, omitting job IDs, settings and filenames. Clearing history leaves previously downloaded CSV files intact.

History keeps up to 500 entries per profile and key. The host prunes entries older than 30 days on the next database access. Clear history removes records for the current profile and key. It leaves files, logs, browser recents and in-memory recovery data intact. Set `TOPAZ_API_DISABLE_HISTORY=1` and restart ComfyUI to disable recording and panel access. Disabling history preserves existing data on disk.

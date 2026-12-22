<h1 id="top" align="center">
  <picture>
    <source media="(max-width: 540px)" srcset="docs/images/banner-mobile.png">
    <img src="docs/images/banner-readme.png" alt="Topaz API for ComfyUI — Image and video upscaling with your own API key and Topaz credits" width="100%">
  </picture>
</h1>

<p align="center">
  <strong>Upscale photos, restore video and change frame rates with your own Topaz credits.</strong><br>
  Community nodes by <a href="https://github.com/bardisty">bardisty</a>, independent of Topaz Labs.
</p>

<p align="center">
  <a href="#installation"><strong>Install</strong></a>&emsp;
  <a href="#your-api-key">API key</a>&emsp;
  <a href="#topaz-api-image-upscale">Image</a>&emsp;
  <a href="#topaz-api-video-upscale">Video</a>&emsp;
  <a href="#recipes">Workflows</a>&emsp;
  <a href="#costs-and-limits">Costs</a>&emsp;
  <a href="#troubleshooting">Troubleshooting</a>
</p>

## Before and after

<picture>
  <source media="(max-width: 540px)" srcset="docs/images/falcon-detail-mobile.webp">
  <img src="docs/images/falcon-detail.webp" width="100%" alt="Matching crops of the falcon before and after a 2× upscale with Wonder 4. The result shows finer feathers around the eye.">
</picture>

[Wonder 4](example_workflows/image-wonder.json) upscaled the falcon from [484 × 272](docs/images/falcon.png) to [968 × 544](docs/images/falcon-wonder-4.png) for **1 Topaz credit**, matching the estimate.

<details>
<summary>Compare the full images in ComfyUI for free</summary>

1. Download the [original PNG](docs/images/falcon.png) and [upscaled PNG](docs/images/falcon-wonder-4.png) to your ComfyUI input folder.
2. Open the [comparison workflow](example_workflows/compare-images.json) on GitHub and choose **Download raw file**. Drag the JSON onto the ComfyUI canvas with Nodes 2.0 enabled.
3. Check that **Original** and **Upscaled** show the two files. Run the workflow and drag the divider across the eye. These built-in nodes work without a Topaz key or credits.

To try the upscale yourself, load the original in the [Wonder 4 workflow](example_workflows/image-wonder.json). It uses the same 2× scale and one-credit limit as this example. Leave `estimate_only` on for a free estimate. Turn it off only when you're ready to spend credits.

</details>

<details>
<summary>See six more examples from Topaz</summary>

Open a preview and drag the divider. Each of these examples uses a different source.

| [Standard 2][standard-view] for photo detail | [Wonder 4][wonder-view] for restoration | [Bloom 2][bloom-view] for creative detail |
| :---: | :---: | :---: |
| [![Macaw feathers before and after a 4× upscale][standard-thumb]][standard-view] | [![Family portrait before and after restoration][wonder-thumb]][wonder-view] | [![Dragon illustration before and after creative enhancement][bloom-thumb]][bloom-view] |
| **[Proteus][proteus-view] for video cleanup** | **[Starlight 2.7][starlight-view] for AI video** | **[Starlight Fast 3][fast-view] for AI video** |
| [![Underwater footage before and after Proteus][proteus-thumb]][proteus-view] | [![Spaceship scene before and after Starlight 2.7 at 4K][starlight-thumb]][starlight-view] | [![Period drama scene before and after Starlight Fast 3][fast-thumb]][fast-view] |

</details>

## How the nodes work

- **Use your Topaz credits.** Choose the nodes marked **(own key)**. ComfyUI's built-in Topaz nodes use Comfy credits.
- **Check the cost first.** Estimate an [image batch](#image-credit-estimates) or [video](#video-credit-estimates) and set a credit limit before you render.
- **Try a short clip.** [Render a few seconds](#video-test-renders) to check motion and detail before paying for the full video.
- **Recover your work.** Reopen completed jobs from [job history](#job-history) after a restart, even if the download stopped.

<details>
<summary>Compare image and video settings, outputs and recovery</summary>

| | [Image Upscale](#topaz-api-image-upscale) | [Video Upscale](#topaz-api-video-upscale) |
| --- | --- | --- |
| Before you run | [Estimate a batch locally](#image-credit-estimates) without a key and set a batch limit | [Preview video settings](#video-info) locally, [estimate credits](#video-credit-estimates) with Topaz and set a per-video limit |
| Output | RGB or [RGBA images](#keeping-transparency). Connect **Save Image** to keep them. | Saves the file as delivered and returns `VIDEO`. |
| If you stop | Requests cancellation while waiting for a new job. Reusing a job only stops the local wait. | Stops locally. [Review cancellation](#canceling-a-video-job) to see the cost of stopping the Topaz job. |
| If you run again | [Reuses matching images](#duplicate-job-protection) in the same batch positions. | [Reuses a matching video](#duplicate-job-protection) and saves another copy. |
| After a restart | Open [Retrieve Image](#recovering-image-jobs) for a single image or batch, or download a PNG from history. | Open [Retrieve Video](#recovering-video-jobs) from history to finish a download. |

[Models and presets](#models)&emsp; [Custom sizes](#custom-output-dimensions)&emsp; [Metadata](#job-metadata)&emsp; [Retries](#duplicate-job-protection)&emsp; [Credit usage](#credit-usage)

</details>

## Before you install

- **ComfyUI 0.47.4 or newer** includes the Python dependencies. Topaz runs the models, so you don't need a local Topaz app, model downloads or a dedicated GPU for these nodes.
- **Rendering requires a Topaz account, an [API key](#your-api-key) and credits.** You can try the [image estimate workflow](example_workflows/image-estimate.json) without a key. Existing cloud credits work without a separate API subscription. Unlimited rendering in a Topaz app doesn't cover API jobs. [Topaz billing FAQ](https://developer.topazlabs.com/getting-started/faqs)
- **Processing uploads your media**, settings and any prompt. Video estimates send metadata, settings and any prompt without uploading the video. Topaz says it [deletes source and output files seven days after processing](https://developer.topazlabs.com/getting-started/faqs). See [how the pack handles your data](SECURITY.md#api-keys).

## Installation

### ComfyUI-Manager

Search for **Topaz API (own key)** by **bardisty**, install it, and restart ComfyUI.

<details>
<summary>Can't find the pack, or Manager blocks the install?</summary>

The Comfy Registry's automated scanner flags this pack because it reads an API key and calls Topaz's API. A flagged release may take longer to appear while it awaits manual review.

ComfyUI-Manager allows flagged packs when ComfyUI listens only on localhost (the default). If you use a network address such as `--listen 0.0.0.0`, add `topaz-api` on its own line in `nodepack-whitelist.list` next to Manager's `config.ini`, or use the manual install below.

</details>

### Manual install

Run these commands from the folder that contains `ComfyUI`, then restart ComfyUI.

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/bardisty/comfyui-topaz-api.git
```

### Your API key

1. Open [Manage API Keys](https://account.topazlabs.com/manage-api), choose **Create API Key** and give the key a name. Copy it before leaving the page. [Topaz only shows it once](https://developer.topazlabs.com/getting-started/api-key).
2. Choose one method below **on the machine running ComfyUI**. If you set both, the environment variable takes priority.

| Method | Where to put the key | When changes take effect |
| --- | --- | --- |
| Text file | Paste just the key into `ComfyUI/user/topaz_api_key.txt`. If you use a custom user folder, put the file next to the `default/` folder. | On the next check or run |
| Environment variable | Set `TOPAZ_API_KEY` in the environment that starts ComfyUI. | After restarting ComfyUI |

### Check your key and balance

Click **Check API key & balance** on any upscale or retrieval node in this pack. From an empty canvas, open **Help → Topaz API: Check key and balance**. Both options check the configured key with Topaz without queuing a workflow, uploading media or spending credits.

**API key verified** means Topaz accepted the key. The dialog shows which key source ComfyUI used. Compare your estimate with **Available** credits. **Total** includes any credits already **Reserved** for other jobs. A valid key can have zero available credits. Click **Refresh** to check again. [Topaz credit balance](https://developer.topazlabs.com/reference/account/credits)

**Image Upscale** and **Video Upscale** also check for a key and for settings that can't work when you queue, before any other node starts. A long generation won't finish only to fail at the upscale. Local image estimates don't need a key. To run a workflow without a key when its Topaz nodes sit behind a switch, bypass them with **Ctrl+B**.

The key stays out of the browser, saved workflows and output metadata. **On a shared server, anyone with access to ComfyUI can check the balance or cancel a video if they know its request ID.** Anyone who can run the nodes can spend credits. Only give access to people you trust.

To hide the account balance, set `TOPAZ_API_HIDE_BALANCE=1` on the host. To disable video cancellation and its estimates, set `TOPAZ_API_DISABLE_VIDEO_CANCEL=1`. To disable [job history](#job-history), set `TOPAZ_API_DISABLE_HISTORY=1`. Restart ComfyUI after changing these settings.

## Topaz API: Image Upscale

> [!IMPORTANT]
> **Check that `estimate_only` is on before running an example.** If the control is missing, update the pack first. With it off, even a preview can spend credits.

[Load the Standard 2 workflow](example_workflows/image-standard.json) or follow the steps below. Click [**Help me choose a model**](#models) on the node to compare estimates for your image without sending anything to Topaz.

![Load Image connected to Image Upscale and Save Image. Estimate only is on. Standard 2 at 2× estimates one credit for a 968 × 544 output.](docs/images/image-workflow.png)

1. Choose one still image in **Load Image**. Connect it to **Topaz API: Image Upscale (own key)** under **Topaz API → Image**. You can also connect **VAE Decode**.
2. Start with **Standard 2**, `scale` **2** and `max_credits` **1**. Check the output size and estimated credits on the node. If it says **Over limit**, reduce the scale or choose a smaller image.
3. Connect `image` to **Save Image** or **Preview Image**. Turn **`estimate_only` on** and run the workflow to check the full batch cost on the node. No image is saved during this step.
4. For a paid upscale, turn **`estimate_only` off** and run again. The Topaz node returns images in input order. **Save Image** keeps a copy.

Use an integer `scale` from **1** to **6**. A scale of **1** enhances at the original size. The default of **2** doubles each dimension. For a specific size in pixels, set [custom output dimensions](#custom-output-dimensions) or one longest edge for a mix of portrait and landscape images.

**While it runs**, the node shows the current step and how long it has taken, such as `Image 3 of 8. Processing at Topaz`. A list shows one line for each running item.

**Compare your result.** In Nodes 2.0, add ComfyUI's built-in [Compare Images](https://github.com/Comfy-Org/embedded-docs/blob/main/comfyui_embedded_docs/docs/ImageCompare/en.md). Connect the original image to `image_a` and the upscaled image to `image_b`, then drag the slider. To compare an existing result without submitting another upscale, use **Load Image** or **Retrieve Image** for the second input in a separate workflow.

<details>
<summary>How to read the image report</summary>

<img src="docs/images/image-report.png" width="394" alt="Example report for a 484 × 272 image doubled to 968 × 544, with one estimated and one reported credit.">

This screenshot uses sample job data. The report shows the delivered size, credits reported by Topaz when available, the original estimate and a process ID for each image. Save the IDs if you need to [recover a job](#recovering-image-jobs). Reused jobs include their original credit amounts.

Long reports scroll inside the node. Press **Tab** to focus the report, then use **Page Down** or **Page Up**. Look for lines marked **WARNING** when checking a batch.

</details>

### Image credit estimates

The live panel uses the sizes it can read from the graph. When it shows a price per image or a setting comes from another node, turn on **`estimate_only`** and run. Image Upscale uses the actual input dimensions, batch size and connected settings. It calculates the full cost locally before [job reuse](#duplicate-job-protection), without reading your key, contacting Topaz or recording a job.

**Try the [batch estimate workflow](example_workflows/image-estimate.json).** Three blank 1024 × 1024 images with Wonder 4 at 4× cost an estimated **9 credits**. The report warns that a paid run would exceed `max_credits` **5**. Change `scale` to **2** and run again to see **3 credits** in Preview Any.

The node returns `report` and [`metadata`](#job-metadata) and skips branches that need its `image` output. Keep a connection to an output node such as **Save Image** or **Preview Any** so ComfyUI runs the estimate. Upstream and independent nodes can still run and spend credits.

New nodes and older workflows default to `estimate_only` **off**. A paid run checks the actual batch against `max_credits` again, even if inputs changed after the estimate.

### Keeping transparency

[Open the transparent PNG workflow](example_workflows/image-transparent.json) or connect **both outputs** of **Load Image** to **Image Upscale**. Connect `IMAGE` to `image` and `MASK` to `mask`. Send the result straight to **Save Image** for a transparent PNG.

- If another node already supplies an **RGBA** image, leave `mask` disconnected. Use **Split Image with Alpha** after upscaling if the next node needs separate RGB and mask inputs.
- For a batch, use one mask for all images or one per image in the same order. Masks must match the source dimensions. White means transparent, black means opaque and gray keeps partial transparency.
- The node uploads RGB and resizes the original alpha locally to the delivered size. [Custom sizes](#custom-output-dimensions) use transparent padding or a centered crop. Models can change the subject's outline, so check fine edges such as hair.

**Keep the original mask for [recovery](#recovering-image-jobs).** Job history stores no masks. **Download PNG** gives you the file from Topaz without the local transparency.

## Topaz API: Video Upscale

> [!IMPORTANT]
> **When `estimate_only` is off, running the node can spend Topaz credits.** ComfyUI's Stop leaves a processing job running at Topaz. Use [Review cancellation](#canceling-a-video-job) to stop it there. If you don't see the estimate controls, update the pack before trying the examples.

[Load the Proteus workflow](example_workflows/video-proteus.json) or follow the steps below. For a long video, [try a few seconds first](#video-test-renders). [Compare video costs](#video-upscale) before choosing a model.

![Load Video connected to Topaz API Video Upscale in ComfyUI. Proteus is set to Auto, resolution to 2x source, and audio to Copy. Estimate only is on.](docs/images/video-workflow.png)

*With `estimate_only` on, running the workflow gets a quote. A paid run doubles this 640 × 360 clip to 1280 × 720 at the original 24 fps. No separate Save Video node is needed.*

1. Choose a short MP4 in **Load Video**, or use **Create Video**. Connect `VIDEO` to **Topaz API: Video Upscale (own key)** under **Topaz API → Video**.
2. Select **Proteus** in the model menu, or click [**Help me choose a model**](#models) → **Clean up everyday footage** → **Apply model**. Choose **2x source** and leave `parameters` on **Auto** and `interpolation` **off**. A new node starts with **Starlight 2.7** and **4K (2160p)**.
3. Compare **Source** and **Expected** in [Video info](#video-info). You can [set a custom size](#custom-output-dimensions) and [choose what happens to the audio](#video-audio). Click **Estimate credits** for a directly connected MP4. For other sources, turn on **`estimate_only`** and run the workflow.
4. Set **`max_credits`** to your budget for one clip. For a paid render, turn **`estimate_only` off** and run once. Preview the result on the node or open `ComfyUI/output/video/`. The node passes the saved file to its `video` output without re-encoding it.

**While it runs**, both video nodes show the current step, the time spent on it and a percentage when one is available. Steps include converting the file, uploading, waiting in Topaz's queue, processing and downloading. The timer keeps counting while Topaz is quiet, so a long queue doesn't look like a frozen node.

**If the run stops, keep the request ID.** Video Upscale logs the ID before asking Topaz to reserve credits. After acceptance, the ID and **Review cancellation…** appear on the node, including inside a subgraph. Once processing starts, [Retrieve Video](#recovering-video-jobs) can finish the download without starting another render.

### Video test renders

Use **Test clip** to check a difficult shot before paying for the whole video. Pick a moment with motion, faces or fine detail. **Rendering the clip costs Topaz credits.** You can get a quote first without uploading any video.

1. Open the [test render workflow](example_workflows/video-test-render.json) and choose a video at least five seconds long. Check that `render_range` is **Test clip** and `estimate_only` is **on**. If either control is missing, update the pack first.
2. Run the workflow. The example starts at **2 seconds** and takes **3 seconds** of footage. ComfyUI prepares that section locally and asks Topaz for a quote. **Estimate credits** is disabled because the clip needs to be encoded first.
3. For a paid test, set `max_credits`, turn **`estimate_only` off** and run again. Preview the result on the node or look for `topaz_test_00001_.mp4` in the video output folder.
   To compare models, set `filename_prefix` to `video/%model%`. The files are then named `Proteus_test_00001_.mp4`, `Iris-Medium-Quality-faces_test_00001_.mp4` and so on.
4. **Turn `estimate_only` back on before switching to Full video.** Get a new quote and check your limit. The full render is a separate job. The node warns you if you switch back with `estimate_only` off.

<img src="docs/images/video-test-render.png" width="430" alt="Test clip starts at 2 seconds and lasts 3 seconds. Video info shows 192 source frames and 72 expected frames at 24 fps. Estimate only is on.">

`start_seconds` counts from the start of the connected video, including any upstream trim. Set `duration_seconds` to **0.1–60 seconds**. The range must fit inside the input and include at least one frame. If the node can't prepare or verify the clip, it stops before requesting a quote or uploading anything.

**Source** shows the whole file. **Expected** shows the test output, including interpolation and slow motion. The node rounds the start forward and the end back to keep whole frames inside your selection. At 24 fps, the first 0.1 seconds give you two frames, about 0.083 seconds. The report shows the selected range and the prepared clip's measured duration and frame rate. The quote uses the prepared MP4.

ComfyUI can re-encode audio during trimming. Choose [Remove](#video-audio) to keep audio off the upload. If you already rendered a clip with a partial frame, use [Retrieve Video](#recovering-video-jobs) with its request ID to get that result. A change to the clip length can cause a new charge.

### Video info

Connect **Load Video** directly to **Video Upscale**. The panel compares resolution, frame rate, frame count, duration and audio as you change settings. It also shows the source file size and video codec. **No API key or credits are needed.** ComfyUI reads the file on its host without running the workflow or contacting Topaz.

<img src="docs/images/video-info.png" width="418" alt="Video info shows a 320 × 180 source at 24 fps with AAC audio. The expected output is 640 × 360 at 48 fps with audio set to Copy. Both last five seconds.">

In this [upscale and interpolate example](example_workflows/video-upscale-interpolation.json), doubling the frame rate doubles the frame count and keeps the duration. Set `slowmo` to **2** to double the duration as well.

- **≈** marks an estimated frame count. A dash means the value is unknown or depends on a connected setting. Check any warnings about the model, encoder, interpolation or upload size before running.
- **Refresh** reads the file again and clears the quote. Use it after replacing a file with another of the same name.
- **Rotated videos** use the orientation you see during playback. For example, a 1920 × 1080 phone video tagged for a 90° turn shows as 1080 × 1920. At **2x source**, both the test clip and full video request 2160 × 3840. ComfyUI applies 90° and 270° turns when preparing a temporary MP4, which takes extra time and disk space and can re-encode audio. The original stays intact.
- **MP4, MOV, M4V, MKV, WebM and AVI** files in the top level of the ComfyUI input folder support local inspection. For other sources, including **Create Video**, run with `estimate_only` on. The report includes the input details and actual size of the MP4 prepared for upload.

### Video audio

Use the `audio` menu on **Video Upscale**. A clip without an audio track stays silent.

| Setting | What happens |
| --- | --- |
| **Copy** (default) | Asks Topaz to keep the audio from the uploaded MP4. Existing workflows use this setting. For other formats and generated clips, ComfyUI may convert the audio when preparing the MP4. |
| **Convert to AAC**, **Convert to AC3**, **Convert to PCM** | Asks Topaz to [convert the audio](https://developer.topazlabs.com/getting-started/request-parameters/video) to the selected codec. Try AAC for MP4 playback. |
| **Remove** | Keeps the soundtrack on the ComfyUI host. The node copies the video track into a temporary MP4 without re-encoding it, checks that it has no audio, and requests silent output. Allow disk space for this copy. The original file stays intact. |

**For slow motion**, check sync on a short clip first. Increasing `fps` alone keeps the duration. Increasing `slowmo` makes the video longer, and the node does not stretch the soundtrack. Choose **Remove** to add retimed audio in your editor later.

**Video Upscale** and **Retrieve Video** report the audio found in the saved file. For multiple tracks, the report shows the track count. Check the result before sharing it.

### Video credit estimates

| Action | What happens |
| --- | --- |
| **Estimate credits** | Requests a **Full video** quote for an MP4 connected directly from **Load Video**. Uses the original file size before rotation or audio removal. No workflow runs. Changing the file or settings clears the quote. Changing `max_credits` keeps it, and **Set max_credits to…** copies the top of the range. |
| **Run** with `estimate_only` on | Uses the actual `VIDEO` input, connected settings and exact upload size after any conversion or audio removal. Returns the estimate through `report` and skips nodes that need this node's video output. Upstream and independent nodes can still run and incur costs. |
| **Run** with `estimate_only` off | Checks for a [matching job](#duplicate-job-protection). For a new job, requests a fresh estimate and checks `max_credits` before accepting. This is the default for new nodes and existing workflows. |

Both estimate options require your key. They send video metadata, filter settings and any prompt to Topaz. Neither uploads the video or reserves credits. The node warns if the upper estimate exceeds your available credits. A failed balance lookup leaves the estimate usable. Non-MP4 and generated inputs may need a temporary local conversion to measure the upload size.

**The limit applies to the top of the range.** For a quote of 3–5 credits, a limit of 4 stops the job and 5 allows it. A positive limit also stops the job if Topaz returns no usable quote. The default of **0 disables the limit**. Each clip gets its own check, including each item in a list. The check covers the initial estimate, not a cumulative budget or guaranteed final charge. Topaz [checks the file again after upload](https://developer.topazlabs.com/reference/video/create-request/create-video-request).

Both nodes show the report on the canvas and return it as text. A completed video report includes the filters, dimensions, frame rates, credit estimate, request ID and path. If the estimate changes, the report shows both values.

## Job metadata

Both upscale nodes and both retrieval nodes return `metadata` as JSON alongside the media and the readable `report`. Connect it to **Topaz API: Extract Metadata** to use one value in your workflow. Extraction runs locally without an API key. Running an upstream upscale can still spend credits.

**Try the [image](example_workflows/image-estimate.json) or [video](example_workflows/video-metadata.json) estimate workflow.** Check that `estimate_only` is on, then run the workflow. **Extract Metadata** reads **Estimated credits (max)** and sends the `integer` output to **Preview Any**. Clicking **Estimate credits** on the video node alone only updates the panel.

| To get | Choose | Connect |
| --- | --- | --- |
| A request or process ID | **Job ID** | `text`. For a batch, `index` 0 selects the first image. **All job IDs** returns one per line. |
| Image batch pricing | **Input batch size** or **Estimated credits per image** | `integer`. **Estimated credits (max)** gives the full batch estimate. |
| The size Topaz delivered | **Output width** or **Output height** | `integer`. Use **Requested width** or **Requested height** for estimates. |
| The saved video name | **Output filename** | `text`. The directory is omitted. |
| Video timing | **Output fps** or **Output duration (seconds)** | `number`. **Elapsed seconds** measures this node run, including local work and transfers. |
| Selected test range | **Test clip start (seconds)** or **Test clip duration (seconds)** | `number`. Available on Video Upscale estimates and renders in **Test clip** mode. |
| A batch charge | **Reported credits** | `integer`. Counts each original image job once, including reused jobs. Use **Item reported credits** for one image. |

The `text` output works for every available field. `integer` accepts integers and `number` accepts numeric values. Missing or incompatible values skip the connected branch. `available` is false for missing data and true for a real zero. Video credits are estimates. A batch with an unknown charge has no reported total.

<details>
<summary>JSON format and privacy</summary>

Version 1 includes `schema_version`, `media_type`, `operation` (upscale, retrieve or estimate), `model`, `settings`, `input`, `requested`, `output`, `credits`, `items` and `elapsed_seconds`. Image settings use the values sent in the form. For video, `input` describes the prepared upload. The `credits` object separates `estimated_min`, `estimated_max` and `reported`. Unknown values are null. Retrieval can fill in the model and requested size from local history.

Each item has an `id`, `model` and `reused` flag. Image items also include `estimated_credits` and `reported_credits`, in batch order. An estimate has no items or delivered output. Image Upscale includes `input.batch_size` and `credits.estimated_per_image` in both modes. Check job IDs and filenames before sharing metadata.

</details>

## Custom output dimensions

On **Image Upscale** and **Video Upscale**, setting either `output_width` or `output_height` overrides the scale or resolution preset. Both default to **0**, so saved workflows keep their existing sizes. Check the updated credit estimate before running.

| `output_width` | `output_height` | Result for a 1280 × 720 source |
| ---: | ---: | --- |
| 0 | 0 | Uses image `scale` or video `resolution` |
| 1920 | 0 | 1920 × 1080, preserving proportions |
| 0 | 1440 | 2560 × 1440, preserving proportions |
| 2048 | 1152 | Requests 2048 × 1152 directly |

**Images of different shapes:** on **Image Upscale**, set `output_long_edge` instead. It targets the longer side, so **2048** makes a 16:9 photo 2048 × 1152 and a 9:16 photo 1152 × 2048. Setting `output_width` to 2048 would make the portrait photo 2048 × 3641, with about three times the pixels. Leave the other two sizes at **0** when you use it.

**Images** use whole pixels. If you specify both sides with a different aspect ratio, [Topaz adds padding](https://developer.topazlabs.com/getting-started/request-parameters/image) to keep the whole image. Turn on **`crop_to_fill`** in the advanced controls to fill the frame by cropping the edges instead.

**Video** requires multiples of **4** for custom targets. The node rounds an automatic side to the nearest multiple of 4. For interpolation alone, leave both at **0** to keep the source size. Choose an upscale model to resize and interpolate together. [Starlight 2.7](https://developer.topazlabs.com/video-models/upscaling-and-enhancement/generative/starlight-2.7) fits the source inside the target and can deliver fewer pixels than requested. The report flags any size difference and the node saves the video as delivered.

## Recipes

Find the [example workflows](example_workflows/) in ComfyUI's [Workflow Templates](https://docs.comfy.org/interface/features/template) or open a link below and choose **Download raw file** on GitHub. Drag the JSON file onto the canvas and select your own input.

**Opening a workflow is free.** All Image Upscale and Video Upscale examples start with `estimate_only` **on**. Check that setting and `max_credits` after loading. If the switch is missing, update the pack before running. Image estimates run locally. Video estimates require your Topaz key. The two retrieval examples only use existing jobs.

| Image workflow | Use it for | Starting settings |
| --- | --- | --- |
| [Compare images](example_workflows/compare-images.json) | Inspect the [falcon example](#before-and-after) or two of your own files with a slider | Two local images in Nodes 2.0. No Topaz request. |
| [Batch estimate](example_workflows/image-estimate.json) | Check a batch total without a file or API key | Three blank images, Wonder 4, 4×, `max_credits` **5**. Try 2× to get under the limit. |
| [Standard 2](example_workflows/image-standard.json) | Enlarge a photo or graphic while keeping the original detail | 2×, `max_credits` **1**. Adjust sharpening, denoising or compression repair as needed. |
| [Transparent PNG](example_workflows/image-transparent.json) | Keep the transparent background of a logo or cutout | Standard 2, 2×, `max_credits` **1**. Both image and mask are connected. |
| [Wonder 4](example_workflows/image-wonder.json) | Restore a damaged photo or recover faces automatically | 2×, `max_credits` **1**. Inspect faces closely after restoration. |
| [Bloom 2](example_workflows/image-bloom.json) | Add texture to AI artwork or an illustration | 2×, `max_credits` **3**. Replace the watercolor prompt or clear it for automatic guidance. |
| [Retrieve Image](example_workflows/retrieve-image.json) | [Recover one image or a batch](#recovering-image-jobs) | Paste process IDs to preview existing results. Reconnect the original mask for transparency. |

| Video workflow | Use it for | Starting settings |
| --- | --- | --- |
| [Proteus](example_workflows/video-proteus.json) | Clean up and enlarge a clip | **Auto**, **2x source**. Choose **source size** for cleanup alone. |
| [Test render](example_workflows/video-test-render.json) | [Try a short section](#video-test-renders) | Quote seconds 2 through 5 with **Test clip** and `estimate_only` **on**. |
| [Extract Metadata](example_workflows/video-metadata.json) | Send the upper credit estimate to Preview Any | Keep `estimate_only` **on** and run the workflow. |
| [Starlight 2.7](example_workflows/video-starlight.json) | Restore AI footage at 4K | **4K (2160p)**, `sharpness` **4**. Lower it for a softer result. |
| [Interpolation only](example_workflows/video-interpolation.json) | Convert 24 fps to 60 fps at the original size | **None (interpolation only)**, **Chronos**, `fps` **60**, `slowmo` **1**. |
| [Upscale and interpolate](example_workflows/video-upscale-interpolation.json) | Double a 24 fps clip's dimensions and frame rate | **Proteus**, **2x source**, **Apollo**, `fps` **48**, `slowmo` **1**. |
| [Retrieve Video](example_workflows/retrieve-video.json) | [Recover a running or finished job](#recovering-video-jobs) | Choose a recent request or paste its ID. No source clip or new render needed. |

For a prompt-guided video, choose **Astra 2 (creative)** and describe the scene in `prompt`. Keep the clip to 450 frames or fewer. To export an editing master, choose **ProRes 422 HQ (mov)** with any enhancement model.

## Models

Click **Help me choose a model** on either upscale node. Under **Models**, pick a goal and click **Apply model** to use the recommendation. Press **Esc** to leave the node unchanged. The guide works without a key and spends no credits. You can still choose any model from the full `model` menu.

Switching models can reset model-specific controls, including prompts. Your scale or resolution, credit limit and `estimate_only` setting stay the same. If a model setting is wired to another node, the guide keeps the connection and explains why it can't switch.

### Model presets

Select **Presets** in the guide to see suggested settings for common tasks, or [save your own](#my-presets). Check the values and click **Apply preset**. You can adjust the controls afterwards and save them with your workflow. Applying a preset never queues a job.

- **Images** have starting points for natural photos, compressed web photos, flat artwork, lettering and scans. For example, **Clean up a compressed web photo** sets Standard 2 to 0.3 sharpening, 0.45 denoising and 0.75 compression repair.
- **Videos** have starting points for low light, blocky footage, soft faces, animation and gentler Starlight sharpening. Precision presets use **Relative** and reset the remaining model sliders to zero, including hidden ones. Check the advanced inputs to fine-tune them.

Presets leave output size, interpolation, audio, encoding and spending controls alone. Check the new estimate before running. Try a small sample first.

<img src="docs/images/model-guide.png" width="650" alt="Image presets in the model guide showing the model, settings and estimated cost for each choice.">

### My Presets

Save the settings you've tuned and use them in another workflow. For example, set Proteus to **Relative**, adjust the noise and sharpening sliders and try a [video test render](#video-test-renders). Save the settings you like for the rest of the footage.

1. Set the model and its controls on **Image Upscale** or **Video Upscale**. Open **Help me choose a model → My Presets → Save current settings**.
2. Give the preset a name, review the values and click **Save preset**. Image and video presets have separate lists in your ComfyUI profile. They survive restarts and work without a Topaz key.
3. On another node of the same kind, open **My Presets**, select the saved name and click **Apply preset**. Check the credit estimate before you run.

<img src="docs/images/my-presets.png" width="650" alt="My Presets on Image Upscale with Family photos selected. The guide shows its Standard 2 settings, estimated cost and controls for managing the preset.">

Presets include model controls such as seeds and advanced sliders. Output size, interpolation, audio, encoding, test range, `max_credits`, `estimate_only` and `render_version` stay as set on the destination node. The guide stops if a model control is connected or the chosen video model needs different interpolation.

- **Update from node** replaces the selected preset with the node's current settings after confirmation. **Duplicate** keeps the original. **Rename** and **Delete** leave existing workflows unchanged.
- **Export JSON** downloads the selected preset. Use **Import JSON** on the same kind of node to review and save it under an unused name. Importing leaves the node untouched.
- **Prompts are optional.** Check **Include prompt** to save or share one. Anyone using the same profile can see saved prompts. Applying a preset without a prompt keeps the current text if the model stays the same. Changing models can reset it.
- **Presets changed** means another editor saved to the same list first. Reopen **My Presets** to load those changes, then retry your edit.

### Images

Start with **Standard 2** for a clean enlargement, **Wonder 4** for automatic restoration or **Bloom 2** for creative detail. Scroll down in the guide to compare all 13 models. Each price uses the same dimensions and batch size as the [local estimate](#image-upscale), including manual entries. **Over limit** means the estimate exceeds your `max_credits` setting.

| If you're working with… | Try | First adjustment |
| --- | --- | --- |
| Everyday photos or graphics | [Standard 2](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/precision/standard-2) | Adjust `sharpen`, `denoise` and `fix_compression` independently. |
| An old or blurry photo | [Wonder 4](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/generative/wonder-4) | Restoration is automatic. Check faces and fine details. |
| Artwork that needs new detail | [Bloom 2](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/creative/bloom-2) | Start with low `creativity`. Leave the prompt blank for automatic guidance. |
| A sharp photo for print | [High Fidelity 3](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/precision/high-fidelity-3) | Lower `recovery_strength` if fine textures look exaggerated. |
| Line art or 3D renders | [Art & CGI](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/precision/art-and-cgi) | Reduce `sharpen` if you see halos along outlines. |
| Lettering, logos or diagrams | [Text & Shapes](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/precision/text-and-shapes) | Check the smallest letters. Lower `opacity` to blend in a basic resize. |
| Small web photos or mixed-quality batches | [Standard Max](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/generative/standard-max) | No extra settings. Compare the result with Standard 2 at the same size. |
| Photos that need a lighter touch | [Wonder 3.5](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/generative/wonder-3.5) | Pick **low**, **medium** or **high** for `enhancement_strength`. |
| Scans missing hair, fabric or foliage detail | [Recover 3](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/generative/recover-3) | Raise `enhancement_strength` gradually. Reconstructed details can differ from the source. |
| Generated portraits | [Detail Faces](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/precision/detail-faces) | Choose a source with faces at least 512 × 512 pixels. Lower `detail_strength` if skin looks unnatural. |
| A restoration you want to steer with words | [Redefine](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/generative/redefine) | Describe the subject or leave the prompt blank for automatic guidance. Adjust `texture` and `detail_level` separately. |
| Artificial-looking materials in generated images | [Bloom 1 Realism](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/creative/bloom-1-realism) | Try `creativity` **2**. This model works without a prompt. |
| A style change that should keep faces or colors | [Bloom 1 Creative](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/creative/bloom-1-creative) | Add an optional style prompt. Set `face_preservation` and `color_preservation` independently. |

Topaz lists **Art & CGI** and **Text & Shapes** as legacy models. It recommends **Wonder 3.5** as a newer option. Check the [price difference](#image-upscale) before switching.

On High Fidelity 3 and Text & Shapes, `opacity` controls how much of the model's result to use. Connect a [mask](#keeping-transparency) for transparency. On models with a `seed`, keep it fixed when comparing prompts. Changing the prompt or model can start a new paid job.

### Video

Start with **Proteus** for general cleanup, **Iris** for faces, **Gaia CG** for animation or **Starlight 2.7** for heavy restoration. [Estimate credits](#video-credit-estimates) again after changing models.

Choose **Change only the frame rate** in the guide to keep the source dimensions. It keeps your [interpolation](#frame-interpolation) model or enables **Apollo** if interpolation was off. Check the target `fps` before running.

#### Generative

Topaz bills Starlight and Astra per output frame.

| Model | Controls and limits |
| --- | --- |
| Starlight 2.7 | `sharpness` from 1 to 5. Maximum output of 4096 px per side. |
| Starlight Fast 3 and Fast 2 | Choose Fast 3 when turnaround matters. Neither version has extra controls. |
| Astra 2 (creative) | `creativity` controls how much detail Astra can reinvent. Set it to 0 to stay closest to the source. Leave `sharp` at 0.5 to skip pre-sharpening. Up to 9,000 frames without a prompt or 450 with one. |
| Starlight Precise 2.6 and 2.5 | 2.6 has a `sharpness` range of 1.0 to 5.0. Topaz replaced it with Starlight 2.7. Version 2.5 has no extra controls. |
| Astra 1 / Starlight Creative | Low, middle, or high `creativity`. Deprecated, with retirement scheduled on or after January 1, 2027. |

#### Precision

[Precision models](https://developer.topazlabs.com/video-models/upscaling-and-enhancement/precision) generally cost less than generative models and give you direct control over cleanup and sharpening.

| Model | When to use it | Variants and limits |
| --- | --- | --- |
| Proteus | General cleanup, especially for a first test | Standard or Natural (2× only) |
| Rhea | Enlarge fine textures at a high scale | Up to 4× |
| Iris | Restore faces in soft or compressed footage | Medium Quality or Low Quality |
| Artemis | Match cleanup strength to the source quality | High, Medium or Low Quality |
| Gaia | Preserve clean footage or upscale animation and CG | High Quality or CG |
| Theia | Tune sharpness or keep the original texture | Fine Tune Detail or Fine Tune Fidelity |

Start with `parameters` set to **Auto**. Topaz estimates the settings and ignores the sliders. Choose **Relative** to adjust those estimates or **Manual** to use your exact values.

Show advanced inputs to adjust detail, compression artifact recovery, noise, halos, preblur, sharpening, original detail recovery, grain, and grain size.

#### Frame interpolation

To change only the frame rate, set `model` to **None (interpolation only)**, choose an interpolation model, and set the target `fps`. The node keeps the source dimensions. You can also interpolate as part of an upscale.

Try **Apollo** for exact multiples such as 24 → 48 fps, **Chronos** for layered movement or **Aion** for complex slow motion. The Fast variants favor simpler motion and shorter processing times. See [Topaz's interpolation guide](https://developer.topazlabs.com/video-models/frame-interpolation) and [slow-motion examples](https://docs.topazlabs.com/video-ai/filters/frame-interpolation).

- **Starlight and Astra** support Apollo and Chronos.
- **Precision and interpolation-only jobs** also support Apollo Fast, Chronos Fast, and Aion.

Under advanced inputs, set `slowmo` to **2** to double the clip's duration, or turn on `remove_duplicates` to replace repeated frames. Lower `duplicate_threshold` to catch only near-identical frames.

#### Other inputs

| Input | What it does |
| --- | --- |
| `resolution` | **4K (2160p)**, **1440p**, and **1080p** target the short edge and cap the long edge at the matching 16:9 width. **2x source** doubles both dimensions. **source size** keeps them. Presets preserve aspect ratio and round dimensions to multiples of 4. |
| `output_width`, `output_height` | [Custom pixel targets](#custom-output-dimensions). Set one side to keep proportions. Reset both to 0 to use `resolution` again. |
| `encoder` | H.265 10-bit (default), H.265 8-bit, H.264, and AV1 10-bit produce MP4 files. ProRes 422 HQ produces a MOV. |
| `audio` | [Copy, convert or remove audio](#video-audio). Choose **Remove** to strip audio before upload. |
| `compression` | Low, Mid, or High for MP4 output. Low gives the largest file and best quality. This is separate from the Precision slider that repairs compression artifacts. |
| `filename_prefix` | Path and filename under ComfyUI's output folder. The default `video/topaz` produces names such as `video/topaz_00001_.mp4`. Add `%model%` to name files after the model, so `video/%model%` saves `video/Proteus_00001_.mp4`. `%year%`, `%month%`, `%day%`, `%width%` and `%height%` fill in the date and output size. Video Upscale checks the path before it asks for a paid render. |
| `render_range` | **Full video** (default) processes the connected input. **Test clip** shows `start_seconds` and `duration_seconds` and adds `_test` to the filename prefix. |
| `upload_crf` | Advanced. H.264 quality for test clips, rotated, trimmed or cropped sources, generated videos and other conversions to MP4. Lower values preserve more detail. The default is 10. Audio removal alone does not re-encode the video track. |
| `render_version` | Advanced. Leave at **0** to [reuse matching jobs](#duplicate-job-protection). Choose an unused number for another paid render. |

## Costs and limits

To see what past runs cost, open [Credit usage](#credit-usage) from ComfyUI's Help menu.

### Image Upscale

Topaz [prices images](https://developer.topazlabs.com/getting-started/model-pricing/image-models) by **output** megapixels (MP) and rounds each image's cost up separately. For one 1024 × 1024 image, 2× produces 2048 × 2048 and 4× produces 4096 × 4096.

| Models | Output per credit | 2× | 4× |
| --- | ---: | ---: | ---: |
| Standard 2, High Fidelity 3, Art & CGI, Text & Shapes, Detail Faces | 24 MP | 1 credit | 1 credit |
| Wonder 4, Wonder 3.5 | 8 MP | 1 credit | 3 credits |
| Standard Max, Recover 3, Redefine | 4 MP | 2 credits | 5 credits |
| Bloom 2, Bloom 1 Realism, Bloom 1 Creative | 2 MP | 3 credits | 9 credits |

**`max_credits` stops the upload if the estimated batch cost exceeds your limit.** Its default of **0** disables the check. ComfyUI runs the node once for each item in a list, so each item gets its own limit. Up to four image items or two videos run at a time, and **Stop** cancels the ones still waiting without a charge. The estimate can't guarantee a final charge.

<details>
<summary>How the estimate works with connections, batches and retries</summary>

The estimate reads dimensions from **Load Image** and common workflows such as **Empty Latent Image → KSampler → VAE Decode**. For other sources, such as a subgraph or an API node, it uses the input size from the last run and marks the price **Last run**. An `estimate_only` run is enough. You can edit the size, and it clears when you change the connected node. If both output dimensions are set, the node can estimate credits even when the source size is unknown. When the batch size is unknown, it shows credits per image. If prompted, enter the input width, height and optional batch size under **Manual**. With both output dimensions set, it only asks for the batch size. These values only affect the estimate and aren't saved. A connected model or size input can defer the estimate until execution.

At execution, the node checks actual input dimensions and the full batch count, including reused jobs. If Topaz reports a different cost, the report warns you and the node checks the remaining budget before submitting another image.

</details>

**A slightly smaller image can cost a credit less.** A 1024 × 1024 image at 2× is 4.19 MP, just over a step for several models. With Bloom 2, 2000 × 2000 costs 2 credits instead of 3. If trimming up to 5% per side saves a credit, the node offers a button that sets `output_width` or `output_height` for you.

The node transfers **8-bit RGB PNGs** and handles [transparency](#keeping-transparency) locally. Output is limited to 32,000 pixels per side and 256 MP, or less if Pillow's image safety limit is lower (about 179 MP by default). The node keeps the delivered pixels and flags any size difference in the report. All images in an output batch must have matching dimensions.

### Video Upscale

For a **10-second, 1280 × 720 clip at 30 fps** with interpolation off, Topaz publishes these estimates for 300 output frames.

| Model | 1080p | 4K |
| --- | ---: | ---: |
| [Proteus](https://developer.topazlabs.com/getting-started/model-pricing/video-models) | 3 credits | 9 credits |
| [Starlight 2.7](https://developer.topazlabs.com/video-models/upscaling-and-enhancement/generative/starlight-2.7) | 12 credits | 26 credits |
| [Starlight Fast 3](https://developer.topazlabs.com/video-models/upscaling-and-enhancement/generative/starlight-fast-3) | 12 credits | 26 credits |

These rates were checked in December 2026. Topaz's Proteus example uses H.265 with **High** compression. The node defaults to **Low**. Use the [calculator](https://developer.topazlabs.com/credit-calculator) for your settings, especially if you add interpolation or slow motion. Check your Topaz account for actual charges.

For a shorter test, **5 seconds at 24 fps** gives 120 frames. Both Starlight models above estimate **5 credits at 1080p** or **11 at 4K**. Topaz says [Fast 3](https://developer.topazlabs.com/video-models/upscaling-and-enhancement/generative/starlight-fast-3) can render 10 seconds at 1080p in under 40 seconds. Allow extra time for transfers and queueing.

- Topaz requires the [MP4 prepared for upload](https://developer.topazlabs.com/reference/video/create-request/create-video-request) to be **under 100 GB**. The node checks the size before requesting a quote. For other formats and generated video, the converted MP4 counts.
- Starlight 2.7 and H.264 each cap the output at **4096 pixels per side**. The node checks these limits and Astra 2's frame count before upload.
- H.265 and the built-in presets support up to **8192 pixels per side**. For larger custom targets, the node supports **16,384 × 8704** with AV1 in either orientation and **16,384 × 16,384** with ProRes, subject to the model's limits. See [Topaz's encoder limits](https://developer.topazlabs.com/reference/video/create-request/create-video-request).

### Large video uploads

**You don't need to split the clip.** Video Upscale streams the MP4 to the [upload URLs Topaz provides](https://developer.topazlabs.com/reference/video/accept-request/accept-and-upload-video-request). For example, if Topaz returns three URLs for a 1.2 GB file, the node sends 500 MB, 500 MB and 200 MB in order. A short clip over 500 MB can still use a single URL.

During upload, the progress bar tracks bytes sent and the node shows the part number. If a connection drops or storage returns a temporary error, the node retries only the affected part, up to three attempts in the same run. The ComfyUI log shows the request ID and part number.

## Duplicate job protection

**Leave `render_version` at 0 for normal use.** With `estimate_only` off, both upscale nodes check for a matching job under your ComfyUI profile and Topaz key. If a node finds one, it waits for that job or downloads the result without uploading again. The report says **Reused** and shows the original job's credits or estimate. You can also check **Item reused** in [Extract Metadata](#job-metadata).

**Want another paid render with the same settings?** Open the node's advanced inputs and change `render_version` to a number you haven't used for that job, such as **1**. Keep it at **1** to retry that version. Switching back to **0** looks for the original job. This applies to the entire image batch and leaves model seeds unchanged.

- **Images** match the uploaded PNG, processing settings and batch position. Keep the same order when resuming a batch. Changing a mask can change the uploaded colors. Image Upscale keeps the matches available at the start of the batch even if new jobs push them out of history during the run.
- **Videos** match the prepared MP4 and processing settings, including audio and encoding. The node reads the file locally before requesting a paid render. A conversion that produces different bytes can lead to a new job. To recover a video submitted before the rotation fix, use [Retrieve Video](#recovering-video-jobs) with the original request ID. Estimate-only runs always get a quote and skip matching.
- Changing only `max_credits` or `filename_prefix` preserves a match. Image Upscale still checks the full batch against your limit. A reused video saves another copy with the current prefix.

**Check [Job history](#job-history) before retrying an interrupted run.** Matching survives restarts for jobs recorded since this feature was installed, while their history entries remain. Older jobs, missing IDs, a different profile or key, and removed or pruned records can lead to a new charge. If you have the ID and only want the existing result, use [Retrieve Image](#recovering-image-jobs) or [Retrieve Video](#recovering-video-jobs).

## Job history

Open **Help → Topaz API: Job history** in ComfyUI, even on an empty canvas. Search by model, setting, date, ID, dimensions or video filename, or filter by date, media type and status. Expand a job to see its settings, copy its ID and compare requested and delivered dimensions.

<img src="docs/images/job-history.png" width="760" alt="Sample job history showing images and videos, with one completed video expanded to show its ID, dimensions, estimated credits, settings and saved filename.">

**Reload list** reads the last known status from the ComfyUI host. **Refresh status** checks one job with Topaz. Neither action queues a workflow. Image batches have one entry per image. Completed images show reported credits when available. [Video costs are estimates](https://developer.topazlabs.com/reference/video/get-request-status/get-video-request-status), even when the range narrows to one number.

- **Settings** lists the choices you made on the node, such as sliders, scale, encoder and test range. **Copy settings** puts them on the clipboard. Precision sliders at 0 are left out. Prompts aren't saved, so the list only notes that you used one. Jobs from before this was added show no settings.
- **Open Retrieve Image** opens a separate workflow for an existing job. Use **Select for batch** to [recover several images](#recovering-image-jobs) together. **Download PNG** saves a completed image directly to your browser's downloads.
- **Open Retrieve Video** opens a separate workflow with the request ID filled in. Run it to wait for the job or save the file. For an interrupted upload, refresh the status first.
- **Review cancellation…** shows the [estimated charge and refund](#canceling-a-video-job) before you decide.

The host keeps the latest **500 jobs for up to 30 days** per ComfyUI profile and API key. This starts with new submissions after the update. Quote-only checks and older jobs are excluded. **Download results promptly.** Topaz can remove the files before their history entries expire.

**Remove…** deletes one local entry. **Clear history…** removes all listed records for this profile and key, including jobs hidden by your filters. Neither cancels jobs, deletes files or clears the separate [recent video list](#recovering-video-jobs). Anyone sharing the same ComfyUI profile and key can see these records and retrieve results. See [storage and privacy](SECURITY.md#job-history).

## Credit usage

Open **Help → Topaz API: Credit usage** or click **Credit usage** in [Job history](#job-history). The dashboard starts with the last seven days. Filter by media type, model or local submission date. Choose **All history** to include the full date range for your profile and key.

<img src="docs/images/credit-usage.png" width="760" alt="Sample ComfyUI credit usage dashboard showing 40 reported credits for 40 images and an estimated 32 to 47 credits for five videos, with daily bars and totals by model.">

Each completed job counts once, even if you retrieve it again or its download expires. A batch of four images counts as four jobs.

- **Reported credits** come from completed images for which Topaz returned a cost, including zero.
- **Estimated credits** cover videos and images without a reported cost. Striped bars show the upper estimate. Hover over a day, tap the chart or use the previous and next buttons to see the range. With the chart focused, use the arrow keys to step through days or Home and End to jump to either end.
- The **Completed jobs** count includes jobs with unknown costs. A dash means no amount is available.

**Export CSV** saves the filtered totals by date, media type and model. Export before clearing history or reaching the [retention limits](#job-history) if you want a longer record. **Reload** reads local history. To check an individual job with Topaz, use **Refresh status** in Job history.

Check your [Topaz account](https://account.topazlabs.com/manage-api) for final charges. Jobs without confirmed completion are excluded, so the dashboard can miss charges for canceled jobs, interrupted runs and work outside this history.

## Stopping and recovering jobs

**Check [Job history](#job-history) and your [Topaz account](https://account.topazlabs.com/manage-api) before resubmitting.** You can also find the process ID (image) or request ID (video) in the report, error or ComfyUI log. If an upload stopped before you received an ID, check for a matching job. A second upload can cost credits even if the first result never reached ComfyUI.

### Recovering image jobs

Use **Topaz API: Retrieve Image (own key)** with the original Topaz account to wait for an existing job or download a completed result without risking a new submission.

1. Open **Help → Topaz API: Job history**, expand an image and choose **Open Retrieve Image**. For several images, click **Select for batch** on each one in the order you want, then **Open batch**.
2. If the job is missing from history, load the [Retrieve Image workflow](example_workflows/retrieve-image.json) and paste the Topaz process ID from the original report or ComfyUI log into `process_id`. For a batch, paste one ID per line or separate them with commas. This also works with history disabled.
3. Run the separate workflow to preview the results. Connect **Save Image** to keep a copy or use the `image` output in another workflow. The report lists the IDs and original credits when available.

**To restore transparency**, connect the original **Load Image** `MASK` to `mask` on **Retrieve Image**. For RGBA sources, get the mask from **Split Image with Alpha**. Match the original `crop_to_fill` setting in the advanced controls. You can change the mask here without paying for another upscale.

With no mask connected, **Retrieve Image** keeps any transparency in the downloaded PNG. It also ignores the blank 64 × 64 mask that **Load Image** supplies for files without alpha. If you intentionally need a solid black 64 × 64 mask, resize it to 128 × 128 before connecting it.

<img src="docs/images/image-recovery.png" width="760" alt="Sample history with two images selected for recovery. The first selected image is complete and the second is still processing.">

All images in a batch must have the same **delivered dimensions**. If a job failed, was canceled or expired, remove its ID and retrieve the others. Retrieve Image never uploads, resubmits or cancels a job. **Stop** and the three-hour wait limit per image only end the local wait. The original job can still finish and incur charges.

If a batch stopped before every image received an ID, only the submitted jobs can be retrieved. To resume a partial batch in **Image Upscale**, queue the same images in the same order with the same settings and `render_version`. [Duplicate job protection](#duplicate-job-protection) checks each position separately. New submissions can spend credits.

<details>
<summary>When can an image retry cost credits?</summary>

If Image Upscale discovers an expired match, it stops. **Queue again with the same settings, image order and `render_version`** to replace the expired image and reuse the available results. Each replacement can cost credits. Failed, canceled or deleted images can also be replaced.

Topaz keeps [seven days of image status history](https://developer.topazlabs.com/getting-started/errors). A missing status (HTTP 404) counts as expired only for a job recorded at least seven days ago. A status response of HTTP 410 confirms expiry immediately. A recent 404 or a failed download keeps the original ID for another attempt.

Use Retrieve Image for mask adjustments. Identical requests in the same ComfyUI process wait for each other.

For a new image job, the node requests cancellation if you stop while waiting for processing, the wait reaches three hours per image or Topaz quotes more than the remaining limit. Check the ComfyUI log for confirmation. Topaz may decline cancellation or charge for work already done. For a reused job, Stop only ends the local wait.

</details>

### Canceling a video job

**Stop** interrupts the local upload or ends the wait in ComfyUI. Topaz can still hold credits or finish a render. To [cancel the job at Topaz](https://developer.topazlabs.com/reference/video/cancel-request/cancel-video-request), follow these steps without queuing a workflow.

1. Click **Review cancellation…** in [Job history](#job-history), under the request ID on **Video Upscale**, or after choosing a request on [**Retrieve Video**](example_workflows/retrieve-video.json).
2. Verify the request ID and check the estimated charge and refund. Choose **Keep job** or press **Esc** to leave the job alone.
3. Choose **Cancel Topaz job** only if you're ready to stop the render permanently. The node rechecks the estimate. If the credit amounts changed, review them and confirm again.

<img src="docs/images/video-cancellation.png" width="422" alt="Example cancellation review with 12 credits reserved, an estimated charge of 6 credits and an estimated refund of 6 credits.">

This example uses sample data. [Topaz estimates a full refund before processing starts](https://developer.topazlabs.com/reference/video/cancel-estimate/estimate-cancellation-outcome). Once processing begins, Topaz can charge for work already done and a cancellation fee. The final amounts can change while the job runs. If confirmation fails, check the job in Topaz before trying again.

### Recovering video jobs

**If Topaz [refuses the credit reservation (HTTP 402)](https://developer.topazlabs.com/getting-started/errors)**, add credits and queue again with the same `render_version`. Video Upscale gets a fresh quote and checks `max_credits` again. You can also keep the same version if you stopped before the node sent the acceptance request.

**If Topaz reports that the job failed**, queue again with the same `render_version`. Topaz [doesn't charge for failed jobs](https://developer.topazlabs.com/getting-started/faqs), so Video Upscale gets a fresh quote, checks `max_credits` and starts a new render. Canceled and expired jobs still need an unused `render_version`.

**If acceptance timed out or the connection dropped**, check the request ID in [Job history](#job-history) or the ComfyUI log. The node keeps that ID so a retry checks the existing request. Confirm its status with Topaz before choosing a new paid render.

If ComfyUI stopped, restarted or lost the connection after upload, use **Topaz API: Retrieve Video (own key)** with the same Topaz account. This works even if you no longer have the source file. If Video Upscale finds a matching request but can't retrieve it, it stops without starting another paid render.

1. Choose **Open Retrieve Video** in [Job history](#job-history) and skip to step 3. For a job missing from history, open the [Retrieve Video workflow](example_workflows/retrieve-video.json) in a new tab, or add just **Retrieve Video** to an empty workflow. This keeps paid nodes out of the queue.
2. Choose a recent request by time and output size, or paste the Topaz request ID from the original node, report or ComfyUI log into `request_id`. The ComfyUI prompt ID is a different ID.
3. Run the workflow. The node waits if Topaz is still processing, then saves the original MP4 or MOV under `filename_prefix` (default `video/topaz`). It returns `video` and `report` and shows a preview. To download another copy, change the prefix and run again.

**If the upload stops**, check the request in Topaz before running again. Topaz may already have reserved credits. Retrieve Video cannot resume a partial upload, accept a quote or restart a failed or canceled job.

**During processing**, both video nodes retry temporary status and download errors. **Stop** and the three-hour processing timeout end the local wait. The original job can still finish and incur charges unless you [cancel it](#canceling-a-video-job).

Download the result promptly. Topaz [normally provides a seven-day download link](https://developer.topazlabs.com/reference/video/get-request-status/get-video-request-status). Checking again doesn't renew an expired link.

The recent list keeps up to 20 request IDs with timestamps and output dimensions in this browser for up to seven days. It can include jobs that never finished uploading. Use **Clear recent requests from this browser** to remove the list. If the browser missed the ID or storage is disabled, use the ComfyUI log.

## Troubleshooting

| Problem | What to check |
| --- | --- |
| I can't find the nodes | Check the [Manager install notes](#comfyui-manager), restart ComfyUI, refresh the page and search for `own key`. Check the startup log for import errors. |
| My key is missing or rejected | [Check the key source](#check-your-key-and-balance). Save just the key on one line in a UTF-8 file. The check also spots a file with an extra `.txt` or one saved inside `default/`. If `TOPAZ_API_KEY` is set, changing the file has no effect. Restart ComfyUI after editing the environment variable. |
| The check timed out or Topaz is unavailable | The check couldn't verify the key. Check the host's connection and try **Refresh** later. |
| I see an estimate but the job fails | The image estimate runs locally. Use [Check API key & balance](#check-your-key-and-balance) to verify the key and compare the estimate with available credits. |
| The image estimate is missing or says “per image” | Check the input connection. Run with [`estimate_only` on](#image-credit-estimates) to check the actual batch. The node then remembers the input size. You can also type it under **Manual**. |
| I got an image estimate but no image | With `estimate_only` on, the node only returns the estimate. Turn it off for a paid run and connect **Save Image** or **Preview Image**. |
| **Estimate credits** is disabled | For [test clips](#video-test-renders), connected settings, files in subfolders or other formats, turn on `estimate_only` and run. The button works for a full MP4 in the top level of the input folder connected directly from **Load Video**. |
| I got a video estimate but no file | Check `estimate_only`. Turn it off only when you're ready to spend credits. A blocked or over-budget job won't save a file. |
| Retrieve Image can't find a result | Use the Topaz image process ID and the original account. Check whether the job failed, was canceled or expired. For a batch, try the other IDs separately. |
| Retrieve Video can't find my request | Check that it's a Topaz video request ID and that the configured key belongs to the original account. Check Topaz for unfinished uploads, failed jobs or expired files. |
| A job is missing from history | Click **Reload list**. Check the ComfyUI profile, configured key and host settings. For older jobs or storage errors, look for the ID in the report or ComfyUI log. |
| The node keeps finding an old job | Check its status in [Job history](#job-history). To start a new paid render, choose an unused [`render_version`](#duplicate-job-protection) under advanced inputs. |
| The node can't check for duplicates | Check that ComfyUI can read and write its user folder and that you're using the original profile. Use a retrieval node if you already have the job ID. |
| A [multipart upload](#large-video-uploads) failed | Check the request ID in Topaz before running again. If processing started, use [Retrieve Video](#recovering-video-jobs). Otherwise, check your connection and make sure the MP4 stayed unchanged during upload. |
| My video finished but won't preview | Open the saved file in a player that supports its codec. Try H.264 for future MP4 exports. Re-running just to change the codec can cost credits. |
| ComfyUI crashed or I was charged without a result | Check the [recovery steps](#stopping-and-recovering-jobs) before running again. Keep the job ID for support. |

<details>
<summary>Can I connect a frame batch or keep the audio?</summary>

Video Upscale takes ComfyUI's `VIDEO` type. If your loader returns `IMAGE` frames, use **Create Video** with the original frame rate and connect the audio if available. Leave [`audio`](#video-audio) on **Copy** in Video Upscale to keep the soundtrack.

</details>

## License

Topaz API for ComfyUI is licensed under [GPL-3.0-or-later](LICENSE), the same license as ComfyUI.

[Changelog](CHANGELOG.md) &emsp; [Contributing](CONTRIBUTING.md) &emsp; [Report a bug](https://github.com/bardisty/comfyui-topaz-api/issues/new/choose) &emsp; [Security](SECURITY.md)

<p align="center">
  <a href="#top"><img src="docs/images/icon.png" width="48" alt="Topaz API"><br>Back to top</a>
</p>

[standard-view]: https://compare.topazlabs.com/share/image?src1=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2FBird.png&src1label=Before&src2=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2FBird%20Standard%202%204x.png&src2label=After&zoom=1&view=slider
[standard-thumb]: <https://4007072434-files.gitbook.io/~/files/v0/b/gitbook-x-prod.appspot.com/o/spaces%2FJkSwaYgAsTQke14gpXAF%2Fuploads%2FYDLk41ND0n3B5ZXTohfH%2FStandard_2_slider.jpg?alt=media>
[wonder-view]: https://compare.topazlabs.com/share/image?src1=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2Fwonder4_ex3-oldphoto.jpg&src1label=Before&src2=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2Fwonder4_ex3-output.png&src2label=After&zoom=1&view=slider
[wonder-thumb]: <https://938351258-files.gitbook.io/~/files/v0/b/gitbook-x-prod.appspot.com/o/spaces%2Fik4tc42rkpL9SRR51NLK%2Fuploads%2F7vkUm52IkyNp9odXUYPh%2FWonder4_ex3-oldphoto_slider.jpg?alt=media>
[bloom-view]: https://compare.topazlabs.com/share/image?src1=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2FGenerated%20Image%20December%2016%2C%202025%20-%2010_17AM%20copy.png&src1label=Before&src2=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2FGenerated%20Image%20December%2016%2C%202025%20-%2010_17AM-bloom-2.png&src2label=After&zoom=1&view=slider
[bloom-thumb]: <https://4007072434-files.gitbook.io/~/files/v0/b/gitbook-x-prod.appspot.com/o/spaces%2FJkSwaYgAsTQke14gpXAF%2Fuploads%2FzYcRJaeJpXlBpCcGuz2Q%2FBloom2_Generated_Image_December_16_2025_-_10_17AM_slider.jpg?alt=media>
[proteus-view]: https://compare.topazlabs.com/share/video?src1=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2FSC_RipAq_001_EPRIII_LQ2.mp4&src1label=Before&src2=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2FSC_RipAq_001_EPRIII_LQ2_1_prob4.mp4&src2label=After&zoom=1&view=slider
[proteus-thumb]: <https://4007072434-files.gitbook.io/~/files/v0/b/gitbook-x-prod.appspot.com/o/spaces%2FJkSwaYgAsTQke14gpXAF%2Fuploads%2FUrxNNr6PLLPjh6Z9XyhU%2FProteus_(Ex_1)_slider.jpg?alt=media>
[starlight-view]: https://compare.topazlabs.com/share/video?src1=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2Fstarlight27_Cinematic_ultra-photorealistic_v_232585_Oqn.mp4&src1label=Before&src2=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2Fstarlight27_Cinematic_ultra-photorealistic_v_232585_Oqn-SL-2.7-enhancement-model-starlight-2-7-sharpness-max-speed-boost-on-4k.mp4&src2label=After&zoom=1&view=slider
[starlight-thumb]: <https://938351258-files.gitbook.io/~/files/v0/b/gitbook-x-prod.appspot.com/o/spaces%2Fik4tc42rkpL9SRR51NLK%2Fuploads%2Fn03A2DYPo3AMlOlg0DJr%2FStarlight_27_-_genai_232585_slider.jpg?alt=media>
[fast-view]: https://compare.topazlabs.com/share/video?src1=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2Fvideo19-seedance1.5pro-slf3-before.mp4&src1label=Before&src2=https%3A%2F%2Fdownloads.topazlabs.com%2Fweb-assets%2Fmodel-examples%2Fvideo19-seedance1.5pro-slf3-after.mp4&src2label=After&zoom=1&view=slider
[fast-thumb]: <https://4007072434-files.gitbook.io/~/files/v0/b/gitbook-x-prod.appspot.com/o/spaces%2FJkSwaYgAsTQke14gpXAF%2Fuploads%2FWxbaubRraS4eiZeGo6Ws%2Fvideo19-seedance1.5pro-slf3_slider.jpg?alt=media>

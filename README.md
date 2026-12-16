<h1 id="top" align="center"><img src="docs/images/banner.png" alt="Topaz API (own key)" width="100%"></h1>

<p align="center">
  <strong>Upscale images and video in ComfyUI with your own Topaz API key</strong><br>
  <a href="#installation">Install</a>&emsp;
  <a href="#your-api-key">API key</a>&emsp;
  <a href="#topaz-api-image-upscale">Image upscale</a>&emsp;
  <a href="#topaz-api-video-upscale">Video upscale</a>&emsp;
  <a href="#recipes">Recipes</a>&emsp;
  <a href="#models">Models</a>&emsp;
  <a href="#costs-and-limits">Costs and limits</a>
</p>

**Image Upscale** estimates credits on the canvas before you queue and returns images to your workflow. **Video Upscale** saves the finished clip without re-encoding it. Both nodes show a report after a run.

![Load Video connected to Topaz API Video Upscale with Proteus, Auto, and 2x source selected. The node saves the video and displays a job report.](docs/images/workflow.svg)

*With these settings, a 1280 × 720 clip becomes 2560 × 1440 at its original frame rate. No separate Save Video node is needed.*

**Which Topaz node should I use?** ComfyUI's built-in Topaz nodes use Comfy credits. Choose the nodes marked **(own key)** to send jobs directly to `api.topazlabs.com`. They appear in your Topaz dashboard and bill to your Topaz account. This pack also offers Starlight 2.7, all 12 Precision models, 1440p output, and ProRes 422 HQ.

This is a community project. Topaz Labs doesn't make or support it.

## Installation

You'll need **ComfyUI 0.47.4 or newer** and a [Topaz API key](https://developer.topazlabs.com). ComfyUI already includes all the Python packages this node needs.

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

Choose one method. If you set both, the environment variable takes priority.

| Method | Where to put the key | When changes take effect |
| --- | --- | --- |
| Text file | Paste just the key into `ComfyUI/user/topaz_api_key.txt`. If you use a custom user folder, put the file next to the `default/` folder. | On the next run |
| Environment variable | Set `TOPAZ_API_KEY` in the environment that starts ComfyUI. | After restarting ComfyUI |

Neither node has a key field, so your key stays out of saved workflows and output metadata. [See where your key and media go](SECURITY.md#api-keys).

## Topaz API: Image Upscale

> [!IMPORTANT]
> **API upscales spend Topaz credits**, even with unlimited image rendering in a Topaz app. Each new image job is billed separately. [Topaz billing FAQ](https://developer.topazlabs.com/getting-started/faqs)

1. Connect **Load Image** or **VAE Decode** to **Topaz API: Image Upscale (own key)** under **Topaz API → Image**.
2. Choose a model and set `scale` from 1 to 6. The default doubles both dimensions. Use 1 for enhancement at the source size.
3. Check the live estimate. To stop before upload if the estimated batch cost exceeds a limit, set `max_credits`. The default of 0 disables this check.
4. Connect the `image` output to **Preview Image**, **Save Image**, or the next step in your pipeline and queue the workflow. The node returns an RGB batch in input order. It doesn't save a separate file.

| Model | Controls | Output per credit | 1024 × 1024 at 4× |
| --- | --- | ---: | ---: |
| [Standard 2](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/precision/standard-2) | Sharpen, denoise and fix compression artifacts | 24 MP | 1 credit |
| [Wonder 4](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/generative/wonder-4) | Automatic restoration and face recovery | 8 MP | 3 credits |
| [Bloom 2](https://developer.topazlabs.com/image-models/upscaling-and-enhancement/creative/bloom-2) | Creativity, seed and optional prompt. Leave the prompt blank for automatic guidance. | 2 MP | 9 credits |

The estimate uses [Topaz's output megapixel pricing](https://developer.topazlabs.com/getting-started/model-pricing/image-models). It rounds up each image separately. The node reads dimensions from the loaded image or common workflows such as **Empty Latent Image → KSampler → VAE Decode**. When batch size is unknown, it shows credits per image. For other sources, enter the input width, height and optional batch size under **Manual**. Those values only affect the estimate and aren't saved. If a connection supplies the model or scale at runtime, the estimate waits until execution.

The node checks `max_credits` against the actual input dimensions and batch count for each execution. This is an estimate for the full batch, including reused jobs. ComfyUI runs each item in a **list** separately, so each item gets its own limit. The estimate cannot guarantee a final charge. If Topaz reports a different cost, the node warns in the report and checks the remaining budget before submitting another image.

### Recovering image jobs

If a status check or download fails, the node retries it automatically. If the batch still stops, check the process IDs in the error or ComfyUI log against your Topaz dashboard. **If an upload was interrupted and no ID came back, check for a job before queueing again.** A second upload can cost credits even if the first result never reached ComfyUI.

With the same ComfyUI process running, queue the same images in the same order with the same model settings and API key to reuse recent jobs. Changing only `max_credits` also reuses them if the batch passes the estimate check. An identical concurrent request waits for the first one. The node remembers up to 4,096 process IDs for six days in memory. Restarting ComfyUI, evicting an ID or changing the input can cause a new paid submission. Topaz keeps completed outputs for [seven days](https://developer.topazlabs.com/getting-started/faqs). If Topaz reports that a job is gone, the node forgets its ID and stops before submitting a replacement.

The `report` shows each process ID, the number of reused jobs and the original credits reported by Topaz when available. If the delivered dimensions differ from the request, the node keeps the delivered pixels and reports the difference. All images in one output batch must have matching dimensions.

The node accepts RGB images and uses 8-bit PNG for transfer. Output is limited to 32,000 pixels per side and 256 MP, or less if Pillow's image safety limit is lower (about 179 MP by default).

## Topaz API: Video Upscale

> [!IMPORTANT]
> **Queueing a clip starts a paid job.** Try a short clip first. Once Topaz is processing it, stopping the ComfyUI queue only stops the wait. Cancel the job in your Topaz dashboard if needed.

1. Add **Load Video** and choose a short MP4 under 500 MB. If you already have a **Create Video** node, you can use its output instead.
2. Search for **Topaz API: Video Upscale (own key)** under **Topaz API → Video**. Connect the source's `VIDEO` output to `video`.
3. To double the video's dimensions, select **Proteus**, leave `parameters` on **Auto**, set `resolution` to **2x source**, and leave `interpolation` **off**.
4. Queue the workflow. When Topaz finishes, preview the result on the node or open `ComfyUI/output/video/`. The default filename starts with `topaz_`.

The **video** output passes the saved file to the next node. The **report** output gives you the same text you see on the canvas, including the filters, input and output dimensions and frame rates, credit estimate when available, request ID, and file path.

## Recipes

| Goal | Model | Settings |
| --- | --- | --- |
| Clean up a clip at its original size | Proteus | Choose **source size** and **Auto**. Switch to **Relative** to adjust the cleanup. |
| Restore an AI video at 4K | Starlight 2.7 | Choose **4K (2160p)**. Start at `sharpness` **4** and lower it for a softer result. |
| Guide detail with a prompt | Astra 2 (creative) | Describe the scene in `prompt`. Keep the clip to 450 frames or fewer. |
| Convert 24 fps to 48 fps at the same size | None (interpolation only) | Choose **Apollo** and set `fps` to **48**. Leave `slowmo` at **1**. |
| Export a master for editing | Any enhancement model | Set `encoder` to **ProRes 422 HQ (mov)**. The compression setting has no effect. |

## Models

### Generative

Starlight and Astra work well for AI video and heavy restoration. Topaz bills these models per output frame.

| Model | Controls and limits |
| --- | --- |
| Starlight 2.7 | `sharpness` from 1 to 5. Maximum output of 4096 px per side. |
| Starlight Fast 3 and Fast 2 | No extra controls. |
| Astra 2 (creative) | `creativity` controls how much detail Astra can reinvent. Set it to 0 to stay closest to the source. Leave `sharp` at 0.5 to skip pre-sharpening. Up to 9,000 frames without a prompt or 450 with one. |
| Starlight Precise 2.6 and 2.5 | 2.6 has a `sharpness` range of 1.0 to 5.0. Topaz replaced it with Starlight 2.7. Version 2.5 has no extra controls. |
| Astra 1 / Starlight Creative | Low, middle, or high `creativity`. Deprecated, with retirement scheduled on or after January 1, 2027. |

### Precision

These models cost less than the generative models and give you direct control over cleanup and sharpening.

| Model | Variants and limits |
| --- | --- |
| Proteus | Standard or Natural (2× only) |
| Rhea | Up to 4× |
| Iris | Medium Quality or Low Quality, for faces |
| Artemis | High, Medium, or Low Quality |
| Gaia | High Quality or CG |
| Theia | Fine Tune Detail or Fine Tune Fidelity |

Start with `parameters` set to **Auto**. Topaz estimates the settings and ignores the sliders. Choose **Relative** to adjust those estimates or **Manual** to use your exact values.

Show advanced inputs to adjust detail, compression artifact recovery, noise, halos, preblur, sharpening, original detail recovery, grain, and grain size.

### Frame interpolation

To change only the frame rate, set `model` to **None (interpolation only)**, choose an interpolation model, and set the target `fps`. The node keeps the source dimensions. You can also interpolate as part of an upscale.

- **Starlight and Astra** support Apollo and Chronos.
- **Precision and interpolation-only jobs** also support Apollo Fast, Chronos Fast, and Aion.

Under advanced inputs, set `slowmo` to **2** to double the clip's duration, or turn on `remove_duplicates` to replace repeated frames. Lower `duplicate_threshold` to catch only near-identical frames.

## Other inputs

| Input | What it does |
| --- | --- |
| `resolution` | **4K (2160p)**, **1440p**, and **1080p** target the short edge and cap the long edge at the matching 16:9 width. **2x source** doubles both dimensions. **source size** keeps them. The node preserves aspect ratio and rounds dimensions to multiples of 4. |
| `encoder` | H.265 10-bit (default), H.265 8-bit, H.264, and AV1 10-bit produce MP4 files. ProRes 422 HQ produces a MOV. |
| `compression` | Low, Mid, or High for MP4 output. Low gives the largest file and best quality. This is separate from the Precision slider that repairs compression artifacts. |
| `filename_prefix` | Path and filename under ComfyUI's output folder. The default `video/topaz` produces names such as `video/topaz_00001_.mp4`. |
| `upload_crf` | Advanced. The node uploads existing MP4 files directly. For other inputs it creates an H.264 MP4 at this quality. Lower values preserve more detail. The default is 10. |

## Costs and limits

### Image Upscale

Check the [live estimate and per-model rates](#topaz-api-image-upscale) before queueing. The node requests cancellation if you stop while waiting for processing, the wait reaches three hours per image, or Topaz quotes more than the remaining credit limit. Check the ComfyUI log for confirmation. Topaz may decline cancellation or charge for work already done.

### Video Upscale

- **Billing.** The credit estimate appears in the report **after** the job finishes. Check your Topaz account for actual charges. Slow motion increases the number of output frames and can raise the cost.
- **Timeout.** The node stops waiting after three hours. The job may still finish and incur charges. Check its status in the Topaz dashboard.
- **Uploads.** The node supports single-part uploads under 500 MB. For inputs converted to MP4, the limit applies to the converted file.
- **Output size.** Starlight 2.7 and H.264 each limit output to 4096 px per side. The node checks these limits and Astra 2's frame count before upload.

## License

Topaz API is licensed under [GPL-3.0-or-later](LICENSE), the same license as ComfyUI.

[Changelog](CHANGELOG.md) &emsp; [Contributing](CONTRIBUTING.md) &emsp; [Report a bug](https://github.com/bardisty/comfyui-topaz-api/issues/new/choose) &emsp; [Security](SECURITY.md)

<p align="center">
  <a href="#top"><img src="docs/images/icon.png" width="48" alt="Topaz API"><br>Back to top</a>
</p>

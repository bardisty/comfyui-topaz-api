<p align="center"><img src="docs/images/icon.png" width="128" alt=""></p>

<h1 align="center">Topaz API (own key)</h1>

ComfyUI nodes for Topaz Labs' cloud API, called with your own Topaz API key and billed to your Topaz account. The first node, **Topaz API: Video Upscale**, upscales and restores video with Starlight, Astra and Topaz's Precision models, with optional frame interpolation.

This is a community node pack. Topaz Labs doesn't make or support it.

ComfyUI also has built-in Topaz nodes. Those run through Comfy's API service and bill Comfy credits. This pack sends requests straight to `api.topazlabs.com` with your key, so jobs appear in your Topaz dashboard and bill to your Topaz account. It also offers models and output options the built-in node doesn't, such as Starlight 2.7, the Precision models, 1440p output and ProRes.

## Installation

### Requirements

- **ComfyUI** 0.47.4 or newer.
- **A Topaz API key** from your Topaz Labs account. See [Topaz's API documentation](https://developer.topazlabs.com).

The pack needs no Python packages beyond what ComfyUI already includes.

### ComfyUI-Manager

Search for **Topaz API** in ComfyUI-Manager, install it, and restart ComfyUI.

> [!NOTE]
> The Comfy Registry's automated scanner flags this pack, because it reads an API key and calls Topaz's API. A flagged version waits for a manual review before the registry lists it. ComfyUI-Manager still installs flagged packs when ComfyUI only listens on localhost (the default). If your ComfyUI binds to a network address such as `--listen 0.0.0.0`, add `topaz-api` to `nodepack-whitelist.list` next to ComfyUI-Manager's `config.ini`, or install manually below.

### Manual install

Clone the repository into `ComfyUI/custom_nodes/` and restart ComfyUI:

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/bardisty/comfyui-topaz-api.git
```

### Your API key

The node looks for the key in two places, in this order:

1. The `TOPAZ_API_KEY` environment variable. Set it before starting ComfyUI; a change takes effect after a restart.
2. A file named `topaz_api_key.txt` in ComfyUI's user folder: the folder that holds `default/`, which is `ComfyUI/user/` in a standard install. The node reads the file on every run, so no restart is needed.

The key is never a widget, so it stays out of saved workflows and the metadata of saved files. See [SECURITY.md](SECURITY.md) for what the node sends where.

## Topaz API: Video Upscale

Find it under **Topaz API > Video**, or search for "topaz". Connect a video, for example from Load Video or Create Video, pick a model and a size, and queue. The node uploads the clip, waits for Topaz to finish, and saves Topaz's file to ComfyUI's output folder as delivered, without re-encoding it.

### Models

**Generative** models suit AI video and heavy restoration. They bill per output frame.

| Model | Settings |
| --- | --- |
| Starlight 2.7 | `sharpness` 1 to 5. Outputs at most 4096 px per side. |
| Starlight Precise 2.6 | `sharpness` 1.0 to 5.0. Topaz replaced it with Starlight 2.7. |
| Starlight Precise 2.5 | None |
| Starlight Fast 3, Starlight Fast 2 | None |
| Astra 2 (creative) | `creativity`, an optional scene `prompt`, and `sharp`. Takes at most 9,000 frames, or 450 with a prompt. |
| Astra 1 / Starlight Creative | `creativity` low, middle or high. Deprecated; Topaz retires it on or after January 1, 2027. |

**Precision** models are Topaz's classic enhancement models and cost much less: Proteus, Proteus Natural (2x only), Rhea (up to 4x), Iris Medium and Low Quality (faces), Artemis High, Medium and Low Quality, Gaia High Quality and CG, and Theia Fine Tune Detail and Fidelity. Each has a `parameters` choice:

- **Auto**: Topaz estimates every setting, and the sliders are ignored.
- **Relative**: your slider values nudge Topaz's estimates.
- **Manual**: your slider values are used as they are.

The sliders (details, compression, noise, halo, preblur, sharpen, recover original detail, grain and grain size) are advanced widgets, hidden until you show advanced inputs.

Choose **None (interpolation only)** to change only the frame rate.

### Other inputs

- **resolution**: 4K, 1440p or 1080p set the short edge and cap the long edge at the matching 16:9 width. **2x source** and **source size** scale the input. The aspect ratio is kept, and Topaz rounds sizes to multiples of 4. Ignored for interpolation only.
- **interpolation**: off, or Apollo, Apollo Fast, Chronos, Chronos Fast or Aion, with a target `fps`. Advanced widgets add a `slowmo` factor and duplicate-frame removal. With a Starlight or Astra model, Topaz accepts only Apollo and Chronos.
- **encoder**: H.265 10-bit (the default), H.265 8-bit, H.264, ProRes 422 HQ in a MOV, or AV1 10-bit. H.264 is limited to 4096 px per side.
- **compression**: Low, Mid or High, for every encoder except ProRes. Low gives the largest file and the best quality.
- **filename_prefix**: the path under ComfyUI's output folder. A counter and the extension are added.
- **upload_crf** (advanced): when the input isn't already an MP4 file, the node encodes an H.264 upload at this quality. The default of 10 is visually lossless.

The node outputs the upscaled **video** and a **report**: the filters sent, the input and output sizes and frame rates, Topaz's credit estimate, the request id and the saved file. The report also shows on the node after each run.

### Costs and limits

- Topaz bills each job to your account. Check the credit estimate in the report against your plan.
- Stopping the ComfyUI queue only stops the node from waiting. The job keeps running at Topaz and is billed, so cancel it in your Topaz dashboard if needed. The node also stops waiting after 3 hours.
- Uploads must be a single part, which means files under 500 MB.
- The node checks the limits it knows about before it contacts Topaz: Starlight 2.7's and H.264's 4096 px per side, and Astra 2's frame counts. A job over a limit stops with an error before anything is uploaded.

## License

GPL-3.0-or-later, the same license as ComfyUI. See [LICENSE](LICENSE).

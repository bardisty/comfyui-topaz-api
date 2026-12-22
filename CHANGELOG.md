# Changelog

What changed in each Topaz API release, newest first. Each release's [GitHub release page](https://github.com/bardisty/comfyui-topaz-api/releases) shows the same notes, with the list of merged pull requests under them.

## 0.4.0: Live job status, fewer wasted credits and settings in job history

### Before you update

- **Image Upscale** and **Video Upscale** keep your saved settings and connections. Restart ComfyUI and refresh the page after updating, or **Estimate credits** can fail.
- **Topaz nodes behind a switch that is off** now need an API key, because paid upscales check for one when you queue. Bypass them with **Ctrl+B** to run the workflow without a key.
- **List inputs** now run up to four images or two videos at a time. Before, every item started at once, so a long list can take longer.
- **Failed videos** render again when you queue the same settings. Before, you had to change `render_version`. The new run gets a fresh quote and checks `max_credits`.
- **Job history** now saves the settings of new jobs, but never your prompt text. If other people can open your ComfyUI, such as on a shared server, they can see those settings too.

### New

#### Follow a job while it runs

- **All four upscale and retrieval nodes** show the current step and a running timer, with a percentage when one is available. Batches name the image, and lists show a line for each running item.

#### Avoid wasted credits

- **Image Upscale** and **Video Upscale** catch a missing key and settings that can't work when you queue, before any other node starts.
- **Image Upscale** offers a slightly smaller size when it saves a credit. For example, a 1024 × 1024 image with `Bloom 2` costs 2 credits at 2000 × 2000 instead of 3 at 2048 × 2048.
- **Video Upscale** keeps your quote when you change `max_credits`. **Set max_credits to…** copies the top of the quoted range.
- **Video Upscale** warns you when you switch from **Test clip** back to **Full video** with `estimate_only` off.

#### Set sizes and file names

- **Image Upscale** adds `output_long_edge`. One value suits both portrait and landscape images. See [custom output dimensions](https://github.com/bardisty/comfyui-topaz-api/blob/v0.4.0/README.md#custom-output-dimensions).
- **Image Upscale** remembers the input size from the last run when it can't read it from the workflow, such as for images from a subgraph or an API node. The live estimate marks these prices **Last run**. It also reads sizes through more samplers, image scaling and bypassed nodes.
- **Video Upscale** and **Retrieve Video** accept `%model%` in `filename_prefix`. `video/%model%` saves files such as `video/Proteus_00001_.mp4`.

#### Find out how you made a result

- **Job history** shows the settings behind each new job, with a button to copy them. Search by setting or date, or show only today or the last seven days. See [Job history](https://github.com/bardisty/comfyui-topaz-api/blob/v0.4.0/README.md#job-history).
- **Compare images** is a new [example workflow](https://github.com/bardisty/comfyui-topaz-api/blob/v0.4.0/example_workflows/compare-images.json) for inspecting two images with a slider. It needs no API key or credits.

### Fixed

- **Image Upscale** and **Video Upscale** say what to do when Topaz refuses a request, such as for a bad key or missing credits, instead of showing raw JSON. The key check also spots a key file with the wrong name or in the wrong folder.
- **Video Upscale** checks `filename_prefix` before a paid render. Before, a bad path failed after the render, and on Windows a colon could hide the finished video.
- **Video Upscale** no longer says it is waiting after a job fails or you stop the run. The request ID and **Review cancellation…** stay on the node.
- **Video Upscale** shows the right dimensions when a custom size is over the limit.
- **Image Upscale** keeps a typed input size and batch size when you set both output dimensions.

## 0.3.0: Video credit estimates, test clips and job recovery

### Before you update

- **Image Upscale** and **Video Upscale** keep your saved settings and connections. Existing workflows have `estimate_only` off, so running them can still spend Topaz credits.
- **Duplicate job protection** reuses matching jobs by default. Keep images in the same batch order when retrying. Choose an unused `render_version` only when you want a new paid render with the same settings.
- **Job history** starts with new submissions. Reuse after a restart requires a matching entry under the same ComfyUI profile and API key. Save any older job IDs for **Retrieve Image** or **Retrieve Video**.
- **Shared servers** expose the credit balance to ComfyUI users by default. Anyone with access and a video request ID can cancel that job. Review the [host settings](https://github.com/bardisty/comfyui-topaz-api/blob/v0.3.0/README.md#check-your-key-and-balance) before updating.

### New

#### Check costs before you render

- **Check API key & balance** verifies your key and shows available and reserved credits without running a workflow.
- **Image Upscale** estimates the whole batch locally with `estimate_only` on. Try the [batch estimate example](https://github.com/bardisty/comfyui-topaz-api/blob/v0.3.0/example_workflows/image-estimate.json) without a key.
- **Video Upscale** can request a quote without uploading the video. Click **Estimate credits** for an MP4 connected directly from **Load Video**, or run with `estimate_only` on for other inputs.
- **Video Upscale** checks the upper estimate against `max_credits` before accepting each new job. Set a positive limit to block missing or over-budget quotes. Topaz can revise the estimate after upload.
- **Credit usage** in the Help menu separates reported costs from estimates. Filter completed jobs by date, media type or model and export totals as CSV.

#### Choose settings and test a clip

- **Help me choose a model** suggests models and presets by task. Save your own settings in **My Presets** or share them as JSON.
- **Image Upscale** adds ten models, including `High Fidelity 3`, `Recover 3` and `Redefine`.
- **Image Upscale** preserves transparency when you connect both `IMAGE` and `MASK` from **Load Image**. Keep the mask for recovery.
- **Image Upscale** and **Video Upscale** accept `output_width` and `output_height`. Set one dimension to keep the original proportions or both to request an exact size.
- **Video info** shows source and expected dimensions, frame rate, duration and audio on the node.
- **Video Upscale** lets you try a short section before rendering the full video. Set `render_range` to **Test clip** and choose the start and duration in seconds. Rendering the clip costs credits.
- **Video Upscale** can copy or convert audio. Choose **Remove** to strip the soundtrack locally before upload.
- **Video Upscale** handles large files with multipart uploads. You can follow upload progress, and the node retries only the affected part after a temporary failure.

#### Recover jobs and use their results

- **Job history** in the Help menu keeps up to 500 jobs for 30 days per profile and key. Search for a job, refresh its status or open a separate retrieval workflow. Download results promptly because files can expire sooner.
- **Retrieve Image** and **Retrieve Video** wait for existing jobs or download finished results without starting another render. For transparent images, reconnect the original mask.
- **Review cancellation** shows the estimated charge and refund before you cancel a video at Topaz. ComfyUI's **Stop** only stops the local upload or wait.
- **Extract Metadata** reads the new `metadata` output on all four upscale and retrieval nodes. Use a job ID, credit estimate or delivered size in another node without parsing the report.

### Fixed

- **Video Upscale** respects upstream trims and crops on MP4 inputs and uses playback dimensions for rotated footage.
- **Image Upscale** stops waiting when Topaz reports an expired or deleted image. Retrying the batch reuses available matches. New submissions can cost credits.

## 0.2.0: Image upscaling with live credit estimates

### Before you update

- Existing video workflows need no changes. Image Upscale uses the same Topaz API key. Each new image job uses Topaz credits.

### New

- **Topaz API: Image Upscale (own key)** enhances a single image or a batch with `Standard 2`, `Wonder 4`, or `Bloom 2`. Set `scale` from 1 to 6 and connect the `image` output to Preview Image, Save Image, or the next node in your workflow.
- **Image Upscale** shows a live credit estimate before you queue. Set `max_credits` to stop before upload if the estimated batch cost exceeds your limit. The default of 0 disables this check.
- **Image Upscale** can reuse recent jobs if a batch stops during processing or download. Keep ComfyUI running and queue the same images in the same order with the same model settings and API key.

## 0.1.0: Topaz Video Upscale with your own key

### Before you update

- Nothing to do. This is the first release.

### New

- **Topaz API: Video Upscale** upscales and restores video through Topaz Labs' cloud Video API with your own key, billed to your Topaz account. It offers the Starlight and Astra generative models, Topaz's twelve Precision models, and Apollo, Chronos and Aion frame interpolation, at 4K, 1440p, 1080p, 2x or source size, encoded as H.265, H.264, ProRes 422 HQ or AV1.

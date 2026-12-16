# Changelog

What changed in each Topaz API release, newest first. Each release's [GitHub release page](https://github.com/bardisty/comfyui-topaz-api/releases) shows the same notes, with the list of merged pull requests under them.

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

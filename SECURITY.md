# Security Policy

## Reporting a vulnerability

If you find a security issue in Topaz API, please report it privately through GitHub's [private vulnerability reporting](https://github.com/bardisty/comfyui-topaz-api/security/advisories/new) rather than opening a public issue.

## API keys

**Image Upscale** and **Video Upscale** read your Topaz API key from the `TOPAZ_API_KEY` environment variable or `<ComfyUI user dir>/topaz_api_key.txt`. Neither stores keys in node widgets, saved workflows, or output metadata.

- The key goes only to `api.topazlabs.com`, in the `X-API-Key` header. The node doesn't follow redirects on those requests, so a redirect can't send the key to another host.
- The live image estimate runs locally. When you run Image Upscale, the node uploads each image as a PNG and sends your model settings and any Bloom prompt to Topaz. It downloads results over HTTPS using a separate session without your API key.
- For recovery, Image Upscale keeps recent process IDs, timestamps and fingerprints of requests in memory. Fingerprints include a hash of the API key so different keys cannot reuse each other's jobs. The recovery cache stores no raw key, images, prompts or download URLs. Process IDs appear in reports and logs.
- **Estimate credits** and **estimate_only** send video dimensions, timing, file size, output settings, filters and any Astra prompt to Topaz. They create an unaccepted request and check the available credit balance for warnings. Neither sends video bytes. The button uses a ComfyUI route limited to MP4 files directly in the input folder. On shared servers, users can request estimates and see low-balance warnings.
- For paid video jobs, the node checks the current request's estimate before accepting it when a limit is set. Video goes up to, and comes back from, the presigned URLs Topaz returns for each job. These requests carry no key, and the node accepts only https URLs for them. The upload doesn't follow redirects either, so your video goes only to the host Topaz named.
- Error messages leave out the presigned URLs, which work as short-lived credentials.

Please don't paste API keys into bug reports or exported workflows.

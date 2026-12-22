"""Stream video bytes to the signed storage URLs for one accepted request."""
import asyncio
import logging
import os

import aiohttp
from yarl import URL

import comfy.utils

from . import live
from .client import _https

PART_BYTES = 500_000_000
MAX_PARTS = 150
SIZE_LIMIT = 100_000_000_000  # exclusive, in decimal bytes
READ_BYTES = 1 << 20


class UploadError(RuntimeError):
    """A message safe to show without exposing a signed URL."""


class UploadSizeError(ValueError):
    """A local size error that the estimate panel can show directly."""


def check_size(size):
    if not 0 < size < SIZE_LIMIT:
        raise UploadSizeError("Topaz requires a nonempty MP4 under 100 GB. Check the file prepared for upload.")


def check_source(source, original):
    current = os.fstat(source.fileno())
    if (not os.path.samestat(current, original) or current.st_size != original.st_size
            or current.st_mtime_ns != original.st_mtime_ns):
        raise UploadError("The video changed after the quote. Upload stopped.")


def part_size(size, count):
    # Topaz may issue a single URL even for a large file. At the URL cap,
    # spread the bytes over the available parts using integer ceiling division.
    if not 1 <= count <= MAX_PARTS:
        raise UploadError("Topaz returned an invalid number of upload URLs.")
    length = max(PART_BYTES, (size + count - 1) // count)
    if (count - 1) * length >= size:
        raise UploadError("Topaz returned too many upload URLs for this file.")
    return length


async def _put(storage, url, source, offset, length, progress):
    # Each attempt gets a fresh iterator starting at the same byte. Explicit
    # Content-Length keeps the signed PUT a raw, fixed-length request.
    source.seek(offset)
    remaining = length

    async def chunks():
        nonlocal remaining
        while remaining:
            chunk = await asyncio.to_thread(source.read, min(READ_BYTES, remaining))
            if not chunk:
                raise UploadError("Unexpected end of the video during upload.")
            remaining -= len(chunk)
            yield chunk
            progress(offset + length - remaining)

    headers = {"Content-Type": "video/mp4", "Content-Length": str(length)}
    async with storage.put(URL(url, encoded=True), data=chunks(), headers=headers, allow_redirects=False) as response:
        if 200 <= response.status < 300 and remaining:
            raise UploadError("Storage responded before the video part was sent.")
        return response.status, response.headers.get("ETag")


async def upload(source, original, urls, rid, check):
    if not isinstance(urls, list):
        raise UploadError("Topaz did not return an upload URL list.")
    count = len(urls)
    size = original.st_size
    step = part_size(size, count)
    # Check the entire plan before sending the first byte.
    for url in urls:
        _https(url, "upload")
    if len(set(urls)) != count:
        raise UploadError("Topaz returned duplicate upload URLs.")

    bar = comfy.utils.ProgressBar(100)
    last = 0

    def progress(sent):
        nonlocal last
        percent = min(99, sent * 100 // size)
        if percent > last:
            bar.update_absolute(percent)
            last = percent
            live.step(step_text, percent)

    results = []
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=60, sock_read=1800)
    # Never share the authenticated Topaz session with storage.
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as storage:
        for number, url in enumerate(urls, 1):
            offset = (number - 1) * step
            length = min(step, size - offset)
            label = f"part {number} of {count}"
            step_text = f"Uploading {label}" if count > 1 else "Uploading"
            live.step(step_text, last)
            logging.info("Topaz request %s: uploading %s (%d bytes)", rid, label, length)
            for attempt in range(3):
                check()
                check_source(source, original)
                try:
                    status, tag = await _put(storage, url, source, offset, length, progress)
                except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, asyncio.TimeoutError):
                    status = None
                if status is not None and 200 <= status < 300:
                    break
                retryable = status in (None, 408, 429) or 500 <= status < 600
                if not retryable or attempt == 2:
                    reason = f"HTTP {status}" if status is not None else "connection failed"
                    raise UploadError(f"Topaz upload failed on {label} ({reason}).")
                logging.warning("Topaz request %s: retrying upload of %s", rid, label)
                await asyncio.sleep(2 ** attempt)
            if not tag or not tag.strip():
                if count > 1:
                    raise UploadError(f"Storage returned no ETag for {label}.")
                # The single-URL completion schema requires an entry but ignores its value.
                tag = "unused"
            results.append({"partNum": number, "eTag": tag})
    check_source(source, original)
    bar.update_absolute(100)
    return results

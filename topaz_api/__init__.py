"""Topaz API: ComfyUI nodes for Topaz Labs' cloud API, called with your own Topaz API key."""
from comfy_api.latest import ComfyExtension


class TopazAPIExtension(ComfyExtension):
    async def get_node_list(self):
        from . import image, video
        return [*video.NODES, *image.NODES]


async def comfy_entrypoint() -> TopazAPIExtension:
    return TopazAPIExtension()

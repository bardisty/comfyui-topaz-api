from comfy_api.latest import ComfyExtension


class TopazAPIExtension(ComfyExtension):
    async def on_load(self):
        from server import PromptServer
        from .account import check_account
        from .video_preview import info, preview
        PromptServer.instance.routes.post("/topaz-api/account/check")(check_account)
        PromptServer.instance.routes.post("/topaz-api/video/info")(info)
        PromptServer.instance.routes.post("/topaz-api/video/estimate")(preview)

    async def get_node_list(self):
        from . import image, video
        return [*video.NODES, *image.NODES]


async def comfy_entrypoint() -> TopazAPIExtension:
    return TopazAPIExtension()

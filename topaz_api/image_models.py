"""Image Upscale choices, prices and multipart fields from the individual Topaz model pages.

https://developer.topazlabs.com/image-models/upscaling-and-enhancement
"""
from dataclasses import dataclass

from comfy_api.latest import io


@dataclass(frozen=True)
class _Setting:
    name: str
    default: float | int | bool | str
    minimum: float | int = 0
    maximum: float | int = 1
    step: float = 0.01
    choices: tuple[str, ...] = ()
    api_name: str = ""
    tip: str = ""

    def widget(self):
        args = dict(default=self.default, tooltip=self.tip or None)
        if self.choices:
            return io.Combo.Input(self.name, options=list(self.choices), **args)
        if isinstance(self.default, str):
            return io.String.Input(self.name, multiline=True, **args)
        if isinstance(self.default, bool):
            return io.Boolean.Input(self.name, **args)
        if isinstance(self.default, int):
            return io.Int.Input(self.name, min=self.minimum, max=self.maximum, **args)
        return io.Float.Input(self.name, min=self.minimum, max=self.maximum, step=self.step,
                              display_mode=io.NumberDisplay.slider, **args)

    def encode(self, model):
        value = model.get(self.name, self.default)
        if self.choices:
            if value not in self.choices:
                raise ValueError(f"Choose {', '.join(self.choices)} for {self.name}.")
            return value
        if isinstance(self.default, str):
            if not isinstance(value, str):
                raise ValueError(f"{self.name} must be text.")
            return value.strip()
        if isinstance(self.default, bool):
            if type(value) is not bool:
                raise ValueError(f"{self.name} must be a boolean.")
            return "true" if value else "false"
        if isinstance(self.default, int):
            if type(value) is not int or not self.minimum <= value <= self.maximum:
                raise ValueError(f"{self.name} must be an integer between {self.minimum} and {self.maximum}.")
            return str(value)
        if type(value) not in (int, float) or not self.minimum <= value <= self.maximum:
            raise ValueError(f"{self.name} must be between {self.minimum} and {self.maximum}.")
        return str(round(float(value), 4))


@dataclass(frozen=True)
class _Model:
    api_name: str
    endpoint: str
    mp_per_credit: int
    goal: str
    tip: str
    settings: tuple[_Setting, ...] = ()
    autoprompt: bool = False
    section: str = ""


_ENHANCE = "/enhance/async"
_GENERATIVE = "/enhance-gen/async"
_SHARPEN = _Setting("sharpen", 0.5)
_DENOISE = _Setting("denoise", 0.5)
_COMPRESSION = _Setting("fix_compression", 0.5)
_BLEND = "Lower values blend in more of a basic resize. This does not change transparency."
_CREATIVITY = "Higher values give the model more freedom to change the image."
_AUTO_PROMPT = _Setting("prompt", "", tip="Leave blank for an automatic prompt.")
_SEED = _Setting("seed", 1, 1, 2000)

# Keep the three original choices first and their widget order stable for saved workflows.
MODELS = {
    "Standard 2": _Model(
        "Standard V2", _ENHANCE, 24, "Enlarge a photo or graphic",
        "Keep the original detail. Adjust sharpening, noise and compression separately.",
        (_SHARPEN, _DENOISE, _COMPRESSION)),
    "Wonder 4": _Model(
        "Wonder 4", _GENERATIVE, 8, "Restore an old or blurry photo",
        "Let the model handle the repairs. Check faces and fine details for changes."),
    "Bloom 2": _Model(
        "Bloom 2", _GENERATIVE, 2, "Add texture to artwork",
        "Bloom can invent detail. Try low creativity first and add a prompt if needed.",
        (_Setting("creativity", 3, 1, 9, tip=_CREATIVITY), _AUTO_PROMPT, _Setting("seed", 2, 1, 2000)),
        autoprompt=True),
    "High Fidelity 3": _Model(
        "Upscale High Fidelity V3", _ENHANCE, 24, "Prepare a sharp photo for print",
        "Start with a clear, detailed photo. Lower recovery strength for a gentler result.",
        (_Setting("recovery_strength", 0.333, 0.01, 1.0, step=0.001, tip="How much fine detail to recover."),
         _Setting("opacity", 1.0, 0.01, 1.0, tip=_BLEND)),
        section="Photos, artwork and text"),
    "Art & CGI": _Model(
        "CGI", _ENHANCE, 24, "Keep line art and renders clean",
        "Legacy model for crisp outlines and flat colors. Wonder 3.5 is a newer option.",
        (_SHARPEN, _DENOISE)),
    "Text & Shapes": _Model(
        "Text Refine", _ENHANCE, 24, "Enlarge lettering and logos",
        "Legacy model for signs and diagrams. Check small letters against the source.",
        (_SHARPEN, _DENOISE, _COMPRESSION, _Setting("opacity", 1.0, tip=_BLEND))),
    "Standard Max": _Model(
        "Standard MAX", _GENERATIVE, 4, "Enlarge small web photos",
        "Add natural texture across a batch of mixed-quality photos. No settings to tune.",
        section="Restoration and faces"),
    "Wonder 3.5": _Model(
        "Wonder 3.5", _GENERATIVE, 8, "Choose how strongly to restore a photo",
        "Try low on clean sources and high on blurry or compressed images.",
        (_Setting("enhancement_strength", "high", choices=("low", "medium", "high")),)),
    "Recover 3": _Model(
        "Recover 3", _GENERATIVE, 4, "Rebuild texture in a damaged scan",
        "Recover hair, fabric or foliage. Higher strength can invent missing detail.",
        (_Setting("enhancement_strength", 5.0, 0.0, 10.0, step=0.1, tip="How much texture to reconstruct."),)),
    "Detail Faces": _Model(
        "Detail", _GENERATIVE, 24, "Refine a generated portrait",
        "Best when each face is at least 512 × 512 pixels in the source. Check eyes and skin.",
        (_Setting("detail_strength", 5.0, 0.0, 10.0, step=0.1, tip="How much detail to add to faces."),)),
    "Redefine": _Model(
        "Redefine", _GENERATIVE, 4, "Guide a restoration with a prompt",
        "Describe the subject, then tune texture and detail separately. Start with low creativity.",
        (_Setting("creativity", 3, 1, 6, tip=_CREATIVITY), _AUTO_PROMPT, _SEED,
         _Setting("creativity_boost", True, api_name="creativityBoost", tip="Amplify the creativity setting."),
         _Setting("detail_level", 1, 1, 5, api_name="detailLevel"), _Setting("texture", 1, 1, 5)),
        autoprompt=True, section="Creative controls"),
    "Bloom 1 Realism": _Model(
        "Bloom Realism", _GENERATIVE, 2, "Make generated materials look natural",
        "Try this for plastic-looking skin, fabrics or metal. No prompt needed.",
        (_Setting("creativity", 2, 1, 4, tip=_CREATIVITY), _SEED)),
    "Bloom 1 Creative": _Model(
        "Bloom", _GENERATIVE, 2, "Restyle art while keeping faces or colors",
        "Use a prompt for a new style. Choose whether to preserve faces and source colors.",
        (_Setting("creativity", 3, 1, 9, tip=_CREATIVITY), _Setting("prompt", "", tip="Optional style guidance."),
         _SEED, _Setting("creativity_boost", False, api_name="creativityBoost", tip="Amplify the creativity setting."),
         _Setting("face_preservation", True, api_name="facePreservation"),
         _Setting("color_preservation", True, api_name="colorPreservation"))),
}

MP_PER_CREDIT = {name: spec.mp_per_credit for name, spec in MODELS.items()}

# Starting points for the guide. Applying one edits the existing controls once.
PRESETS = {
    "Standard 2": [
        dict(goal="Keep a clean photo natural", settings=dict(sharpen=0.2, denoise=0.15, fix_compression=0.1)),
        dict(goal="Clean up a compressed web photo", settings=dict(sharpen=0.3, denoise=0.45, fix_compression=0.75)),
    ],
    "Art & CGI": [
        dict(goal="Smooth flat colors in artwork", settings=dict(sharpen=0.25, denoise=0.35)),
    ],
    "Text & Shapes": [
        dict(goal="Sharpen lettering and logos", settings=dict(sharpen=0.4, denoise=0.1, fix_compression=0.2, opacity=1)),
    ],
    "Wonder 3.5": [
        dict(goal="Restore a slightly faded scan", settings=dict(enhancement_strength="medium")),
    ],
}
MODEL_GUIDE = [dict(model=name, goal=spec.goal, tip=spec.tip, section=spec.section, presets=PRESETS.get(name, []))
               for name, spec in MODELS.items()]


def model_options():
    return [io.DynamicCombo.Option(name, [setting.widget() for setting in spec.settings])
            for name, spec in MODELS.items()]


def history_settings(model, scale, output_width, output_height, *, long_edge=0, crop_to_fill=False):
    """The choices as named on the node. Note that a prompt was used, without its text."""
    values = {s.name: model.get(s.name, s.default) for s in MODELS[model["model"]].settings}
    prompted = bool(values.pop("prompt", "").strip())
    values = {k: round(v, 4) if type(v) is float else v for k, v in values.items()}
    size = {k: v for k, v in (("output_width", output_width), ("output_height", output_height),
                              ("output_long_edge", long_edge)) if v}
    values.update(size or {"scale": scale})
    if crop_to_fill:
        values["crop_to_fill"] = True
    if prompted:
        values["prompted"] = True
    return values


def request_fields(model, width, height, *, crop_to_fill=False):
    spec = MODELS.get(model.get("model"))
    if spec is None:
        raise ValueError("Choose a supported Topaz image model.")
    fields = {"model": spec.api_name, "output_width": str(width), "output_height": str(height), "output_format": "png"}
    if crop_to_fill:
        fields["crop_to_fill"] = "true"
    # Never forward stale controls (especially prompts) from a previous choice.
    for setting in spec.settings:
        value = setting.encode(model)
        if value:
            fields[setting.api_name or setting.name] = value
    if spec.autoprompt:
        fields["autoprompt"] = "false" if "prompt" in fields else "true"
    return spec.endpoint, fields

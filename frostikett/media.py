"""Etikettengrößen und wie sie bedruckt werden."""
from dataclasses import dataclass

from brother_ql.labels import ALL_LABELS, FormFactor
from brother_ql.models import ALL_MODELS

from .i18n import Text, UserError

NARROWEST = 50       # mm; auf schmaleren Endlosrollen hat der QR-Code neben Text keinen Platz
MODELS = {m.identifier: m for m in ALL_MODELS if m.identifier.startswith("QL-")}


class MediaError(UserError):
    pass


@dataclass(frozen=True)
class Media:
    """Breite und Höhe in Punkten, so wie das Etikett gelesen wird. Höhe None heißt endlos."""
    id: str
    width: int
    height: int | None
    mm: tuple
    dpi: int = 300
    min_length: int = 200    # kürzere Etiketten kann der Drucker nicht sauber schneiden
    rotate: bool = False     # wird quer gelesen, aber längs gedruckt
    red: bool = False

    @property
    def title(self):
        if self.height is None:
            return Text("{width} mm endlos, schwarz/rot" if self.red else "{width} mm endlos", width=self.mm[0])
        return Text("{width} × {length} mm", width=self.mm[0], length=self.mm[1])


ROLL_62 = Media("62", 696, None, (62, 0))


def brother_media(width, length, model="QL-700", red=False):
    """Etikett zu den Maßen (mm), die der Drucker meldet."""
    size = f"{width} × {length} mm" if length else f"{width} mm"
    found = [label for label in ALL_LABELS
             if label.tape_size == (width, length) and label.form_factor in (FormFactor.ENDLESS, FormFactor.DIE_CUT)
             and (not label.restricted_to_models or model in label.restricted_to_models)
             and (label.identifier == "62red") == (red and (width, length) == (62, 0))]
    if not found:
        raise MediaError("Diese Etiketten werden nicht unterstützt ({size}).", size=size)
    label = found[0]
    across, along = label.dots_printable
    if not along:
        if width < NARROWEST:
            raise MediaError("Die Rolle mit {width} mm ist zu schmal. Nötig sind mindestens {minimum} mm.",
                             width=width, minimum=NARROWEST)
        return Media(label.identifier, across, None, (width, 0), red=red and width == 62,
                     min_length=max(200, MODELS[model].min_max_length_dots[0]))
    if min(across, along) < 200:
        raise MediaError("Diese Etiketten werden nicht unterstützt ({size}).", size=size)
    turned = along > across
    return Media(label.identifier, max(across, along), min(across, along),
                 (max(width, length), min(width, length)), rotate=turned)

"""Which page templates exist. A template belongs to dev or to eval, never to both."""

from collections.abc import Callable

from reportlab.platypus import Flowable

from . import layouts as dev
from . import layouts_eval as evaluation
from .layouts import PrintedInvoice, PrintedOrder, PrintedReceipt
from .render import Recorded

INVOICE_LAYOUTS: dict[str, tuple[str, Callable[[PrintedInvoice, Recorded], list[Flowable]]]] = {
    "L01": ("dev", dev.invoice_l01),
    "L02": ("dev", dev.invoice_l02),
    "L03": ("dev", dev.invoice_l03),
    "L04": ("eval", evaluation.invoice_l04),
    "L05": ("eval", evaluation.invoice_l05),
    "L06": ("eval", evaluation.invoice_l06),
    "L07": ("eval", evaluation.invoice_l07),
    "L08": ("eval", evaluation.invoice_l08),
}
ORDER_TEMPLATES: dict[str, tuple[str, Callable[[PrintedOrder, Recorded], list[Flowable]]]] = {
    "P01": ("dev", dev.order_p01),
    "P02": ("eval", evaluation.order_p02),
}
RECEIPT_TEMPLATES: dict[str, tuple[str, Callable[[PrintedReceipt, Recorded], list[Flowable]]]] = {
    "G01": ("dev", dev.receipt_g01),
    "G02": ("eval", evaluation.receipt_g02),
}

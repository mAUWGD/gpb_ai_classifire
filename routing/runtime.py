"""Load the models required to serve routing requests."""

from .knowledge_matcher import load_index, local_encoder
from .knowledge_taxonomy import source_sections
from .operation_classifier import load_operation_classifier


def load_routing_models() -> None:
    source_sections()
    load_operation_classifier()
    index = load_index()
    if index is None:
        raise RuntimeError("Missing knowledge matcher index")
    if index["dense"] is not None:
        local_encoder()

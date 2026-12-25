"""Load the models required to serve routing requests."""

from .knowledge_matcher import load_index, load_semantic_classifier, local_encoder
from .knowledge_taxonomy import source_sections
from .operation_classifier import load_operation_classifier


def load_routing_models() -> None:
    source_sections()
    load_operation_classifier()
    index = load_index()
    if index is None or index["dense"] is None:
        raise RuntimeError("Missing semantic knowledge matcher index")
    if local_encoder() is None:
        raise RuntimeError("Missing semantic encoder for knowledge classification")
    load_semantic_classifier()

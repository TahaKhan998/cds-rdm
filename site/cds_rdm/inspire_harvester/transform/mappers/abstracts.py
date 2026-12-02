# -*- coding: utf-8 -*-
#
# Copyright (C) 2026 CERN.
#
# CDS-RDM is free software; you can redistribute it and/or modify it under
# the terms of the MIT License; see LICENSE file for more details.

"""Shared helpers for picking the primary INSPIRE abstract."""

from cds_rdm.inspire_harvester.transform.resource_types import ResourceType

# Sources treated as "preprint-like" for abstract selection.
_ARXIV_LIKE = frozenset({"arxiv", "cds"})


def select_primary_abstract(abstracts, resource_type=None):
    """Return the primary abstract text for ``resource_type``.

    - article: prefer a non-arXiv/CDS abstract when present
    - preprint / default: prefer an arXiv/CDS abstract when present
    - otherwise: first abstract
    """
    if not abstracts:
        return None

    prefer_arxiv_like = resource_type != ResourceType.ARTICLE

    if prefer_arxiv_like:
        for abstract in abstracts:
            source = (abstract.get("source") or "").lower()
            if source in _ARXIV_LIKE and abstract.get("value"):
                return abstract["value"]
    else:
        for abstract in abstracts:
            source = (abstract.get("source") or "").lower()
            if source and source not in _ARXIV_LIKE and abstract.get("value"):
                return abstract["value"]

    first = abstracts[0]
    return first.get("value")

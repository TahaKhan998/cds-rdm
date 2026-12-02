# -*- coding: utf-8 -*-
#
# Copyright (C) 2026 CERN.
#
# CDS-RDM is free software; you can redistribute it and/or modify it under
# the terms of the MIT License; see LICENSE file for more details.

"""Field update strategies for core metadata fields."""

import copy
import re

import dateparser

from cds_rdm.inspire_harvester.transform.resource_types import ResourceType
from cds_rdm.inspire_harvester.update.engine import UpdateConflict, UpdateResult
from cds_rdm.inspire_harvester.update.field import FieldUpdateBase
from cds_rdm.inspire_harvester.update.fields.base import (
    ListOfDictAppendUniqueUpdate,
    OverwriteFieldUpdate,
)
from cds_rdm.inspire_harvester.utils import get_path, set_path

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_abstract_text(value):
    """Normalize abstract text for duplicate comparison."""
    if not value:
        return ""
    text = _HTML_TAG_RE.sub(" ", str(value))
    return _WHITESPACE_RE.sub(" ", text).strip().casefold()


def _meeting_key(item):
    """Prefer inspire cnum; fall back to title."""
    for ident in item.get("identifiers") or []:
        if ident.get("scheme") == "inspire" and ident.get("identifier"):
            return ident["identifier"]
    return item.get("title")


class AdditionalDescriptionsUpdate(ListOfDictAppendUniqueUpdate):
    """Append unique additional descriptions, skipping the primary abstract.

    After ``metadata.description`` has been overwritten, drop any incoming
    abstract entry that matches that description (exact or normalized) so
    updates don't pile on a second copy of the same abstract.
    """

    def __init__(self):
        """Match additional descriptions on their description text."""
        super().__init__(key_field="description")

    def update(self, current, incoming, path, ctx):
        """Filter out abstracts that duplicate the primary description."""
        description = get_path(current, "metadata.description")
        normalized_primary = _normalize_abstract_text(description)
        inc_list = get_path(incoming, path) or []
        filtered = []
        for item in inc_list:
            if (item.get("type") or {}).get("id") != "abstract":
                filtered.append(item)
                continue
            text = item.get("description")
            if text == description or _normalize_abstract_text(text) == normalized_primary:
                continue
            filtered.append(item)

        # Temporarily view filtered incoming via a shallow wrapper dict.
        filtered_incoming = copy.deepcopy(incoming)
        set_path(filtered_incoming, path, filtered)
        return super().update(current, filtered_incoming, path, ctx)


class MeetingUpdate(ListOfDictAppendUniqueUpdate):
    """Merge meetings by inspire cnum; upgrade degraded title fallbacks."""

    def __init__(self):
        """Key on inspire cnum when present, otherwise title."""
        super().__init__(
            key_field="title",
            key_func=_meeting_key,
            enrich_existing=True,
        )

    def _deep_fill_missing(self, base, inc):
        """Fill missing fields and replace cnum/acronym-only titles."""
        out = super()._deep_fill_missing(base, inc)
        cnum = next(
            (
                ident.get("identifier")
                for ident in (base.get("identifiers") or [])
                if ident.get("scheme") == "inspire"
            ),
            None,
        )
        degraded = {t for t in (cnum, base.get("acronym")) if t}
        incoming_title = inc.get("title")
        if (
            base.get("title") in degraded
            and incoming_title
            and incoming_title not in degraded
        ):
            out["title"] = copy.deepcopy(incoming_title)
        return out


class ThesisPublicationDateUpdate(OverwriteFieldUpdate):
    """Conflict if a thesis publication_date changed; otherwise overwrite."""

    def update(self, current, incoming, path, ctx):
        """Return a conflict when a thesis date differs; otherwise overwrite."""
        current_date = get_path(current, path)
        incoming_date = get_path(incoming, path)
        resource_type = get_path(current, "metadata.resource_type.id")

        if resource_type != ResourceType.THESIS:
            return super().update(current, incoming, path, ctx)

        if current_date and incoming_date and current_date != incoming_date:
            return UpdateResult(
                updated=current,
                conflicts=[
                    UpdateConflict(
                        path=path,
                        kind="date_mismatch",
                        message="Incoming thesis publication_date differs, please check the date on INSPIRE",
                        current=current_date,
                        incoming=incoming_date,
                    )
                ],
            )

        return super().update(current, incoming, path, ctx)


class PublicationDateUpdate(FieldUpdateBase):
    """
    Update publication_date only if incoming value is more accurate.

    Accuracy (granularity):
        YYYY < YYYY-MM < YYYY-MM-DD

    Uses dateutil for parsing and validation.
    """

    def __init__(
        self,
        conflict_on_year_mismatch: bool = True,
        conflict_on_same_year_mismatch: bool = True,
    ):
        """Initialize with flags controlling conflict reporting for date discrepancies."""
        self.conflict_on_year_mismatch = conflict_on_year_mismatch
        self.conflict_on_same_year_mismatch = conflict_on_same_year_mismatch

    def _granularity(self, s: str) -> int:
        """Return 1,2,3 for year, month, day granularity."""
        s = s.strip()
        if len(s) == 4:
            return 1
        if len(s) == 7:
            return 2
        if len(s) == 10:
            return 3
        raise ValueError("Invalid publication_date format")

    def _parse(self, s: str):
        """Parse and validate date string."""
        # dateutil parses partial dates but fills missing parts with defaults.
        dt = dateparser.parse(s)
        return dt, self._granularity(s)

    def update(self, current, incoming, path, ctx):
        """Update publication_date only when the incoming value is more granular."""
        cur_v = get_path(current, path)
        inc_v = get_path(incoming, path)

        if inc_v is None:
            return UpdateResult(updated=current)

        # Parse both
        try:
            cur_dt, cur_g = self._parse(str(cur_v))
        except ValueError:
            return UpdateResult(
                updated=current,
                conflicts=[
                    UpdateConflict(
                        path=path,
                        kind="invalid_date",
                        message="Current publication_date invalid",
                        current=cur_v,
                    )
                ],
            )

        try:
            inc_dt, inc_g = self._parse(str(inc_v))
        except ValueError:
            return UpdateResult(
                updated=current,
                conflicts=[
                    UpdateConflict(
                        path=path,
                        kind="invalid_date",
                        message="Incoming publication_date invalid",
                        incoming=inc_v,
                    )
                ],
            )

        # Year mismatch
        if cur_dt.year != inc_dt.year:
            if self.conflict_on_year_mismatch:
                return UpdateResult(
                    updated=current,
                    conflicts=[
                        UpdateConflict(
                            path=path,
                            kind="year_mismatch",
                            message="Incoming publication_date year differs",
                            current=cur_v,
                            incoming=inc_v,
                        )
                    ],
                )
            return UpdateResult(updated=current)

        # Same year but contradicts known month/day
        if inc_g >= 2 and cur_g >= 2 and inc_dt.month != cur_dt.month:
            if self.conflict_on_same_year_mismatch:
                return UpdateResult(
                    updated=current,
                    conflicts=[
                        UpdateConflict(
                            path=path,
                            kind="month_mismatch",
                            message="Incoming publication_date contradicts current month",
                            current=cur_v,
                            incoming=inc_v,
                        )
                    ],
                )
            return UpdateResult(updated=current)

        if inc_g == 3 and cur_g == 3 and inc_dt.day != cur_dt.day:
            if self.conflict_on_same_year_mismatch:
                return UpdateResult(
                    updated=current,
                    conflicts=[
                        UpdateConflict(
                            path=path,
                            kind="day_mismatch",
                            message="Incoming publication_date contradicts current day",
                            current=cur_v,
                            incoming=inc_v,
                        )
                    ],
                )
            return UpdateResult(updated=current)

        # Incoming more accurate → update
        if inc_g > cur_g:
            updated = copy.deepcopy(current)
            set_path(updated, path, inc_v.strip())
            return UpdateResult(
                updated=updated,
                audit=[f"{path}: updated to more accurate value ({cur_v} → {inc_v})"],
            )

        # Otherwise keep current
        return UpdateResult(updated=current)

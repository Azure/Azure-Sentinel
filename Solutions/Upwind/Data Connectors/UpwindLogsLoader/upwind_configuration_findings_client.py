"""Upwind API client for fetching configuration (posture) findings."""

import logging
from datetime import datetime

from .upwind_client import (
    UpwindClient,
    rename_reserved_columns,
    severities_at_least,
)

# "title" is a reserved/invalid Log Analytics custom-table column name, so
# it's renamed before upload. The DCR/table schema uses "title_text".
_COLUMN_RENAME_MAP = {"title": "title_text"}

# Only failing findings are ingested. A rule that passes is re-evaluated on
# every sweep and so matches the window again on every run, which for a large
# org is the overwhelming majority of the dataset (often >99%) while carrying
# nothing Sentinel can alert on. Dropping them server-side keeps the run inside
# its time budget rather than spending it re-sending findings already uploaded.
_FAILED_FINDING_STATUS = "fail"


class UpwindConfigurationFindingsClient(UpwindClient):
    """Client for the Upwind configuration findings API."""

    def __init__(self, config, time_budget=None):
        super().__init__(config, time_budget)
        # The configuration findings search endpoint accepts up to 1000 items
        # per page.
        self.page_size = config.get("upwind_config_findings_page_size", self.page_size)

    def fetch_configuration_findings(
        self, window_start: datetime, window_end: datetime, on_page
    ) -> int:
        """
        Fetch configuration findings that started failing within the run's time
        window. Passing findings are left behind; see _FAILED_FINDING_STATUS.

        :param window_start: Start of the run's time window, shared by every
            dataset in the run.
        :param window_end: End of the run's time window (when the run started).
        :param on_page: Callback invoked with each page of configuration findings.
        :return: Total number of configuration findings fetched.
        :raises RuntimeError: If the API returns errors after exhausting retries.
        """

        url = f"{self.api_base_url}/v2/organizations/{self.org_id}/configurations/findings/search"
        time_fmt = "%Y-%m-%dT%H:%M:%SZ"

        # first_seen_time is when the finding's status last changed, so a
        # failing finding is sent when it starts failing, not after every rescan.
        search_body = {
            "conditions": [
                {"field": "first_seen_time", "operator": "gt", "value": [window_start.strftime(time_fmt)]},
                {"field": "first_seen_time", "operator": "lt", "value": [window_end.strftime(time_fmt)]},
                {"field": "status", "operator": "eq", "value": [_FAILED_FINDING_STATUS]},
            ]
        }

        severities = severities_at_least(
            self.config.get("upwind_min_severity_config_findings")
        )
        if severities:
            search_body["conditions"].append(
                {"field": "severity", "operator": "in", "value": severities}
            )
            logging.info(
                "Filtering configuration findings to severities: %s", ", ".join(severities)
            )

        def emit(items):
            on_page(rename_reserved_columns(items, _COLUMN_RENAME_MAP))

        total = self._fetch_paginated(url, search_body, emit)
        logging.info("Fetched %d total configuration findings.", total)
        return total

import logging
import re
from os import environ

from azure.core.exceptions import HttpResponseError
from azure.identity import DefaultAzureCredential
from azure.monitor.ingestion import LogsIngestionClient

DEFAULT_STREAM_NAME = "Custom-DomainToolsDomainEnrichment"


def legacy_column_name(title: str, key_type: type) -> str:
    """
    Builds the column name the retired HTTP Data Collector API gave a field, so the
    DomainToolsDomainEnrichment_CL columns (and the DomainToolsDNSActivity parser) stay the same.

    Args:
        title (str): The field title, e.g. "Risk Score".
        key_type (type): The field type from custom_tuple.

    Returns:
        str: The column name, e.g. "Risk_Score_d".
    """
    suffix = {int: "_d", bool: "_b"}.get(key_type, "_s")
    return re.sub(r"[^A-Za-z0-9_]", "_", title) + suffix


def save_to_sentinel(logs: list) -> bool:
    """
    Saves rows to the DomainToolsDomainEnrichment_CL table with the Logs Ingestion API, using the
    Function App's managed identity. The data collection rule is set in the app settings
    DCR_ENDPOINT, DCR_IMMUTABLE_ID and DCR_STREAM_NAME.

    Args:
        logs (list): The rows to save, one dict per domain.

    Returns:
        bool: True if all rows were accepted, False otherwise.
    """
    endpoint = environ["DCR_ENDPOINT"]
    rule_id = environ["DCR_IMMUTABLE_ID"]
    stream_name = environ.get("DCR_STREAM_NAME") or DEFAULT_STREAM_NAME

    try:
        client = LogsIngestionClient(endpoint=endpoint, credential=DefaultAzureCredential())
        with client:
            client.upload(rule_id=rule_id, stream_name=stream_name, logs=logs)
    except HttpResponseError as ex:
        logging.error(f"Events are not processed into Azure: {ex}")
        return False
    return True

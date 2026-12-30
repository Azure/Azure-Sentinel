"""Init file for http stater function."""

import logging
import inspect
from azure.functions import HttpRequest, HttpResponse
from azure.durable_functions import DurableOrchestrationClient
from ..SharedCode import consts
from ..SharedCode.logger import applogger
from ..SharedCode.infoblox_exception import InfobloxException
from ..SharedCode.input_validation import validate_type_and_target

ALLOWED_ORCHESTRATOR = "InfobloxDossierOrchestrator"

def _clean_param(value):
    """Strip a request parameter, returning None when it is missing or not a string.

    Args:
        value: Raw parameter value from the request.

    Returns:
        str | None: The stripped string, or None if the value is missing or not a string.
    """
    if not isinstance(value, str):
        return None
    return value.strip()


def get_data_from_request_body(req: HttpRequest):
    """Extract type_of_data and target in a function.

    Missing or non-string parameters are returned as None so the caller can
    reject them with an HTTP 400 through validate_type_and_target.

    Args:
        req (HttpRequest): The HTTP request object.

    Returns:
        tuple: A tuple containing the extracted type_of_data and target (either may be None).
    """
    type_of_data = _clean_param(req.params.get("type"))
    target = _clean_param(req.params.get("target"))
    return type_of_data, target


async def main(req: HttpRequest, starter: str) -> HttpResponse:
    """Async function that serves as the main entry point for handling HTTP requests.

    Args:
        req (HttpRequest): The incoming HTTP request object.
        starter (str): The identifier for the DurableOrchestrationClient.

    Returns:
        HttpResponse: The response generated based on the request processing.
    """
    __method_name = inspect.currentframe().f_code.co_name
    try:
        function_name = req.route_params.get("functionName")
        if function_name != ALLOWED_ORCHESTRATOR:
            return HttpResponse("Unknown orchestrator.", status_code=404)
        type_of_data, target = get_data_from_request_body(req)
        if not validate_type_and_target(type_of_data, target):
            applogger.error(
                consts.LOG_FORMAT.format(
                    consts.LOGS_STARTS_WITH,
                    __method_name,
                    consts.DOSSIER_HTTP_STARTER_FUNCTION_NAME,
                    "Invalid or missing Type or Target in request",
                )
            )
            return HttpResponse("Invalid or missing 'type' or 'target' parameter.", status_code=400)
        applogger.info(
            consts.LOG_FORMAT.format(
                consts.LOGS_STARTS_WITH,
                __method_name,
                consts.DOSSIER_HTTP_STARTER_FUNCTION_NAME,
                "Got params from request. Type = {}, Target = {}".format(type_of_data, target),
            )
        )
        client = DurableOrchestrationClient(starter)
        instance_id = await client.start_new(
            function_name,
            None,
            {"type": type_of_data, "target": target},
        )
        logging.info(f"Started orchestration with ID = '{instance_id}'.")
        return client.create_check_status_response(req, instance_id)
    except InfobloxException:
        raise InfobloxException()
    except Exception as error:
        applogger.error(
            consts.LOG_FORMAT.format(
                consts.LOGS_STARTS_WITH,
                __method_name,
                consts.DOSSIER_HTTP_STARTER_FUNCTION_NAME,
                "Unexpected error : Error-{}".format(error),
            )
        )
        raise InfobloxException()

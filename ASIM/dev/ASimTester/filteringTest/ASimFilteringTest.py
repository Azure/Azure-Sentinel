__unittest = True #prevents stacktrace during most assertions

import unittest
import os
import sys
import yaml
import contextlib
import argparse
import re
import json
from ipaddress import AddressValueError, IPv4Address
from datetime import datetime, timedelta, timezone
from azure.monitor.query import LogsQueryClient, LogsQueryStatus
from azure.identity import DefaultAzureCredential
from azure.core.exceptions import HttpResponseError


DUMMY_VALUE = "\'!not_REAL_vAlUe\'"
MAX_FILTERING_PARAMETERS = 2

# Negative value as it is cannot be a port number and less likely to be an ID of some event. Also, the absolute value is greater than the maximal possible port number.
INT_DUMMY_VALUE = -967799
# The index of the column with the value from a query response.
COLUMN_INDEX_IN_ROW = 0

argparse_parser = argparse.ArgumentParser()
argparse_parser.add_argument("ws_id", help = "workspace ID")
argparse_parser.add_argument("parser_file_relative_path", help = "relative path to the parser file")
argparse_parser.add_argument("days_delta", default = 1, type = int, help = "number of days to query over ,default is set to  1", nargs='?')
args = argparse_parser.parse_args()
ws_id = args.ws_id
parser_file_path = args.parser_file_relative_path
days_delta = args.days_delta


end_time = datetime.now(timezone.utc)
start_time = end_time - timedelta(days = days_delta)


def attempt_to_connect(credential):
    try:
        with contextlib.redirect_stderr(None):
            client = LogsQueryClient(credential)
            empty_query = ""
            response = client.query_workspace(
                    workspace_id = ws_id, 
                    query = empty_query,
                    timespan = timedelta(days = 1)
                    )
            if response.status == LogsQueryStatus.PARTIAL or response.status == LogsQueryStatus.FAILURE:
                raise Exception()
            else:
                return client
    except Exception as e:
        return None
    

# Authenticating the user
client = attempt_to_connect(DefaultAzureCredential(exclude_interactive_browser_credential = False))
if client is None:
    client = attempt_to_connect(DefaultAzureCredential(exclude_interactive_browser_credential = False, exclude_shared_token_cache_credential = True))
    if client is None:
        print("Couldn't connect to workspace")
        sys.exit()


def get_parser(parser_path):
    try:
        with open(parser_path, 'r') as file_stream:
            return yaml.safe_load(file_stream)
    except:
        raise Exception()


# Creating a string of the parameters of a parser. 
# Example: for a parser with two parameters: (Name: eventtype, Type: string, Default: 'Query'), (Name: disabled, Type: bool, Default: false)
# The output will be: eventtype:string='Query',disabled:bool=False
def create_parameters_string(parser_file):
    paramsList = []
    for param in parser_file['ParserParams']:
        paramDefault = f"\'{param['Default']}\'" if param['Type']=="string" else param['Default']
        paramsList.append(f"{param['Name']}:{param['Type']}={paramDefault}")
    return ','.join(paramsList)


# Creating a string of the values in the list with commas between them
# Example: for a list: ['ab', 'cd', 'ef'] the output will be: "'ab','cd','ef'"
def create_values_string(values_list):
    joined_string = ','.join("@'" + str(val).replace("'", "''") + "'" for val in values_list)
    return joined_string


def get_email_recipient_expressions(recipient_columns, parser_name=None):
    expressions = {column: column for column in recipient_columns}
    if parser_name in (
        "vimEmailEventProofpointTAPBlocked", "vimEmailEventProofpointTAPDelivered"
    ):
        # These parsers expose the envelope array only through scalar/JSON-string Dst.
        expressions["Dst"] = (
            'case(isempty(Dst), dynamic([]), gettype(parse_json(Dst)) == "array", '
            'parse_json(Dst), pack_array(Dst))'
        )
    return expressions


def is_ipv4_prefix_parameter(parameter_name):
    return (parameter_name.endswith("_has_any_prefix")
            or parameter_name == "commandline_has_any_ip_prefix")


def get_ipv4_values(rows):
    values = []
    for row in rows:
        if not isinstance(row[0], str):
            continue
        for candidate in re.findall(r"(?<![\w.:])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![\w.])", row[0]):
            try:
                address = str(IPv4Address(candidate))
            except AddressValueError:
                continue
            if address not in values:
                values.append(address)
    return values
    

# Taking the query string from a parser file and returning a string with a definition of a KQL function
def create_query_definition_string(parser_file):
    params_str = create_parameters_string(parser_file) 
    query_from_yaml = parser_file['ParserQuery']
    return f"let query= ({params_str}) {{ {query_from_yaml} }};\n"


# Returning a string representing a call for a KQL function without parameters
def create_execution_string_without_parameters(column_name):
    return f"query() | summarize count() by {column_name}\n" 


# Returning a string representing a call for a KQL function with one parameter
def create_execution_strings_with_one_parameter(parameter, value, column_name):
    return f"query({parameter}={value}) | summarize count() by {column_name}\n"


def get_substring_or_default(default, substring, rows, current_list):
    '''
    Returning the substring of a string if this substring is not in the list ("current_list") and if this substring is not contained in all of the values in rows.
    If the substring is not in the list and not contained in all of the values in rows, the substring is returned.
    If the substring is in the list or contained in all of the values in rows, the default value is returned.
    '''
    if substring in current_list:
        return default
    # This prefix is the only possible prefix and thus, it is returned
    if len(rows) == 1:
        return substring
    # Checking if there is at least one value in rows that the substring is not contained in.
    for row in rows:
        value = row[COLUMN_INDEX_IN_ROW]
        if substring not in value:
            return substring
    return default


def get_prefix(str, rows, current_list, delimiter):
    '''
    Returns the prefix of a string until its last occurrence of the delimiter, under certain conditions:
    - The prefix is not present in the 'current_list'.
    - The prefix is not contained in all of the values in rows.
    If the string does not contain the delimiter or fails to meet the conditions above, the original string is returned.
    Example:
        delimiter = '.'
        str = "example.com.subdomain"
        output = "example.com"
    '''
    last_delimiter_index = str.rfind(delimiter)
    # If there is no delimiter in the string, return the string
    if last_delimiter_index == -1:
        return str
    
    substring = str[:last_delimiter_index]
    return get_substring_or_default(str, substring, rows, current_list)


def get_postfix(str, rows, current_list, delimiter):
    '''
    Returns the postfix of a string following the first occurrence of the delimiter, under certain conditions:
    - The postfix is not present in the 'current_list'.
    - The postfix is not contained in all of the values in rows.
    If the string does not contain the delimiter or fails to meet the conditions above, the original string is returned.
    Example:
        delimiter = '.'
        str = "example.com.subdomain"
        output = "com.subdomain"
    '''
    first_delimiter_index = str.find(delimiter)
    # If there is no delimiter in the string, return the string
    if first_delimiter_index == -1:
        return str
    
    substring = str[first_delimiter_index + 1:]
    return get_substring_or_default(str, substring, rows, current_list)


def get_frequent_non_word_character_from_rows(rows):
    '''
    Returns the most frequent non-word character from the first 5 values in rows.
    Example:
        rows = ["123.456.4.1/4" , "44-55.5.1293", "11/33.99.13.12"]
        output = '.' (as '.' appearers in the values of rows more than '/' and '-')
    '''
    character_count = {}
    number_of_rows_to_check = 5
    # Counting each occurrence of a non-word character
    for index, row in enumerate(rows):
        if index == number_of_rows_to_check:
            break
        value = row[COLUMN_INDEX_IN_ROW]
        # Getting a list of all non-word characters in value using regex
        non_words_characters_list = re.findall(r'\W', value)
        # Incrementing the count for each non-word character by one
        for character in non_words_characters_list:
            character_count[character] = character_count.get(character, 0) + 1

    # Return the character with maximal count. If no non-word character was found return space by default.
    return max(character_count, key=character_count.get) if len(character_count) > 0 else ' '


def get_splitted_parts_of_string(values_list):
    '''
    The function finds the first string in values_list list which can be split by a non-word character into two substrings.
    The function returns those two substrings or a tuple of None if no string in values_list can be split by a non-word character.
    Example:
        values_list = ["1235ab6" , "44-55.5.1293", "11/33.99.13.12"]
        output = ("44-", "55.5.1293")
    '''
    for value in values_list:
        for i, char in enumerate(value):
            # Splitting the value if the i-th character is non-word and return the substrings
            if not char.isalnum() and i + 1 < len(value):
                return (value[:i+1], value[i+1:])
    return (None, None)


class FilteringTest(unittest.TestCase):
    # "Main" function which opens the parser file, checks if it has all the required fields, checks if there is data in the provided workspace and then initiates the tests for each parameter in the parser.
    def tests_main_func(self):
        if not os.path.exists(parser_file_path):
            self.fail(f"File path does not exist: {parser_file_path}")
        if not parser_file_path.endswith('.yaml'): 
            self.fail(f"Not a yaml file: {parser_file_path}")
        try:
            parser_file = get_parser(parser_file_path)
        except:
            self.fail(f"Cannot open file: {parser_file_path}")
        self.check_required_fields(parser_file)
        query_definition = create_query_definition_string(parser_file)
        self.check_data_in_workspace(query_definition)
        columns_in_answer = self.get_columns_of_parser_answer(query_definition)
        schema_of_parser = parser_file['Normalization']['Schema']
        if schema_of_parser not in all_schemas_parameters:
            self.fail(f"Schema: {schema_of_parser} - Not an existing schema or not supported by the validations script")
        param_to_column_mapping = all_schemas_parameters[schema_of_parser]
        if schema_of_parser == "EmailEvent":
            self.email_event_default_test(parser_file["ParserParams"], query_definition)
        for param in parser_file['ParserParams']:
            param_name = param['Name']
            with self.subTest():
                if param_name not in param_to_column_mapping:
                    self.fail(f"parameter: {param_name} - No such parameter in {schema_of_parser} schema")
                column_name_in_table = param_to_column_mapping[param_name]
                if schema_of_parser == "EmailEvent" and param_name == "pack":
                    self.pack_test(query_definition)
                self.send_param_to_test(
                    param, query_definition, columns_in_answer, column_name_in_table,
                    parser_file.get('ParserName'),
                )


    def send_param_to_test(self, param, query_definition, columns_in_answer, column_name_in_table, parser_name=None):
        """
        Sending parameters to the suitable test according to the parameter type  

        Parameters
        ----------
        param : A parameter field from the parser yaml file
        query_definition : A string with a definition of the parser's query
        columns_in_answer : Set of column names that will be in the response from the query call
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        """
        param_name = param['Name']
        param_type = param['Type']
        if (param_name == "pack"):
            return 
        if (param_name == "disabled"):
            self.disabled_test(query_definition)
        elif isinstance(column_name_in_table, tuple):
            self.email_recipient_test(
                param_name, query_definition, column_name_in_table, columns_in_answer, parser_name
            )
        elif column_name_in_table not in columns_in_answer:
            print(
                f"Parameter: {param_name} - mapped column {column_name_in_table} is unavailable; "
                "filtering validation is partial."
            )
            self.unavailable_column_test(param, query_definition)
            return
        elif (param_type == "datetime"):
            pass #TODO add test for datetime
        elif (param_type == "dynamic"):
            self.dynamic_test(param, query_definition, column_name_in_table)
        else:
            self.scalar_test(param, query_definition, column_name_in_table)

    
    # Checking if the provided workspace has some data
    def check_data_in_workspace(self, query_definition):
        check_data_response = self.send_query(query_definition + "query() | take 5")
        if len(check_data_response.tables[0].rows) == 0:
            self.fail("No data in the provided workspace")
          

    # Checking if all fields from "required_fields" array are in the yaml file.
    def check_required_fields(self, parser_file):
        required_fields = ["ParserParams", "ParserQuery", "Normalization.Schema" ]
        missing_fields = []
        for full_field in required_fields:
            file = parser_file
            fields = full_field.split('.')
            for field_name in fields:
                if field_name not in file:
                    missing_fields.append(full_field)
                    break
                file = file[field_name]
        if len(missing_fields) != 0:
            self.fail(f"The following fields are missing in the file:\n{missing_fields}")

    def get_count_for_query(self, query):
        return self.send_query(query + " | count\n").tables[0].rows[0][0]

    def get_comparison_rows(self, query_definition, queries, columns, baseline_query="query()"):
        # Sample discovery may use earlier requests; comparison branches must not.
        branches = [
            f"({query} | project comparison_side='{side}', {columns})"
            for side, query in queries.items()
        ]
        rows = self.send_query(
            query_definition
            + f"let baseline = materialize({baseline_query});\n"
            + "union " + ",\n".join(branches)
        ).tables[0].rows
        comparisons = {side: [] for side in queries}
        for row in rows:
            values = list(row)
            self.assertIn(values[0], comparisons, "Unexpected comparison branch")
            comparisons[values[0]].append(values[1:])
        return comparisons

    def assert_same_count(self, query_definition, actual_query, message, baseline_query="query()"):
        comparisons = self.get_comparison_rows(
            query_definition,
            {"baseline": "baseline | count", "actual": actual_query + " | count"},
            "Count", baseline_query,
        )
        for rows in comparisons.values():
            self.assertEqual(len(rows), 1, "Missing or duplicate comparison count")
        self.assertEqual(comparisons["actual"], comparisons["baseline"], message)

    def unavailable_column_test(self, param, query_definition):
        param_name = param["Name"]
        param_type = param["Type"]
        default = param["Default"]
        if param_type == "string":
            default = f"'{default}'"
        self.assert_same_count(
            query_definition, f"query({param_name}={default})",
            f"Parameter: {param_name} - Default changed the unfiltered result set.",
        )
        if param_type == "dynamic":
            absent_value = f"dynamic([{DUMMY_VALUE}])"
        elif param_type == "datetime":
            absent_value = (
                "datetime(9999-12-31T23:59:59Z)"
                if param_name == "starttime"
                else "datetime(0001-01-01T00:00:00Z)"
            )
        else:
            absent_value = INT_DUMMY_VALUE if param_type == "int" else DUMMY_VALUE
        self.assertEqual(
            self.get_count_for_query(query_definition + f"query({param_name}={absent_value})\n"),
            0,
            f"Parameter: {param_name} - Returned results for an absent value.",
        )

    def email_event_default_test(self, parser_params, query_definition):
        defaults = []
        for param in parser_params:
            default = param["Default"]
            if param["Type"] == "string":
                default = f"'{default}'"
            defaults.append(f"{param['Name']}={default}")
        self.assert_same_count(
            query_definition, f"query({', '.join(defaults)})",
            "EmailEvent - Explicit default filters changed the unfiltered result set.",
        )

    def pack_test(self, query_definition):
        self.assert_same_count(
            query_definition, "query(pack=true)",
            "Parameter: pack - Changed the number of results.", "query(pack=false)",
        )

    def email_recipient_test(self, parameter_name, query_definition, recipient_columns, columns_in_answer, parser_name=None):
        self.assert_same_count(
            query_definition, f"query({parameter_name}=dynamic([]))",
            f"Parameter: {parameter_name} - Empty array changed results.",
        )
        expressions = get_email_recipient_expressions(recipient_columns, parser_name)
        available_columns = {
            column: expression for column, expression in expressions.items()
            if column in columns_in_answer
        }
        for column in expressions:
            if column not in columns_in_answer:
                print(f"Parameter: {parameter_name} - {column} is unavailable; matching coverage is partial.")
        array_values = ", ".join(
            f"coalesce({expression}, dynamic([]))" for expression in available_columns.values()
        )
        if not available_columns:
            print(f"Parameter: {parameter_name} - recipient columns are unavailable; matching validation is partial.")
            values = []
        else:
            values = []
            for column, expression in available_columns.items():
                candidates = [row[0] for row in self.send_query(
                    query_definition
                    + f"query() | mv-expand recipient={expression} "
                    "| where isnotempty(tostring(recipient)) | distinct recipient=tostring(recipient) | take 2\n"
                ).tables[0].rows]
                if not candidates:
                    print(f"Parameter: {parameter_name} - {column} is empty; matching coverage is partial.")
                values.extend(value for value in candidates if value not in values)
        if not values:
            print(f"Parameter: {parameter_name} - no recipient values are present; matching validation is partial.")
        candidate_value_lists = [[value] for value in values]
        if len(values) > 1:
            candidate_value_lists.append(values)
        for selected_values in candidate_value_lists:
            literal = f"dynamic([{create_values_string(selected_values)}])"
            row_projection = "| project-away ASimMatching* | extend filter_test_row=tostring(pack_all()) | project filter_test_row\n"
            comparisons = self.get_comparison_rows(
                query_definition,
                {
                    "expected": f"baseline | where array_concat({array_values}) has_any ({literal}) " + row_projection,
                    "actual": f"query({parameter_name}={literal}) " + row_projection,
                },
                "filter_test_row",
            )
            expected_rows, actual_rows = comparisons["expected"], comparisons["actual"]
            self.assertTrue(expected_rows, f"Parameter: {parameter_name} - No baseline recipient match.")
            self.assertCountEqual([json.loads(row[0]) for row in actual_rows],
                                  [json.loads(row[0]) for row in expected_rows],
                                  f"Parameter: {parameter_name} - Recipient results differ from the expected union.")
        absent_count = self.get_count_for_query(
            query_definition + f"query({parameter_name}=dynamic([{DUMMY_VALUE}]))\n"
        )
        self.assertEqual(absent_count, 0, f"Parameter: {parameter_name} - Matched a fictive recipient.")
    

    def scalar_test(self, param, query_definition, column_name_in_table):
        """
        Test for parameter which are not datetime,dynamic or disabled  

        Parameters
        ----------
        param : A parameter field from the parser yaml file
        query_definition : A definition of the parser's query
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        """
        param_name = param['Name']
        no_filter_query = query_definition + create_execution_string_without_parameters(column_name_in_table)
        no_filter_response = self.send_query(no_filter_query)
        self.assertNotEqual(len(no_filter_response.tables[0].rows) , 0 , f"No data for parameter:{param_name}")
        if len(no_filter_response.tables[0].rows) == 1:
            print(
                f"Parameter: {param_name} - only one value is present; "
                "selectivity validation is partial."
            )
        rows = no_filter_response.tables[0].rows
        if "Default" in param:
            default = param["Default"]
            if param["Type"] == "string":
                default = "'" + str(default).replace("'", "''") + "'"
            comparisons = self.get_comparison_rows(
                query_definition,
                {
                    "baseline": f"baseline | summarize count() by {column_name_in_table}",
                    "actual": create_execution_strings_with_one_parameter(param_name, default, column_name_in_table).strip(),
                },
                f"{column_name_in_table}, count_",
            )
            self.assertTrue(comparisons["baseline"], f"Parameter: {param_name} - No baseline default results.")
            self.assertCountEqual(comparisons["actual"], comparisons["baseline"],
                                  f"Parameter: {param_name} - Default changed the unfiltered result set.")
        candidates = [row[0] for row in rows if row[0] is not None and row[0] != ""]
        if param_name == "response_has_ipv4":
            candidates = get_ipv4_values(rows)
        elif param_name.endswith("_has"):
            candidates = [term for value in candidates for term in re.findall(r"[^\W_]+", str(value))]
        if not candidates:
            print(f"Parameter: {param_name} - no usable positive values; matching validation is partial.")
        else:
            selected_value = candidates[0]
            value_to_filter = ("'" + str(selected_value).replace("'", "''") + "'"
                               if param["Type"] == "string" else str(selected_value))
            if param_name == "response_has_ipv4":
                predicate = f"has_ipv4(tostring({column_name_in_table}), {value_to_filter})"
            elif param_name.endswith("_has"):
                predicate = f"{column_name_in_table} has {value_to_filter}"
            else:
                predicate = f"{column_name_in_table} == {value_to_filter}"
            comparisons = self.get_comparison_rows(
                query_definition,
                {
                    "expected": f"baseline | where {predicate} | summarize count() by {column_name_in_table}",
                    "actual": create_execution_strings_with_one_parameter(param_name, value_to_filter, column_name_in_table).strip(),
                },
                f"{column_name_in_table}, count_",
            )
            self.scalar_test_check_filtering(param_name, comparisons, value_to_filter)

        # Performing a query with a non-existing value, expecting to return no results
        self.scalar_test_check_fictive_value(param_name, query_definition, column_name_in_table, param['Type'])


    def scalar_test_check_filtering(self, param_name, comparisons, value_to_filter):
        with self.subTest():
            self.assertNotEqual(0, len(comparisons["actual"]), f"Parameter: {param_name} - Got no results at all after filtering, while results where expected. Filtered by value: {value_to_filter}")
        with self.subTest():
            self.assertTrue(comparisons["expected"], f"Parameter: {param_name} - No native match for positive value: {value_to_filter}")
            self.assertCountEqual(
                comparisons["actual"],
                comparisons["expected"],
                f"Parameter: {param_name} - Results differ from native scalar matching.",
            )
        

    def scalar_test_check_fictive_value(self, parameter_name, query_definition, column_name_in_table, parameter_type):
        fictive_value = INT_DUMMY_VALUE if parameter_type == "int" else DUMMY_VALUE
        no_results_query = query_definition + create_execution_strings_with_one_parameter(parameter_name, fictive_value, column_name_in_table)
        no_results_response = self.send_query(no_results_query)
        with self.subTest():
            self.assertEqual(0, len(no_results_response.tables[0].rows), f"Parameter: {parameter_name} - Returned results for non existing filter value. Filtered by value: {fictive_value}")

        
    # Select populated candidates; the native predicate determines their selectivity.
    def get_values_for_dynamic_tests(self, rows):
        values = []
        for row in rows:
            value = row[COLUMN_INDEX_IN_ROW]
            if value is not None and value != "" and value not in values:
                values.append(value)
            if len(values) == MAX_FILTERING_PARAMETERS:
                break
        return values
    

    def get_response_for_query_with_parameters(self, parameter_name, query_definition, column_name_in_table, values_list, include_individuals=False):
        '''
        Return same-request comparison rows and the string of filter values.

        Parameters
        ----------
        parameter_name : Name of a parser's parameter
        query_definition : A definition of the parser's query
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        values_list : List of values that will be used to perform filtering.
        '''
        filter_parameters = create_values_string(values_list)
        groups = {"actual": values_list}
        if include_individuals:
            groups.update(first=values_list[:1], second=values_list[1:2])
        queries = {"baseline": f"baseline | summarize count() by {column_name_in_table}"}
        for side, values in groups.items():
            literal = f"dynamic([{create_values_string(values)}])"
            queries[side] = create_execution_strings_with_one_parameter(
                parameter_name, literal, column_name_in_table
            ).strip()
            if self.filter_is_single_column(parameter_name):
                if is_ipv4_prefix_parameter(parameter_name):
                    predicate = f"has_any_ipv4_prefix(tostring({column_name_in_table}), {literal})"
                    matching = "KQL IPv4-prefix"
                else:
                    operator = ("has_all" if parameter_name.endswith("_has_all") else
                                "has_any" if parameter_name.endswith("_has_any") else "in~")
                    predicate = f"{column_name_in_table} {operator} ({literal})"
                    matching = "native dynamic"
                queries[side + "_expected"] = (
                    f"baseline | where {predicate} | summarize count() by {column_name_in_table}"
                )
        comparisons = self.get_comparison_rows(
            query_definition, queries, f"{column_name_in_table}, count_"
        )
        if self.filter_is_single_column(parameter_name):
            for side in groups:
                self.assertCountEqual(comparisons[side], comparisons[side + "_expected"],
                                  f"Parameter: {parameter_name} - Results differ from {matching} matching.")
        return (comparisons, filter_parameters)
    

    # The function Send a query with one parameter. Refer to get_response_for_query_with_parameters for more details.
    def get_response_for_query_with_one_parameter(self, parameter_name, query_definition, column_name_in_table, values_list):
        filtering_with_one_value_list = [values_list[0]]
        return self.get_response_for_query_with_parameters(parameter_name, query_definition, column_name_in_table, filtering_with_one_value_list)


    def dynamic_tests_assertions(self, parameter_name, filtered_rows, filter_parameters, baseline_rows):
        # Native predicate equality enforces reduction when baseline matches are excluded.
        # Alias-only checks can prove a subset, but cannot identify which field matched.
        actual_count = sum(row[1] for row in filtered_rows)
        baseline_count = sum(row[1] for row in baseline_rows)
        self.assertGreater(actual_count, 0,
                           f"Parameter: {parameter_name} - Got no positive matches for: {filter_parameters}")
        for value, count in filtered_rows:
            baseline_value_count = sum(row[1] for row in baseline_rows if row[0] == value)
            self.assertLessEqual(
                count, baseline_value_count,
                f"Parameter: {parameter_name} - Filtering returned events outside the baseline."
            )
        if actual_count == baseline_count:
            print(
                f"Parameter: {parameter_name} - filter values matched all baseline events; "
                "selectivity validation is partial."
            )

    def filter_is_single_column(self, parameter_name):
        return parameter_name not in {
            "ipaddr_has_any_prefix", "hostname_has_any", "username_has_any", "hashes_has_any"
        }

    def dynamic_response_matches_filter(self, parameter_name, rows, filter_values):
        if not self.filter_is_single_column(parameter_name):
            print(
                f"Parameter: {parameter_name} - the mapped alias may omit matching fields; "
                "single-column match validation is partial."
            )
            return
        if is_ipv4_prefix_parameter(parameter_name):
            # The query helper compares results with the native KQL predicate.
            return
        normalized_filters = [str(value).casefold() for value in filter_values]
        for row in rows:
            output_value = str(row[COLUMN_INDEX_IN_ROW]).casefold()
            if parameter_name.endswith("_has_all"):
                matches = all(value in output_value for value in normalized_filters)
            elif parameter_name.endswith("_has_any"):
                matches = any(value in output_value for value in normalized_filters)
            else:
                matches = output_value in normalized_filters
            self.assertTrue(
                matches,
                f"Parameter: {parameter_name} - Filter returned an unrelated value: {output_value}",
            )

    def values_list_is_available(self, values_list, parameter_name, test_type):
        if len(values_list) == 0:
            print(
                f"Parameter: {parameter_name} - no values are available for {test_type} tests; "
                "matching validation is partial."
            )
            return False
        return True


    def dynamic_tests_helper(self, parameter_name, query_definition, no_filter_rows, column_name_in_table, values_list, test_type):
        """
        Performing filtering with one and two values (if possible) for dynamic parameters.

        Parameters
        ----------
        parameter_name : Name of a parser's parameter
        query_definition : A definition of the parser's query
        no_filter_rows : Earlier candidate-discovery rows, never used as a comparison baseline.
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        values_list : List of at most two values that will be used to perform filtering.
        test_type : Name of the specific tests performed. It can be default testing or specific testing for  has_any/has_any_prefix parameters
        """
        if not self.values_list_is_available(values_list, parameter_name, test_type):
            self.dynamic_tests_check_fictive_value(parameter_name, query_definition, column_name_in_table)
            return

        comparisons, _ = self.get_response_for_query_with_parameters(
            parameter_name, query_definition, column_name_in_table, values_list,
            include_individuals=len(values_list) > 1,
        )
        groups = {"actual": values_list}
        if len(values_list) > 1:
            groups.update(first=values_list[:1], second=values_list[1:2])
        for side, values in groups.items():
            self.dynamic_response_matches_filter(parameter_name, comparisons[side], values)
            self.dynamic_tests_assertions(
                parameter_name, comparisons[side], create_values_string(values),
                comparisons["baseline"],
            )
        if len(values_list) > 1:
            expected_values = {
                str(row[COLUMN_INDEX_IN_ROW])
                for row in comparisons["first"]
            } | {
                str(row[COLUMN_INDEX_IN_ROW])
                for row in comparisons["second"]
            }
            actual_values = {
                str(row[COLUMN_INDEX_IN_ROW])
                for row in comparisons["actual"]
            }
            self.assertEqual(
                actual_values,
                expected_values,
                f"Parameter: {parameter_name} - Multi-value filter did not return the union of individual matches."
            )
            for value in actual_values:
                first_count = sum(row[1] for row in comparisons["first"]
                                  if str(row[0]) == value)
                second_count = sum(row[1] for row in comparisons["second"]
                                   if str(row[0]) == value)
                combined_count = sum(row[1] for row in comparisons["actual"]
                                     if str(row[0]) == value)
                self.assertGreaterEqual(combined_count, max(first_count, second_count),
                                        f"Parameter: {parameter_name} - Union lost individual matches.")
                self.assertLessEqual(combined_count, first_count + second_count,
                                     f"Parameter: {parameter_name} - Union added unrelated matches.")
        else:
            print(
                f"Parameter: {parameter_name} - only one value is available for {test_type} tests; "
                "multi-value validation is partial."
            )

        # Performing a query with a non-existing value, expecting to return no results
        self.dynamic_tests_check_fictive_value(parameter_name, query_definition, column_name_in_table)
    

    # Performing filtering for dynamic parameters with values which taken from no_filter_rows. Refer to has_any_test function for parameters description.
    # These tests can be suitable for many dynamic parameters such as parameters that end with "has_any" or "has_any_prefix" but are not mandatory. 
    def dynamic_common_tests(self, parameter_name, query_definition, no_filter_rows, column_name_in_table):
        selected_values = self.get_values_for_dynamic_tests(no_filter_rows)
        with self.subTest():
            self.dynamic_tests_helper(parameter_name, query_definition, no_filter_rows, column_name_in_table, selected_values, "default")


    # Performing a query with a non-existing value, expecting to return no results. Refer to has_any_test function for parameters description.
    def dynamic_tests_check_fictive_value(self, parameter_name, query_definition, column_name_in_table):
        no_results_query = query_definition + create_execution_strings_with_one_parameter(parameter_name,f"dynamic([{DUMMY_VALUE}])" ,column_name_in_table)
        no_results_response = self.send_query(no_results_query)
        with self.subTest():
            self.assertEqual(0, len(no_results_response.tables[0].rows), f"Parameter: {parameter_name} - Returned results for non existing filter value. Filtered by value: {DUMMY_VALUE}")


    def get_substrings_list(self, rows, num_of_substrings, delimiter):
        '''
        The function return a list with at most "num_of_substrings" substrings of values from "rows" to substrings_list.
        A substring of a value will be either its postfix from after the first occurrence of delimiter in the value or its prefix until the last occurrence of delimiter in the value.
        '''
        substrings_list = []
        # Looking for values with substrings that can be appended to the list
        for row in rows:
            if len(substrings_list) == num_of_substrings:
                break

            value = row[COLUMN_INDEX_IN_ROW]
            post = get_postfix(value, rows, substrings_list, delimiter)
            # Post will equal value if: value dont contain the delimiter, post is in the list, post is contained in an item in the list.
            if post != value:
                substrings_list.append(post)
            else:
                pre = get_prefix(value, rows, substrings_list, delimiter)
                # pre will equal value if: value dont contain the delimiter, pre is in the list, pre is contained in an item in the list.
                if pre != value:
                    substrings_list.append(pre)
            
        return substrings_list
        

    def has_any_test(self, parameter_name, query_definition, no_filter_rows, column_name_in_table):
        """
        Test for dynamic parameters with a name that ends with "has_any". Filtering is made with substrings of values from no_filter_rows.   
        
        Parameters
        ----------
        parameter_name : Name of a parser's parameter
        query_definition : A definition of the parser's query
        no_filter_rows : The rows from a response for the parser query with no filter applied
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        """
        self.dynamic_common_tests(parameter_name, query_definition, no_filter_rows, column_name_in_table)
        populated_rows = [row for row in no_filter_rows if isinstance(row[0], str) and row[0]]
        delimiter = get_frequent_non_word_character_from_rows(populated_rows)
        # Getting substrings that will be the values of the filtering parameters
        selected_substrings = self.get_substrings_list(populated_rows, MAX_FILTERING_PARAMETERS, delimiter)
        with self.subTest():
            self.dynamic_tests_helper(parameter_name, query_definition, no_filter_rows, column_name_in_table, selected_substrings, "has_any")
        

    def has_all_test(self, parameter_name, query_definition, no_filter_rows, column_name_in_table):
        """
        Test for dynamic parameters with a name that ends with "has_all". Filtering is made with prefixes of values from no_filter_rows.   
        
        Parameters
        ----------
        parameter_name : Name of a parser's parameter
        query_definition : A definition of the parser's query
        no_filter_rows : The rows from a response for the parser query with no filter applied
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        """
        values_list = self.get_values_for_dynamic_tests(no_filter_rows)
        if not self.values_list_is_available(values_list, parameter_name, "has_all"):
            self.dynamic_tests_check_fictive_value(parameter_name, query_definition, column_name_in_table)
            return

        # Performing filtering with one value
        comparisons, one_value_string = self.get_response_for_query_with_one_parameter(parameter_name, query_definition, column_name_in_table, values_list)
        self.dynamic_response_matches_filter(parameter_name, comparisons["actual"], [values_list[0]])
        self.dynamic_tests_assertions(
            parameter_name,
            comparisons["actual"],
            one_value_string,
            comparisons["baseline"],
        )

        # Performing filtering with two values if possible
        first_part_of_a_value , second_part_of_a_value = get_splitted_parts_of_string(values_list)
        if first_part_of_a_value is None:
            print(
                f"Parameter: {parameter_name} - no value can be split for a multi-value has_all check; "
                "multi-value validation is partial."
            )
            self.dynamic_tests_check_fictive_value(parameter_name, query_definition, column_name_in_table)
            return
        splitted_parts_list = [first_part_of_a_value , second_part_of_a_value]
        comparisons, values_string = self.get_response_for_query_with_parameters(parameter_name, query_definition, column_name_in_table, splitted_parts_list)
        self.dynamic_response_matches_filter(parameter_name, comparisons["actual"], splitted_parts_list)
        self.dynamic_tests_assertions(
            parameter_name,
            comparisons["actual"],
            values_string,
            comparisons["baseline"],
        )

        # Performing a query with a non-existing value, expecting to return no results
        self.dynamic_tests_check_fictive_value(parameter_name, query_definition, column_name_in_table)


    def get_prefix_list(self, rows, num_of_prefixes, delimiter):
        '''
        Return up to num_of_prefixes distinct, dot-terminated IPv4 network prefixes.
        '''
        prefix_list = []
        for address in get_ipv4_values(rows):
            prefix = address.rsplit(".", 1)[0] + "."
            if prefix not in prefix_list:
                prefix_list.append(prefix)
            if len(prefix_list) == num_of_prefixes:
                break
    
        return prefix_list


    def has_any_prefix_test(self, parameter_name, query_definition, no_filter_rows, column_name_in_table):
        """
        Test for dynamic parameters with a name that ends with "has_any_prefix". Filtering is made with prefixes of values from no_filter_rows.   
        
        Parameters
        ----------
        parameter_name : Name of a parser's parameter
        query_definition : A definition of the parser's query
        no_filter_rows : The rows from a response for the parser query with no filter applied
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        """
        addresses = get_ipv4_values(no_filter_rows)[:MAX_FILTERING_PARAMETERS]
        self.dynamic_tests_helper(parameter_name, query_definition, no_filter_rows,
                                  column_name_in_table, addresses, "IPv4")
        # Getting prefixes that will be the values of the filtering parameters
        selected_prefixes = self.get_prefix_list(no_filter_rows, MAX_FILTERING_PARAMETERS, '.')
        with self.subTest():
            self.dynamic_tests_helper(parameter_name, query_definition, no_filter_rows, column_name_in_table, selected_prefixes, "has_any_prefix")
            

    def dynamic_test(self, parameter, query_definition, column_name_in_table):
        """
        Test for dynamic parameters. Dynamic parameter receive as value an array of strings.

        Parameters
        ----------
        param : A parameter field from the parser yaml file
        query_definition : A definition of the parser's query
        column_name_in_table : The name of the column in the query response on which the parameter performs filtering
        """
        parameter_name = parameter['Name']
        no_filter_query = query_definition + create_execution_string_without_parameters(column_name_in_table)
        no_filter_response = self.send_query(no_filter_query)
        no_filter_rows = no_filter_response.tables[0].rows
        self.assertNotEqual(len(no_filter_rows) , 0 , f"No data for parameter:{parameter_name}")
        if len(no_filter_rows) == 1:
            print(
                f"Parameter: {parameter_name} - only one value is present; "
                "selectivity validation is partial."
            )
        if parameter["Default"] == "dynamic([])":
            self.assert_same_count(
                query_definition, f"query({parameter_name}=dynamic([]))",
                f"Parameter: {parameter_name} - Empty array changed the unfiltered result set.",
            )

        # Specific tests parameters with certain suffixes 
        if parameter_name.endswith('has_any'):
            self.has_any_test(parameter_name, query_definition,no_filter_rows, column_name_in_table)
        elif is_ipv4_prefix_parameter(parameter_name):
            self.has_any_prefix_test(parameter_name, query_definition, no_filter_rows, column_name_in_table)
        elif parameter_name.endswith('has_all'):
            self.has_all_test(parameter_name, query_definition, no_filter_rows, column_name_in_table)
        else:
            self.dynamic_common_tests(parameter_name, query_definition, no_filter_rows, column_name_in_table)


    def disabled_test(self, query_definition):
        """
        Test for "disabled" parameter. The two checked values for this parameter are True and False.

        Parameters
        ----------
        query_definition : A string with a definition of the parser's query
        """
        disabled_true_query = query_definition + f"query(disabled=true) | summarize count()\n"
        disabled_true_response = self.send_query(disabled_true_query)
        self.assertEqual(0, disabled_true_response.tables[0].rows[0][0], "Expected to return 0 results for disabled=true")

        disabled_false_query = query_definition + f"query(disabled=false) | summarize count()\n"
        disabled_false_response = self.send_query(disabled_false_query)
        self.assertNotEqual(0, disabled_false_response.tables[0].rows[0][0], "Expected to return results for disabled=false")


    # Return a set of the columns that will appear in a response of a query call
    def get_columns_of_parser_answer(self, query_definition):
        response = self.send_query(query_definition + f"query() | getschema\n")
        columns_set = set()
        for row in response.tables[0].rows:
            columns_set.add(row['ColumnName'])
        return columns_set


    def send_query(self, query_str):
        """
        Sending a query to the workspace with the id provided by the user.
        If the query call was successful' the method returns the response to the query.

        Parameters
        ----------
        query_str : A string with the KQL query that will be sent to the workspace.
        """
        failed_query_message = f"The following query failed:\n{query_str}"
        try:
            response = client.query_workspace(
                workspace_id = ws_id,
                query = query_str,
                timespan = (start_time, end_time)
                )
            if response.status == LogsQueryStatus.PARTIAL:
                self.fail(f"Got partial response for the following query:\n{query_str}")
            elif response.status == LogsQueryStatus.FAILURE:
                self.fail(failed_query_message)
            elif response.tables == None or len(response.tables) == 0:
                self.fail("No data tables were returned in the response for the query")
            else:
                return response
        except HttpResponseError as err:
            self.fail(failed_query_message)


##############################################################################################################################

# Time bounds use ingestion time except EmailEvent's normalized message/event times.
# The legacy dispatcher does not yet exercise available datetime columns.
# Other entries map each parameter to the normalized column it filters.
all_schemas_parameters = {
    "AuditEvent" :
    {
		"actorusername_has_any" : "ActorUsername",
        "disabled" : "",
        "pack" : "",
        "endtime" : "TimeGenerated",
        "eventresult" : "EventResult",
		"eventtype_in" : "EventType",
        "newvalue_has_any" : "NewValue",
        "object_has_any" : "Object",
        "operation_has_any" : "Operation",
        "srcipaddr_has_any_prefix" : "SrcIpAddr",
        "starttime" : "TimeGenerated",
    },
    "Authentication" : 
    {
        "disabled" : "",
        "pack" : "",
        "endtime" : "TimeGenerated",
        "starttime" : "TimeGenerated",
        "targetusername_has" : "TargetUsername"
    },
    "Dns" : 
    {
        "disabled" : "",
        "pack" : "",
        "domain_has_any" : "Domain",
        "eventtype" : "EventType",
        "endtime" : "TimeGenerated",
        "response_has_any_prefix" : "DnsResponseName",
        "response_has_ipv4" : "DnsResponseName",
        "responsecodename" : "DnsResponseCodeName",
        "srcipaddr" : "SrcIpAddr",
        "starttime" : "TimeGenerated"
    },
    "EmailEvent" :
    {
        "disabled" : "",
        "starttime" : "EventStartTime",
        "endtime" : "EventEndTime",
        "ipaddr_has_any_prefix" : "IpAddr",
        "emailfromaddress_has_any" : "EmailFromAddress",
        "emailrecipient_has_any" : ("EmailToRecipients", "EmailCCRecipients", "EmailBCCRecipients"),
        "emailsubject_has_any" : "EmailSubject",
        "emaildirection_in" : "EmailDirection",
        "emaildeliverylocation_in" : "EmailDeliveryLocation",
        "eventresult" : "EventResult",
        "pack" : ""
    },
    "NetworkSession" :
    {
        "disabled" : "",
        "pack" : "",
        "dstipaddr_has_any_prefix" : "DstIpAddr",
        "dstportnumber" : "DstPortNumber",
        "dvcaction" : "DvcAction",
        "endtime" : "TimeGenerated",
        "eventresult" : "EventResult",
        "hostname_has_any" : "Hostname",
        "ipaddr_has_any_prefix" : "IpAddr",
        "srcipaddr_has_any_prefix" : "SrcIpAddr",
        "starttime" : "TimeGenerated"
    },
	"ProcessEvent" :
	{
		"actingprocess_has_any" : "ActingProcessName",
		"actorusername_has" : "ActorUsername",
		"commandline_has_all" : "CommandLine",
		"commandline_has_any" : "CommandLine",
		"commandline_has_any_ip_prefix" : "CommandLine",
		"disabled" : "",
		"pack" : "",
		"dvchostname_has_any" : "DvcHostname",
		"dvcipaddr_has_any_prefix" : "DvcIpAddr",
		"dvcname_has_any" : "",
		"endtime" : "TimeGenerated",
        "eventtype" : "EventType",
		"hashes_has_any" : "Hash",
		"parentprocess_has_any" : "ParentProcessName",
		"starttime" : "TimeGenerated",
		"targetprocess_has_any" : "TargetProcessName",
		"targetusername_has" : "TargetUsername"
	},
    "WebSession" :
    {
        "disabled" : "",
        "pack" : "",
        "endtime" : "TimeGenerated",
        "eventresult" : "EventResult",
        "eventresultdetails_in" : "EventResultDetails",
        "httpuseragent_has_any" : "HttpUserAgent",
        "ipaddr_has_any_prefix" : "IpAddr",
        "srcipaddr_has_any_prefix" : "SrcIpAddr",
        "starttime" : "TimeGenerated",
        "url_has_any" : "Url"
    }
}

##############################################################################################################################


if __name__ == '__main__':
    suite = unittest.TestLoader().loadTestsFromTestCase(FilteringTest)
    runner = unittest.TextTestRunner()
    runner.run(suite)